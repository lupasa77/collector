from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import math
import os
from typing import Any
from zoneinfo import ZoneInfo

from psycopg2 import sql
from psycopg2.extras import RealDictCursor, execute_values

from config import Config, load_config, setup_logging
from db import create_connection, release_advisory_lock, try_acquire_advisory_lock


ACTUALS_WRITER_RUNS_TABLE = "actuals_writer_runs"


@dataclass(frozen=True)
class MarketSpec:
    source_table: str
    history_table: str
    business_fields: tuple[str, ...]
    default_target_field: str
    granularity_minutes: int
    default_publish_lag_minutes: int


MARKET_SPECS: dict[str, MarketSpec] = {
    "ibex_dayahead": MarketSpec(
        source_table="ibex_dayahead",
        history_table="ibex_dayahead_history",
        business_fields=("price",),
        default_target_field="price",
        granularity_minutes=60,
        default_publish_lag_minutes=120,
    ),
    "ibex_during": MarketSpec(
        source_table="ibex_during",
        history_table="ibex_during_history",
        business_fields=("average_price", "last_price", "max_price", "min_price", "traded_energy"),
        default_target_field="last_price",
        granularity_minutes=60,
        default_publish_lag_minutes=60,
    ),
    "ibex_during_15": MarketSpec(
        source_table="ibex_during_15",
        history_table="ibex_during_15_history",
        business_fields=("average_price", "last_price", "max_price", "min_price", "traded_energy"),
        default_target_field="last_price",
        granularity_minutes=15,
        default_publish_lag_minutes=30,
    ),
}


@dataclass(frozen=True)
class ActualsConfig:
    base_config: Config
    writer_name: str
    writer_interval_seconds: int
    writer_lock_key: int
    actuals_table: str
    source_table: str
    history_table: str
    target_field: str
    granularity_minutes: int
    backfill_publish_lag_minutes: int
    source_timezone: str


def _get_env(name: str, default: str) -> str:
    value = os.getenv(name, default).strip()
    return value or default


def _get_env_int(name: str, default: int, minimum: int) -> int:
    raw = os.getenv(name, str(default))
    try:
        value = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Environment variable {name} must be an integer.") from exc
    if value < minimum:
        raise ValueError(f"Environment variable {name} must be >= {minimum}.")
    return value


def resolve_market_spec(source_table: str, target_field: str | None = None) -> tuple[MarketSpec, str]:
    spec = MARKET_SPECS.get(source_table)
    if spec is None:
        raise ValueError(
            f"Unsupported ACTUALS_SOURCE_TABLE={source_table!r}. "
            f"Allowed: {', '.join(sorted(MARKET_SPECS))}"
        )

    resolved_target = (target_field or spec.default_target_field).strip()
    if resolved_target not in spec.business_fields:
        raise ValueError(
            f"Unsupported ACTUALS_SOURCE_TARGET_FIELD={resolved_target!r} for {source_table}. "
            f"Allowed: {', '.join(spec.business_fields)}"
        )
    return spec, resolved_target


def load_actuals_config() -> ActualsConfig:
    base_config = load_config()
    source_table = _get_env("ACTUALS_SOURCE_TABLE", os.getenv("ML_TABLE_NAME", "ibex_during_15"))
    target_default = os.getenv("ML_TARGET_FIELD", "")
    target_override = os.getenv("ACTUALS_SOURCE_TARGET_FIELD", target_default).strip() or None
    spec, target_field = resolve_market_spec(source_table, target_override)
    return ActualsConfig(
        base_config=base_config,
        writer_name=_get_env("ACTUALS_WRITER_NAME", "ibex_actuals_writer"),
        writer_interval_seconds=_get_env_int("ACTUALS_WRITER_INTERVAL_SECONDS", 60, 1),
        writer_lock_key=_get_env_int("ACTUALS_WRITER_LOCK_KEY", 9042028, 1),
        actuals_table=_get_env("ML_ACTUALS_TABLE", "ibex_actual_prices"),
        source_table=source_table,
        history_table=spec.history_table,
        target_field=target_field,
        granularity_minutes=spec.granularity_minutes,
        backfill_publish_lag_minutes=_get_env_int(
            "ACTUALS_BACKFILL_PUBLISH_LAG_MINUTES",
            spec.default_publish_lag_minutes,
            1,
        ),
        source_timezone=base_config.source_timezone,
    )


def setup_actuals_logging(level_name: str) -> None:
    setup_logging(level_name)


def closed_slot_cutoff(reference_time: datetime, granularity_minutes: int) -> datetime:
    return reference_time.astimezone(timezone.utc) - timedelta(minutes=granularity_minutes)


