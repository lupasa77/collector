from __future__ import annotations

import os
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from threading import Lock
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

import psycopg2
from fastapi import BackgroundTasks, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from psycopg2 import sql
from psycopg2.extras import RealDictCursor
from psycopg2.pool import ThreadedConnectionPool

from collector import run_cycle as run_collector_cycle
from config import load_config, load_local_env, setup_logging
from ml_config import load_ml_config
from profile_pipeline import (
    build_profile_forecast,
    ensure_schema as ensure_profile_schema,
    get_comparison as get_profile_comparison,
    get_actual_price_curve,
    get_forecast_for_date,
    get_profiles_list,
    load_profile_config,
    rebuild_profiles_standalone,
    run_forecast_standalone,
)
from plan_pipeline import (
    generate_plan,
    get_plan_for_date,
    get_plan_range,
    ensure_schema as ensure_plan_schema,
)
from profitability_backtest import (
    create_pending_run,
    get_daily as get_profitability_daily,
    get_summary as get_profitability_summary,
    list_runs as list_profitability_runs,
    run_backtest as run_profitability_backtest,
)
from ml_pipeline import (
    get_dataset_scope_specs,
    get_ml_alert_rows,
    get_ml_monitoring_payload,
    get_ml_status_payload,
    get_forecast_mode_specs,
    get_supported_training_methods,
    predict_current_slots,
    predict_historical_slots,
    preview_training_dataset,
    replay_historical_range,
    resolve_target_field,
    run_training_cycle,
)
from mladen_reader import read_mladen_battery_metadata, read_mladen_operation
from profitability import compute_mladen_revenue, revenue_result_to_dict
from training_metrics import normalize_training_run_metrics

TABLE_SPECS: dict[str, dict[str, Any]] = {
    "ibex_dayahead": {
        "history_table": "ibex_dayahead_history",
        "fields": ["price"],
        "default_metric": "price",
    },
    "ibex_during": {
        "history_table": "ibex_during_history",
        "fields": ["average_price", "last_price", "max_price", "min_price", "traded_energy"],
        "default_metric": "last_price",
    },
    "ibex_during_15": {
        "history_table": "ibex_during_15_history",
        "fields": ["average_price", "last_price", "max_price", "min_price", "traded_energy"],
        "default_metric": "last_price",
    },
}

load_local_env()

_DB_POOL: ThreadedConnectionPool | None = None
_DB_POOL_LOCK = Lock()


def _get_pool() -> ThreadedConnectionPool:
    global _DB_POOL
    if _DB_POOL is None:
        with _DB_POOL_LOCK:
            if _DB_POOL is None:
                _DB_POOL = ThreadedConnectionPool(
                    minconn=2,
                    maxconn=10,
                    host=get_required_env("DB_HOST"),
                    port=get_int_env("DB_PORT", 5432),
                    dbname=get_required_env("DB_NAME"),
                    user=get_required_env("DB_USER"),
                    password=get_required_env("DB_PASSWORD"),
                    connect_timeout=10,
                    options="-c timezone=UTC",
                )
    return _DB_POOL


ACTION_TASKS: dict[str, dict[str, Any]] = {}
ACTION_TASKS_LOCK = Lock()


class MlActionRequest(BaseModel):
    table: str = Field(default="ibex_during_15")
    target_field: str | None = Field(default=None)
    dataset_scope: str = Field(default="all_history")
    dataset_days: int | None = Field(default=None, ge=1, le=3650)
    dataset_start_utc: str | None = Field(default=None)
    dataset_end_utc: str | None = Field(default=None)
    training_method: str = Field(default="gradient_boosting")
    evaluation_days: int | None = Field(default=None, ge=1, le=365)
    min_train_rows: int | None = Field(default=None, ge=10, le=1_000_000)
    min_unique_slots: int | None = Field(default=None, ge=5, le=1_000_000)
    model_params: dict[str, Any] = Field(default_factory=dict)


class PredictionActionRequest(MlActionRequest):
    lookback_hours: int = Field(default=0, ge=0, le=240)
    lookahead_hours: int = Field(default=72, ge=1, le=240)
    training_run_id: int | None = Field(default=None, ge=1)
    forecast_mode: str | None = Field(default=None)


class ProfitabilityBacktestRequest(BaseModel):
    from_date: date
    to_date: date
    seed: int = Field(default=42)


def get_required_env(name: str) -> str:
    value = os.getenv(name)
    if value is None or value.strip() == "":
        raise RuntimeError(f"Environment variable {name} is required.")
    return value


def get_required_env_any(primary: str, fallback: str) -> str:
    value = os.getenv(primary)
    if value is not None and value.strip() != "":
        return value
    return get_required_env(fallback)


def get_int_env(name: str, default: int) -> int:
    value = os.getenv(name, str(default))
    try:
        return int(value)
    except ValueError as exc:
        raise RuntimeError(f"Environment variable {name} must be int.") from exc


def get_float_env(name: str, default: float) -> float:
    value = os.getenv(name, str(default))
    try:
        return float(value)
    except ValueError as exc:
        raise RuntimeError(f"Environment variable {name} must be float.") from exc


def _connect_elhim_db():
    return psycopg2.connect(
        host=get_required_env_any("ELHIM_DB_HOST", "MLADEN_DB_HOST"),
        port=get_int_env("ELHIM_DB_PORT", get_int_env("MLADEN_DB_PORT", 5432)),
        dbname=get_required_env_any("ELHIM_DB_NAME", "MLADEN_DB_NAME"),
        user=get_required_env_any("ELHIM_DB_USER", "MLADEN_DB_USER"),
        password=get_required_env_any("ELHIM_DB_PASSWORD", "MLADEN_DB_PASSWORD"),
        connect_timeout=10,
        options="-c timezone=UTC -c default_transaction_read_only=on",
    )


def get_source_timezone() -> ZoneInfo:
    source_tz_name = os.getenv("SOURCE_TIMEZONE", "UTC")
    try:
        return ZoneInfo(source_tz_name)
    except Exception as exc:
        raise RuntimeError(
            f"Invalid SOURCE_TIMEZONE value: {source_tz_name}. Use IANA timezone name."
        ) from exc


def normalize_datetime(value: Any, source_tz: ZoneInfo) -> Any:
    if not isinstance(value, datetime):
        return value
    if value.tzinfo is None:
        return value.replace(tzinfo=source_tz).astimezone(timezone.utc)
    return value.astimezone(timezone.utc)


def serialize_value(value: Any, source_tz: ZoneInfo) -> Any:
    if isinstance(value, datetime):
        return normalize_datetime(value, source_tz).isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, dict):
        return {k: serialize_value(v, source_tz) for k, v in value.items()}
    if isinstance(value, list):
        return [serialize_value(v, source_tz) for v in value]
    return value


def serialize_rows(rows: list[dict[str, Any]], source_tz: ZoneInfo) -> list[dict[str, Any]]:
    serialized: list[dict[str, Any]] = []
    for row in rows:
        serialized.append({key: serialize_value(value, source_tz) for key, value in row.items()})
    return serialized


def parse_iso_datetime(value: str, source_tz: ZoneInfo) -> datetime:
    normalized = value.strip()
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid datetime format: {value}") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=source_tz)
    return parsed.astimezone(timezone.utc)


def parse_optional_iso_datetime(value: str | None, source_tz: ZoneInfo) -> datetime | None:
    if value is None or value.strip() == "":
        return None
    return parse_iso_datetime(value, source_tz)


def _normalize_dataset_scope(
    dataset_scope: str,
    dataset_days: int | None,
    dataset_start: datetime | None,
    dataset_end: datetime | None,
) -> str:
    scope = (dataset_scope or "all_history").strip().lower()
    if scope == "last_n_days":
        if dataset_days is None or dataset_days <= 0:
            raise HTTPException(status_code=400, detail="dataset_days must be > 0 when dataset_scope='last_n_days'.")
    elif scope == "custom_range":
        if dataset_start is None and dataset_end is None:
            raise HTTPException(
                status_code=400,
                detail="dataset_scope='custom_range' requires dataset_start_utc or dataset_end_utc.",
            )
    elif scope != "all_history":
        raise HTTPException(
            status_code=400,
            detail="Unsupported dataset scope. Allowed: all_history, last_n_days, custom_range.",
        )

    if dataset_start is not None and dataset_end is not None and dataset_end < dataset_start:
        raise HTTPException(status_code=400, detail="dataset_end_utc must be greater than or equal to dataset_start_utc.")
    return scope


