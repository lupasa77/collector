from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import logging
import math
import pickle
from typing import Any

import numpy as np
import pandas as pd
from psycopg2 import Binary, sql
from psycopg2.extras import Json, RealDictCursor
from sklearn.ensemble import GradientBoostingRegressor, RandomForestRegressor
from sklearn.impute import SimpleImputer
from sklearn.inspection import permutation_importance
from sklearn.linear_model import Ridge
from sklearn.metrics import mean_absolute_error, mean_squared_error
from sklearn.pipeline import Pipeline

from db import create_connection, release_advisory_lock, try_acquire_advisory_lock
from ml_config import MLConfig
from ml_release_a import (
    build_status_payload_release_a,
    fetch_alert_rows_release_a,
    fetch_monitoring_payload_release_a,
    get_supported_training_methods_release_a,
    get_latest_training_summary_release_a,
    predict_current_slots_release_a,
    predict_historical_slots_release_a,
    preview_training_dataset_release_a,
    replay_historical_range_release_a,
    resolve_target_field_release_a,
    run_training_cycle_release_a,
    use_release_a_mode,
)

LOGGER = logging.getLogger("ibex-self-learning")


# ─── Gap-aware training helpers ───────────────────────────────────────────────


def _fetch_gap_intervals(
    conn,
    table_name: str,
    gap_threshold_seconds: int,
) -> list[tuple[Any, Any]]:
    """Fetch and merge gap intervals from collector_runs and history table."""
    spec = get_table_spec(table_name)

    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """
            WITH with_next AS (
                SELECT finished_at AS gs,
                       LEAD(started_at) OVER (ORDER BY started_at) AS ge
                FROM collector_runs
                WHERE status = 'success' AND finished_at IS NOT NULL
            )
            SELECT gs, ge FROM with_next
            WHERE ge IS NOT NULL
              AND EXTRACT(EPOCH FROM (ge - gs)) > %s
            ORDER BY gs;
            """,
            (gap_threshold_seconds,),
        )
        runs_gaps: list[tuple[Any, Any]] = [(r["gs"], r["ge"]) for r in cur.fetchall()]

    hist_query = sql.SQL(
        """
        WITH dc AS (SELECT DISTINCT captured_at FROM {ht}),
        wn AS (
            SELECT captured_at AS gs,
                   LEAD(captured_at) OVER (ORDER BY captured_at) AS ge
            FROM dc
        )
        SELECT gs, ge FROM wn
        WHERE ge IS NOT NULL
          AND EXTRACT(EPOCH FROM (ge - gs)) > %s
        ORDER BY gs;
        """
    ).format(ht=sql.Identifier(spec.history_table))
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(hist_query, (gap_threshold_seconds,))
        hist_gaps: list[tuple[Any, Any]] = [(r["gs"], r["ge"]) for r in cur.fetchall()]

    all_gaps = sorted(runs_gaps + hist_gaps, key=lambda x: x[0])
    if not all_gaps:
        return []

    merged: list[tuple[Any, Any]] = [all_gaps[0]]
    for gs, ge in all_gaps[1:]:
        prev_gs, prev_ge = merged[-1]
        if gs <= prev_ge:
            merged[-1] = (prev_gs, max(prev_ge, ge))
        else:
            merged.append((gs, ge))

    return merged


def _apply_gap_filter(
    df: pd.DataFrame,
    gap_intervals: list[tuple[Any, Any]],
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """
    Filter out rows whose time_slot is corrupted by a collection gap.
    Also nullifies lag features that cross a gap boundary.
    Returns (filtered_df, summary).
    """
    if df.empty or not gap_intervals:
        return df, {"gap_filter_applied": bool(gap_intervals), "rows_excluded": 0, "slot_counts": {}}

    utc = timezone.utc

    def _to_ts(val: Any) -> pd.Timestamp:
        ts = pd.Timestamp(val)
        if ts.tzinfo is None:
            return ts.tz_localize("UTC")
        return ts.tz_convert("UTC")

    pd_gaps = [(_to_ts(gs), _to_ts(ge)) for gs, ge in gap_intervals]

    slot_first = df.groupby("time_slot")["captured_at"].min()

    slot_status: dict[Any, str] = {}
    for slot, first_cap in slot_first.items():
        slot_ts = _to_ts(slot)
        first_cap_ts = _to_ts(first_cap)
        status = "clean"
        for gs, ge in pd_gaps:
            if gs <= slot_ts <= ge:
                status = "target_corrupt"
                break
            if first_cap_ts < ge and gs < slot_ts:
                status = "history_corrupt"
                break
        slot_status[slot] = status

    counts: dict[str, int] = {"clean": 0, "target_corrupt": 0, "history_corrupt": 0}
    for s in slot_status.values():
        counts[s] = counts.get(s, 0) + 1

    usable_mask = df["time_slot"].map(
        lambda s: slot_status.get(s, "clean") not in ("target_corrupt", "history_corrupt")
    )
    rows_before = len(df)
    filtered = df[usable_mask].copy()

    # Nullify cross-gap lag features for boundary rows
    if "prev_captured_at" in filtered.columns and not filtered.empty:
        try:
            cap_series = pd.to_datetime(filtered["captured_at"], utc=True, errors="coerce")
            prev_series = pd.to_datetime(filtered["prev_captured_at"], utc=True, errors="coerce")
            for gs, ge in pd_gaps:
                cross_mask = prev_series.notna() & (prev_series < gs) & (cap_series > gs)
                if cross_mask.any():
                    filtered.loc[cross_mask, "minutes_since_prev_capture"] = np.nan
                    if "delta_from_prev_target" in filtered.columns:
                        filtered.loc[cross_mask, "delta_from_prev_target"] = np.nan
        except Exception:
            LOGGER.warning("Could not nullify cross-gap lag features.", exc_info=True)

    return filtered, {
        "gap_filter_applied": True,
        "slot_counts": counts,
        "rows_before_filter": rows_before,
        "rows_excluded": rows_before - len(filtered),
        "rows_after_filter": len(filtered),
    }


@dataclass(frozen=True)
class ModelTableSpec:
    source_table: str
    history_table: str
    business_fields: list[str]
    default_target_field: str


TABLE_SPECS: dict[str, ModelTableSpec] = {
    "ibex_dayahead": ModelTableSpec(
        source_table="ibex_dayahead",
        history_table="ibex_dayahead_history",
        business_fields=["price"],
        default_target_field="price",
    ),
    "ibex_during": ModelTableSpec(
        source_table="ibex_during",
        history_table="ibex_during_history",
        business_fields=["average_price", "last_price", "max_price", "min_price", "traded_energy"],
        default_target_field="last_price",
    ),
    "ibex_during_15": ModelTableSpec(
        source_table="ibex_during_15",
        history_table="ibex_during_15_history",
        business_fields=["average_price", "last_price", "max_price", "min_price", "traded_energy"],
        default_target_field="last_price",
    ),
}


class InsufficientTrainingDataError(RuntimeError):
    pass


DATASET_SCOPE_SPECS: dict[str, dict[str, Any]] = {
    "all_history": {
        "label": "All history",
        "description": "Use every completed historical snapshot available for the selected market and metric.",
    },
    "last_n_days": {
        "label": "Last N days",
        "description": "Train only on the most recent delivery slots inside a rolling day window.",
    },
    "custom_range": {
        "label": "Custom range",
        "description": "Train only on delivery slots that fall inside a manually selected UTC range.",
    },
}

FORECAST_MODE_SPECS: dict[str, dict[str, Any]] = {
    "artifact_selected": {
        "label": "Artifact decision",
        "description": "Use the strategy saved in the selected artifact: ML only if it beat the baseline during evaluation.",
    },
    "ml_candidate": {
        "label": "Force ML candidate",
        "description": "Always apply the model prediction from the selected training artifact.",
    },
    "naive_current_value": {
        "label": "Force baseline",
        "description": "Ignore ML and keep the latest declared market value as the forecast.",
    },
}

TRAINING_METHOD_SPECS: dict[str, dict[str, Any]] = {
    "gradient_boosting": {
        "label": "Gradient boosting",
        "description": "Boosted regression trees that usually work well on non-linear price shifts.",
        "candidate_model_name": "gradient_boosting_delta_v1",
        "params": {
            "n_estimators": {"type": "int", "label": "Trees", "default": 300, "min": 50, "max": 2000},
            "learning_rate": {"type": "float", "label": "Learning rate", "default": 0.03, "min": 0.001, "max": 1.0},
            "max_depth": {"type": "int", "label": "Tree depth", "default": 3, "min": 1, "max": 12},
            "subsample": {"type": "float", "label": "Row subsample", "default": 0.9, "min": 0.1, "max": 1.0},
            "min_samples_leaf": {"type": "int", "label": "Min leaf size", "default": 1, "min": 1, "max": 200},
        },
    },
    "random_forest": {
        "label": "Random forest",
        "description": "Bagged decision trees that are stable and less sensitive to local noise.",
        "candidate_model_name": "random_forest_delta_v1",
        "params": {
            "n_estimators": {"type": "int", "label": "Trees", "default": 400, "min": 50, "max": 2000},
            "max_depth": {"type": "int", "label": "Tree depth", "default": 10, "min": 2, "max": 32},
            "min_samples_leaf": {"type": "int", "label": "Min leaf size", "default": 1, "min": 1, "max": 200},
        },
    },
    "ridge": {
        "label": "Ridge regression",
        "description": "Regularized linear regression for fast, interpretable baseline-style ML runs.",
        "candidate_model_name": "ridge_delta_v1",
        "params": {
            "alpha": {"type": "float", "label": "Regularization", "default": 1.0, "min": 0.0001, "max": 1000.0},
        },
    },
}


def _serialize_value(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _serialize_value(inner) for key, inner in value.items()}
    if isinstance(value, list):
        return [_serialize_value(item) for item in value]
    if isinstance(value, tuple):
        return [_serialize_value(item) for item in value]
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).isoformat()
    if isinstance(value, pd.Timestamp):
        return value.tz_convert("UTC").isoformat() if value.tzinfo else value.isoformat()
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return None
        return value
    return value