def slot_is_closed(time_slot: datetime, reference_time: datetime, granularity_minutes: int) -> bool:
    return time_slot.astimezone(timezone.utc) <= closed_slot_cutoff(reference_time, granularity_minutes)


def compute_published_at(time_slot: datetime, publish_lag_minutes: int) -> datetime:
    return time_slot.astimezone(timezone.utc) + timedelta(minutes=publish_lag_minutes)


def normalize_datetime(value: Any, source_tz: ZoneInfo) -> Any:
    if not isinstance(value, datetime):
        return value
    if value.tzinfo is None:
        return value.replace(tzinfo=source_tz).astimezone(timezone.utc)
    return value.astimezone(timezone.utc)


def normalize_price(value: Any) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return number


def merge_backfill_sources(
    history_rows: list[dict[str, Any]],
    source_rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    merged: dict[datetime, dict[str, Any]] = {}

    for row in source_rows:
        price = normalize_price(row.get("price"))
        time_slot = row.get("time_slot")
        if time_slot is None or price is None:
            continue
        merged[time_slot] = {
            "time_slot": time_slot,
            "price": price,
            "source_kind": "source_table",
        }

    for row in history_rows:
        price = normalize_price(row.get("price"))
        time_slot = row.get("time_slot")
        if time_slot is None or price is None:
            continue
        merged[time_slot] = {
            "time_slot": time_slot,
            "price": price,
            "source_kind": "history_latest",
        }

    return [merged[slot] for slot in sorted(merged)]


def build_backfill_rows(
    rows: list[dict[str, Any]],
    publish_lag_minutes: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    prepared: list[dict[str, Any]] = []
    violations: list[dict[str, Any]] = []
    for row in rows:
        time_slot = row["time_slot"].astimezone(timezone.utc)
        published_at = compute_published_at(time_slot, publish_lag_minutes)
        record = {
            "time_slot": time_slot,
            "price": row["price"],
            "published_at": published_at,
            "source_kind": row.get("source_kind"),
        }
        if published_at <= time_slot:
            violations.append(record)
            continue
        prepared.append(record)
    return prepared, violations


def detect_gap_sequences(
    time_slots: list[datetime],
    granularity_minutes: int,
    *,
    max_samples: int = 10,
) -> dict[str, Any]:
    if len(time_slots) < 2:
        return {
            "gap_count": 0,
            "missing_slot_count": 0,
            "samples": [],
        }

    step = timedelta(minutes=granularity_minutes)
    gap_count = 0
    missing_slot_count = 0
    samples: list[dict[str, Any]] = []

    normalized = sorted(slot.astimezone(timezone.utc) for slot in time_slots)
    for previous, current in zip(normalized, normalized[1:]):
        delta = current - previous
        if delta <= step:
            continue
        gap_count += 1
        missing_slots = int((delta // step) - 1)
        missing_slot_count += missing_slots
        if len(samples) < max_samples:
            samples.append(
                {
                    "after": previous.isoformat(),
                    "before": current.isoformat(),
                    "missing_slots": missing_slots,
                }
            )

    return {
        "gap_count": gap_count,
        "missing_slot_count": missing_slot_count,
        "samples": samples,
    }


def select_forward_candidates(
    latest_history_rows: list[dict[str, Any]],
    existing_actuals_by_slot: dict[datetime, dict[str, Any]],
) -> tuple[list[dict[str, Any]], int, int]:
    candidates: list[dict[str, Any]] = []
    inserts = 0
    updates = 0
    for row in latest_history_rows:
        time_slot = row["time_slot"]
        price = normalize_price(row.get("price"))
        if time_slot is None or price is None:
            continue
        existing = existing_actuals_by_slot.get(time_slot)
        if existing is None:
            inserts += 1
            candidates.append({"time_slot": time_slot, "price": price})
            continue
        existing_price = normalize_price(existing.get("price"))
        if existing_price is None or existing_price != price:
            updates += 1
            candidates.append({"time_slot": time_slot, "price": price})
    return candidates, inserts, updates


def ensure_actuals_schema(conn, config: ActualsConfig) -> None:
    actuals_table = sql.Identifier(config.actuals_table)
    published_index = sql.Identifier(f"idx_{config.actuals_table}_published_at")
    actuals_runs_table = sql.Identifier(ACTUALS_WRITER_RUNS_TABLE)
    runs_started_index = sql.Identifier(f"idx_{ACTUALS_WRITER_RUNS_TABLE}_started_at")
    runs_status_index = sql.Identifier(f"idx_{ACTUALS_WRITER_RUNS_TABLE}_status")

    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                """
                CREATE TABLE IF NOT EXISTS {actuals_table} (
                    time_slot TIMESTAMPTZ PRIMARY KEY,
                    price DOUBLE PRECISION NOT NULL,
                    published_at TIMESTAMPTZ NOT NULL
                );
                """
            ).format(actuals_table=actuals_table)
        )
        cur.execute(
            sql.SQL(
                """
                CREATE INDEX IF NOT EXISTS {published_index}
                    ON {actuals_table} (published_at);
                """
            ).format(
                published_index=published_index,
                actuals_table=actuals_table,
            )
        )
        cur.execute(
            sql.SQL(
                """
                CREATE TABLE IF NOT EXISTS {runs_table} (
                    id BIGSERIAL PRIMARY KEY,
                    writer_name TEXT NOT NULL,
                    started_at TIMESTAMPTZ NOT NULL,
                    finished_at TIMESTAMPTZ NULL,
                    status TEXT NOT NULL,
                    rows_inserted INTEGER NOT NULL DEFAULT 0,
                    rows_updated INTEGER NOT NULL DEFAULT 0,
                    error_message TEXT NULL
                );
                """
            ).format(runs_table=actuals_runs_table)
        )
        cur.execute(
            sql.SQL("COMMENT ON TABLE {runs_table} IS 'tag: ai';").format(runs_table=actuals_runs_table)
        )
        cur.execute(
            sql.SQL(
                """
                CREATE INDEX IF NOT EXISTS {started_index}
                    ON {runs_table} (started_at DESC);
                """
            ).format(
                started_index=runs_started_index,
                runs_table=actuals_runs_table,
            )
        )
        cur.execute(
            sql.SQL(
                """
                CREATE INDEX IF NOT EXISTS {status_index}
                    ON {runs_table} (status, started_at DESC);
                """
            ).format(
                status_index=runs_status_index,
                runs_table=actuals_runs_table,
            )
        )


def create_actuals_writer_run(conn, writer_name: str, started_at: datetime) -> int:
    with conn.cursor() as cur:
        cur.execute(
            f"""
            INSERT INTO {ACTUALS_WRITER_RUNS_TABLE} (
                writer_name,
                started_at,
                status,
                rows_inserted,
                rows_updated
            )
            VALUES (%s, %s, %s, %s, %s)
            RETURNING id;
            """,
            (writer_name, started_at, "running", 0, 0),
        )
        return int(cur.fetchone()[0])


def finish_actuals_writer_run(
    conn,
    run_id: int,
    *,
    finished_at: datetime,
    status: str,
    rows_inserted: int,
    rows_updated: int,
    error_message: str | None,
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            f"""
            UPDATE {ACTUALS_WRITER_RUNS_TABLE}
            SET finished_at = %s,
                status = %s,
                rows_inserted = %s,
                rows_updated = %s,
                error_message = %s
            WHERE id = %s;
            """,
            (finished_at, status, rows_inserted, rows_updated, error_message, run_id),
        )


def fetch_latest_closed_history_rows(
    conn,
    config: ActualsConfig,
    reference_time: datetime,
) -> list[dict[str, Any]]:
    cutoff = closed_slot_cutoff(reference_time, config.granularity_minutes)
    query = sql.SQL(
        """
        SELECT DISTINCT ON (time_slot)
            time_slot,
            {target_field}::DOUBLE PRECISION AS price,
            captured_at
        FROM {history_table}
        WHERE time_slot <= %s
          AND {target_field} IS NOT NULL
        ORDER BY time_slot ASC, captured_at DESC, id DESC;
        """
    ).format(
        target_field=sql.Identifier(config.target_field),
        history_table=sql.Identifier(config.history_table),
    )
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(query, (cutoff,))
        return [
            {
                "time_slot": row["time_slot"].astimezone(timezone.utc),
                "price": normalize_price(row["price"]),
                "captured_at": row["captured_at"],
            }
            for row in cur.fetchall()
        ]


def fetch_closed_source_rows(
    conn,
    config: ActualsConfig,
    reference_time: datetime,
) -> list[dict[str, Any]]:
    try:
        source_tz = ZoneInfo(config.source_timezone)
    except Exception as exc:
        raise ValueError(
            f"Invalid SOURCE_TIMEZONE value: {config.source_timezone}. "
            "Use an IANA timezone such as UTC or Europe/Sofia."
        ) from exc

    local_cutoff = closed_slot_cutoff(reference_time, config.granularity_minutes).astimezone(source_tz).replace(tzinfo=None)
    query = sql.SQL(
        """
        SELECT
            time_slot,
            {target_field}::DOUBLE PRECISION AS price
        FROM {source_table}
        WHERE time_slot <= %s
          AND {target_field} IS NOT NULL
        ORDER BY time_slot ASC;
        """
    ).format(
        target_field=sql.Identifier(config.target_field),
        source_table=sql.Identifier(config.source_table),
    )
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(query, (local_cutoff,))
        rows = []
        for row in cur.fetchall():
            normalized_time_slot = normalize_datetime(row["time_slot"], source_tz)
            if normalized_time_slot is None:
                continue
            rows.append(
                {
                    "time_slot": normalized_time_slot,
                    "price": normalize_price(row["price"]),
                }
            )
        return rows


def fetch_existing_actuals_map(
    conn,
    config: ActualsConfig,
    time_slots: list[datetime] | None = None,
) -> dict[datetime, dict[str, Any]]:
    base = sql.SQL(
        """
        SELECT time_slot, price, published_at
        FROM {actuals_table}
        """
    ).format(actuals_table=sql.Identifier(config.actuals_table))

    params: tuple[Any, ...] = ()
    if time_slots:
        query = base + sql.SQL(" WHERE time_slot = ANY(%s) ORDER BY time_slot ASC;")
        params = (time_slots,)
    else:
        query = base + sql.SQL(" ORDER BY time_slot ASC;")

    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(query, params)
        return {
            row["time_slot"].astimezone(timezone.utc): {
                "price": normalize_price(row["price"]),
                "published_at": row["published_at"],
            }
            for row in cur.fetchall()
        }


def fetch_actuals_table_summary(conn, config: ActualsConfig) -> dict[str, Any]:
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            sql.SQL(
                """
                SELECT
                    COUNT(*)::BIGINT AS row_count,
                    MIN(time_slot) AS min_time_slot,
                    MAX(time_slot) AS max_time_slot,
                    COUNT(*) FILTER (WHERE published_at <= time_slot)::BIGINT AS invalid_published_at_rows
                FROM {actuals_table};
                """
            ).format(actuals_table=sql.Identifier(config.actuals_table))
        )
        row = cur.fetchone()
    return dict(row)


def fetch_all_actual_time_slots(conn, config: ActualsConfig) -> list[datetime]:
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("SELECT time_slot FROM {actuals_table} ORDER BY time_slot ASC;").format(
                actuals_table=sql.Identifier(config.actuals_table)
            )
        )
        return [value[0].astimezone(timezone.utc) for value in cur.fetchall()]