def _build_dataset_preview_query(
    *,
    history_table: str,
    target_field: str,
    actuals_table: str,
    actuals_time_slot_field: str,
    actuals_market_field: str | None,
    actuals_market_value: str | None,
) -> sql.SQL:
    actuals_where_parts: list[sql.Composable] = [sql.SQL("1=1")]
    if actuals_market_field and actuals_market_value is not None:
        actuals_where_parts.append(
            sql.SQL("{field} = {value}").format(
                field=sql.Identifier(actuals_market_field),
                value=sql.Literal(actuals_market_value),
            )
        )

    return sql.SQL(
        """
        WITH max_slot AS (
            SELECT MAX(time_slot) AS max_time_slot
            FROM {history_table}
        ),
        scope AS (
            SELECT
                CASE
                    WHEN %s = 'last_n_days'
                        THEN COALESCE(%s::timestamptz, (SELECT max_time_slot FROM max_slot))
                             - (%s::int * INTERVAL '1 day')
                    ELSE %s::timestamptz
                END AS scope_start,
                CASE
                    WHEN %s = 'last_n_days'
                        THEN COALESCE(%s::timestamptz, (SELECT max_time_slot FROM max_slot))
                    ELSE %s::timestamptz
                END AS scope_end
        ),
        scoped AS (
            SELECT
                id,
                captured_at,
                time_slot,
                {target_field} AS target_value
            FROM {history_table}
            CROSS JOIN scope
            WHERE (scope.scope_start IS NULL OR time_slot >= scope.scope_start)
              AND (scope.scope_end IS NULL OR time_slot <= scope.scope_end)
        ),
        summary_rows AS (
            SELECT
                COUNT(*)::BIGINT AS filtered_rows,
                MIN(time_slot) AS filtered_window_start_utc,
                MAX(time_slot) AS filtered_window_end_utc
            FROM scoped
        ),
        distinct_slots AS (
            SELECT DISTINCT time_slot
            FROM scoped
        ),
        actuals_slots AS (
            SELECT DISTINCT {actuals_time_slot_field} AS time_slot
            FROM {actuals_table}
            WHERE {actuals_where_clause}
        ),
        slot_summary AS (
            SELECT
                COUNT(*)::BIGINT AS filtered_slots,
                COUNT(a.time_slot)::BIGINT AS filtered_slots_with_actuals
            FROM distinct_slots ds
            LEFT JOIN actuals_slots a ON a.time_slot = ds.time_slot
        ),
        coverage_weekday AS (
            SELECT
                (EXTRACT(ISODOW FROM time_slot AT TIME ZONE 'UTC')::INT - 1) AS weekday,
                COUNT(*)::BIGINT AS cnt
            FROM distinct_slots
            GROUP BY 1
        ),
        coverage_hour AS (
            SELECT
                EXTRACT(HOUR FROM time_slot AT TIME ZONE 'UTC')::INT AS hour,
                COUNT(*)::BIGINT AS cnt
            FROM distinct_slots
            GROUP BY 1
        ),
        sample_rows AS (
            SELECT id, captured_at, time_slot, target_value
            FROM scoped
            ORDER BY time_slot DESC, captured_at DESC, id DESC
            LIMIT %s
        )
        SELECT
            sr.filtered_rows,
            ss.filtered_slots,
            ss.filtered_slots_with_actuals,
            sr.filtered_window_start_utc,
            sr.filtered_window_end_utc,
            COALESCE(
                (
                    SELECT ARRAY_AGG(COALESCE(cw.cnt, 0)::BIGINT ORDER BY g.weekday)
                    FROM generate_series(0, 6) AS g(weekday)
                    LEFT JOIN coverage_weekday cw ON cw.weekday = g.weekday
                ),
                ARRAY[]::BIGINT[]
            ) AS by_weekday,
            COALESCE(
                (
                    SELECT ARRAY_AGG(COALESCE(ch.cnt, 0)::BIGINT ORDER BY g.hour)
                    FROM generate_series(0, 23) AS g(hour)
                    LEFT JOIN coverage_hour ch ON ch.hour = g.hour
                ),
                ARRAY[]::BIGINT[]
            ) AS by_hour,
            COALESCE(
                (
                    SELECT json_agg(
                        json_build_object(
                            'id', id,
                            'captured_at', captured_at,
                            'time_slot', time_slot,
                            'target_value', target_value
                        )
                        ORDER BY time_slot DESC, captured_at DESC, id DESC
                    )
                    FROM sample_rows
                ),
                '[]'::json
            ) AS rows
        FROM summary_rows sr
        CROSS JOIN slot_summary ss;
        """
    ).format(
        history_table=sql.Identifier(history_table),
        target_field=sql.Identifier(target_field),
        actuals_table=sql.Identifier(actuals_table),
        actuals_time_slot_field=sql.Identifier(actuals_time_slot_field),
        actuals_where_clause=sql.SQL(" AND ").join(actuals_where_parts),
    )


# ─── Gap detection helpers ────────────────────────────────────────────────────


def _find_collector_gaps(gap_threshold_seconds: int) -> list[dict[str, Any]]:
    rows = fetch_all(
        """
        WITH with_next AS (
            SELECT
                finished_at AS gap_start,
                LEAD(started_at) OVER (ORDER BY started_at) AS gap_end
            FROM collector_runs
            WHERE status = 'success' AND finished_at IS NOT NULL
        )
        SELECT gap_start, gap_end,
               EXTRACT(EPOCH FROM (gap_end - gap_start))::BIGINT AS duration_seconds
        FROM with_next
        WHERE gap_end IS NOT NULL
          AND EXTRACT(EPOCH FROM (gap_end - gap_start)) > %s
        ORDER BY gap_start;
        """,
        (gap_threshold_seconds,),
    )
    return [dict(row) for row in rows]


def _find_history_gaps(history_table: str, gap_threshold_seconds: int) -> list[dict[str, Any]]:
    query = sql.SQL(
        """
        WITH distinct_captures AS (SELECT DISTINCT captured_at FROM {ht}),
        with_next AS (
            SELECT captured_at AS gap_start,
                   LEAD(captured_at) OVER (ORDER BY captured_at) AS gap_end
            FROM distinct_captures
        )
        SELECT gap_start, gap_end,
               EXTRACT(EPOCH FROM (gap_end - gap_start))::BIGINT AS duration_seconds
        FROM with_next
        WHERE gap_end IS NOT NULL
          AND EXTRACT(EPOCH FROM (gap_end - gap_start)) > %s
        ORDER BY gap_start;
        """
    ).format(ht=sql.Identifier(history_table))
    rows = fetch_all(query, (gap_threshold_seconds,))
    return [dict(row) for row in rows]