def _to_float_series(series: pd.Series) -> pd.Series:
    return pd.to_numeric(series, errors="coerce").astype(float)


def _fetch_dataframe(conn, query: sql.SQL | str, params: tuple[Any, ...] = ()) -> pd.DataFrame:
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(query, params)
        rows = list(cur.fetchall())
        columns = [desc[0] for desc in cur.description] if cur.description else []
    return pd.DataFrame(rows, columns=columns)


def _metric_rmse(y_true: np.ndarray, y_pred: np.ndarray) -> float:
    return float(np.sqrt(mean_squared_error(y_true, y_pred)))


def get_supported_training_methods() -> dict[str, Any]:
    release_a_methods = get_supported_training_methods_release_a()
    legacy_methods = _serialize_value(TRAINING_METHOD_SPECS)
    merged = dict(legacy_methods)
    merged.update(release_a_methods)
    return merged


def get_dataset_scope_specs() -> dict[str, Any]:
    return _serialize_value(DATASET_SCOPE_SPECS)


def get_forecast_mode_specs() -> dict[str, Any]:
    return _serialize_value(FORECAST_MODE_SPECS)


def _resolve_training_method(method_key: str | None) -> str:
    normalized = (method_key or "gradient_boosting").strip()
    if normalized in TRAINING_METHOD_SPECS:
        return normalized
    release_a_methods = get_supported_training_methods_release_a()
    if normalized in release_a_methods:
        return normalized
    all_methods = sorted(set(TRAINING_METHOD_SPECS) | set(release_a_methods))
    raise ValueError(
        f"Unsupported training method {normalized!r}. "
        f"Allowed: {', '.join(all_methods)}"
    )


def _resolve_dataset_scope(dataset_scope: str | None) -> str:
    normalized = (dataset_scope or "all_history").strip()
    if normalized not in DATASET_SCOPE_SPECS:
        raise ValueError(
            f"Unsupported dataset scope {normalized!r}. "
            f"Allowed: {', '.join(sorted(DATASET_SCOPE_SPECS))}"
        )
    return normalized


def _resolve_forecast_mode(forecast_mode: str | None) -> str:
    normalized = (forecast_mode or "artifact_selected").strip()
    if normalized not in FORECAST_MODE_SPECS:
        raise ValueError(
            f"Unsupported forecast mode {normalized!r}. "
            f"Allowed: {', '.join(sorted(FORECAST_MODE_SPECS))}"
        )
    return normalized


def _coerce_model_param(
    method_key: str,
    param_name: str,
    raw_value: Any,
    definition: dict[str, Any],
) -> int | float:
    if raw_value is None or raw_value == "":
        raw_value = definition["default"]

    try:
        if definition["type"] == "int":
            value = int(raw_value)
        elif definition["type"] == "float":
            value = float(raw_value)
        else:
            raise ValueError(f"Unsupported parameter type for {method_key}.{param_name}.")
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"Parameter {param_name!r} for method {method_key!r} has invalid value {raw_value!r}."
        ) from exc

    minimum = definition.get("min")
    maximum = definition.get("max")
    if minimum is not None and value < minimum:
        raise ValueError(
            f"Parameter {param_name!r} for method {method_key!r} must be >= {minimum}."
        )
    if maximum is not None and value > maximum:
        raise ValueError(
            f"Parameter {param_name!r} for method {method_key!r} must be <= {maximum}."
        )
    return value


def sanitize_model_params(method_key: str | None, raw_params: dict[str, Any] | None) -> dict[str, Any]:
    resolved_method = _resolve_training_method(method_key)
    spec = TRAINING_METHOD_SPECS[resolved_method]
    definitions = spec["params"]
    payload = raw_params or {}

    unknown = sorted(set(payload).difference(definitions))
    if unknown:
        raise ValueError(
            f"Unsupported parameters for method {resolved_method!r}: {', '.join(unknown)}"
        )

    return {
        param_name: _coerce_model_param(resolved_method, param_name, payload.get(param_name), definition)
        for param_name, definition in definitions.items()
    }


def _build_estimator(method_key: str, resolved_params: dict[str, Any]):
    if method_key == "gradient_boosting":
        return GradientBoostingRegressor(
            random_state=42,
            n_estimators=int(resolved_params["n_estimators"]),
            learning_rate=float(resolved_params["learning_rate"]),
            max_depth=int(resolved_params["max_depth"]),
            subsample=float(resolved_params["subsample"]),
            min_samples_leaf=int(resolved_params["min_samples_leaf"]),
        )

    if method_key == "random_forest":
        return RandomForestRegressor(
            random_state=42,
            n_estimators=int(resolved_params["n_estimators"]),
            max_depth=int(resolved_params["max_depth"]),
            min_samples_leaf=int(resolved_params["min_samples_leaf"]),
            n_jobs=1,
        )

    if method_key == "ridge":
        return Ridge(alpha=float(resolved_params["alpha"]))

    raise ValueError(f"Unsupported training method {method_key!r}.")


def get_table_spec(table_name: str) -> ModelTableSpec:
    spec = TABLE_SPECS.get(table_name)
    if spec is None:
        raise ValueError(f"Unsupported ML table: {table_name}")
    return spec


def resolve_target_field(table_name: str, requested_field: str | None) -> str:
    try:
        return resolve_target_field_release_a(table_name, requested_field)
    except ValueError:
        pass
    spec = get_table_spec(table_name)
    target_field = requested_field or spec.default_target_field
    if target_field not in spec.business_fields:
        raise ValueError(
            f"Unsupported target field {target_field!r} for table {table_name}. "
            f"Allowed: {', '.join(spec.business_fields)}"
        )
    return target_field


def _qualified_columns(alias: str, columns: list[str]) -> sql.SQL:
    return sql.SQL(", ").join(
        sql.SQL("{}.{}").format(sql.Identifier(alias), sql.Identifier(column))
        for column in columns
    )


def _dayahead_lookup(alias: str, table_name: str) -> tuple[sql.SQL, sql.SQL]:
    if table_name == "ibex_dayahead":
        return sql.SQL("NULL::INTEGER AS dayahead_price"), sql.SQL("")

    return (
        sql.SQL("d.price AS dayahead_price"),
        sql.SQL(
            """
            LEFT JOIN LATERAL (
                SELECT d.price
                FROM ibex_dayahead_history d
                WHERE d.time_slot = {alias}.time_slot
                  AND d.captured_at <= {alias}.captured_at
                ORDER BY d.captured_at DESC, d.id DESC
                LIMIT 1
            ) d ON TRUE
            """
        ).format(alias=sql.Identifier(alias)),
    )


def build_training_dataset(conn, table_name: str, target_field: str) -> pd.DataFrame:
    spec = get_table_spec(table_name)
    target_field = resolve_target_field(table_name, target_field)
    dayahead_select, dayahead_join = _dayahead_lookup("s", table_name)

    query = sql.SQL(
        """
        WITH final_rows AS (
            SELECT DISTINCT ON (time_slot)
                time_slot,
                captured_at AS final_captured_at,
                {target_field} AS final_target_value
            FROM {history_table}
            WHERE captured_at <= time_slot
            ORDER BY time_slot, captured_at DESC, id DESC
        ),
        snapshots AS (
            SELECT
                h.id,
                h.captured_at,
                h.source_created_at,
                h.source_updated_at,
                h.time_slot,
                {business_columns},
                h.{target_field} AS current_target_value,
                f.final_captured_at,
                f.final_target_value,
                ROW_NUMBER() OVER (PARTITION BY h.time_slot ORDER BY h.captured_at ASC, h.id ASC) AS revision_number,
                COUNT(*) OVER (PARTITION BY h.time_slot) AS revisions_before_delivery,
                LAG(h.{target_field}) OVER (
                    PARTITION BY h.time_slot
                    ORDER BY h.captured_at ASC, h.id ASC
                ) AS prev_target_value,
                LAG(h.captured_at) OVER (
                    PARTITION BY h.time_slot
                    ORDER BY h.captured_at ASC, h.id ASC
                ) AS prev_captured_at
            FROM {history_table} h
            JOIN final_rows f ON f.time_slot = h.time_slot
            WHERE h.captured_at <= f.final_captured_at
        )
        SELECT
            s.*,
            {dayahead_select}
        FROM snapshots s
        {dayahead_join}
        ORDER BY s.captured_at ASC, s.time_slot ASC, s.id ASC;
        """
    ).format(
        target_field=sql.Identifier(target_field),
        history_table=sql.Identifier(spec.history_table),
        business_columns=_qualified_columns("h", spec.business_fields),
        dayahead_select=dayahead_select,
        dayahead_join=dayahead_join,
    )

    return _fetch_dataframe(conn, query)


def build_current_snapshot_dataset(
    conn,
    table_name: str,
    target_field: str,
    window_start: datetime,
    window_end: datetime,
) -> pd.DataFrame:
    spec = get_table_spec(table_name)
    target_field = resolve_target_field(table_name, target_field)
    dayahead_select, dayahead_join = _dayahead_lookup("o", table_name)

    query = sql.SQL(
        """
        WITH ordered AS (
            SELECT
                h.id,
                h.captured_at,
                h.source_created_at,
                h.source_updated_at,
                h.time_slot,
                {business_columns},
                h.{target_field} AS current_target_value,
                ROW_NUMBER() OVER (PARTITION BY h.time_slot ORDER BY h.captured_at ASC, h.id ASC) AS revision_number,
                COUNT(*) OVER (PARTITION BY h.time_slot) AS revisions_before_delivery,
                LAG(h.{target_field}) OVER (
                    PARTITION BY h.time_slot
                    ORDER BY h.captured_at ASC, h.id ASC
                ) AS prev_target_value,
                LAG(h.captured_at) OVER (
                    PARTITION BY h.time_slot
                    ORDER BY h.captured_at ASC, h.id ASC
                ) AS prev_captured_at,
                ROW_NUMBER() OVER (
                    PARTITION BY h.time_slot
                    ORDER BY h.captured_at DESC, h.id DESC
                ) AS latest_rank
            FROM {history_table} h
            WHERE h.time_slot >= %s
              AND h.time_slot <= %s
        )
        SELECT
            o.*,
            {dayahead_select}
        FROM ordered o
        {dayahead_join}
        WHERE o.latest_rank = 1
        ORDER BY o.time_slot ASC;
        """
    ).format(
        business_columns=_qualified_columns("h", spec.business_fields),
        target_field=sql.Identifier(target_field),
        history_table=sql.Identifier(spec.history_table),
        dayahead_select=dayahead_select,
        dayahead_join=dayahead_join,
    )

    return _fetch_dataframe(conn, query, (window_start, window_end))


