from __future__ import annotations

import logging
import time
import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from config import Config, load_config, setup_logging
from db import (
    create_connection,
    create_run,
    fetch_latest_history_for_slots,
    fetch_source_rows,
    finish_run,
    insert_history_rows,
    release_advisory_lock,
    try_acquire_advisory_lock,
)

LOGGER = logging.getLogger("ibex-history-collector")


@dataclass(frozen=True)
class TableSpec:
    source_table: str
    history_table: str
    business_fields: list[str]


TABLE_SPECS = [
    TableSpec(
        source_table="ibex_dayahead",
        history_table="ibex_dayahead_history",
        business_fields=["price"],
    ),
    TableSpec(
        source_table="ibex_during",
        history_table="ibex_during_history",
        business_fields=[
            "average_price",
            "last_price",
            "max_price",
            "min_price",
            "traded_energy",
        ],
    ),
    TableSpec(
        source_table="ibex_during_15",
        history_table="ibex_during_15_history",
        business_fields=[
            "average_price",
            "last_price",
            "max_price",
            "min_price",
            "traded_energy",
        ],
    ),
]


def normalize_datetime(value: Any, source_tz: ZoneInfo) -> Any:
    if not isinstance(value, datetime):
        return value
    if value.tzinfo is None:
        return value.replace(tzinfo=source_tz).astimezone(timezone.utc)
    return value.astimezone(timezone.utc)


def normalize_source_row(
    row: dict[str, Any],
    business_fields: list[str],
    source_tz: ZoneInfo,
) -> dict[str, Any]:
    normalized = {
        "time_slot": normalize_datetime(row.get("time_slot"), source_tz),
        "source_created_at": normalize_datetime(row.get("created_at"), source_tz),
        "source_updated_at": normalize_datetime(row.get("updated_at"), source_tz),
    }
    for field in business_fields:
        normalized[field] = row.get(field)
    return normalized


def normalize_history_row(
    row: dict[str, Any],
    business_fields: list[str],
    source_tz: ZoneInfo,
) -> dict[str, Any]:
    normalized = {
        "time_slot": normalize_datetime(row.get("time_slot"), source_tz),
        "source_created_at": normalize_datetime(row.get("source_created_at"), source_tz),
        "source_updated_at": normalize_datetime(row.get("source_updated_at"), source_tz),
    }
    for field in business_fields:
        normalized[field] = row.get(field)
    return normalized


def row_signature(row: dict[str, Any], business_fields: list[str]) -> tuple[Any, ...]:
    fields = [*business_fields, "source_created_at", "source_updated_at"]
    return tuple(row.get(field) for field in fields)


def _fingerprint_value(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).isoformat(timespec="microseconds")
    return value


def compute_row_fingerprint(row: dict[str, Any], business_fields: list[str]) -> str:
    fields = ["time_slot", *business_fields, "source_created_at", "source_updated_at"]
    payload = {field: _fingerprint_value(row.get(field)) for field in fields}
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def process_table(
    conn,
    spec: TableSpec,
    window_start: datetime,
    window_end: datetime,
    captured_at: datetime,
    source_tz: ZoneInfo,
) -> tuple[int, int]:
    source_rows_raw = fetch_source_rows(
        conn=conn,
        source_table=spec.source_table,
        business_fields=spec.business_fields,
        window_start=window_start,
        window_end=window_end,
    )
    source_rows = [
        normalize_source_row(row=row, business_fields=spec.business_fields, source_tz=source_tz)
        for row in source_rows_raw
    ]
    source_count = len(source_rows)

    if source_count == 0:
        return 0, 0

    source_by_slot: dict[datetime, dict[str, Any]] = {}
    for row in source_rows:
        slot = row["time_slot"]
        if slot is not None:
            source_by_slot[slot] = row

    time_slots = list(source_by_slot.keys())
    latest_history_raw = fetch_latest_history_for_slots(
        conn=conn,
        history_table=spec.history_table,
        business_fields=spec.business_fields,
        time_slots=time_slots,
    )
    latest_history = [
        normalize_history_row(
            row=row,
            business_fields=spec.business_fields,
            source_tz=source_tz,
        )
        for row in latest_history_raw
    ]
    latest_history_by_slot = {row["time_slot"]: row for row in latest_history}

    rows_to_insert: list[dict[str, Any]] = []
    for time_slot, source_row in source_by_slot.items():
        latest_row = latest_history_by_slot.get(time_slot)
        if latest_row is not None and row_signature(source_row, spec.business_fields) == row_signature(
            latest_row, spec.business_fields
        ):
            continue
        row_for_insert = dict(source_row)
        row_for_insert["captured_at"] = captured_at
        row_for_insert["row_fingerprint"] = compute_row_fingerprint(
            row=source_row,
            business_fields=spec.business_fields,
        )
        rows_to_insert.append(row_for_insert)

    inserted = insert_history_rows(
        conn=conn,
        history_table=spec.history_table,
        business_fields=spec.business_fields,
        rows=rows_to_insert,
    )
    return source_count, inserted