def insert_backfill_rows(conn, config: ActualsConfig, rows: list[dict[str, Any]]) -> None:
    if not rows:
        return

    values = [
        (row["time_slot"], row["price"], row["published_at"])
        for row in rows
    ]
    query = sql.SQL(
        """
        INSERT INTO {actuals_table} (time_slot, price, published_at)
        VALUES %s
        ON CONFLICT (time_slot) DO NOTHING;
        """
    ).format(actuals_table=sql.Identifier(config.actuals_table))
    with conn.cursor() as cur:
        execute_values(cur, query.as_string(conn), values, page_size=1000)


def upsert_forward_rows(
    conn,
    config: ActualsConfig,
    rows: list[dict[str, Any]],
    published_at: datetime,
) -> None:
    if not rows:
        return

    values = [
        (row["time_slot"], row["price"], published_at)
        for row in rows
    ]
    query = sql.SQL(
        """
        INSERT INTO {actuals_table} (time_slot, price, published_at)
        VALUES %s
        ON CONFLICT (time_slot) DO UPDATE
        SET price = EXCLUDED.price,
            published_at = CASE
                WHEN {actuals_table}.price IS DISTINCT FROM EXCLUDED.price
                    THEN EXCLUDED.published_at
                ELSE {actuals_table}.published_at
            END
        WHERE {actuals_table}.price IS DISTINCT FROM EXCLUDED.price;
        """
    ).format(actuals_table=sql.Identifier(config.actuals_table))
    with conn.cursor() as cur:
        execute_values(cur, query.as_string(conn), values, page_size=1000)


__all__ = [
    "ACTUALS_WRITER_RUNS_TABLE",
    "ActualsConfig",
    "MarketSpec",
    "build_backfill_rows",
    "closed_slot_cutoff",
    "compute_published_at",
    "create_actuals_writer_run",
    "detect_gap_sequences",
    "ensure_actuals_schema",
    "fetch_all_actual_time_slots",
    "fetch_actuals_table_summary",
    "fetch_closed_source_rows",
    "fetch_existing_actuals_map",
    "fetch_latest_closed_history_rows",
    "finish_actuals_writer_run",
    "insert_backfill_rows",
    "load_actuals_config",
    "merge_backfill_sources",
    "release_advisory_lock",
    "select_forward_candidates",
    "setup_actuals_logging",
    "slot_is_closed",
    "try_acquire_advisory_lock",
    "upsert_forward_rows",
]