def build_replay_snapshot_dataset(
    conn,
    table_name: str,
    target_field: str,
    as_of: datetime,
    window_start: datetime,
    window_end: datetime,
) -> pd.DataFrame:
    spec = get_table_spec(table_name)
    target_field = resolve_target_field(table_name, target_field)
    dayahead_select, dayahead_join = _dayahead_lookup("o", table_name)

    query = sql.SQL(
        """
        WITH final_rows AS (
            SELECT DISTINCT ON (time_slot)
                time_slot,
                captured_at AS final_captured_at,
                {target_field} AS final_target_value
            FROM {history_table}
            WHERE captured_at <= time_slot
            ORDER BY time_slot, captured_at DESC, id DESC
        ),
        ordered AS (
            SELECT
                h.id,
                h.captured_at,
                h.source_created_at,
                h.source_updated_at,
                h.time_slot,
                {business_columns},
                h.{target_field} AS current_target_value,
                f.final_captured_at,
                f.final_target_value,
                ROW_NUMBER() OVER (PARTITION BY h.time_slot ORDER BY h.captured_at ASC, h.id ASC) AS revision_number,
                COUNT(*) OVER (PARTITION BY h.time_slot) AS revisions_before_delivery,
                LAG(h.{target_field}) OVER (
                    PARTITION BY h.time_slot
                    ORDER BY h.captured_at ASC, h.id ASC
                ) AS prev_target_value,
                LAG(h.captured_at) OVER (
                    PARTITION BY h.time_slot
                    ORDER BY h.captured_at ASC, h.id ASC
                ) AS prev_captured_at,
                ROW_NUMBER() OVER (
                    PARTITION BY h.time_slot
                    ORDER BY h.captured_at DESC, h.id DESC
                ) AS latest_rank
            FROM {history_table} h
            JOIN final_rows f ON f.time_slot = h.time_slot
            WHERE h.captured_at <= %s
              AND h.time_slot >= %s
              AND h.time_slot <= %s
        )
        SELECT
            o.*,
            {dayahead_select}
        FROM ordered o
        {dayahead_join}
        WHERE o.latest_rank = 1
        ORDER BY o.time_slot ASC;
        """
    ).format(
        business_columns=_qualified_columns("h", spec.business_fields),
        target_field=sql.Identifier(target_field),
        history_table=sql.Identifier(spec.history_table),
        dayahead_select=dayahead_select,
        dayahead_join=dayahead_join,
    )

    return _fetch_dataframe(conn, query, (as_of, window_start, window_end))