def run_cycle(config: Config, source_tz: ZoneInfo) -> None:
    cycle_started_at = datetime.now(timezone.utc)
    window_start = cycle_started_at - timedelta(days=config.lookback_days)
    window_end = cycle_started_at + timedelta(days=config.lookahead_days)

    LOGGER.info(
        "Cycle started. Window: [%s, %s], source_tz=%s",
        window_start.isoformat(),
        window_end.isoformat(),
        config.source_timezone,
    )

    with create_connection(config) as conn:
        lock_acquired = try_acquire_advisory_lock(conn, config.collector_lock_key)
        if not lock_acquired:
            LOGGER.info(
                "Cycle skipped: advisory lock %s is held by another collector instance.",
                config.collector_lock_key,
            )
            return

        try:
            run_id = create_run(conn, config.collector_name, cycle_started_at)
            conn.commit()

            total_inserted = 0
            try:
                for spec in TABLE_SPECS:
                    source_count, inserted_count = process_table(
                        conn=conn,
                        spec=spec,
                        window_start=window_start,
                        window_end=window_end,
                        captured_at=cycle_started_at,
                        source_tz=source_tz,
                    )
                    total_inserted += inserted_count
                    LOGGER.info(
                        "Table %s -> read=%s, inserted=%s",
                        spec.source_table,
                        source_count,
                        inserted_count,
                    )

                finish_run(
                    conn=conn,
                    run_id=run_id,
                    finished_at=datetime.now(timezone.utc),
                    status="success",
                    rows_inserted=total_inserted,
                    error_message=None,
                )
                conn.commit()
                LOGGER.info("Cycle finished. Total inserted=%s", total_inserted)
            except Exception as exc:
                conn.rollback()
                error_text = str(exc)[:4000]
                try:
                    finish_run(
                        conn=conn,
                        run_id=run_id,
                        finished_at=datetime.now(timezone.utc),
                        status="failed",
                        rows_inserted=0,
                        error_message=error_text,
                    )
                    conn.commit()
                except Exception:
                    LOGGER.exception("Failed to update collector_runs after cycle error.")
                raise
        finally:
            try:
                release_advisory_lock(conn, config.collector_lock_key)
                conn.commit()
            except Exception:
                LOGGER.exception(
                    "Failed to release advisory lock key=%s.",
                    config.collector_lock_key,
                )


def main() -> None:
    config = load_config()
    setup_logging(config.log_level)

    try:
        source_tz = ZoneInfo(config.source_timezone)
    except Exception as exc:
        raise ValueError(
            f"Invalid SOURCE_TIMEZONE value: {config.source_timezone}. Use IANA timezone (e.g. UTC, Europe/Sofia)."
        ) from exc

    LOGGER.info(
        "Collector started with interval=%ss, lookback_days=%s, lookahead_days=%s, lock_key=%s",
        config.poll_interval_seconds,
        config.lookback_days,
        config.lookahead_days,
        config.collector_lock_key,
    )

    while True:
        try:
            run_cycle(config=config, source_tz=source_tz)
        except Exception:
            LOGGER.exception("Cycle failed.")

        time.sleep(config.poll_interval_seconds)


if __name__ == "__main__":
    main()