def _merge_gap_sources(
    runs_gaps: list[dict[str, Any]],
    history_gaps: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    matched_runs: set[int] = set()
    matched_history: set[int] = set()
    result: list[dict[str, Any]] = []

    for i, rg in enumerate(runs_gaps):
        for j, hg in enumerate(history_gaps):
            if j in matched_history:
                continue
            if rg["gap_start"] < hg["gap_end"] and rg["gap_end"] > hg["gap_start"]:
                merged_start = min(rg["gap_start"], hg["gap_start"])
                merged_end = max(rg["gap_end"], hg["gap_end"])
                result.append({
                    "gap_start": merged_start,
                    "gap_end": merged_end,
                    "duration_seconds": int((merged_end - merged_start).total_seconds()),
                    "detected_by": "both",
                })
                matched_runs.add(i)
                matched_history.add(j)
                break

    for i, rg in enumerate(runs_gaps):
        if i not in matched_runs:
            result.append({**rg, "detected_by": "runs"})

    for j, hg in enumerate(history_gaps):
        if j not in matched_history:
            result.append({**hg, "detected_by": "history"})

    result.sort(key=lambda x: x["gap_start"])
    return result


def _classify_dataset_slots(
    history_table: str,
    merged_gaps: list[dict[str, Any]],
    dataset_start: datetime | None,
    dataset_end: datetime | None,
) -> dict[str, Any]:
    conditions: list[sql.Composable] = []
    params: list[Any] = []
    if dataset_start is not None:
        conditions.append(sql.SQL("time_slot >= %s"))
        params.append(dataset_start)
    if dataset_end is not None:
        conditions.append(sql.SQL("time_slot <= %s"))
        params.append(dataset_end)

    where = (sql.SQL(" WHERE ") + sql.SQL(" AND ").join(conditions)) if conditions else sql.SQL("")
    query = sql.SQL(
        "SELECT time_slot, MIN(captured_at) AS first_captured_at FROM {ht}{where} GROUP BY time_slot"
    ).format(ht=sql.Identifier(history_table), where=where)

    rows = fetch_all(query, tuple(params))
    if not rows:
        return {
            "total_slots": 0,
            "slot_counts": {"clean": 0, "target_corrupt": 0, "history_corrupt": 0},
            "usable_slots": 0,
            "excluded_slots": 0,
        }

    tz = timezone.utc
    gap_intervals: list[tuple[datetime, datetime]] = []
    for gap in merged_gaps:
        gs = gap["gap_start"]
        ge = gap["gap_end"]
        if isinstance(gs, datetime) and gs.tzinfo is None:
            gs = gs.replace(tzinfo=tz)
        if isinstance(ge, datetime) and ge.tzinfo is None:
            ge = ge.replace(tzinfo=tz)
        gap_intervals.append((gs, ge))

    counts: dict[str, int] = {"clean": 0, "target_corrupt": 0, "history_corrupt": 0}
    for row in rows:
        slot = row["time_slot"]
        first_cap = row["first_captured_at"]
        if isinstance(slot, datetime) and slot.tzinfo is None:
            slot = slot.replace(tzinfo=tz)
        if isinstance(first_cap, datetime) and first_cap.tzinfo is None:
            first_cap = first_cap.replace(tzinfo=tz)

        status = "clean"
        for gs, ge in gap_intervals:
            if gs <= slot <= ge:
                status = "target_corrupt"
                break
            if first_cap < ge and gs < slot:
                status = "history_corrupt"
                break
        counts[status] = counts.get(status, 0) + 1

    usable = counts["clean"]
    excluded = counts["target_corrupt"] + counts["history_corrupt"]
    return {
        "total_slots": len(rows),
        "slot_counts": counts,
        "usable_slots": usable,
        "excluded_slots": excluded,
    }


def _compute_slot_coverage(
    history_table: str,
    dataset_start: datetime | None,
    dataset_end: datetime | None,
) -> dict[str, Any]:
    conditions: list[sql.Composable] = []
    params: list[Any] = []
    if dataset_start is not None:
        conditions.append(sql.SQL("time_slot >= %s"))
        params.append(dataset_start)
    if dataset_end is not None:
        conditions.append(sql.SQL("time_slot <= %s"))
        params.append(dataset_end)

    where = (sql.SQL(" WHERE ") + sql.SQL(" AND ").join(conditions)) if conditions else sql.SQL("")
    query = sql.SQL("SELECT DISTINCT time_slot FROM {ht}{where}").format(
        ht=sql.Identifier(history_table), where=where
    )
    rows = fetch_all(query, tuple(params))
    if not rows:
        return {"by_weekday": [0] * 7, "by_hour": [0] * 24}

    by_weekday = [0] * 7
    by_hour = [0] * 24
    tz = timezone.utc
    for row in rows:
        slot = row["time_slot"]
        if isinstance(slot, datetime):
            if slot.tzinfo is None:
                slot = slot.replace(tzinfo=tz)
            by_weekday[slot.weekday()] += 1
            by_hour[slot.hour] += 1

    return {"by_weekday": by_weekday, "by_hour": by_hour}


def build_runtime_ml_config(
    *,
    table: str,
    target_field: str,
    dataset_scope: str | None = None,
    dataset_days: int | None = None,
    dataset_start_utc: datetime | None = None,
    dataset_end_utc: datetime | None = None,
    training_method: str | None = None,
    evaluation_days: int | None = None,
    min_train_rows: int | None = None,
    min_unique_slots: int | None = None,
    model_params: dict[str, Any] | None = None,
):
    base_config = load_ml_config()
    return replace(
        base_config,
        table_name=table,
        target_field=target_field,
        dataset_scope=dataset_scope or base_config.dataset_scope,
        dataset_days=dataset_days if dataset_days is not None else base_config.dataset_days,
        dataset_start_utc=dataset_start_utc,
        dataset_end_utc=dataset_end_utc,
        candidate_model_key=training_method or base_config.candidate_model_key,
        evaluation_days=evaluation_days if evaluation_days is not None else base_config.evaluation_days,
        min_train_rows=min_train_rows if min_train_rows is not None else base_config.min_train_rows,
        min_unique_slots=min_unique_slots if min_unique_slots is not None else base_config.min_unique_slots,
        model_params=model_params or {},
    )


def fetch_all(query: sql.SQL | str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
    pool = _get_pool()
    conn = pool.getconn()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(query, params)
            return list(cur.fetchall())
    except Exception:
        conn.rollback()
        raise
    finally:
        pool.putconn(conn)


def fetch_one(query: sql.SQL | str, params: tuple[Any, ...] = ()) -> dict[str, Any] | None:
    pool = _get_pool()
    conn = pool.getconn()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(query, params)
            row = cur.fetchone()
            return dict(row) if row else None
    except Exception:
        conn.rollback()
        raise
    finally:
        pool.putconn(conn)


def get_table_spec(table: str) -> dict[str, Any]:
    spec = TABLE_SPECS.get(table)
    if spec is None:
        raise HTTPException(status_code=400, detail=f"Unsupported table: {table}")
    return spec


def resolve_ml_target_field(table: str, target_field: str | None) -> str:
    try:
        return resolve_target_field(table, target_field)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def compute_changes(
    rows: list[dict[str, Any]],
    compare_fields: list[str],
    source_tz: ZoneInfo,
) -> list[dict[str, Any]]:
    previous_by_slot: dict[datetime, dict[str, Any]] = {}
    result: list[dict[str, Any]] = []

    for row in rows:
        slot = normalize_datetime(row.get("time_slot"), source_tz)
        previous = previous_by_slot.get(slot) if slot is not None else None

        changed_fields: list[str] = []
        change_details: list[dict[str, Any]] = []

        if previous is None:
            changed_fields = ["initial_snapshot"]
        else:
            for field in compare_fields:
                old_value = previous.get(field)
                new_value = row.get(field)
                if old_value != new_value:
                    changed_fields.append(field)
                    change_details.append(
                        {
                            "field": field,
                            "old": serialize_value(old_value, source_tz),
                            "new": serialize_value(new_value, source_tz),
                        }
                    )

        enriched = dict(row)
        enriched["changed_fields"] = changed_fields
        enriched["changed_count"] = len(changed_fields)
        enriched["is_initial"] = previous is None
        enriched["change_details"] = change_details
        result.append(enriched)

        if slot is not None:
            previous_by_slot[slot] = row

    return result


def get_time_window(lookback_hours: int, lookahead_hours: int) -> tuple[datetime, datetime]:
    now_utc = datetime.now(timezone.utc)
    return now_utc - timedelta(hours=lookback_hours), now_utc + timedelta(hours=lookahead_hours)


def get_schema_requirements() -> tuple[dict[str, set[str]], str | None]:
    requirements: dict[str, set[str]] = {}

    for table_name, spec in TABLE_SPECS.items():
        fields = set(spec["fields"])
        requirements[table_name] = {"time_slot", "created_at", "updated_at", *fields}
        requirements[spec["history_table"]] = {
            "id",
            "captured_at",
            "source_created_at",
            "source_updated_at",
            "time_slot",
            "row_fingerprint",
            *fields,
        }

    requirements["collector_runs"] = {
        "id",
        "collector_name",
        "started_at",
        "finished_at",
        "status",
        "rows_inserted",
        "error_message",
    }
    requirements["ml_training_runs"] = {
        "id",
        "model_name",
        "table_name",
        "target_field",
        "selected_strategy",
        "candidate_model_name",
        "started_at",
        "finished_at",
        "status",
        "train_rows",
        "test_rows",
        "train_slots",
        "test_slots",
        "window_start",
        "window_end",
        "evaluation_start",
        "evaluation_end",
        "metrics_json",
        "top_correlations_json",
        "feature_importances_json",
        "feature_columns_json",
        "artifact_sha256",
        "artifact",
        "error_message",
    }
    requirements["ml_alerts"] = {
        "id",
        "created_at",
        "severity",
        "alert_type",
        "model_name",
        "table_name",
        "target_field",
        "artifact_sha256",
        "artifact_schema_version",
        "feature_schema_version",
        "message",
        "details",
        "status",
        "resolved_at",
    }
    requirements["ml_prediction_audit"] = {
        "id",
        "created_at",
        "model_name",
        "table_name",
        "target_field",
        "artifact_sha256",
        "artifact_schema_version",
        "feature_schema_version",
        "as_of_utc",
        "time_slot",
        "delivery_day",
        "horizon_minutes",
        "horizon_bucket",
        "current_value",
        "current_value_field",
        "seasonal_baseline_prediction",
        "blend_baseline_prediction",
        "ml_raw_prediction",
        "active_prediction",
        "selected_baseline_strategy",
        "selected_strategy",
        "selected_alpha",
        "actual_final_value",
        "actual_available_at",
        "error_current",
        "error_seasonal",
        "error_blend",
        "error_ml_raw",
        "error_active",
        "evaluation_status",
        "warning_type",
        "warning_message",
        "fallback_reason",
    }

    try:
        ml_config = load_ml_config()
    except Exception as exc:
        return requirements, f"ML config is invalid: {exc}"

    if ml_config.final_value_source == "actuals_table":
        actuals_columns = {
            ml_config.actuals_time_slot_field,
            ml_config.actuals_target_field,
        }
        if ml_config.actuals_available_at_field:
            actuals_columns.add(ml_config.actuals_available_at_field)
        if ml_config.actuals_market_field:
            actuals_columns.add(ml_config.actuals_market_field)
        requirements[ml_config.actuals_table] = actuals_columns

    return requirements, None


def inspect_schema_contract() -> dict[str, Any]:
    requirements, config_error = get_schema_requirements()
    table_names = sorted(requirements)
    rows = fetch_all(
        """
        SELECT table_name, column_name
        FROM information_schema.columns
        WHERE table_schema = current_schema()
          AND table_name = ANY(%s);
        """,
        (table_names,),
    )

    existing_columns: dict[str, set[str]] = {}
    for row in rows:
        table_name = str(row["table_name"])
        existing_columns.setdefault(table_name, set()).add(str(row["column_name"]))

    table_checks: list[dict[str, Any]] = []
    blocking_issues: list[str] = []
    ready_tables = 0

    for table_name in table_names:
        expected_columns = set(requirements[table_name])
        actual_columns = existing_columns.get(table_name, set())
        missing_columns = sorted(expected_columns - actual_columns)
        present = bool(actual_columns)
        ready = present and not missing_columns
        if ready:
            ready_tables += 1
        elif not present:
            blocking_issues.append(f"Missing table `{table_name}`.")
        else:
            missing_columns_text = ", ".join(missing_columns)
            blocking_issues.append(f"Table `{table_name}` is missing columns: {missing_columns_text}.")

        table_checks.append(
            {
                "table_name": table_name,
                "present": present,
                "ready": ready,
                "expected_columns": sorted(expected_columns),
                "missing_columns": missing_columns,
            }
        )

    if config_error:
        blocking_issues.append(config_error)

    return {
        "schema_ok": not blocking_issues,
        "schema_error": config_error,
        "schema_summary": f"{ready_tables}/{len(table_checks)} required tables match the API contract.",
        "ready_tables": ready_tables,
        "required_tables": len(table_checks),
        "blocking_issues": blocking_issues,
        "schema_checks": table_checks,
    }


def _store_action_task(task_id: str, payload: dict[str, Any]) -> None:
    with ACTION_TASKS_LOCK:
        ACTION_TASKS[task_id] = payload


def _update_action_task(task_id: str, **updates: Any) -> None:
    with ACTION_TASKS_LOCK:
        task = ACTION_TASKS.get(task_id)
        if task is None:
            return
        task.update(updates)


def _list_action_tasks(limit: int) -> list[dict[str, Any]]:
    with ACTION_TASKS_LOCK:
        rows = list(ACTION_TASKS.values())
    rows.sort(key=lambda item: str(item.get("started_at") or ""), reverse=True)
    return rows[:limit]


def _run_action_task(task_id: str, runner) -> None:
    setup_logging(os.getenv("LOG_LEVEL", "INFO"))
    try:
        result = runner()
        result_status = str(result.get("status") or "success") if isinstance(result, dict) else "success"
        _update_action_task(
            task_id,
            status=result_status,
            finished_at=datetime.now(timezone.utc).isoformat(),
            result=result,
        )
    except Exception as exc:
        _update_action_task(
            task_id,
            status="failed",
            finished_at=datetime.now(timezone.utc).isoformat(),
            error_message=str(exc),
        )


def _enqueue_action(background_tasks: BackgroundTasks, action_type: str, label: str, params: dict[str, Any], runner) -> dict[str, Any]:
    source_tz = get_source_timezone()
    task_id = str(uuid4())
    task = {
        "task_id": task_id,
        "action_type": action_type,
        "label": label,
        "params": params,
        "status": "running",
        "started_at": datetime.now(timezone.utc).isoformat(),
        "finished_at": None,
        "result": None,
        "error_message": None,
    }
    _store_action_task(task_id, task)
    background_tasks.add_task(_run_action_task, task_id, runner)
    return serialize_value(task, source_tz)


app = FastAPI(title="GridPredition API", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=os.getenv("API_CORS_ORIGINS", "*").split(","),
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/health")
def healthcheck() -> dict[str, Any]:
    source_tz = get_source_timezone()
    db_ok = False
    db_error = None
    schema_ok = False
    schema_error = None
    schema_summary = "Schema check was not started."
    blocking_issues: list[str] = []
    schema_checks: list[dict[str, Any]] = []
    ready_tables = 0
    required_tables = 0

    try:
        row = fetch_one("SELECT 1 AS ok;")
        db_ok = row is not None and row.get("ok") == 1
        if db_ok:
            try:
                schema_report = inspect_schema_contract()
            except Exception as exc:
                schema_error = str(exc)
                schema_summary = "Schema check failed while inspecting metadata tables."
                blocking_issues = [f"Schema check failed: {exc}"]
            else:
                schema_ok = bool(schema_report["schema_ok"])
                schema_error = schema_report["schema_error"]
                schema_summary = schema_report["schema_summary"]
                blocking_issues = schema_report["blocking_issues"]
                schema_checks = schema_report["schema_checks"]
                ready_tables = int(schema_report["ready_tables"])
                required_tables = int(schema_report["required_tables"])
    except Exception as exc:
        db_error = str(exc)
        schema_error = "Schema check skipped because the database connection failed."
        schema_summary = "Schema check skipped because the database connection failed."

    status = "ok" if db_ok and schema_ok else "degraded"

    return {
        "status": status,
        "db_ok": db_ok,
        "db_error": db_error,
        "schema_ok": schema_ok,
        "schema_error": schema_error,
        "schema_summary": schema_summary,
        "ready_tables": ready_tables,
        "required_tables": required_tables,
        "blocking_issues": blocking_issues,
        "schema_checks": schema_checks,
        "source_timezone": str(source_tz),
        "server_time_utc": datetime.now(timezone.utc).isoformat(),
    }


@app.get("/api/meta")
def get_meta() -> dict[str, Any]:
    payload: dict[str, Any] = {
        "tables": TABLE_SPECS,
        "ml_methods": get_supported_training_methods(),
        "dataset_scopes": get_dataset_scope_specs(),
        "forecast_modes": get_forecast_mode_specs(),
        "ml_defaults": {},
    }
    try:
        ml_config = load_ml_config()
    except Exception as exc:
        payload["config_error"] = str(exc)
        return payload

    payload["ml_defaults"] = {
        "training_method": ml_config.candidate_model_key,
        "dataset_scope": ml_config.dataset_scope,
        "evaluation_days": ml_config.evaluation_days,
        "min_train_rows": ml_config.min_train_rows,
        "min_unique_slots": ml_config.min_unique_slots,
    }
    return payload


@app.get("/api/profitability/elhim")
def get_elhim_profitability(
    from_date: date = Query(...),
    to_date: date = Query(...),
    idle_threshold_kw: float | None = Query(None, ge=0, le=100),
) -> dict[str, Any]:
    if to_date < from_date:
        raise HTTPException(status_code=400, detail="to_date must be greater than or equal to from_date.")
    if (to_date - from_date).days > 366:
        raise HTTPException(status_code=400, detail="Date range is too large. Use 366 days or less.")

    threshold = idle_threshold_kw if idle_threshold_kw is not None else get_float_env("ELHIM_IDLE_THRESHOLD_KW", get_float_env("MLADEN_IDLE_THRESHOLD_KW", 1.0))
    source_tz = get_source_timezone()
    pool = _get_pool()
    ibex_conn = pool.getconn()
    elhim_conn = None
    try:
        try:
            elhim_conn = _connect_elhim_db()
        except Exception as exc:
            raise HTTPException(status_code=503, detail=f"Elhim database unavailable: {exc}") from exc

        slots = read_mladen_operation(
            elhim_conn,
            from_date,
            to_date,
            idle_threshold_kw=threshold,
        )
        metadata = read_mladen_battery_metadata(elhim_conn)
        result = compute_mladen_revenue(
            ibex_conn,
            slots,
            rated_capacity=metadata.get("rated_capacity"),
            rated_power=metadata.get("rated_power"),
        )
        payload = revenue_result_to_dict(result)
        payload["from_date"] = from_date.isoformat()
        payload["to_date"] = to_date.isoformat()
        payload["idle_threshold_kw"] = threshold
        payload["object_path"] = metadata.get("object_path")
        return serialize_value(payload, source_tz)
    except HTTPException:
        raise
    except Exception as exc:
        if elhim_conn is not None:
            elhim_conn.rollback()
        ibex_conn.rollback()
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    finally:
        if elhim_conn is not None:
            elhim_conn.close()
        pool.putconn(ibex_conn)


@app.get("/api/profitability/mladen")
def get_mladen_profitability_compat(
    from_date: date = Query(...),
    to_date: date = Query(...),
    idle_threshold_kw: float | None = Query(None, ge=0, le=100),
) -> dict[str, Any]:
    return get_elhim_profitability(from_date, to_date, idle_threshold_kw)


@app.get("/api/ml/dataset/preview")
def get_ml_dataset_preview(
    table: str = Query("ibex_during_15"),
    target_field: str | None = Query(None),
    dataset_scope: str = Query("all_history"),
    dataset_days: int | None = Query(None, ge=1, le=3650),
    dataset_start_utc: str | None = Query(None),
    dataset_end_utc: str | None = Query(None),
    evaluation_days: int | None = Query(None, ge=1, le=365),
    min_train_rows: int | None = Query(None, ge=10, le=1_000_000),
    min_unique_slots: int | None = Query(None, ge=5, le=1_000_000),
    sample_limit: int = Query(20, ge=1, le=200),
) -> dict[str, Any]:
    source_tz = get_source_timezone()
    get_table_spec(table)
    resolved_target_field = resolve_ml_target_field(table, target_field)
    dataset_start = parse_optional_iso_datetime(dataset_start_utc, source_tz)
    dataset_end = parse_optional_iso_datetime(dataset_end_utc, source_tz)
    config = build_runtime_ml_config(
        table=table,
        target_field=resolved_target_field,
        dataset_scope=dataset_scope,
        dataset_days=dataset_days,
        dataset_start_utc=dataset_start,
        dataset_end_utc=dataset_end,
        evaluation_days=evaluation_days,
        min_train_rows=min_train_rows,
        min_unique_slots=min_unique_slots,
    )

    try:
        payload = preview_training_dataset(
            config=config,
            table_name=table,
            target_field=resolved_target_field,
            dataset_scope=dataset_scope,
            dataset_days=dataset_days,
            dataset_start_utc=dataset_start,
            dataset_end_utc=dataset_end,
            evaluation_days=evaluation_days,
            min_train_rows=min_train_rows,
            min_unique_slots=min_unique_slots,
            sample_limit=sample_limit,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return serialize_value(payload, source_tz)


@app.get("/api/collector/status")
def get_collector_status() -> dict[str, Any]:
    source_tz = get_source_timezone()
    poll_interval = get_int_env("POLL_INTERVAL_SECONDS", 60)

    try:
        latest_run = fetch_one(
            """
            SELECT id, collector_name, started_at, finished_at, status, rows_inserted, error_message
            FROM collector_runs
            ORDER BY started_at DESC
            LIMIT 1;
            """
        )
    except Exception as exc:
        return {
            "status": "failed",
            "is_stale": True,
            "poll_interval_seconds": poll_interval,
            "message": f"Collector status unavailable: {exc}",
            "latest_run": None,
        }
    if latest_run is None:
        return {
            "status": "unknown",
            "is_stale": True,
            "poll_interval_seconds": poll_interval,
            "message": "No rows in collector_runs yet.",
            "latest_run": None,
        }

    started_at = normalize_datetime(latest_run.get("started_at"), source_tz)
    if not isinstance(started_at, datetime):
        raise HTTPException(status_code=500, detail="collector_runs.started_at is invalid.")

    age_seconds = int((datetime.now(timezone.utc) - started_at).total_seconds())
    is_stale = age_seconds > poll_interval * 4

    run_status = str(latest_run.get("status") or "unknown")
    if run_status == "success" and not is_stale:
        health_status = "healthy"
    elif run_status == "failed":
        health_status = "failed"
    elif is_stale:
        health_status = "stale"
    else:
        health_status = "warning"

    return {
        "status": health_status,
        "is_stale": is_stale,
        "age_seconds": age_seconds,
        "poll_interval_seconds": poll_interval,
        "latest_run": serialize_value(latest_run, source_tz),
    }


@app.get("/api/collector/runs")
def get_collector_runs(limit: int = Query(100, ge=1, le=1000)) -> dict[str, Any]:
    source_tz = get_source_timezone()
    rows = fetch_all(
        """
        SELECT id, collector_name, started_at, finished_at, status, rows_inserted, error_message
        FROM collector_runs
        ORDER BY started_at DESC
        LIMIT %s;
        """,
        (limit,),
    )
    return {"rows": serialize_rows(rows, source_tz)}


@app.get("/api/forecasts/current")
def get_current_forecasts(
    table: str,
    lookback_hours: int = Query(24, ge=1, le=240),
    lookahead_hours: int = Query(72, ge=1, le=240),
) -> dict[str, Any]:
    source_tz = get_source_timezone()
    spec = get_table_spec(table)
    fields: list[str] = spec["fields"]
    window_start, window_end = get_time_window(lookback_hours=lookback_hours, lookahead_hours=lookahead_hours)

    columns = ["time_slot", *fields, "created_at", "updated_at"]
    query = sql.SQL(
        """
        SELECT {columns}
        FROM {table}
        WHERE time_slot >= %s
          AND time_slot <= %s
        ORDER BY time_slot ASC;
        """
    ).format(
        columns=sql.SQL(", ").join(sql.Identifier(col) for col in columns),
        table=sql.Identifier(table),
    )
    rows = fetch_all(query, (window_start, window_end))

    return {
        "table": table,
        "fields": fields,
        "window_start_utc": window_start.isoformat(),
        "window_end_utc": window_end.isoformat(),
        "rows": serialize_rows(rows, source_tz),
    }


@app.get("/api/history/changes")
def get_history_changes(
    table: str,
    lookback_hours: int = Query(24, ge=1, le=240),
    lookahead_hours: int = Query(72, ge=1, le=240),
    limit: int = Query(5000, ge=100, le=50000),
) -> dict[str, Any]:
    source_tz = get_source_timezone()
    spec = get_table_spec(table)
    history_table: str = spec["history_table"]
    fields: list[str] = spec["fields"]
    compare_fields = [*fields, "source_created_at", "source_updated_at"]
    window_start, window_end = get_time_window(lookback_hours=lookback_hours, lookahead_hours=lookahead_hours)

    columns = ["id", "captured_at", "source_created_at", "source_updated_at", "time_slot", *fields]
    query = sql.SQL(
        """
        SELECT {columns}
        FROM {history_table}
        WHERE time_slot >= %s
          AND time_slot <= %s
        ORDER BY time_slot ASC, captured_at ASC, id ASC
        LIMIT %s;
        """
    ).format(
        columns=sql.SQL(", ").join(sql.Identifier(col) for col in columns),
        history_table=sql.Identifier(history_table),
    )
    rows = fetch_all(query, (window_start, window_end, limit))
    rows_with_changes = compute_changes(rows=rows, compare_fields=compare_fields, source_tz=source_tz)

    return {
        "table": table,
        "history_table": history_table,
        "fields": fields,
        "window_start_utc": window_start.isoformat(),
        "window_end_utc": window_end.isoformat(),
        "rows": serialize_rows(rows_with_changes, source_tz),
    }


@app.get("/api/history/versions")
def get_versions_per_slot(
    table: str,
    captured_lookback_days: int = Query(7, ge=1, le=120),
) -> dict[str, Any]:
    source_tz = get_source_timezone()
    spec = get_table_spec(table)
    history_table: str = spec["history_table"]
    captured_end = datetime.now(timezone.utc)
    captured_start = captured_end - timedelta(days=captured_lookback_days)

    query = sql.SQL(
        """
        SELECT time_slot, COUNT(*)::INTEGER AS versions
        FROM {history_table}
        WHERE captured_at >= %s
          AND captured_at <= %s
        GROUP BY time_slot
        ORDER BY time_slot ASC;
        """
    ).format(history_table=sql.Identifier(history_table))
    rows = fetch_all(query, (captured_start, captured_end))

    return {
        "table": table,
        "history_table": history_table,
        "captured_start_utc": captured_start.isoformat(),
        "captured_end_utc": captured_end.isoformat(),
        "rows": serialize_rows(rows, source_tz),
    }


@app.get("/api/history/slot")
def get_slot_evolution(
    table: str,
    time_slot: str,
) -> dict[str, Any]:
    source_tz = get_source_timezone()
    spec = get_table_spec(table)
    history_table: str = spec["history_table"]
    fields: list[str] = spec["fields"]
    compare_fields = [*fields, "source_created_at", "source_updated_at"]
    parsed_slot = parse_iso_datetime(time_slot, source_tz)

    columns = ["id", "captured_at", "source_created_at", "source_updated_at", "time_slot", *fields]
    query = sql.SQL(
        """
        SELECT {columns}
        FROM {history_table}
        WHERE time_slot = %s
        ORDER BY captured_at ASC, id ASC;
        """
    ).format(
        columns=sql.SQL(", ").join(sql.Identifier(col) for col in columns),
        history_table=sql.Identifier(history_table),
    )
    rows = fetch_all(query, (parsed_slot,))
    rows_with_changes = compute_changes(rows=rows, compare_fields=compare_fields, source_tz=source_tz)

    return {
        "table": table,
        "history_table": history_table,
        "time_slot_utc": parsed_slot.isoformat(),
        "fields": fields,
        "rows": serialize_rows(rows_with_changes, source_tz),
    }


@app.get("/api/ml/status")
def get_ml_status(
    table: str = Query("ibex_during_15"),
    target_field: str | None = Query(None),
) -> dict[str, Any]:
    resolved_target_field = resolve_ml_target_field(table, target_field)
    config = load_ml_config()
    payload = get_ml_status_payload(
        config=config,
        table_name=table,
        target_field=resolved_target_field,
    )
    payload["latest_run"] = normalize_training_run_metrics(payload.get("latest_run"))
    return serialize_value(payload, get_source_timezone())


@app.get("/api/ml/runs")
def get_ml_runs(
    table: str = Query("ibex_during_15"),
    target_field: str | None = Query(None),
    limit: int = Query(30, ge=1, le=200),
) -> dict[str, Any]:
    source_tz = get_source_timezone()
    resolved_target_field = resolve_ml_target_field(table, target_field)
    rows = fetch_all(
        """
        SELECT
            id,
            model_name,
            table_name,
            target_field,
            selected_strategy,
            candidate_model_name,
            started_at,
            finished_at,
            status,
            train_rows,
            test_rows,
            train_slots,
            test_slots,
            window_start,
            window_end,
            evaluation_start,
            evaluation_end,
            metrics_json,
            top_correlations_json,
            feature_importances_json,
            feature_columns_json,
            artifact_sha256,
            error_message
        FROM ml_training_runs
        WHERE table_name = %s
          AND target_field = %s
        ORDER BY started_at DESC
        LIMIT %s;
        """,
        (table, resolved_target_field, limit),
    )
    rows = [normalize_training_run_metrics(row) or row for row in rows]
    return {
        "table": table,
        "target_field": resolved_target_field,
        "rows": serialize_rows(rows, source_tz),
    }


@app.get("/api/ml/alerts")
def get_ml_alerts(
    table: str = Query("ibex_during_15"),
    target_field: str | None = Query(None),
    limit: int = Query(100, ge=1, le=500),
) -> dict[str, Any]:
    resolved_target_field = resolve_ml_target_field(table, target_field)
    config = load_ml_config()
    payload = get_ml_alert_rows(
        config,
        table_name=table,
        target_field=resolved_target_field,
        limit=limit,
    )
    return serialize_value(payload, get_source_timezone())


@app.get("/api/ml/monitoring")
def get_ml_monitoring(
    table: str = Query("ibex_during_15"),
    target_field: str | None = Query(None),
) -> dict[str, Any]:
    resolved_target_field = resolve_ml_target_field(table, target_field)
    config = load_ml_config()
    payload = get_ml_monitoring_payload(
        config,
        table_name=table,
        target_field=resolved_target_field,
    )
    return serialize_value(payload, get_source_timezone())


@app.get("/api/ml/predictions/current")
def get_current_ml_predictions(
    table: str = Query("ibex_during_15"),
    target_field: str | None = Query(None),
    lookback_hours: int = Query(0, ge=0, le=240),
    lookahead_hours: int = Query(72, ge=1, le=240),
    training_run_id: int | None = Query(None, ge=1),
    forecast_mode: str | None = Query(None),
) -> dict[str, Any]:
    source_tz = get_source_timezone()
    resolved_target_field = resolve_ml_target_field(table, target_field)
    config = load_ml_config()

    try:
        payload = predict_current_slots(
            config=config,
            table_name=table,
            target_field=resolved_target_field,
            lookback_hours=lookback_hours,
            lookahead_hours=lookahead_hours,
            training_run_id=training_run_id,
            forecast_mode=forecast_mode,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return serialize_value(payload, source_tz)


@app.get("/api/ml/predictions/replay")
def get_historical_ml_predictions(
    table: str = Query("ibex_during_15"),
    target_field: str | None = Query(None),
    as_of_utc: str = Query(...),
    lookback_hours: int = Query(0, ge=0, le=240),
    lookahead_hours: int = Query(72, ge=1, le=240),
    training_run_id: int | None = Query(None, ge=1),
    forecast_mode: str | None = Query(None),
) -> dict[str, Any]:
    source_tz = get_source_timezone()
    resolved_target_field = resolve_ml_target_field(table, target_field)
    config = load_ml_config()
    as_of = parse_iso_datetime(as_of_utc, source_tz)

    try:
        payload = predict_historical_slots(
            config=config,
            as_of=as_of,
            table_name=table,
            target_field=resolved_target_field,
            lookback_hours=lookback_hours,
            lookahead_hours=lookahead_hours,
            training_run_id=training_run_id,
            forecast_mode=forecast_mode,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return serialize_value(payload, source_tz)


@app.get("/api/ml/predictions/replay-range")
def get_historical_ml_prediction_range(
    table: str = Query("ibex_during_15"),
    target_field: str | None = Query(None),
    range_start_utc: str = Query(...),
    range_end_utc: str = Query(...),
    step_hours: int = Query(6, ge=1, le=168),
    lookback_hours: int = Query(0, ge=0, le=240),
    lookahead_hours: int = Query(72, ge=1, le=240),
    training_run_id: int | None = Query(None, ge=1),
    forecast_mode: str | None = Query(None),
) -> dict[str, Any]:
    source_tz = get_source_timezone()
    resolved_target_field = resolve_ml_target_field(table, target_field)
    config = load_ml_config()
    range_start = parse_iso_datetime(range_start_utc, source_tz)
    range_end = parse_iso_datetime(range_end_utc, source_tz)

    try:
        payload = replay_historical_range(
            config=config,
            range_start=range_start,
            range_end=range_end,
            step_hours=step_hours,
            table_name=table,
            target_field=resolved_target_field,
            lookback_hours=lookback_hours,
            lookahead_hours=lookahead_hours,
            training_run_id=training_run_id,
            forecast_mode=forecast_mode,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return serialize_value(payload, source_tz)


@app.get("/api/actions")
def get_action_tasks(limit: int = Query(20, ge=1, le=100)) -> dict[str, Any]:
    source_tz = get_source_timezone()
    return {"rows": serialize_rows(_list_action_tasks(limit), source_tz)}


@app.get("/api/actions/{task_id}")
def get_action_task(task_id: str) -> dict[str, Any]:
    source_tz = get_source_timezone()
    with ACTION_TASKS_LOCK:
        task = ACTION_TASKS.get(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail=f"Unknown task id: {task_id}")
    return serialize_value(task, source_tz)


@app.post("/api/actions/collector/run-once")
def run_collector_once(background_tasks: BackgroundTasks) -> dict[str, Any]:
    def runner() -> dict[str, Any]:
        config = load_config()
        source_tz = get_source_timezone()
        run_collector_cycle(config=config, source_tz=source_tz)
        return {
            "message": "Collector cycle finished.",
            "collector_name": config.collector_name,
        }

    return _enqueue_action(
        background_tasks=background_tasks,
        action_type="collector_run_once",
        label="Collector cycle",
        params={},
        runner=runner,
    )


@app.post("/api/actions/ml/train-once")
def run_ml_train_once(request: MlActionRequest, background_tasks: BackgroundTasks) -> dict[str, Any]:
    source_tz = get_source_timezone()
    table = request.table
    get_table_spec(table)
    resolved_target_field = resolve_ml_target_field(table, request.target_field)
    dataset_start = parse_optional_iso_datetime(request.dataset_start_utc, source_tz)
    dataset_end = parse_optional_iso_datetime(request.dataset_end_utc, source_tz)

    def runner() -> dict[str, Any]:
        config = build_runtime_ml_config(
            table=table,
            target_field=resolved_target_field,
            dataset_scope=request.dataset_scope,
            dataset_days=request.dataset_days,
            dataset_start_utc=dataset_start,
            dataset_end_utc=dataset_end,
            training_method=request.training_method,
            evaluation_days=request.evaluation_days,
            min_train_rows=request.min_train_rows,
            min_unique_slots=request.min_unique_slots,
            model_params=request.model_params,
        )
        result = run_training_cycle(config)
        return {
            "status": result.get("status", "success"),
            "message": "ML training cycle finished.",
            "table": table,
            "target_field": resolved_target_field,
            "training_method": request.training_method,
            "training_result": result,
            "details": result.get("message"),
        }

    return _enqueue_action(
        background_tasks=background_tasks,
        action_type="ml_train_once",
        label="ML training",
        params={
            "table": table,
            "target_field": resolved_target_field,
            "training_method": request.training_method,
            "dataset_scope": request.dataset_scope,
            "dataset_days": request.dataset_days,
            "dataset_start_utc": request.dataset_start_utc,
            "dataset_end_utc": request.dataset_end_utc,
            "evaluation_days": request.evaluation_days,
            "min_train_rows": request.min_train_rows,
            "min_unique_slots": request.min_unique_slots,
            "model_params": request.model_params,
        },
        runner=runner,
    )


@app.get("/api/dataset/gaps")
def get_dataset_gaps(
    table: str = Query("ibex_during_15"),
    dataset_start_utc: str | None = Query(None),
    dataset_end_utc: str | None = Query(None),
) -> dict[str, Any]:
    source_tz = get_source_timezone()
    spec = get_table_spec(table)
    history_table: str = spec["history_table"]
    poll_interval = get_int_env("POLL_INTERVAL_SECONDS", 60)
    gap_threshold_seconds = poll_interval * 2

    dataset_start = parse_optional_iso_datetime(dataset_start_utc, source_tz)
    dataset_end = parse_optional_iso_datetime(dataset_end_utc, source_tz)

    runs_gaps = _find_collector_gaps(gap_threshold_seconds)
    history_gaps = _find_history_gaps(history_table, gap_threshold_seconds)

    if dataset_start is not None:
        runs_gaps = [g for g in runs_gaps if g["gap_end"] >= dataset_start]
        history_gaps = [g for g in history_gaps if g["gap_end"] >= dataset_start]
    if dataset_end is not None:
        runs_gaps = [g for g in runs_gaps if g["gap_start"] <= dataset_end]
        history_gaps = [g for g in history_gaps if g["gap_start"] <= dataset_end]

    merged_gaps = _merge_gap_sources(runs_gaps, history_gaps)

    return serialize_value(
        {
            "table": table,
            "history_table": history_table,
            "poll_interval_seconds": poll_interval,
            "gap_threshold_seconds": gap_threshold_seconds,
            "total_gaps": len(merged_gaps),
            "gaps": merged_gaps,
        },
        source_tz,
    )


@app.get("/api/dataset/preview")
def get_dataset_preview_with_gaps(
    table: str = Query("ibex_during_15"),
    target_field: str | None = Query(None),
    dataset_scope: str = Query("all_history"),
    dataset_days: int | None = Query(None, ge=1, le=3650),
    dataset_start_utc: str | None = Query(None),
    dataset_end_utc: str | None = Query(None),
    evaluation_days: int | None = Query(None, ge=1, le=365),
    min_train_rows: int | None = Query(None, ge=10, le=1_000_000),
    min_unique_slots: int | None = Query(None, ge=5, le=1_000_000),
    sample_limit: int = Query(20, ge=1, le=200),
) -> dict[str, Any]:
    source_tz = get_source_timezone()
    spec = get_table_spec(table)
    history_table: str = spec["history_table"]
    resolved_target_field = resolve_ml_target_field(table, target_field)
    ml_config = load_ml_config()
    dataset_start = parse_optional_iso_datetime(dataset_start_utc, source_tz)
    dataset_end = parse_optional_iso_datetime(dataset_end_utc, source_tz)

    normalized_scope = _normalize_dataset_scope(dataset_scope, dataset_days, dataset_start, dataset_end)
    effective_min_train_rows = min_train_rows or ml_config.min_train_rows
    effective_min_unique_slots = min_unique_slots or ml_config.min_unique_slots
    horizon_count = max(1, len(set(ml_config.forecast_horizons_minutes)))

    query = _build_dataset_preview_query(
        history_table=history_table,
        target_field=resolved_target_field,
        actuals_table=ml_config.actuals_table,
        actuals_time_slot_field=ml_config.actuals_time_slot_field,
        actuals_market_field=ml_config.actuals_market_field,
        actuals_market_value=ml_config.actuals_market_value,
    )
    row = fetch_one(
        query,
        (
            normalized_scope,
            dataset_end,
            dataset_days or 0,
            dataset_start,
            normalized_scope,
            dataset_end,
            dataset_end,
            sample_limit,
        ),
    ) or {}

    filtered_rows = int(row.get("filtered_rows") or 0)
    filtered_slots = int(row.get("filtered_slots") or 0)
    filtered_slots_with_actuals = int(row.get("filtered_slots_with_actuals") or 0)
    estimated_train_rows = filtered_slots_with_actuals * horizon_count

    if filtered_rows == 0:
        status = "empty"
        ready_for_training = False
        message = "No rows found in the selected range."
    elif filtered_slots_with_actuals == 0:
        status = "missing_actuals"
        ready_for_training = False
        message = "History is available, but there are no matching actual values for the time slots."
    elif estimated_train_rows < effective_min_train_rows or filtered_slots_with_actuals < effective_min_unique_slots:
        status = "too_small"
        ready_for_training = False
        message = (
            f"Not enough data for training: about {estimated_train_rows} training rows "
            f"and {filtered_slots_with_actuals} slots with actuals."
        )
    else:
        status = "ready"
        ready_for_training = True
        message = "Dataset is ready for training."

    summary = {
        "dataset_scope": normalized_scope,
        "dataset_days": dataset_days,
        "requested_start_utc": dataset_start,
        "requested_end_utc": dataset_end,
        "filtered_rows": filtered_rows,
        "filtered_slots": filtered_slots,
        "filtered_slots_with_actuals": filtered_slots_with_actuals,
        "train_rows": estimated_train_rows,
        "test_rows": 0,
        "train_slots": filtered_slots_with_actuals,
        "test_slots": 0,
        "min_train_rows": effective_min_train_rows,
        "min_unique_slots": effective_min_unique_slots,
        "filtered_window_start_utc": row.get("filtered_window_start_utc"),
        "filtered_window_end_utc": row.get("filtered_window_end_utc"),
    }
    coverage = {
        "by_weekday": list(row.get("by_weekday") or [0] * 7),
        "by_hour": list(row.get("by_hour") or [0] * 24),
    }
    gap_analysis = {
        "total_slots": filtered_slots,
        "slot_counts": {
            "clean": filtered_slots_with_actuals,
            "target_corrupt": max(filtered_slots - filtered_slots_with_actuals, 0),
            "history_corrupt": 0,
        },
        "excluded_slots": max(filtered_slots - filtered_slots_with_actuals, 0),
        "usable_rows_estimate": estimated_train_rows,
        "usable_slots": filtered_slots_with_actuals,
        "rows_lost_to_gaps": 0,
    }

    return serialize_value(
        {
            "table": table,
            "history_table": history_table,
            "target_field": resolved_target_field,
            "status": status,
            "ready_for_training": ready_for_training,
            "message": message,
            "summary": summary,
            "coverage": coverage,
            "gap_analysis": gap_analysis,
            "rows": row.get("rows") or [],
        },
        source_tz,
    )


@app.post("/api/actions/ml/predict-current")
def run_prediction_once(request: PredictionActionRequest, background_tasks: BackgroundTasks) -> dict[str, Any]:
    table = request.table
    get_table_spec(table)
    resolved_target_field = resolve_ml_target_field(table, request.target_field)

    def runner() -> dict[str, Any]:
        config = replace(load_ml_config(), table_name=table, target_field=resolved_target_field)
        payload = predict_current_slots(
            config=config,
            table_name=table,
            target_field=resolved_target_field,
            lookback_hours=request.lookback_hours,
            lookahead_hours=request.lookahead_hours,
            training_run_id=request.training_run_id,
            forecast_mode=request.forecast_mode,
        )
        return {
            "status": "success",
            "message": "Current forecast was generated.",
            "table": table,
            "target_field": resolved_target_field,
            "lookback_hours": request.lookback_hours,
            "lookahead_hours": request.lookahead_hours,
            "rows": len(payload.get("rows", [])),
            "selected_strategy": payload.get("selected_strategy"),
            "training_run_id": payload.get("artifact_run_id"),
            "requested_forecast_mode": payload.get("requested_forecast_mode"),
            "effective_forecast_mode": payload.get("effective_forecast_mode"),
            "prediction_generated_at_utc": payload.get("prediction_generated_at_utc"),
            "artifact_available": payload.get("artifact_available", True),
            "details": payload.get("message"),
        }

    return _enqueue_action(
        background_tasks=background_tasks,
        action_type="prediction_run_once",
        label="Forecast generation",
        params={
            "table": table,
            "target_field": resolved_target_field,
            "lookback_hours": request.lookback_hours,
            "lookahead_hours": request.lookahead_hours,
            "training_run_id": request.training_run_id,
            "forecast_mode": request.forecast_mode,
        },
        runner=runner,
    )


# ─── Comparison helpers ───────────────────────────────────────────────────────


@app.post("/api/actions/profitability/run")
def run_profitability_once(request: ProfitabilityBacktestRequest, background_tasks: BackgroundTasks) -> dict[str, Any]:
    if request.to_date < request.from_date:
        raise HTTPException(status_code=400, detail="to_date must be greater than or equal to from_date.")

    pool = _get_pool()
    conn = pool.getconn()
    try:
        run_id = create_pending_run(conn, request.from_date, request.to_date, seed=request.seed)
    except Exception as exc:
        try:
            conn.rollback()
        except Exception:
            pass
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    finally:
        pool.putconn(conn)

    def runner() -> dict[str, Any]:
        pool = _get_pool()
        conn = pool.getconn()
        elhim_conn = None
        try:
            elhim_conn = _connect_elhim_db()
            return run_profitability_backtest(
                conn=conn,
                elhim_conn=elhim_conn,
                from_date=request.from_date,
                to_date=request.to_date,
                seed=request.seed,
                run_id=run_id,
            )
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            raise
        finally:
            if elhim_conn is not None:
                elhim_conn.close()
            pool.putconn(conn)

    task = _enqueue_action(
        background_tasks=background_tasks,
        action_type="profitability_backtest",
        label="Profitability backtest",
        params={
            "from_date": request.from_date.isoformat(),
            "to_date": request.to_date.isoformat(),
            "seed": request.seed,
            "run_id": run_id,
        },
        runner=runner,
    )
    task["run_id"] = run_id
    if isinstance(task.get("params"), dict):
        task["params"]["run_id"] = run_id
    return task


@app.get("/api/profitability/runs")
def get_profitability_runs(limit: int = Query(50, ge=1, le=200)) -> dict[str, Any]:
    source_tz = get_source_timezone()
    pool = _get_pool()
    conn = pool.getconn()
    try:
        return serialize_value({"rows": list_profitability_runs(conn, limit=limit)}, source_tz)
    except Exception as exc:
        try:
            conn.rollback()
        except Exception:
            pass
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    finally:
        pool.putconn(conn)


@app.get("/api/profitability/summary")
def get_profitability_summary_endpoint(run_id: int = Query(..., ge=1)) -> dict[str, Any]:
    source_tz = get_source_timezone()
    pool = _get_pool()
    conn = pool.getconn()
    try:
        return serialize_value(get_profitability_summary(conn, run_id), source_tz)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        try:
            conn.rollback()
        except Exception:
            pass
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    finally:
        pool.putconn(conn)


@app.get("/api/profitability/daily")
def get_profitability_daily_endpoint(run_id: int = Query(..., ge=1)) -> dict[str, Any]:
    source_tz = get_source_timezone()
    pool = _get_pool()
    conn = pool.getconn()
    try:
        return serialize_value(get_profitability_daily(conn, run_id), source_tz)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        try:
            conn.rollback()
        except Exception:
            pass
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    finally:
        pool.putconn(conn)


def _spearman_correlation(x: list[float], y: list[float]) -> float | None:
    n = len(x)
    if n < 3:
        return None

    def _rank(arr: list[float]) -> list[float]:
        indexed = sorted(range(n), key=lambda i: arr[i])
        ranks = [0.0] * n
        i = 0
        while i < n:
            j = i
            while j < n - 1 and arr[indexed[j]] == arr[indexed[j + 1]]:
                j += 1
            avg = (i + j) / 2.0 + 1.0
            for k in range(i, j + 1):
                ranks[indexed[k]] = avg
            i = j + 1
        return ranks

    rx, ry = _rank(x), _rank(y)
    mean_rx = sum(rx) / n
    mean_ry = sum(ry) / n
    cov = sum((rx[i] - mean_rx) * (ry[i] - mean_ry) for i in range(n))
    var_rx = sum((rx[i] - mean_rx) ** 2 for i in range(n))
    var_ry = sum((ry[i] - mean_ry) ** 2 for i in range(n))
    if var_rx == 0.0 or var_ry == 0.0:
        return None
    corr = cov / (var_rx ** 0.5 * var_ry ** 0.5)
    return round(max(-1.0, min(1.0, corr)), 4)


def _compute_comparison_metrics(
    actual_vals: list[float],
    pred_vals: list[float],
) -> dict[str, Any]:
    n = len(actual_vals)
    if n == 0 or n != len(pred_vals):
        return {"mae": None, "shape_correlation": None, "cheap_hours_hit": None, "peak_hours_hit": None}

    mae = round(sum(abs(a - p) for a, p in zip(actual_vals, pred_vals)) / n, 2)
    shape_correlation = _spearman_correlation(pred_vals, actual_vals)
    top_n = min(4, n)

    def _top_hit(reverse: bool) -> float:
        pred_idx = set(sorted(range(n), key=lambda i: pred_vals[i], reverse=reverse)[:top_n])
        actual_idx = set(sorted(range(n), key=lambda i: actual_vals[i], reverse=reverse)[:top_n])
        return round(len(pred_idx & actual_idx) / top_n, 3)

    return {
        "mae": mae,
        "shape_correlation": shape_correlation,
        "cheap_hours_hit": _top_hit(False),
        "peak_hours_hit": _top_hit(True),
    }


# ─── Comparison endpoint ──────────────────────────────────────────────────────


def _hourly_curve_to_map(
    day_start: datetime,
    granularity_minutes: int,
    values: list[float] | None,
) -> dict[datetime, float]:
    if values is None or len(values) != 24:
        return {}

    result: dict[datetime, float] = {}
    for hour, price in enumerate(values):
        base_slot = day_start + timedelta(hours=hour)
        if granularity_minutes == 15:
            for idx in range(4):
                result[base_slot + timedelta(minutes=15 * idx)] = float(price)
        else:
            result[base_slot] = float(price)
    return result


@app.get("/api/comparison/day")
def get_comparison_day(
    date: str = Query(...),
    table: str = Query("ibex_during_15"),
    target_field: str | None = Query(None),
    as_of_override: str | None = Query(None),
) -> dict[str, Any]:
    source_tz = get_source_timezone()
    get_table_spec(table)
    resolved_target = resolve_ml_target_field(table, target_field)

    try:
        delivery_date = datetime.strptime(date.strip(), "%Y-%m-%d").date()
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Invalid date format: {date!r}. Use YYYY-MM-DD.")

    today_utc = datetime.now(timezone.utc).date()
    is_dayahead_table = table == "ibex_dayahead"
    max_future_date = today_utc + timedelta(days=3)
    if delivery_date > max_future_date and is_dayahead_table:
        raise HTTPException(status_code=422, detail="Plans are available only up to today + 3 days.")
    if delivery_date >= today_utc and not is_dayahead_table:
        raise HTTPException(
            status_code=422,
            detail=(
                f"Date {date} is not a closed delivery day — actual prices do not exist yet. "
                "Only past dates are supported."
            ),
        )

    day_start = datetime(delivery_date.year, delivery_date.month, delivery_date.day, 0, 0, 0, tzinfo=timezone.utc)
    day_end = day_start + timedelta(days=1)
    as_of = parse_iso_datetime(as_of_override, source_tz) if as_of_override else day_start

    granularity = 15 if table == "ibex_during_15" else 60
    expected_count = 24 * (60 // granularity)

    if is_dayahead_table and delivery_date >= today_utc:
        now_utc = datetime.now(timezone.utc)
        plan_payload: dict[str, Any] | None = None
        pool = _get_pool()
        conn = pool.getconn()
        try:
            plan_payload = get_plan_for_date(conn, delivery_date)
        except Exception as exc:
            try:
                conn.rollback()
            except Exception:
                pass
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        finally:
            pool.putconn(conn)

        all_slots: list[datetime] = []
        slot = day_start
        while slot < day_end:
            all_slots.append(slot)
            slot += timedelta(minutes=granularity)

        actuals_rows = fetch_all(
            "SELECT time_slot, price FROM ibex_actual_prices "
            "WHERE time_slot >= %s AND time_slot < %s AND published_at <= %s ORDER BY time_slot ASC",
            (day_start, min(day_end, now_utc), now_utc),
        )
        actuals_map: dict[datetime, float] = {}
        for row in actuals_rows:
            ts: datetime = row["time_slot"]
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            ts = ts.astimezone(timezone.utc)
            if ts < now_utc:
                actuals_map[ts] = float(row["price"])

        plan_by_slot: dict[datetime, dict[str, Any]] = {}
        if plan_payload and plan_payload.get("status") == "ok":
            for row in plan_payload.get("rows", []):
                ts = row["time_slot"]
                if ts.tzinfo is None:
                    ts = ts.replace(tzinfo=timezone.utc)
                plan_by_slot[ts.astimezone(timezone.utc)] = row

        merged_rows = []
        for ts in all_slots:
            plan_row = plan_by_slot.get(ts, {})
            is_future_slot = ts >= now_utc
            merged_rows.append(
                {
                    "time_slot": ts.isoformat(),
                    "actual": None if is_future_slot else actuals_map.get(ts),
                    "baseline": None,
                    "ml": plan_row.get("ml_forecast"),
                    "dayahead": plan_row.get("dayahead_at_cutoff"),
                    "profile_forecast": plan_row.get("profile_forecast"),
                    "yesterday": plan_row.get("yesterday_baseline"),
                    "is_future": is_future_slot,
                }
            )

        actual_count = len(actuals_map)
        is_future_day = delivery_date > today_utc
        no_plan = not plan_payload or plan_payload.get("status") != "ok"
        plan_metric_maps: dict[str, dict[datetime, float | None]] = {
            "baseline": {},
            "ml": {},
            "dayahead": {},
            "profile_forecast": {},
            "yesterday": {},
        }
        for ts, plan_row in plan_by_slot.items():
            if day_start <= ts < day_end:
                plan_metric_maps["ml"][ts] = plan_row.get("ml_forecast")
                plan_metric_maps["dayahead"][ts] = plan_row.get("dayahead_at_cutoff")
                plan_metric_maps["profile_forecast"][ts] = plan_row.get("profile_forecast")
                plan_metric_maps["yesterday"][ts] = plan_row.get("yesterday_baseline")

        def _aligned_today(pred_map: dict[datetime, float | None]) -> tuple[list[float], list[float]]:
            av: list[float] = []
            pv: list[float] = []
            for ts in sorted(actuals_map):
                p = pred_map.get(ts)
                if p is not None:
                    av.append(actuals_map[ts])
                    pv.append(float(p))
            return av, pv

        metrics: dict[str, Any] = {}
        for key, pred_map in plan_metric_maps.items():
            av, pv = _aligned_today(pred_map)
            metrics[key] = _compute_comparison_metrics(av, pv)

        summary_text: str | None = None
        scored = {
            key: metrics[key]["shape_correlation"]
            for key in ["dayahead", "profile_forecast", "ml", "yesterday"]
            if metrics.get(key, {}).get("shape_correlation") is not None
        }
        if scored:
            best_key = max(scored, key=lambda k: scored[k])
            labels = {
                "ml": "ML forecast",
                "dayahead": "Day-ahead",
                "profile_forecast": "Profile forecast",
                "yesterday": "Yesterday baseline",
            }
            summary_text = f"On the elapsed part of this day, {labels.get(best_key, best_key)} matched the real curve shape best."

        return serialize_value(
            {
                "date": date,
                "table": table,
                "target_field": resolved_target,
                "as_of_utc": as_of.isoformat(),
                "mode": "future" if is_future_day else "today",
                "expected_slots": expected_count,
                "actual_slots_found": actual_count,
                "is_incomplete": False,
                "incomplete_message": None,
                "dayahead_available": any(row.get("dayahead") is not None for row in merged_rows),
                "replay_error": None,
                "metrics": metrics,
                "summary_text": summary_text,
                "plan_status": "no_plan" if no_plan else "ok",
                "plan_message": (plan_payload or {}).get("message") if no_plan else None,
                "plan_cutoff_utc": (plan_payload or {}).get("cutoff_utc"),
                "future_message": (
                    (
                        "Future day - no actuals yet. "
                        if is_future_day
                        else "Today - actuals stop at the current hour. "
                    )
                    + (
                        f"Plan locked at {(plan_payload or {}).get('cutoff_utc')}."
                        if not no_plan
                        else "No plan generated yet. Click Generate."
                    )
                ),
                "now_utc": now_utc.isoformat(),
                "rows": merged_rows,
            },
            source_tz,
        )

    # ── 1. Actuals ────────────────────────────────────────────────────────────
    actuals_rows = fetch_all(
        "SELECT time_slot, price FROM ibex_actual_prices "
        "WHERE time_slot >= %s AND time_slot < %s ORDER BY time_slot ASC",
        (day_start, day_end),
    )
    actuals_map: dict[datetime, float] = {}
    for row in actuals_rows:
        ts: datetime = row["time_slot"]
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        actuals_map[ts.astimezone(timezone.utc)] = float(row["price"])

    # ── 2. Baseline + ML via replay ───────────────────────────────────────────
    baseline_map: dict[datetime, float | None] = {}
    ml_map: dict[datetime, float | None] = {}
    replay_error: str | None = None
    try:
        config = load_ml_config()
        latest_success_run = fetch_one(
            """
            SELECT id
            FROM ml_training_runs
            WHERE table_name = %s
              AND target_field = %s
              AND status = 'success'
            ORDER BY started_at DESC
            LIMIT 1;
            """,
            (table, resolved_target),
        )
        payload = predict_historical_slots(
            config=config,
            as_of=as_of,
            table_name=table,
            target_field=resolved_target,
            lookback_hours=0,
            lookahead_hours=24,
            training_run_id=int(latest_success_run["id"]) if latest_success_run else None,
        )
        for row in payload.get("rows", []):
            ts_raw = row.get("time_slot")
            if ts_raw is None:
                continue
            if isinstance(ts_raw, str):
                try:
                    ts = datetime.fromisoformat(ts_raw.replace("Z", "+00:00")).astimezone(timezone.utc)
                except ValueError:
                    continue
            elif isinstance(ts_raw, datetime):
                ts = ts_raw.astimezone(timezone.utc)
            else:
                continue
            if day_start <= ts < day_end:
                b = row.get("baseline_predicted_final_value")
                m = row.get("model_predicted_final_value")
                baseline_map[ts] = float(b) if b is not None else None
                ml_map[ts] = float(m) if m is not None else None
    except Exception as exc:
        replay_error = str(exc)

    # ── 3. Day-ahead prices (hourly → expanded to target granularity) ─────────
    da_map: dict[datetime, float] = {}
    da_available = False
    try:
        da_rows = fetch_all(
            """
            SELECT DISTINCT ON (time_slot) time_slot, price
            FROM ibex_dayahead_history
            WHERE time_slot >= %s AND time_slot < %s AND price IS NOT NULL
            ORDER BY time_slot ASC, captured_at DESC, id DESC
            """,
            (day_start, day_end),
        )
        if da_rows:
            da_available = True
            for row in da_rows:
                ts = row["time_slot"]
                if ts.tzinfo is None:
                    ts = ts.replace(tzinfo=timezone.utc)
                ts = ts.astimezone(timezone.utc)
                price = float(row["price"])
                if granularity == 15:
                    for i in range(4):
                        da_map[ts + timedelta(minutes=15 * i)] = price
                else:
                    da_map[ts] = price
    except Exception:
        da_available = False

    # ── 4. Build output rows for all expected slots ───────────────────────────
    all_slots: list[datetime] = []
    slot = day_start
    while slot < day_end:
        all_slots.append(slot)
        slot += timedelta(minutes=granularity)

    profile_map: dict[datetime, float] = {}
    yesterday_map: dict[datetime, float] = {}
    if table == "ibex_dayahead":
        pool = _get_pool()
        conn = pool.getconn()
        try:
            profile_curve = build_profile_forecast(conn, delivery_date)
            yesterday_curve = get_actual_price_curve(conn, delivery_date - timedelta(days=1))
            profile_map = _hourly_curve_to_map(day_start, granularity, profile_curve)
            yesterday_map = _hourly_curve_to_map(day_start, granularity, yesterday_curve)
        except Exception:
            conn.rollback()
            raise
        finally:
            pool.putconn(conn)

    merged_rows = [
        {
            "time_slot": ts.isoformat(),
            "actual": actuals_map.get(ts),
            "baseline": baseline_map.get(ts),
            "ml": ml_map.get(ts),
            "dayahead": da_map.get(ts),
            "profile_forecast": profile_map.get(ts),
            "yesterday": yesterday_map.get(ts),
        }
        for ts in all_slots
    ]

    # ── 5. Coverage check ─────────────────────────────────────────────────────
    actual_count = len(actuals_map)
    is_incomplete = 0 < actual_count < expected_count

    # ── 6. Metrics ────────────────────────────────────────────────────────────
    def _aligned(pred_map: dict) -> tuple[list[float], list[float]]:
        av: list[float] = []
        pv: list[float] = []
        for ts in sorted(actuals_map):
            p = pred_map.get(ts)
            if p is not None:
                av.append(actuals_map[ts])
                pv.append(p)
        return av, pv

    metrics: dict[str, Any] = {}
    metric_sources: list[tuple[str, dict[datetime, float | None]]] = [
        ("baseline", baseline_map),
        ("ml", ml_map),
        ("dayahead", da_map),
    ]
    if table == "ibex_dayahead":
        metric_sources.extend(
            [
                ("profile_forecast", profile_map),
                ("yesterday", yesterday_map),
            ]
        )

    for key, pmap in metric_sources:
        av, pv = _aligned(pmap)
        metrics[key] = _compute_comparison_metrics(av, pv)

    # ── 7. Textual summary ────────────────────────────────────────────────────
    summary_text: str | None = None
    summary_keys = (
        ["baseline", "dayahead", "profile_forecast", "ml", "yesterday"]
        if table == "ibex_dayahead"
        else ["baseline", "ml", "dayahead"]
    )
    scored = {
        key: metrics[key]["shape_correlation"]
        for key in summary_keys
        if metrics.get(key, {}).get("shape_correlation") is not None
    }
    if scored:
        best_key = max(scored, key=lambda k: scored[k])
        _labels = {
            "baseline": "Baseline",
            "ml": "ML forecast",
            "dayahead": "Day-ahead",
            "profile_forecast": "Profile forecast",
            "yesterday": "Yesterday baseline",
        }
        summary_text = f"On this day, {_labels.get(best_key, best_key)} matched the real curve shape best."

    return serialize_value(
        {
            "date": date,
            "table": table,
            "target_field": resolved_target,
            "as_of_utc": as_of.isoformat(),
            "mode": "past",
            "expected_slots": expected_count,
            "actual_slots_found": actual_count,
            "is_incomplete": is_incomplete,
            "incomplete_message": (
                f"Incomplete coverage: {actual_count} of {expected_count} slots have actual prices."
                if is_incomplete
                else None
            ),
            "dayahead_available": da_available,
            "replay_error": replay_error,
            "metrics": metrics,
            "summary_text": summary_text,
            "rows": merged_rows,
        },
        source_tz,
    )


# ─── Profile pipeline endpoints ───────────────────────────────────────────────


@app.get("/api/profile/forecast")
def get_profile_forecast_endpoint(
    delivery_date: str | None = Query(None),
) -> dict[str, Any]:
    if delivery_date is not None:
        try:
            d = datetime.strptime(delivery_date.strip(), "%Y-%m-%d").date()
        except ValueError:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid date {delivery_date!r}. Use YYYY-MM-DD.",
            )
    else:
        cfg = load_profile_config()
        d = datetime.now(timezone.utc).astimezone(cfg.cutoff_timezone).date() + timedelta(days=1)

    pool = _get_pool()
    conn = pool.getconn()
    try:
        ensure_profile_schema(conn)
        forecast = get_forecast_for_date(conn, d)
        if forecast is None:
            return {"status": "not_found", "delivery_date": str(d), "message": "No forecast for this date."}
        return {"status": "ok", **forecast}
    except HTTPException:
        raise
    except Exception as exc:
        try:
            conn.rollback()
        except Exception:
            pass
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    finally:
        pool.putconn(conn)


@app.get("/api/profile/comparison")
def get_profile_comparison_endpoint(
    delivery_date: str = Query(...),
) -> dict[str, Any]:
    try:
        d = datetime.strptime(delivery_date.strip(), "%Y-%m-%d").date()
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid date {delivery_date!r}. Use YYYY-MM-DD.",
        )

    pool = _get_pool()
    conn = pool.getconn()
    try:
        result = get_profile_comparison(conn, d)
        return result
    except Exception as exc:
        try:
            conn.rollback()
        except Exception:
            pass
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    finally:
        pool.putconn(conn)


@app.get("/api/profile/profiles")
def list_profiles_endpoint() -> dict[str, Any]:
    pool = _get_pool()
    conn = pool.getconn()
    try:
        ensure_profile_schema(conn)
        profiles = get_profiles_list(conn)
        return {"status": "ok", "profiles": profiles, "count": len(profiles)}
    except Exception as exc:
        try:
            conn.rollback()
        except Exception:
            pass
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    finally:
        pool.putconn(conn)


@app.post("/api/actions/profile/rebuild")
def trigger_profile_rebuild(background_tasks: BackgroundTasks) -> dict[str, Any]:
    return _enqueue_action(
        background_tasks,
        action_type="profile_rebuild",
        label="Rebuild day-ahead profiles",
        params={},
        runner=rebuild_profiles_standalone,
    )


@app.post("/api/actions/profile/forecast-once")
def trigger_profile_forecast_once(background_tasks: BackgroundTasks) -> dict[str, Any]:
    return _enqueue_action(
        background_tasks,
        action_type="profile_forecast",
        label="Run day-ahead profile forecast",
        params={},
        runner=run_forecast_standalone,
    )


@app.post("/api/actions/plan/generate")
def trigger_plan_generate() -> dict[str, Any]:
    pool = _get_pool()
    conn = pool.getconn()
    try:
        result = generate_plan(conn, datetime.now(timezone.utc))
        return serialize_value({"status": "ok", **result}, get_source_timezone())
    except Exception as exc:
        try:
            conn.rollback()
        except Exception:
            pass
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    finally:
        pool.putconn(conn)


@app.get("/api/plan/")
def get_plan_endpoint(date: str = Query(...)) -> dict[str, Any]:
    try:
        d = datetime.strptime(date.strip(), "%Y-%m-%d").date()
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Invalid date {date!r}. Use YYYY-MM-DD.")
    pool = _get_pool()
    conn = pool.getconn()
    try:
        ensure_plan_schema(conn)
        return serialize_value(get_plan_for_date(conn, d), get_source_timezone())
    except Exception as exc:
        try:
            conn.rollback()
        except Exception:
            pass
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    finally:
        pool.putconn(conn)


@app.get("/api/plan/range")
def get_plan_range_endpoint(
    from_date: str = Query(..., alias="from"),
    to_date: str = Query(..., alias="to"),
) -> dict[str, Any]:
    try:
        start = datetime.strptime(from_date.strip(), "%Y-%m-%d").date()
        end = datetime.strptime(to_date.strip(), "%Y-%m-%d").date()
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date. Use YYYY-MM-DD.")
    if end < start:
        raise HTTPException(status_code=400, detail="to must be greater than or equal to from.")
    pool = _get_pool()
    conn = pool.getconn()
    try:
        return serialize_value(get_plan_range(conn, start, end), get_source_timezone())
    except Exception as exc:
        try:
            conn.rollback()
        except Exception:
            pass
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    finally:
        pool.putconn(conn)
