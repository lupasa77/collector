from __future__ import annotations

import os
from dataclasses import replace
from datetime import datetime, timedelta, timezone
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

from collector import run_cycle as run_collector_cycle
from config import load_config, setup_logging
from ml_config import load_ml_config
from ml_pipeline import get_latest_training_summary, predict_current_slots, resolve_target_field, run_training_cycle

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

ACTION_TASKS: dict[str, dict[str, Any]] = {}
ACTION_TASKS_LOCK = Lock()


class MlActionRequest(BaseModel):
    table: str = Field(default="ibex_during_15")
    target_field: str | None = Field(default=None)


class PredictionActionRequest(MlActionRequest):
    lookback_hours: int = Field(default=0, ge=0, le=240)
    lookahead_hours: int = Field(default=72, ge=1, le=240)


def get_required_env(name: str) -> str:
    value = os.getenv(name)
    if value is None or value.strip() == "":
        raise RuntimeError(f"Environment variable {name} is required.")
    return value


def get_int_env(name: str, default: int) -> int:
    value = os.getenv(name, str(default))
    try:
        return int(value)
    except ValueError as exc:
        raise RuntimeError(f"Environment variable {name} must be int.") from exc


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


def get_db_connection():
    return psycopg2.connect(
        host=get_required_env("DB_HOST"),
        port=get_int_env("DB_PORT", 5432),
        dbname=get_required_env("DB_NAME"),
        user=get_required_env("DB_USER"),
        password=get_required_env("DB_PASSWORD"),
        connect_timeout=10,
        options="-c timezone=UTC",
    )


def fetch_all(query: sql.SQL | str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
    with get_db_connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(query, params)
            return list(cur.fetchall())


def fetch_one(query: sql.SQL | str, params: tuple[Any, ...] = ()) -> dict[str, Any] | None:
    with get_db_connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(query, params)
            row = cur.fetchone()
            return dict(row) if row else None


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


app = FastAPI(title="IBEX History API", version="1.0.0")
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
    try:
        row = fetch_one("SELECT 1 AS ok;")
        db_ok = row is not None and row.get("ok") == 1
    except Exception as exc:
        db_error = str(exc)

    return {
        "status": "ok" if db_ok else "degraded",
        "db_ok": db_ok,
        "db_error": db_error,
        "source_timezone": str(source_tz),
        "server_time_utc": datetime.now(timezone.utc).isoformat(),
    }


@app.get("/api/meta")
def get_meta() -> dict[str, Any]:
    return {"tables": TABLE_SPECS}


@app.get("/api/collector/status")
def get_collector_status() -> dict[str, Any]:
    source_tz = get_source_timezone()
    poll_interval = get_int_env("POLL_INTERVAL_SECONDS", 60)

    latest_run = fetch_one(
        """
        SELECT id, collector_name, started_at, finished_at, status, rows_inserted, error_message
        FROM collector_runs
        ORDER BY started_at DESC
        LIMIT 1;
        """
    )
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
    source_tz = get_source_timezone()
    resolved_target_field = resolve_ml_target_field(table, target_field)
    config = load_ml_config()
    summary = get_latest_training_summary(
        config=config,
        table_name=table,
        target_field=resolved_target_field,
    )
    if summary is None:
        return {
            "status": "unknown",
            "table": table,
            "target_field": resolved_target_field,
            "message": "No ML training runs yet.",
            "latest_run": None,
        }

    return {
        "status": summary.get("status", "unknown"),
        "table": table,
        "target_field": resolved_target_field,
        "latest_run": serialize_value(summary, source_tz),
    }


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
    return {
        "table": table,
        "target_field": resolved_target_field,
        "rows": serialize_rows(rows, source_tz),
    }


@app.get("/api/ml/predictions/current")
def get_current_ml_predictions(
    table: str = Query("ibex_during_15"),
    target_field: str | None = Query(None),
    lookback_hours: int = Query(0, ge=0, le=240),
    lookahead_hours: int = Query(72, ge=1, le=240),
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
    table = request.table
    get_table_spec(table)
    resolved_target_field = resolve_ml_target_field(table, request.target_field)

    def runner() -> dict[str, Any]:
        config = replace(load_ml_config(), table_name=table, target_field=resolved_target_field)
        result = run_training_cycle(config)
        return {
            "status": result.get("status", "success"),
            "message": "ML training cycle finished.",
            "table": table,
            "target_field": resolved_target_field,
            "training_result": result,
            "details": result.get("message"),
        }

    return _enqueue_action(
        background_tasks=background_tasks,
        action_type="ml_train_once",
        label="ML training",
        params={"table": table, "target_field": resolved_target_field},
        runner=runner,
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
        },
        runner=runner,
    )