def _apply_training_dataset_filters(
    dataset: pd.DataFrame,
    *,
    dataset_scope: str | None,
    dataset_days: int | None,
    dataset_start_utc: datetime | None,
    dataset_end_utc: datetime | None,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    resolved_scope = _resolve_dataset_scope(dataset_scope)
    if dataset.empty:
        return dataset.copy(), {
            "dataset_scope": resolved_scope,
            "dataset_days": dataset_days,
            "requested_start_utc": _serialize_value(dataset_start_utc),
            "requested_end_utc": _serialize_value(dataset_end_utc),
            "filtered_window_start_utc": None,
            "filtered_window_end_utc": None,
        }

    filtered = dataset.copy().sort_values(["time_slot", "captured_at", "id"], ascending=[True, True, True])
    scope_start = pd.Timestamp(dataset_start_utc) if dataset_start_utc is not None else None
    scope_end = pd.Timestamp(dataset_end_utc) if dataset_end_utc is not None else None

    if resolved_scope == "last_n_days":
        if dataset_days is None or dataset_days <= 0:
            raise ValueError("dataset_days must be > 0 when dataset_scope='last_n_days'.")
        scope_end = scope_end or filtered["time_slot"].max()
        scope_start = scope_end - pd.Timedelta(days=dataset_days)
    elif resolved_scope == "custom_range" and scope_start is None and scope_end is None:
        raise ValueError(
            "dataset_scope='custom_range' requires dataset_start_utc or dataset_end_utc."
        )

    if scope_start is not None and scope_end is not None and scope_end < scope_start:
        raise ValueError("dataset_end_utc must be greater than or equal to dataset_start_utc.")

    if scope_start is not None:
        filtered = filtered[filtered["time_slot"] >= scope_start].copy()
    if scope_end is not None:
        filtered = filtered[filtered["time_slot"] <= scope_end].copy()

    filtered_window_start = (
        filtered["time_slot"].min().to_pydatetime() if not filtered.empty else None
    )
    filtered_window_end = (
        filtered["time_slot"].max().to_pydatetime() if not filtered.empty else None
    )

    return filtered, {
        "dataset_scope": resolved_scope,
        "dataset_days": dataset_days,
        "requested_start_utc": _serialize_value(dataset_start_utc),
        "requested_end_utc": _serialize_value(dataset_end_utc),
        "filtered_window_start_utc": _serialize_value(filtered_window_start),
        "filtered_window_end_utc": _serialize_value(filtered_window_end),
    }


def _prepare_training_dataset(
    conn,
    *,
    table_name: str,
    target_field: str,
    dataset_scope: str | None,
    dataset_days: int | None,
    dataset_start_utc: datetime | None,
    dataset_end_utc: datetime | None,
    gap_intervals: list[tuple[Any, Any]] | None = None,
) -> tuple[pd.DataFrame, list[str], dict[str, Any]]:
    raw_dataset = build_training_dataset(conn=conn, table_name=table_name, target_field=target_field)
    prepared_dataset, feature_columns = prepare_feature_frame(
        df=raw_dataset,
        table_name=table_name,
        target_field=target_field,
    )
    filtered_dataset, filter_summary = _apply_training_dataset_filters(
        prepared_dataset,
        dataset_scope=dataset_scope,
        dataset_days=dataset_days,
        dataset_start_utc=dataset_start_utc,
        dataset_end_utc=dataset_end_utc,
    )

    gap_filter_summary: dict[str, Any] = {}
    if gap_intervals is not None:
        filtered_dataset, gap_filter_summary = _apply_gap_filter(filtered_dataset, gap_intervals)
        if gap_filter_summary.get("rows_excluded", 0) > 0:
            LOGGER.info(
                "Gap filter excluded %d rows (%d target_corrupt, %d history_corrupt slots).",
                gap_filter_summary["rows_excluded"],
                gap_filter_summary.get("slot_counts", {}).get("target_corrupt", 0),
                gap_filter_summary.get("slot_counts", {}).get("history_corrupt", 0),
            )

    available_rows = int(len(prepared_dataset))
    available_slots = int(prepared_dataset["time_slot"].nunique()) if not prepared_dataset.empty else 0
    filtered_rows = int(len(filtered_dataset))
    filtered_slots = int(filtered_dataset["time_slot"].nunique()) if not filtered_dataset.empty else 0

    summary = {
        "available_rows": available_rows,
        "available_slots": available_slots,
        "filtered_rows": filtered_rows,
        "filtered_slots": filtered_slots,
        **filter_summary,
        **gap_filter_summary,
    }
    return filtered_dataset, feature_columns, summary


def prepare_feature_frame(
    df: pd.DataFrame,
    table_name: str,
    target_field: str,
) -> tuple[pd.DataFrame, list[str]]:
    spec = get_table_spec(table_name)
    working = df.copy()

    datetime_columns = [
        "captured_at",
        "source_created_at",
        "source_updated_at",
        "time_slot",
        "final_captured_at",
        "prev_captured_at",
    ]
    for column in datetime_columns:
        if column in working.columns:
            working[column] = pd.to_datetime(working[column], utc=True, errors="coerce")

    numeric_columns = [
        *spec.business_fields,
        "current_target_value",
        "final_target_value",
        "dayahead_price",
        "prev_target_value",
        "revision_number",
        "revisions_before_delivery",
    ]
    for column in numeric_columns:
        if column in working.columns:
            working[column] = _to_float_series(working[column])

    if "captured_at" not in working.columns or "time_slot" not in working.columns:
        raise ValueError("Feature frame requires captured_at and time_slot columns.")

    working["hours_to_delivery"] = (working["time_slot"] - working["captured_at"]).dt.total_seconds() / 3600.0
    working["minutes_since_source_update"] = (
        working["captured_at"] - working["source_updated_at"]
    ).dt.total_seconds() / 60.0
    working["minutes_since_source_create"] = (
        working["captured_at"] - working["source_created_at"]
    ).dt.total_seconds() / 60.0
    working["minutes_since_prev_capture"] = (
        working["captured_at"] - working["prev_captured_at"]
    ).dt.total_seconds() / 60.0
    working["delta_from_prev_target"] = working["current_target_value"] - working["prev_target_value"]
    working["delta_vs_dayahead"] = working["current_target_value"] - working["dayahead_price"]
    working["spread"] = np.nan
    if "max_price" in working.columns and "min_price" in working.columns:
        working["spread"] = working["max_price"] - working["min_price"]

    working["hour_utc"] = working["time_slot"].dt.hour.astype(float)
    working["weekday"] = working["time_slot"].dt.weekday.astype(float)
    working["month"] = working["time_slot"].dt.month.astype(float)
    working["is_weekend"] = (working["weekday"] >= 5).astype(float)

    if "final_target_value" in working.columns:
        working["target_delta"] = working["final_target_value"] - working["current_target_value"]

    feature_columns = [
        *spec.business_fields,
        "dayahead_price",
        "delta_vs_dayahead",
        "spread",
        "hours_to_delivery",
        "minutes_since_source_update",
        "minutes_since_source_create",
        "minutes_since_prev_capture",
        "revision_number",
        "revisions_before_delivery",
        "prev_target_value",
        "delta_from_prev_target",
        "hour_utc",
        "weekday",
        "month",
        "is_weekend",
    ]

    for column in feature_columns:
        if column not in working.columns:
            working[column] = np.nan

    return working, feature_columns


def _split_train_test(
    dataset: pd.DataFrame,
    evaluation_days: int,
) -> tuple[pd.DataFrame, pd.DataFrame, datetime, datetime, datetime, datetime]:
    if dataset.empty:
        raise InsufficientTrainingDataError("Training dataset is empty.")

    window_start = dataset["time_slot"].min().to_pydatetime()
    window_end = dataset["time_slot"].max().to_pydatetime()
    evaluation_start = (dataset["time_slot"].max() - pd.Timedelta(days=evaluation_days)).to_pydatetime()
    evaluation_end = dataset["time_slot"].max().to_pydatetime()

    evaluation_cutoff = pd.Timestamp(evaluation_start)
    train_df = dataset[dataset["time_slot"] < evaluation_cutoff].copy()
    test_df = dataset[dataset["time_slot"] >= evaluation_cutoff].copy()

    return train_df, test_df, window_start, window_end, evaluation_start, evaluation_end


def _train_candidate_model(
    train_df: pd.DataFrame,
    feature_columns: list[str],
    *,
    method_key: str,
    model_params: dict[str, Any] | None,
) -> tuple[Pipeline, dict[str, Any]]:
    resolved_params = sanitize_model_params(method_key, model_params)
    model = Pipeline(
        [
            ("imputer", SimpleImputer(strategy="median")),
            ("model", _build_estimator(method_key, resolved_params)),
        ]
    )
    model.fit(train_df[feature_columns], train_df["target_delta"])
    return model, resolved_params


def _evaluate_candidate(
    model: Pipeline,
    test_df: pd.DataFrame,
    feature_columns: list[str],
) -> tuple[dict[str, Any], str]:
    actual_final = test_df["final_target_value"].to_numpy(dtype=float)
    baseline_final = test_df["current_target_value"].to_numpy(dtype=float)
    predicted_delta = model.predict(test_df[feature_columns])
    predicted_final = baseline_final + predicted_delta

    metrics = {
        "candidate_mae_final": float(mean_absolute_error(actual_final, predicted_final)),
        "candidate_rmse_final": _metric_rmse(actual_final, predicted_final),
        "baseline_mae_final": float(mean_absolute_error(actual_final, baseline_final)),
        "baseline_rmse_final": _metric_rmse(actual_final, baseline_final),
        "candidate_mean_delta": float(np.mean(predicted_delta)),
        "actual_mean_delta": float(np.mean(test_df["target_delta"].to_numpy(dtype=float))),
    }
    metrics["candidate_beats_baseline"] = bool(
        metrics["candidate_mae_final"] < metrics["baseline_mae_final"]
        and metrics["candidate_rmse_final"] < metrics["baseline_rmse_final"]
    )
    metrics["mae_improvement_vs_baseline"] = float(
        metrics["baseline_mae_final"] - metrics["candidate_mae_final"]
    )
    metrics["rmse_improvement_vs_baseline"] = float(
        metrics["baseline_rmse_final"] - metrics["candidate_rmse_final"]
    )

    selected_strategy = "ml_delta_model" if metrics["candidate_beats_baseline"] else "naive_current_value"
    return metrics, selected_strategy


def _compute_top_correlations(
    train_df: pd.DataFrame,
    feature_columns: list[str],
    limit: int = 10,
) -> list[dict[str, Any]]:
    candidate_columns = [column for column in feature_columns if column in train_df.columns]
    if not candidate_columns:
        return []

    correlation_frame = train_df[candidate_columns + ["target_delta"]].corr(numeric_only=True)
    if "target_delta" not in correlation_frame:
        return []

    series = correlation_frame["target_delta"].drop(labels=["target_delta"], errors="ignore").dropna()
    if series.empty:
        return []

    ranked = series.reindex(series.abs().sort_values(ascending=False).index).head(limit)
    return [
        {
            "feature": feature,
            "correlation": float(value),
            "abs_correlation": float(abs(value)),
        }
        for feature, value in ranked.items()
    ]


def _compute_feature_importances(
    model: Pipeline,
    test_df: pd.DataFrame,
    feature_columns: list[str],
    limit: int = 10,
) -> list[dict[str, Any]]:
    if test_df.empty:
        return []

    try:
        result = permutation_importance(
            model,
            test_df[feature_columns],
            test_df["target_delta"],
            n_repeats=5,
            random_state=42,
            n_jobs=1,
            scoring="neg_mean_absolute_error",
        )
    except Exception:
        LOGGER.exception("Failed to compute permutation importances.")
        return []

    ranked_indexes = np.argsort(result.importances_mean)[::-1]
    payload: list[dict[str, Any]] = []
    for index in ranked_indexes[:limit]:
        payload.append(
            {
                "feature": feature_columns[index],
                "importance_mean": float(result.importances_mean[index]),
                "importance_std": float(result.importances_std[index]),
            }
        )
    return payload


def _build_artifact(
    config: MLConfig,
    table_name: str,
    target_field: str,
    feature_columns: list[str],
    model: Pipeline,
    training_method: str,
    candidate_model_name: str,
    model_params: dict[str, Any],
    dataset_summary: dict[str, Any],
    metrics: dict[str, Any],
    top_correlations: list[dict[str, Any]],
    feature_importances: list[dict[str, Any]],
    selected_strategy: str,
) -> tuple[bytes, str]:
    payload = {
        "artifact_version": 1,
        "model_name": config.model_name,
        "candidate_model_name": candidate_model_name,
        "training_method": training_method,
        "model_params": _serialize_value(model_params),
        "table_name": table_name,
        "target_field": target_field,
        "dataset_scope": config.dataset_scope,
        "dataset_days": config.dataset_days,
        "dataset_start_utc": _serialize_value(config.dataset_start_utc),
        "dataset_end_utc": _serialize_value(config.dataset_end_utc),
        "dataset_summary": _serialize_value(dataset_summary),
        "feature_columns": feature_columns,
        "selected_strategy": selected_strategy,
        "trained_at_utc": datetime.now(timezone.utc).isoformat(),
        "metrics": _serialize_value(metrics),
        "top_correlations": _serialize_value(top_correlations),
        "feature_importances": _serialize_value(feature_importances),
        "model": model,
    }
    artifact = pickle.dumps(payload, protocol=pickle.HIGHEST_PROTOCOL)
    digest = hashlib.sha256(artifact).hexdigest()
    return artifact, digest


def _create_training_run(
    conn,
    model_name: str,
    table_name: str,
    target_field: str,
    started_at: datetime,
) -> int:
    query = """
        INSERT INTO ml_training_runs (
            model_name,
            table_name,
            target_field,
            started_at,
            status
        )
        VALUES (%s, %s, %s, %s, %s)
        RETURNING id;
    """
    with conn.cursor() as cur:
        cur.execute(query, (model_name, table_name, target_field, started_at, "running"))
        return int(cur.fetchone()[0])


def _finish_training_run(
    conn,
    run_id: int,
    *,
    finished_at: datetime,
    status: str,
    selected_strategy: str | None,
    candidate_model_name: str | None,
    train_rows: int,
    test_rows: int,
    train_slots: int,
    test_slots: int,
    window_start: datetime | None,
    window_end: datetime | None,
    evaluation_start: datetime | None,
    evaluation_end: datetime | None,
    metrics: dict[str, Any] | None,
    top_correlations: list[dict[str, Any]] | None,
    feature_importances: list[dict[str, Any]] | None,
    feature_columns: list[str] | None,
    artifact_sha256: str | None,
    artifact: bytes | None,
    error_message: str | None,
) -> None:
    query = """
        UPDATE ml_training_runs
        SET finished_at = %s,
            status = %s,
            selected_strategy = %s,
            candidate_model_name = %s,
            train_rows = %s,
            test_rows = %s,
            train_slots = %s,
            test_slots = %s,
            window_start = %s,
            window_end = %s,
            evaluation_start = %s,
            evaluation_end = %s,
            metrics_json = %s,
            top_correlations_json = %s,
            feature_importances_json = %s,
            feature_columns_json = %s,
            artifact_sha256 = %s,
            artifact = %s,
            error_message = %s
        WHERE id = %s;
    """
    with conn.cursor() as cur:
        cur.execute(
            query,
            (
                finished_at,
                status,
                selected_strategy,
                candidate_model_name,
                train_rows,
                test_rows,
                train_slots,
                test_slots,
                window_start,
                window_end,
                evaluation_start,
                evaluation_end,
                Json(_serialize_value(metrics)) if metrics is not None else None,
                Json(_serialize_value(top_correlations)) if top_correlations is not None else None,
                Json(_serialize_value(feature_importances)) if feature_importances is not None else None,
                Json(_serialize_value(feature_columns)) if feature_columns is not None else None,
                artifact_sha256,
                Binary(artifact) if artifact is not None else None,
                error_message,
                run_id,
            ),
        )


def get_latest_training_summary(
    config: MLConfig,
    table_name: str,
    target_field: str,
) -> dict[str, Any] | None:
    if use_release_a_mode(config):
        return get_latest_training_summary_release_a(config, table_name, target_field)
    table_name = table_name or config.table_name
    target_field = resolve_target_field(table_name, target_field or config.target_field)

    with create_connection(config.base_config) as conn:
        query = """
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
            LIMIT 1;
        """
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(query, (table_name, target_field))
            row = cur.fetchone()
            return _serialize_value(dict(row)) if row else None


def get_ml_status_payload(
    config: MLConfig,
    *,
    table_name: str,
    target_field: str,
) -> dict[str, Any]:
    if use_release_a_mode(config):
        return build_status_payload_release_a(
            config,
            table_name=table_name,
            target_field=target_field,
        )
    summary = get_latest_training_summary(config, table_name, target_field)
    if summary is None:
        return {
            "status": "unknown",
            "table": table_name,
            "target_field": target_field,
            "message": "No ML training runs yet.",
            "latest_run": None,
        }
    return {
        "status": summary.get("status", "unknown"),
        "table": table_name,
        "target_field": target_field,
        "latest_run": summary,
    }


def get_ml_alert_rows(
    config: MLConfig,
    *,
    table_name: str,
    target_field: str,
    limit: int = 100,
) -> dict[str, Any]:
    if use_release_a_mode(config):
        return fetch_alert_rows_release_a(
            config,
            table_name=table_name,
            target_field=target_field,
            limit=limit,
        )
    return {"table": table_name, "target_field": target_field, "rows": []}


def get_ml_monitoring_payload(
    config: MLConfig,
    *,
    table_name: str,
    target_field: str,
) -> dict[str, Any]:
    if use_release_a_mode(config):
        return fetch_monitoring_payload_release_a(
            config,
            table_name=table_name,
            target_field=target_field,
        )
    return {"table": table_name, "target_field": target_field, "monitoring": {}}


def preview_training_dataset(
    config: MLConfig,
    *,
    table_name: str | None = None,
    target_field: str | None = None,
    dataset_scope: str | None = None,
    dataset_days: int | None = None,
    dataset_start_utc: datetime | None = None,
    dataset_end_utc: datetime | None = None,
    evaluation_days: int | None = None,
    min_train_rows: int | None = None,
    min_unique_slots: int | None = None,
    sample_limit: int = 20,
) -> dict[str, Any]:
    if use_release_a_mode(config):
        return preview_training_dataset_release_a(
            config,
            table_name=table_name,
            target_field=target_field,
            dataset_scope=dataset_scope,
            dataset_days=dataset_days,
            dataset_start_utc=dataset_start_utc,
            dataset_end_utc=dataset_end_utc,
            sample_limit=sample_limit,
        )
    resolved_table = table_name or config.table_name
    resolved_target = resolve_target_field(resolved_table, target_field or config.target_field)
    effective_evaluation_days = evaluation_days or config.evaluation_days
    effective_min_train_rows = min_train_rows or config.min_train_rows
    effective_min_unique_slots = min_unique_slots or config.min_unique_slots

    with create_connection(config.base_config) as conn:
        dataset, feature_columns, dataset_summary = _prepare_training_dataset(
            conn=conn,
            table_name=resolved_table,
            target_field=resolved_target,
            dataset_scope=dataset_scope or config.dataset_scope,
            dataset_days=dataset_days if dataset_days is not None else config.dataset_days,
            dataset_start_utc=dataset_start_utc or config.dataset_start_utc,
            dataset_end_utc=dataset_end_utc or config.dataset_end_utc,
        )

    status = "empty"
    message = "No rows match the selected dataset filters."
    train_df = dataset.iloc[0:0].copy()
    test_df = dataset.iloc[0:0].copy()
    window_start = None
    window_end = None
    evaluation_start = None
    evaluation_end = None

    if not dataset.empty:
        try:
            train_df, test_df, window_start, window_end, evaluation_start, evaluation_end = _split_train_test(
                dataset=dataset,
                evaluation_days=effective_evaluation_days,
            )
            status = "ready"
            message = "Dataset is ready for training."
            if train_df.empty or test_df.empty:
                status = "too_small"
                message = "The selected evaluation window leaves either train or test data empty."
            elif len(train_df) < effective_min_train_rows or train_df["time_slot"].nunique() < effective_min_unique_slots:
                status = "too_small"
                message = (
                    "The filtered training slice is smaller than the configured minimums. "
                    f"train_rows={len(train_df)}, train_slots={train_df['time_slot'].nunique()}"
                )
        except InsufficientTrainingDataError as exc:
            status = "too_small"
            message = str(exc)

    ready_for_training = status == "ready"
    timeline_rows: list[dict[str, Any]] = []
    if not dataset.empty:
        timeline_frame = (
            dataset.assign(slot_day=dataset["time_slot"].dt.floor("D"))
            .groupby("slot_day", dropna=True)
            .agg(
                rows=("time_slot", "size"),
                unique_slots=("time_slot", "nunique"),
                avg_target_delta=("target_delta", "mean"),
            )
            .reset_index()
            .sort_values("slot_day", ascending=True)
        )
        timeline_rows = [
            {
                "slot_day": _serialize_value(row.slot_day),
                "rows": int(row.rows),
                "unique_slots": int(row.unique_slots),
                "avg_target_delta": _serialize_value(row.avg_target_delta),
            }
            for row in timeline_frame.itertuples(index=False)
        ]

    preview_columns = [
        "time_slot",
        "captured_at",
        "current_target_value",
        "final_target_value",
        "target_delta",
        "hours_to_delivery",
        "revision_number",
        "revisions_before_delivery",
        "dayahead_price",
    ]
    sample_rows = (
        dataset.sort_values(["captured_at", "time_slot"], ascending=[False, False])[preview_columns]
        .head(max(1, sample_limit))
        .to_dict(orient="records")
        if not dataset.empty
        else []
    )

    return {
        "table": resolved_table,
        "target_field": resolved_target,
        "status": status,
        "ready_for_training": ready_for_training,
        "message": message,
        "feature_columns": feature_columns,
        "summary": _serialize_value(
            {
                **dataset_summary,
                "evaluation_days": effective_evaluation_days,
                "min_train_rows": effective_min_train_rows,
                "min_unique_slots": effective_min_unique_slots,
                "feature_count": len(feature_columns),
                "window_start_utc": _serialize_value(window_start),
                "window_end_utc": _serialize_value(window_end),
                "evaluation_start_utc": _serialize_value(evaluation_start),
                "evaluation_end_utc": _serialize_value(evaluation_end),
                "train_rows": int(len(train_df)),
                "test_rows": int(len(test_df)),
                "train_slots": int(train_df["time_slot"].nunique()) if not train_df.empty else 0,
                "test_slots": int(test_df["time_slot"].nunique()) if not test_df.empty else 0,
                "target_delta_mean": _serialize_value(dataset["target_delta"].mean()) if "target_delta" in dataset else None,
                "target_delta_abs_mean": _serialize_value(dataset["target_delta"].abs().mean()) if "target_delta" in dataset else None,
            }
        ),
        "timeline_rows": _serialize_value(timeline_rows),
        "sample_rows": _serialize_value(sample_rows),
    }


def _load_latest_artifact(
    conn,
    table_name: str,
    target_field: str,
    trained_at_or_before: datetime | None = None,
    run_id: int | None = None,
) -> dict[str, Any] | None:
    if run_id is not None:
        query = """
        SELECT id, started_at, selected_strategy, candidate_model_name, artifact, artifact_sha256
        FROM ml_training_runs
        WHERE id = %s
          AND table_name = %s
          AND target_field = %s
          AND status = 'success'
          AND artifact IS NOT NULL
        LIMIT 1;
    """
        params: tuple[Any, ...] = (run_id, table_name, target_field)
    elif trained_at_or_before is None:
        query = """
        SELECT id, started_at, selected_strategy, candidate_model_name, artifact, artifact_sha256
        FROM ml_training_runs
        WHERE table_name = %s
          AND target_field = %s
          AND status = 'success'
          AND artifact IS NOT NULL
        ORDER BY started_at DESC
        LIMIT 1;
    """
        params = (table_name, target_field)
    else:
        query = """
        SELECT id, started_at, selected_strategy, candidate_model_name, artifact, artifact_sha256
        FROM ml_training_runs
        WHERE table_name = %s
          AND target_field = %s
          AND status = 'success'
          AND artifact IS NOT NULL
          AND started_at <= %s
        ORDER BY started_at DESC
        LIMIT 1;
    """
        params = (table_name, target_field, trained_at_or_before)

    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(query, params)
        row = cur.fetchone()
        if row is None or row.get("artifact") is None:
            return None
        artifact_bytes = bytes(row["artifact"])
        expected_sha256 = row.get("artifact_sha256")
        if expected_sha256:
            actual_sha256 = hashlib.sha256(artifact_bytes).hexdigest()
            if actual_sha256 != expected_sha256:
                LOGGER.error(
                    "Artifact SHA256 mismatch for run %s: expected %s, got %s",
                    row["id"],
                    expected_sha256,
                    actual_sha256,
                )
                raise ValueError(f"Artifact integrity check failed for training run {row['id']}.")
        artifact = pickle.loads(artifact_bytes)
        artifact["_training_run_id"] = int(row["id"])
        artifact["_training_started_at"] = row["started_at"]
        artifact["_db_selected_strategy"] = row.get("selected_strategy")
        artifact["_db_candidate_model_name"] = row.get("candidate_model_name")
        return artifact


def _merge_messages(*messages: str | None) -> str | None:
    parts = [message.strip() for message in messages if isinstance(message, str) and message.strip()]
    if not parts:
        return None
    return " ".join(parts)


def _resolve_prediction_strategy(
    artifact: dict[str, Any],
    forecast_mode: str | None,
) -> tuple[str, str, str | None]:
    requested_mode = _resolve_forecast_mode(forecast_mode)
    if requested_mode == "artifact_selected":
        selected_strategy = str(
            artifact.get("selected_strategy")
            or artifact.get("_db_selected_strategy")
            or "naive_current_value"
        )
        return selected_strategy, requested_mode, None

    if requested_mode == "ml_candidate":
        if artifact.get("model") is None:
            return (
                "naive_current_value",
                "naive_current_value",
                "The selected artifact does not contain a trained ML model, so the baseline forecast is used.",
            )
        return "ml_delta_model", requested_mode, None

    return "naive_current_value", requested_mode, None


def run_training_cycle(config: MLConfig) -> dict[str, Any]:
    if use_release_a_mode(config):
        return run_training_cycle_release_a(config)
    cycle_started_at = datetime.now(timezone.utc)
    table_name = config.table_name
    target_field = resolve_target_field(table_name, config.target_field)
    training_method = _resolve_training_method(config.candidate_model_key)
    candidate_model_name = TRAINING_METHOD_SPECS[training_method]["candidate_model_name"]

    LOGGER.info(
        "Self-learning cycle started. table=%s target=%s evaluation_days=%s method=%s",
        table_name,
        target_field,
        config.evaluation_days,
        training_method,
    )

    with create_connection(config.base_config) as conn:
        lock_acquired = try_acquire_advisory_lock(conn, config.advisory_lock_key)
        if not lock_acquired:
            LOGGER.info(
                "Self-learning cycle skipped: advisory lock %s is held by another trainer.",
                config.advisory_lock_key,
            )
            return {"status": "skipped_lock", "table_name": table_name, "target_field": target_field}

        try:
            import os as _os
            _poll_interval = int(_os.getenv("POLL_INTERVAL_SECONDS", "60"))
            gap_threshold_seconds = _poll_interval * 2
            try:
                gap_intervals = _fetch_gap_intervals(conn, table_name, gap_threshold_seconds)
                if gap_intervals:
                    LOGGER.info(
                        "Gap-aware training: %d collection gaps detected for table=%s.",
                        len(gap_intervals),
                        table_name,
                    )
            except Exception:
                LOGGER.warning("Could not fetch gap intervals; training without gap filter.", exc_info=True)
                gap_intervals = []

            run_id = _create_training_run(
                conn=conn,
                model_name=config.model_name,
                table_name=table_name,
                target_field=target_field,
                started_at=cycle_started_at,
            )
            conn.commit()

            try:
                dataset, feature_columns, dataset_summary = _prepare_training_dataset(
                    conn=conn,
                    table_name=table_name,
                    target_field=target_field,
                    dataset_scope=config.dataset_scope,
                    dataset_days=config.dataset_days,
                    dataset_start_utc=config.dataset_start_utc,
                    dataset_end_utc=config.dataset_end_utc,
                    gap_intervals=gap_intervals,
                )

                total_rows = int(len(dataset))
                total_slots = int(dataset["time_slot"].nunique()) if not dataset.empty else 0
                if total_rows < config.min_train_rows or total_slots < config.min_unique_slots:
                    raise InsufficientTrainingDataError(
                        "Not enough completed snapshots yet. "
                        f"rows={total_rows}, unique_slots={total_slots}, "
                        f"required_rows={config.min_train_rows}, required_slots={config.min_unique_slots}"
                    )

                train_df, test_df, window_start, window_end, evaluation_start, evaluation_end = _split_train_test(
                    dataset=dataset,
                    evaluation_days=config.evaluation_days,
                )
                if train_df.empty or test_df.empty:
                    raise InsufficientTrainingDataError(
                        "Training or evaluation slice is empty after time-based split."
                    )

                train_rows = int(len(train_df))
                test_rows = int(len(test_df))
                train_slots = int(train_df["time_slot"].nunique())
                test_slots = int(test_df["time_slot"].nunique())
                if train_rows < config.min_train_rows or train_slots < config.min_unique_slots:
                    raise InsufficientTrainingDataError(
                        "Training slice is still too small after time-based split. "
                        f"train_rows={train_rows}, train_slots={train_slots}"
                    )

                model, resolved_model_params = _train_candidate_model(
                    train_df=train_df,
                    feature_columns=feature_columns,
                    method_key=training_method,
                    model_params=config.model_params,
                )
                metrics, selected_strategy = _evaluate_candidate(
                    model=model,
                    test_df=test_df,
                    feature_columns=feature_columns,
                )
                metrics.update(
                    {
                        "training_method": training_method,
                        "candidate_model_name": candidate_model_name,
                        "model_params": _serialize_value(resolved_model_params),
                        "dataset_scope": config.dataset_scope,
                        "dataset_days": config.dataset_days,
                        "dataset_start_utc": _serialize_value(config.dataset_start_utc),
                        "dataset_end_utc": _serialize_value(config.dataset_end_utc),
                        "available_rows": dataset_summary["available_rows"],
                        "available_slots": dataset_summary["available_slots"],
                        "filtered_rows": dataset_summary["filtered_rows"],
                        "filtered_slots": dataset_summary["filtered_slots"],
                    }
                )
                top_correlations = _compute_top_correlations(train_df, feature_columns)
                feature_importances = _compute_feature_importances(model, test_df, feature_columns)
                artifact, artifact_sha256 = _build_artifact(
                    config=config,
                    table_name=table_name,
                    target_field=target_field,
                    feature_columns=feature_columns,
                    model=model,
                    training_method=training_method,
                    candidate_model_name=candidate_model_name,
                    model_params=resolved_model_params,
                    dataset_summary=dataset_summary,
                    metrics=metrics,
                    top_correlations=top_correlations,
                    feature_importances=feature_importances,
                    selected_strategy=selected_strategy,
                )

                _finish_training_run(
                    conn=conn,
                    run_id=run_id,
                    finished_at=datetime.now(timezone.utc),
                    status="success",
                    selected_strategy=selected_strategy,
                    candidate_model_name=candidate_model_name,
                    train_rows=train_rows,
                    test_rows=test_rows,
                    train_slots=train_slots,
                    test_slots=test_slots,
                    window_start=window_start,
                    window_end=window_end,
                    evaluation_start=evaluation_start,
                    evaluation_end=evaluation_end,
                    metrics=metrics,
                    top_correlations=top_correlations,
                    feature_importances=feature_importances,
                    feature_columns=feature_columns,
                    artifact_sha256=artifact_sha256,
                    artifact=artifact,
                    error_message=None,
                )
                conn.commit()

                LOGGER.info(
                    "Self-learning cycle finished. selected_strategy=%s baseline_mae=%.2f candidate_mae=%.2f",
                    selected_strategy,
                    metrics["baseline_mae_final"],
                    metrics["candidate_mae_final"],
                )
                return {
                    "status": "success",
                    "table_name": table_name,
                    "target_field": target_field,
                    "training_method": training_method,
                    "candidate_model_name": candidate_model_name,
                    "selected_strategy": selected_strategy,
                    "metrics": _serialize_value(metrics),
                    "top_correlations": _serialize_value(top_correlations),
                    "feature_importances": _serialize_value(feature_importances),
                    "dataset_summary": _serialize_value(dataset_summary),
                    "model_params": _serialize_value(resolved_model_params),
                    "train_rows": train_rows,
                    "test_rows": test_rows,
                }
            except InsufficientTrainingDataError as exc:
                conn.rollback()
                error_text = str(exc)[:4000]
                _finish_training_run(
                    conn=conn,
                    run_id=run_id,
                    finished_at=datetime.now(timezone.utc),
                    status="skipped",
                    selected_strategy=None,
                    candidate_model_name=None,
                    train_rows=0,
                    test_rows=0,
                    train_slots=0,
                    test_slots=0,
                    window_start=None,
                    window_end=None,
                    evaluation_start=None,
                    evaluation_end=None,
                    metrics=None,
                    top_correlations=None,
                    feature_importances=None,
                    feature_columns=None,
                    artifact_sha256=None,
                    artifact=None,
                    error_message=error_text,
                )
                conn.commit()
                LOGGER.warning("Self-learning cycle skipped: %s", error_text)
                return {"status": "skipped", "table_name": table_name, "target_field": target_field, "message": error_text}
            except Exception as exc:
                conn.rollback()
                error_text = str(exc)[:4000]
                try:
                    _finish_training_run(
                        conn=conn,
                        run_id=run_id,
                        finished_at=datetime.now(timezone.utc),
                        status="failed",
                        selected_strategy=None,
                        candidate_model_name=None,
                        train_rows=0,
                        test_rows=0,
                        train_slots=0,
                        test_slots=0,
                        window_start=None,
                        window_end=None,
                        evaluation_start=None,
                        evaluation_end=None,
                        metrics=None,
                        top_correlations=None,
                        feature_importances=None,
                        feature_columns=None,
                        artifact_sha256=None,
                        artifact=None,
                        error_message=error_text,
                    )
                    conn.commit()
                except Exception:
                    LOGGER.exception("Failed to update ml_training_runs after training error.")
                raise
        finally:
            try:
                release_advisory_lock(conn, config.advisory_lock_key)
                conn.commit()
            except Exception:
                LOGGER.exception(
                    "Failed to release self-learning advisory lock key=%s.",
                    config.advisory_lock_key,
                )


def predict_current_slots(
    config: MLConfig,
    *,
    table_name: str | None = None,
    target_field: str | None = None,
    lookback_hours: int = 0,
    lookahead_hours: int = 72,
    training_run_id: int | None = None,
    forecast_mode: str | None = None,
) -> dict[str, Any]:
    if use_release_a_mode(config):
        return predict_current_slots_release_a(
            config,
            table_name=table_name,
            target_field=target_field,
            lookback_hours=lookback_hours,
            lookahead_hours=lookahead_hours,
            training_run_id=training_run_id,
            forecast_mode=forecast_mode,
        )
    resolved_table = table_name or config.table_name
    resolved_target = resolve_target_field(resolved_table, target_field or config.target_field)
    prediction_generated_at = datetime.now(timezone.utc)
    window_start = prediction_generated_at - timedelta(hours=lookback_hours)
    window_end = prediction_generated_at + timedelta(hours=lookahead_hours)

    with create_connection(config.base_config) as conn:
        artifact = _load_latest_artifact(
            conn,
            resolved_table,
            resolved_target,
            run_id=training_run_id,
        )
        current_raw = build_current_snapshot_dataset(
            conn=conn,
            table_name=resolved_table,
            target_field=resolved_target,
            window_start=window_start,
            window_end=window_end,
        )

    if training_run_id is not None and artifact is None:
        raise LookupError(
            f"Training run {training_run_id} does not exist, has no artifact, or belongs to a different table/target."
        )

    current_df, generated_features = prepare_feature_frame(
        df=current_raw,
        table_name=resolved_table,
        target_field=resolved_target,
    )
    fallback_to_baseline = artifact is None
    fallback_message = None
    if fallback_to_baseline:
        artifact = {
            "selected_strategy": "naive_current_value",
            "feature_columns": generated_features,
            "model": None,
            "model_name": None,
            "candidate_model_name": None,
            "training_method": None,
            "model_params": {},
            "metrics": None,
            "top_correlations": [],
            "feature_importances": [],
            "dataset_summary": None,
        }
        fallback_message = (
            f"No successful ML artifact found yet for table={resolved_table}, "
            f"target_field={resolved_target}. Baseline forecast is used instead."
        )

    selected_strategy, effective_forecast_mode, forecast_mode_message = _resolve_prediction_strategy(
        artifact,
        forecast_mode,
    )
    combined_message = _merge_messages(fallback_message, forecast_mode_message)

    if current_df.empty:
        return {
            "table": resolved_table,
            "target_field": resolved_target,
            "selected_strategy": selected_strategy,
            "requested_forecast_mode": _resolve_forecast_mode(forecast_mode),
            "effective_forecast_mode": effective_forecast_mode,
            "prediction_generated_at_utc": prediction_generated_at.isoformat(),
            "artifact_available": not fallback_to_baseline,
            "artifact_run_id": artifact.get("_training_run_id"),
            "artifact_trained_at_utc": _serialize_value(artifact.get("_training_started_at")),
            "message": combined_message,
            "rows": [],
        }

    feature_columns = list(artifact.get("feature_columns") or generated_features)
    for column in feature_columns:
        if column not in current_df.columns:
            current_df[column] = np.nan

    baseline_final = current_df["current_target_value"].to_numpy(dtype=float)
    model_predicted_final = baseline_final.copy()
    model = artifact.get("model")
    if model is not None:
        predicted_delta = model.predict(current_df[feature_columns])
        model_predicted_final = baseline_final + predicted_delta
    else:
        predicted_delta = np.zeros_like(baseline_final)

    if selected_strategy == "ml_delta_model":
        selected_final = model_predicted_final
    else:
        selected_final = baseline_final

    rows: list[dict[str, Any]] = []
    for index, row in current_df.reset_index(drop=True).iterrows():
        payload = {
            "time_slot": row["time_slot"],
            "snapshot_captured_at": row["captured_at"],
            "prediction_generated_at": prediction_generated_at,
            "target_field": resolved_target,
            "current_target_value": float(baseline_final[index]),
            "baseline_predicted_final_value": float(baseline_final[index]),
            "model_predicted_final_value": float(model_predicted_final[index]),
            "selected_predicted_final_value": float(selected_final[index]),
            "selected_predicted_delta": float(selected_final[index] - baseline_final[index]),
            "hours_to_delivery": _serialize_value(row.get("hours_to_delivery")),
            "revision_number": _serialize_value(row.get("revision_number")),
            "revisions_before_delivery": _serialize_value(row.get("revisions_before_delivery")),
            "dayahead_price": _serialize_value(row.get("dayahead_price")),
        }
        for field in get_table_spec(resolved_table).business_fields:
            payload[field] = _serialize_value(row.get(field))
        rows.append(_serialize_value(payload))

    return {
        "table": resolved_table,
        "target_field": resolved_target,
        "selected_strategy": selected_strategy,
        "requested_forecast_mode": _resolve_forecast_mode(forecast_mode),
        "effective_forecast_mode": effective_forecast_mode,
        "artifact_model_name": artifact.get("model_name"),
        "candidate_model_name": artifact.get("candidate_model_name") or artifact.get("_db_candidate_model_name"),
        "training_method": artifact.get("training_method"),
        "model_params": _serialize_value(artifact.get("model_params")),
        "artifact_available": not fallback_to_baseline,
        "artifact_run_id": artifact.get("_training_run_id"),
        "artifact_trained_at_utc": _serialize_value(artifact.get("_training_started_at")),
        "message": combined_message,
        "prediction_generated_at_utc": prediction_generated_at.isoformat(),
        "window_start_utc": window_start.isoformat(),
        "window_end_utc": window_end.isoformat(),
        "metrics": _serialize_value(artifact.get("metrics")),
        "dataset_summary": _serialize_value(artifact.get("dataset_summary")),
        "top_correlations": _serialize_value(artifact.get("top_correlations")),
        "feature_importances": _serialize_value(artifact.get("feature_importances")),
        "rows": rows,
    }


def predict_historical_slots(
    config: MLConfig,
    *,
    as_of: datetime,
    table_name: str | None = None,
    target_field: str | None = None,
    lookback_hours: int = 0,
    lookahead_hours: int = 72,
    training_run_id: int | None = None,
    forecast_mode: str | None = None,
) -> dict[str, Any]:
    if use_release_a_mode(config):
        return predict_historical_slots_release_a(
            config,
            as_of=as_of,
            table_name=table_name,
            target_field=target_field,
            lookback_hours=lookback_hours,
            lookahead_hours=lookahead_hours,
            training_run_id=training_run_id,
            forecast_mode=forecast_mode,
        )
    resolved_table = table_name or config.table_name
    resolved_target = resolve_target_field(resolved_table, target_field or config.target_field)
    replay_generated_at = datetime.now(timezone.utc)
    as_of_utc = as_of.astimezone(timezone.utc)
    window_start = as_of_utc - timedelta(hours=lookback_hours)
    window_end = as_of_utc + timedelta(hours=lookahead_hours)

    with create_connection(config.base_config) as conn:
        artifact = _load_latest_artifact(
            conn,
            resolved_table,
            resolved_target,
            trained_at_or_before=as_of_utc,
            run_id=training_run_id,
        )
        replay_raw = build_replay_snapshot_dataset(
            conn=conn,
            table_name=resolved_table,
            target_field=resolved_target,
            as_of=as_of_utc,
            window_start=window_start,
            window_end=window_end,
        )

    if training_run_id is not None and artifact is None:
        raise LookupError(
            f"Training run {training_run_id} does not exist, has no artifact, or belongs to a different table/target."
        )
    if (
        training_run_id is not None
        and artifact is not None
        and artifact.get("_training_started_at") is not None
        and artifact["_training_started_at"] > as_of_utc
    ):
        trained_at_utc = artifact["_training_started_at"].astimezone(timezone.utc).isoformat()
        raise ValueError(
            f"The selected training run started at {trained_at_utc}, which is newer than the replay timestamp "
            f"{as_of_utc.isoformat()}. Choose an older run or use automatic historical artifact selection."
        )

    replay_df, generated_features = prepare_feature_frame(
        df=replay_raw,
        table_name=resolved_table,
        target_field=resolved_target,
    )
    fallback_to_baseline = artifact is None
    fallback_message = None
    if fallback_to_baseline:
        artifact = {
            "selected_strategy": "naive_current_value",
            "feature_columns": generated_features,
            "model": None,
            "model_name": None,
            "candidate_model_name": None,
            "training_method": None,
            "model_params": {},
            "metrics": None,
            "top_correlations": [],
            "feature_importances": [],
            "dataset_summary": None,
        }
        fallback_message = (
            f"No successful ML artifact was available at {as_of_utc.isoformat()} "
            f"for table={resolved_table}, target_field={resolved_target}. Baseline forecast is used instead."
        )

    selected_strategy, effective_forecast_mode, forecast_mode_message = _resolve_prediction_strategy(
        artifact,
        forecast_mode,
    )
    combined_message = _merge_messages(fallback_message, forecast_mode_message)

    if replay_df.empty:
        return {
            "table": resolved_table,
            "target_field": resolved_target,
            "as_of_utc": as_of_utc.isoformat(),
            "selected_strategy": selected_strategy,
            "requested_forecast_mode": _resolve_forecast_mode(forecast_mode),
            "effective_forecast_mode": effective_forecast_mode,
            "artifact_available": not fallback_to_baseline,
            "artifact_run_id": artifact.get("_training_run_id"),
            "artifact_trained_at_utc": _serialize_value(artifact.get("_training_started_at")),
            "message": combined_message,
            "prediction_generated_at_utc": replay_generated_at.isoformat(),
            "rows": [],
            "replay_metrics": None,
        }

    feature_columns = list(artifact.get("feature_columns") or generated_features)
    for column in feature_columns:
        if column not in replay_df.columns:
            replay_df[column] = np.nan

    baseline_final = replay_df["current_target_value"].to_numpy(dtype=float)
    model_predicted_final = baseline_final.copy()
    model = artifact.get("model")
    has_model_candidate = model is not None
    if has_model_candidate:
        predicted_delta = model.predict(replay_df[feature_columns])
        model_predicted_final = baseline_final + predicted_delta
    else:
        predicted_delta = np.zeros_like(baseline_final)

    selected_final = model_predicted_final if selected_strategy == "ml_delta_model" else baseline_final

    actual_final_series = (
        replay_df["final_target_value"].to_numpy(dtype=float)
        if "final_target_value" in replay_df.columns
        else np.full_like(baseline_final, np.nan, dtype=float)
    )
    if "dayahead_price" in replay_df.columns:
        raw_preliminary_series = replay_df["dayahead_price"].to_numpy(dtype=float)
        preliminary_declared_series = np.where(np.isfinite(raw_preliminary_series), raw_preliminary_series, baseline_final)
    else:
        preliminary_declared_series = baseline_final.copy()
    valid_actual_mask = np.isfinite(actual_final_series)

    replay_metrics = None
    if valid_actual_mask.any():
        actual_values = actual_final_series[valid_actual_mask]
        baseline_values = baseline_final[valid_actual_mask]
        selected_values = selected_final[valid_actual_mask]
        preliminary_values = preliminary_declared_series[valid_actual_mask]
        replay_metrics = {
            "rows_with_actuals": int(valid_actual_mask.sum()),
            "preliminary_mae_final": float(mean_absolute_error(actual_values, preliminary_values)),
            "baseline_mae_final": float(mean_absolute_error(actual_values, baseline_values)),
            "selected_mae_final": float(mean_absolute_error(actual_values, selected_values)),
            "model_mae_final": None,
        }
        replay_metrics["selected_beats_baseline"] = bool(
            replay_metrics["selected_mae_final"] < replay_metrics["baseline_mae_final"]
        )
        replay_metrics["mae_improvement_vs_baseline"] = float(
            replay_metrics["baseline_mae_final"] - replay_metrics["selected_mae_final"]
        )
        replay_metrics["selected_beats_preliminary"] = bool(
            replay_metrics["selected_mae_final"] < replay_metrics["preliminary_mae_final"]
        )
        replay_metrics["selected_improvement_vs_preliminary"] = float(
            replay_metrics["preliminary_mae_final"] - replay_metrics["selected_mae_final"]
        )
        if has_model_candidate:
            model_values = model_predicted_final[valid_actual_mask]
            replay_metrics["model_mae_final"] = float(mean_absolute_error(actual_values, model_values))
            replay_metrics["model_beats_preliminary"] = bool(
                replay_metrics["model_mae_final"] < replay_metrics["preliminary_mae_final"]
            )
            replay_metrics["model_improvement_vs_preliminary"] = float(
                replay_metrics["preliminary_mae_final"] - replay_metrics["model_mae_final"]
            )
        else:
            replay_metrics["model_beats_preliminary"] = None
            replay_metrics["model_improvement_vs_preliminary"] = None

    rows: list[dict[str, Any]] = []
    for index, row in replay_df.reset_index(drop=True).iterrows():
        actual_value = actual_final_series[index]
        baseline_value = float(baseline_final[index])
        model_value = float(model_predicted_final[index])
        selected_value = float(selected_final[index])
        payload = {
            "time_slot": row["time_slot"],
            "snapshot_captured_at": row["captured_at"],
            "replay_as_of_utc": as_of_utc,
            "prediction_generated_at": replay_generated_at,
            "target_field": resolved_target,
            "current_target_value": baseline_value,
            "baseline_predicted_final_value": baseline_value,
            "model_predicted_final_value": model_value,
            "selected_predicted_final_value": selected_value,
            "actual_final_value": None if not np.isfinite(actual_value) else float(actual_value),
            "baseline_absolute_error": None if not np.isfinite(actual_value) else float(abs(actual_value - baseline_value)),
            "model_absolute_error": None if not np.isfinite(actual_value) else float(abs(actual_value - model_value)),
            "selected_absolute_error": None if not np.isfinite(actual_value) else float(abs(actual_value - selected_value)),
            "selected_predicted_delta": float(selected_value - baseline_value),
            "hours_to_delivery": _serialize_value(row.get("hours_to_delivery")),
            "revision_number": _serialize_value(row.get("revision_number")),
            "revisions_before_delivery": _serialize_value(row.get("revisions_before_delivery")),
            "dayahead_price": _serialize_value(row.get("dayahead_price")),
        }
        for field in get_table_spec(resolved_table).business_fields:
            payload[field] = _serialize_value(row.get(field))
        rows.append(_serialize_value(payload))

    return {
        "table": resolved_table,
        "target_field": resolved_target,
        "as_of_utc": as_of_utc.isoformat(),
        "selected_strategy": selected_strategy,
        "requested_forecast_mode": _resolve_forecast_mode(forecast_mode),
        "effective_forecast_mode": effective_forecast_mode,
        "artifact_model_name": artifact.get("model_name"),
        "candidate_model_name": artifact.get("candidate_model_name") or artifact.get("_db_candidate_model_name"),
        "training_method": artifact.get("training_method"),
        "model_params": _serialize_value(artifact.get("model_params")),
        "artifact_available": not fallback_to_baseline,
        "artifact_run_id": artifact.get("_training_run_id"),
        "artifact_trained_at_utc": _serialize_value(artifact.get("_training_started_at")),
        "message": combined_message,
        "prediction_generated_at_utc": replay_generated_at.isoformat(),
        "window_start_utc": window_start.isoformat(),
        "window_end_utc": window_end.isoformat(),
        "metrics": _serialize_value(artifact.get("metrics")),
        "replay_metrics": _serialize_value(replay_metrics),
        "dataset_summary": _serialize_value(artifact.get("dataset_summary")),
        "top_correlations": _serialize_value(artifact.get("top_correlations")),
        "feature_importances": _serialize_value(artifact.get("feature_importances")),
        "rows": rows,
    }


def replay_historical_range(
    config: MLConfig,
    *,
    range_start: datetime,
    range_end: datetime,
    step_hours: int,
    table_name: str | None = None,
    target_field: str | None = None,
    lookback_hours: int = 0,
    lookahead_hours: int = 72,
    training_run_id: int | None = None,
    forecast_mode: str | None = None,
) -> dict[str, Any]:
    if use_release_a_mode(config):
        return replay_historical_range_release_a(
            config,
            range_start=range_start,
            range_end=range_end,
            step_hours=step_hours,
            table_name=table_name,
            target_field=target_field,
            lookback_hours=lookback_hours,
            lookahead_hours=lookahead_hours,
            training_run_id=training_run_id,
            forecast_mode=forecast_mode,
        )
    if step_hours <= 0:
        raise ValueError("step_hours must be > 0.")

    start_utc = range_start.astimezone(timezone.utc)
    end_utc = range_end.astimezone(timezone.utc)
    if end_utc < start_utc:
        raise ValueError("range_end must be greater than or equal to range_start.")

    resolved_table = table_name or config.table_name
    resolved_target = resolve_target_field(resolved_table, target_field or config.target_field)
    checkpoints: list[dict[str, Any]] = []
    aggregate_rows = []

    current_point = start_utc
    while current_point <= end_utc:
        replay = predict_historical_slots(
            config=config,
            as_of=current_point,
            table_name=resolved_table,
            target_field=resolved_target,
            lookback_hours=lookback_hours,
            lookahead_hours=lookahead_hours,
            training_run_id=training_run_id,
            forecast_mode=forecast_mode,
        )
        replay_metrics = replay.get("replay_metrics") or {}
        checkpoint = {
            "as_of_utc": replay.get("as_of_utc"),
            "selected_strategy": replay.get("selected_strategy"),
            "requested_forecast_mode": replay.get("requested_forecast_mode"),
            "effective_forecast_mode": replay.get("effective_forecast_mode"),
            "artifact_available": replay.get("artifact_available"),
            "artifact_run_id": replay.get("artifact_run_id"),
            "rows_with_actuals": replay_metrics.get("rows_with_actuals", 0),
            "preliminary_mae_final": replay_metrics.get("preliminary_mae_final"),
            "baseline_mae_final": replay_metrics.get("baseline_mae_final"),
            "selected_mae_final": replay_metrics.get("selected_mae_final"),
            "model_mae_final": replay_metrics.get("model_mae_final"),
            "mae_improvement_vs_baseline": replay_metrics.get("mae_improvement_vs_baseline"),
            "selected_beats_baseline": replay_metrics.get("selected_beats_baseline"),
            "selected_improvement_vs_preliminary": replay_metrics.get("selected_improvement_vs_preliminary"),
            "selected_beats_preliminary": replay_metrics.get("selected_beats_preliminary"),
            "model_improvement_vs_preliminary": replay_metrics.get("model_improvement_vs_preliminary"),
            "model_beats_preliminary": replay_metrics.get("model_beats_preliminary"),
            "message": replay.get("message"),
        }
        checkpoints.append(_serialize_value(checkpoint))

        if replay_metrics and replay_metrics.get("rows_with_actuals"):
            aggregate_rows.append(replay_metrics)

        current_point = current_point + timedelta(hours=step_hours)

    summary = None
    if aggregate_rows:
        preliminary_maes = [row["preliminary_mae_final"] for row in aggregate_rows if row.get("preliminary_mae_final") is not None]
        baseline_maes = [row["baseline_mae_final"] for row in aggregate_rows if row.get("baseline_mae_final") is not None]
        selected_maes = [row["selected_mae_final"] for row in aggregate_rows if row.get("selected_mae_final") is not None]
        model_maes = [row["model_mae_final"] for row in aggregate_rows if row.get("model_mae_final") is not None]
        improvements = [row["mae_improvement_vs_baseline"] for row in aggregate_rows if row.get("mae_improvement_vs_baseline") is not None]
        preliminary_improvements = [
            row["selected_improvement_vs_preliminary"]
            for row in aggregate_rows
            if row.get("selected_improvement_vs_preliminary") is not None
        ]
        summary = {
            "replay_points": len(checkpoints),
            "points_with_actuals": len(aggregate_rows),
            "avg_preliminary_mae_final": float(np.mean(preliminary_maes)) if preliminary_maes else None,
            "avg_baseline_mae_final": float(np.mean(baseline_maes)) if baseline_maes else None,
            "avg_selected_mae_final": float(np.mean(selected_maes)) if selected_maes else None,
            "avg_model_mae_final": float(np.mean(model_maes)) if model_maes else None,
            "avg_mae_improvement_vs_baseline": float(np.mean(improvements)) if improvements else None,
            "selected_beats_baseline_count": int(sum(1 for row in aggregate_rows if row.get("selected_beats_baseline"))),
            "avg_selected_improvement_vs_preliminary": float(np.mean(preliminary_improvements)) if preliminary_improvements else None,
            "selected_beats_preliminary_count": int(sum(1 for row in aggregate_rows if row.get("selected_beats_preliminary"))),
        }

    return {
        "table": resolved_table,
        "target_field": resolved_target,
        "range_start_utc": start_utc.isoformat(),
        "range_end_utc": end_utc.isoformat(),
        "step_hours": step_hours,
        "requested_forecast_mode": _resolve_forecast_mode(forecast_mode),
        "training_run_id": training_run_id,
        "summary": _serialize_value(summary),
        "rows": checkpoints,
    }
