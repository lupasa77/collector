from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
import hashlib
import logging
import math
import pickle
from typing import Any

import numpy as np
import pandas as pd
from psycopg2 import Binary, sql
from psycopg2.extras import Json, RealDictCursor, execute_values
from sklearn.ensemble import GradientBoostingRegressor, RandomForestRegressor
from sklearn.impute import SimpleImputer
from sklearn.inspection import permutation_importance
from sklearn.linear_model import ElasticNet, HuberRegressor, Ridge
from sklearn.metrics import mean_absolute_error, mean_squared_error
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from db import create_connection, release_advisory_lock, try_acquire_advisory_lock
from ml_config import MLConfig

LOGGER = logging.getLogger("ibex-release-a")

ARTIFACT_SCHEMA_VERSION = 4
DATASET_SCHEMA_VERSION = 3
FEATURE_SCHEMA_VERSION = 3
BASELINE_ROUTER_VERSION = 1

CORRECTION_STRATEGY_LABEL = "ml_correction"
BASELINE_ROUTER_STRATEGY_LABEL = "baseline_router"
FALLBACK_STRATEGY_LABEL = "fallback_baseline"


@dataclass(frozen=True)
class MarketSpec:
    history_table: str
    business_fields: list[str]
    default_target_field: str
    granularity_minutes: int
    market_kind: str


@dataclass(frozen=True)
class FeatureSelectionResult:
    feature_columns: list[str]
    protected_core_features: list[str]
    optional_features_selected: list[str]
    report: dict[str, Any]
    permutation_importance_rows: list[dict[str, Any]]


@dataclass(frozen=True)
class DataBundle:
    market_spec: MarketSpec
    history_df: pd.DataFrame
    actuals_df: pd.DataFrame
    coverage_audit: dict[str, Any]
    dataset_scope_summary: dict[str, Any]


METHOD_SPECS: dict[str, dict[str, Any]] = {
    "ridge": {
        "label": "Ridge regression",
        "description": "Conservative linear residual model for production-safe Release A correction.",
        "candidate_model_name": "ridge_residual_correction_v1",
        "active_candidate": True,
        "experimental_only": False,
        "params": {
            "alpha": {"type": "float", "default": 1.0, "min": 0.0001, "max": 1000.0},
        },
    },
    "huber": {
        "label": "Huber regression",
        "description": "Robust linear residual model that softens the impact of outliers.",
        "candidate_model_name": "huber_residual_correction_v1",
        "active_candidate": True,
        "experimental_only": False,
        "params": {
            "alpha": {"type": "float", "default": 0.0001, "min": 0.0, "max": 10.0},
            "epsilon": {"type": "float", "default": 1.35, "min": 1.0, "max": 10.0},
        },
    },
    "elastic_net": {
        "label": "Elastic net",
        "description": "Sparse linear residual model for small-data experiments with strong shrinkage.",
        "candidate_model_name": "elastic_net_residual_correction_v1",
        "active_candidate": True,
        "experimental_only": False,
        "params": {
            "alpha": {"type": "float", "default": 0.001, "min": 0.000001, "max": 10.0},
            "l1_ratio": {"type": "float", "default": 0.2, "min": 0.0, "max": 1.0},
        },
    },
    "gradient_boosting": {
        "label": "Gradient boosting",
        "description": "Experimental tree model. It may train, but Release A does not activate it by default.",
        "candidate_model_name": "gradient_boosting_residual_correction_v1",
        "active_candidate": False,
        "experimental_only": True,
        "params": {
            "n_estimators": {"type": "int", "default": 300, "min": 50, "max": 4000},
            "learning_rate": {"type": "float", "default": 0.03, "min": 0.001, "max": 1.0},
            "max_depth": {"type": "int", "default": 3, "min": 1, "max": 12},
            "subsample": {"type": "float", "default": 0.9, "min": 0.1, "max": 1.0},
            "min_samples_leaf": {"type": "int", "default": 1, "min": 1, "max": 500},
        },
    },
    "random_forest": {
        "label": "Random forest",
        "description": "Experimental tree ensemble for audit-mode comparisons.",
        "candidate_model_name": "random_forest_residual_correction_v1",
        "active_candidate": False,
        "experimental_only": True,
        "params": {
            "n_estimators": {"type": "int", "default": 400, "min": 50, "max": 4000},
            "max_depth": {"type": "int", "default": 10, "min": 2, "max": 64},
            "min_samples_leaf": {"type": "int", "default": 1, "min": 1, "max": 500},
        },
    },
}

MARKET_SPECS: dict[str, MarketSpec] = {
    "ibex_dayahead": MarketSpec(
        history_table="ibex_dayahead_history",
        business_fields=["price"],
        default_target_field="price",
        granularity_minutes=60,
        market_kind="dayahead",
    ),
    "ibex_during": MarketSpec(
        history_table="ibex_during_history",
        business_fields=["average_price", "last_price", "max_price", "min_price", "traded_energy"],
        default_target_field="last_price",
        granularity_minutes=60,
        market_kind="intraday",
    ),
    "ibex_during_15": MarketSpec(
        history_table="ibex_during_15_history",
        business_fields=["average_price", "last_price", "max_price", "min_price", "traded_energy"],
        default_target_field="last_price",
        granularity_minutes=15,
        market_kind="intraday_15",
    ),
}

PROTECTED_CORE_FEATURES = [
    "current_value",
    "horizon_minutes",
    "minutes_since_midnight",
    "sin_time_of_day",
    "cos_time_of_day",
    "day_of_week",
    "sin_day_of_week",
    "cos_day_of_week",
    "state_age_minutes",
    "revision_count",
    "has_multiple_revisions",
    "last_delta",
    "mean_abs_delta",
]

OPTIONAL_FEATURES = [
    "market_granularity_minutes",
    "month",
    "is_weekend",
    "horizon_bucket_code",
    "first_seen_age_minutes",
    "current_minus_first_value",
    "current_minus_previous_value",
    "abs_last_delta",
    "max_abs_delta",
    "revision_delta_std",
    "revision_reversal_count",
    "revision_direction_last",
    "last_completed_actual_price",
    "actual_rolling_mean_24h",
    "actual_rolling_mean_7d",
    "actual_rolling_median_30d",
    "actual_rolling_std_7d",
    "actual_same_time_yesterday",
    "actual_same_time_last_week",
    "actual_same_time_rolling_4w_median",
    "seasonal_baseline_feature",
]

FORBIDDEN_COLUMNS = {
    "actual_final_value",
    "target_delta_current",
    "target_delta_seasonal",
    "target_delta_blend",
    "final_value",
    "label",
    "y",
    "error_current",
    "error_active",
}

HORIZON_BUCKET_CODES = {
    "under_1h": 0.0,
    "1h_to_6h": 1.0,
    "6h_to_24h": 2.0,
    "1d_to_2d": 3.0,
    "over_2d": 4.0,
}


def get_supported_training_methods_release_a() -> dict[str, Any]:
    return _serialize_value(METHOD_SPECS)


def use_release_a_mode(config: MLConfig) -> bool:
    return (config.dataset_mode or "point_in_time").strip().lower() == "point_in_time"


def get_market_spec(table_name: str) -> MarketSpec:
    spec = MARKET_SPECS.get(table_name)
    if spec is None:
        raise ValueError(f"Unsupported ML table: {table_name}")
    return spec


def resolve_target_field_release_a(table_name: str, requested_field: str | None) -> str:
    spec = get_market_spec(table_name)
    target_field = requested_field or spec.default_target_field
    if target_field not in spec.business_fields:
        raise ValueError(
            f"Unsupported target field {target_field!r} for table {table_name}. "
            f"Allowed: {', '.join(spec.business_fields)}"
        )
    return target_field


def _serialize_value(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _serialize_value(inner) for key, inner in value.items()}
    if isinstance(value, list):
        return [_serialize_value(item) for item in value]
    if isinstance(value, tuple):
        return [_serialize_value(item) for item in value]
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, pd.Timestamp):
        return value.tz_convert("UTC").isoformat() if value.tzinfo else value.isoformat()
    if isinstance(value, pd.Timedelta):
        return value.total_seconds()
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


def _safe_mean(values: list[float]) -> float | None:
    finite = [value for value in values if value is not None and math.isfinite(value)]
    if not finite:
        return None
    return float(np.mean(finite))


def _safe_std(values: list[float]) -> float:
    if len(values) <= 1:
        return 0.0
    return float(np.std(values, ddof=0))


def _expected_slots_per_day(spec: MarketSpec) -> int:
    return int((24 * 60) / spec.granularity_minutes)


def _normalize_scope(
    dataset_scope: str | None,
    dataset_days: int | None,
    dataset_start_utc: datetime | None,
    dataset_end_utc: datetime | None,
    max_available_slot: pd.Timestamp | None,
) -> dict[str, Any]:
    resolved_scope = (dataset_scope or "all_history").strip()
    scope_start = pd.Timestamp(dataset_start_utc, tz="UTC") if dataset_start_utc is not None else None
    scope_end = pd.Timestamp(dataset_end_utc, tz="UTC") if dataset_end_utc is not None else None

    if resolved_scope == "last_n_days":
        if dataset_days is None or dataset_days <= 0:
            raise ValueError("dataset_days must be > 0 when dataset_scope='last_n_days'.")
        if max_available_slot is None or pd.isna(max_available_slot):
            return {
                "dataset_scope": resolved_scope,
                "dataset_days": dataset_days,
                "scope_start": None,
                "scope_end": None,
            }
        scope_end = scope_end or max_available_slot
        scope_start = scope_end - pd.Timedelta(days=dataset_days)
    elif resolved_scope == "custom_range":
        if scope_start is None and scope_end is None:
            raise ValueError("dataset_scope='custom_range' requires dataset_start_utc or dataset_end_utc.")
    elif resolved_scope != "all_history":
        raise ValueError(
            f"Unsupported dataset scope {resolved_scope!r}. Allowed: all_history, last_n_days, custom_range"
        )

    if scope_start is not None and scope_end is not None and scope_end < scope_start:
        raise ValueError("dataset_end_utc must be greater than or equal to dataset_start_utc.")

    return {
        "dataset_scope": resolved_scope,
        "dataset_days": dataset_days,
        "scope_start": scope_start,
        "scope_end": scope_end,
    }


def _apply_time_scope(df: pd.DataFrame, scope: dict[str, Any], time_slot_column: str = "time_slot") -> pd.DataFrame:
    if df.empty:
        return df.copy()
    filtered = df.copy()
    scope_start = scope.get("scope_start")
    scope_end = scope.get("scope_end")
    if scope_start is not None:
        filtered = filtered[filtered[time_slot_column] >= scope_start].copy()
    if scope_end is not None:
        filtered = filtered[filtered[time_slot_column] <= scope_end].copy()
    return filtered


def _build_actuals_query(config: MLConfig) -> sql.SQL:
    available_at_sql = (
        sql.SQL("{col} AS actual_available_at").format(col=sql.Identifier(config.actuals_available_at_field))
        if config.actuals_available_at_field
        else sql.SQL("NULL::TIMESTAMPTZ AS actual_available_at")
    )

    where_parts = [sql.SQL("1=1")]
    if config.actuals_market_field and config.actuals_market_value is not None:
        where_parts.append(
            sql.SQL("{field} = {value}").format(
                field=sql.Identifier(config.actuals_market_field),
                value=sql.Literal(config.actuals_market_value),
            )
        )

    return sql.SQL(
        """
        SELECT
            {time_slot_field} AS time_slot,
            {target_field} AS actual_final_value,
            {available_at_sql}
        FROM {actuals_table}
        WHERE {where_clause}
        ORDER BY {time_slot_field} ASC;
        """
    ).format(
        time_slot_field=sql.Identifier(config.actuals_time_slot_field),
        target_field=sql.Identifier(config.actuals_target_field),
        available_at_sql=available_at_sql,
        actuals_table=sql.Identifier(config.actuals_table),
        where_clause=sql.SQL(" AND ").join(where_parts),
    )


def _ensure_actuals_availability_policy(config: MLConfig, spec: MarketSpec) -> None:
    if config.actuals_available_at_field:
        return
    if config.allow_actuals_safe_lag_fallback:
        lag_minutes = _safe_lag_minutes_for_market(config, spec)
        if lag_minutes is not None:
            return
    if config.require_actuals_available_at_for_production:
        raise ValueError(
            "Actuals availability is not configured for production-safe point-in-time features. "
            "Set ML_ACTUALS_AVAILABLE_AT_FIELD or explicitly enable the per-market safe lag fallback."
        )


def _safe_lag_minutes_for_market(config: MLConfig, spec: MarketSpec) -> int | None:
    if spec.market_kind == "dayahead":
        return config.actuals_safe_lag_minutes_dayahead
    if spec.market_kind == "intraday":
        return config.actuals_safe_lag_minutes_intraday
    return config.actuals_safe_lag_minutes_intraday_15


def _prepare_history_frame(df: pd.DataFrame, spec: MarketSpec) -> pd.DataFrame:
    history = df.copy()
    datetime_columns = ["captured_at", "source_created_at", "source_updated_at", "time_slot"]
    for column in datetime_columns:
        if column in history.columns:
            history[column] = pd.to_datetime(history[column], utc=True, errors="coerce")
    numeric_columns = list(spec.business_fields)
    for column in numeric_columns:
        if column in history.columns:
            history[column] = _to_float_series(history[column])
    history = history.sort_values(["time_slot", "captured_at", "id"], ascending=[True, True, True]).reset_index(drop=True)
    history["delivery_day"] = history["time_slot"].dt.date
    history["minutes_since_midnight"] = history["time_slot"].dt.hour * 60 + history["time_slot"].dt.minute
    return history


def _prepare_actuals_frame(df: pd.DataFrame, config: MLConfig, spec: MarketSpec) -> pd.DataFrame:
    actuals = df.copy()
    if actuals.empty:
        actuals["time_slot"] = pd.to_datetime([], utc=True)
        actuals["actual_final_value"] = pd.Series(dtype=float)
        actuals["actual_available_at"] = pd.to_datetime([], utc=True)
        actuals["availability_time"] = pd.to_datetime([], utc=True)
        actuals["delivery_day"] = pd.Series(dtype="object")
        actuals["minutes_since_midnight"] = pd.Series(dtype=float)
        actuals["day_of_week"] = pd.Series(dtype=float)
        return actuals

    actuals["time_slot"] = pd.to_datetime(actuals["time_slot"], utc=True, errors="coerce")
    actuals["actual_final_value"] = _to_float_series(actuals["actual_final_value"])
    if "actual_available_at" in actuals.columns:
        actuals["actual_available_at"] = pd.to_datetime(actuals["actual_available_at"], utc=True, errors="coerce")
    else:
        actuals["actual_available_at"] = pd.NaT

    lag_minutes = _safe_lag_minutes_for_market(config, spec)
    if config.actuals_available_at_field:
        actuals["availability_time"] = actuals["actual_available_at"]
    elif lag_minutes is not None:
        actuals["availability_time"] = actuals["time_slot"] + pd.to_timedelta(lag_minutes, unit="m")
    else:
        actuals["availability_time"] = pd.NaT

    actuals = actuals.sort_values(["time_slot"], ascending=[True]).drop_duplicates(subset=["time_slot"], keep="last")
    actuals["delivery_day"] = actuals["time_slot"].dt.date
    actuals["minutes_since_midnight"] = actuals["time_slot"].dt.hour * 60 + actuals["time_slot"].dt.minute
    actuals["day_of_week"] = actuals["time_slot"].dt.dayofweek.astype(float)
    return actuals.reset_index(drop=True)


def _load_data_bundle(
    config: MLConfig,
    *,
    table_name: str,
    target_field: str,
    dataset_scope: str | None,
    dataset_days: int | None,
    dataset_start_utc: datetime | None,
    dataset_end_utc: datetime | None,
) -> DataBundle:
    spec = get_market_spec(table_name)
    _ensure_actuals_availability_policy(config, spec)

    history_query = sql.SQL(
        """
        SELECT
            id,
            captured_at,
            source_created_at,
            source_updated_at,
            time_slot,
            {business_columns}
        FROM {history_table}
        ORDER BY time_slot ASC, captured_at ASC, id ASC;
        """
    ).format(
        business_columns=sql.SQL(", ").join(sql.Identifier(column) for column in spec.business_fields),
        history_table=sql.Identifier(spec.history_table),
    )

    with create_connection(config.base_config) as conn:
        history_full = _prepare_history_frame(_fetch_dataframe(conn, history_query), spec)
        actuals_full = _prepare_actuals_frame(_fetch_dataframe(conn, _build_actuals_query(config)), config, spec)

    max_available_slot = history_full["time_slot"].max() if not history_full.empty else None
    scope = _normalize_scope(dataset_scope, dataset_days, dataset_start_utc, dataset_end_utc, max_available_slot)
    history_filtered = _apply_time_scope(history_full, scope)
    actuals_filtered = _apply_time_scope(actuals_full, scope)

    coverage_audit = _build_coverage_audit(
        spec=spec,
        history_df=history_filtered,
        actuals_df=actuals_filtered,
        history_table=spec.history_table,
        actuals_table=config.actuals_table,
        target_field=target_field,
    )
    scope_summary = {
        "dataset_scope": scope["dataset_scope"],
        "dataset_days": scope["dataset_days"],
        "requested_start_utc": _serialize_value(dataset_start_utc),
        "requested_end_utc": _serialize_value(dataset_end_utc),
        "filtered_window_start_utc": _serialize_value(history_filtered["time_slot"].min()) if not history_filtered.empty else None,
        "filtered_window_end_utc": _serialize_value(history_filtered["time_slot"].max()) if not history_filtered.empty else None,
    }
    return DataBundle(
        market_spec=spec,
        history_df=history_filtered,
        actuals_df=actuals_filtered,
        coverage_audit=coverage_audit,
        dataset_scope_summary=scope_summary,
    )


def _build_coverage_audit(
    *,
    spec: MarketSpec,
    history_df: pd.DataFrame,
    actuals_df: pd.DataFrame,
    history_table: str,
    actuals_table: str,
    target_field: str,
) -> dict[str, Any]:
    expected_slots_per_day = _expected_slots_per_day(spec)
    history_unique_slots = int(history_df["time_slot"].nunique()) if not history_df.empty else 0
    actuals_unique_slots = int(actuals_df["time_slot"].nunique()) if not actuals_df.empty else 0

    history_slots = set(history_df["time_slot"].dropna().tolist()) if not history_df.empty else set()
    actual_slots = set(actuals_df["time_slot"].dropna().tolist()) if not actuals_df.empty else set()
    intersection_slots = history_slots.intersection(actual_slots)
    intersection_unique_slots = len(intersection_slots)

    rows_by_day: list[dict[str, Any]] = []
    completed_delivery_days_equivalent = (
        intersection_unique_slots / expected_slots_per_day if expected_slots_per_day > 0 else 0.0
    )

    if intersection_slots:
        intersection_df = pd.DataFrame({"time_slot": list(intersection_slots)})
        intersection_df["time_slot"] = pd.to_datetime(intersection_df["time_slot"], utc=True, errors="coerce")
        intersection_df["delivery_day"] = intersection_df["time_slot"].dt.date
        slots_per_day = intersection_df.groupby("delivery_day", dropna=True).agg(slots=("time_slot", "nunique")).reset_index()
        history_rows_by_day = (
            history_df.groupby("delivery_day", dropna=True)
            .agg(rows=("time_slot", "size"), unique_slots=("time_slot", "nunique"))
            .reset_index()
        )
        merged = slots_per_day.merge(history_rows_by_day, on="delivery_day", how="left")
        for row in merged.itertuples(index=False):
            actual_slots_per_day = int(row.slots)
            missing_slots = max(expected_slots_per_day - actual_slots_per_day, 0)
            coverage_ratio = (
                float(actual_slots_per_day / expected_slots_per_day) if expected_slots_per_day > 0 else None
            )
            rows_by_day.append(
                {
                    "delivery_day": _serialize_value(row.delivery_day),
                    "rows": int(row.rows) if not pd.isna(row.rows) else 0,
                    "slots": int(row.unique_slots) if not pd.isna(row.unique_slots) else actual_slots_per_day,
                    "actual_slots_per_day": actual_slots_per_day,
                    "missing_slots_per_day": missing_slots,
                    "coverage_ratio_per_day": coverage_ratio,
                }
            )

    history_rows_per_slot = (
        history_df.groupby("time_slot", dropna=True).size().astype(float).tolist() if not history_df.empty else []
    )
    return {
        "history_table": history_table,
        "actuals_table": actuals_table,
        "target_field": target_field,
        "history_min_time_slot": _serialize_value(history_df["time_slot"].min()) if not history_df.empty else None,
        "history_max_time_slot": _serialize_value(history_df["time_slot"].max()) if not history_df.empty else None,
        "actuals_min_time_slot": _serialize_value(actuals_df["time_slot"].min()) if not actuals_df.empty else None,
        "actuals_max_time_slot": _serialize_value(actuals_df["time_slot"].max()) if not actuals_df.empty else None,
        "history_rows": int(len(history_df)),
        "history_unique_slots": history_unique_slots,
        "actuals_rows": int(len(actuals_df)),
        "actuals_unique_slots": actuals_unique_slots,
        "intersection_unique_slots": intersection_unique_slots,
        "delivery_days_count": int(len({row["delivery_day"] for row in rows_by_day})),
        "completed_delivery_days": int(math.floor(completed_delivery_days_equivalent)),
        "completed_delivery_day_equivalent": float(completed_delivery_days_equivalent),
        "average_history_rows_per_slot": _safe_mean(history_rows_per_slot),
        "median_history_rows_per_slot": float(np.median(history_rows_per_slot)) if history_rows_per_slot else None,
        "p90_history_rows_per_slot": float(np.percentile(history_rows_per_slot, 90)) if history_rows_per_slot else None,
        "expected_slots_per_day": expected_slots_per_day,
        "rows_by_delivery_day": _serialize_value(rows_by_day),
        "slots_by_delivery_day": _serialize_value(
            [{"delivery_day": row["delivery_day"], "slots": row["slots"]} for row in rows_by_day]
        ),
        "missing_slots_by_delivery_day": _serialize_value(
            [{"delivery_day": row["delivery_day"], "missing_slots": row["missing_slots_per_day"]} for row in rows_by_day]
        ),
        "coverage_ratio_by_delivery_day": _serialize_value(
            [{"delivery_day": row["delivery_day"], "coverage_ratio": row["coverage_ratio_per_day"]} for row in rows_by_day]
        ),
    }


def _coerce_model_param(method_key: str, param_name: str, raw_value: Any, definition: dict[str, Any]) -> int | float:
    if raw_value is None or raw_value == "":
        raw_value = definition["default"]
    try:
        if definition["type"] == "int":
            value = int(raw_value)
        else:
            value = float(raw_value)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"Parameter {param_name!r} for method {method_key!r} has invalid value {raw_value!r}."
        ) from exc
    if "min" in definition and value < definition["min"]:
        raise ValueError(f"Parameter {param_name!r} for method {method_key!r} must be >= {definition['min']}.")
    if "max" in definition and value > definition["max"]:
        raise ValueError(f"Parameter {param_name!r} for method {method_key!r} must be <= {definition['max']}.")
    return value


def sanitize_model_params_release_a(method_key: str, raw_params: dict[str, Any] | None) -> dict[str, Any]:
    normalized = (method_key or "ridge").strip()
    if normalized not in METHOD_SPECS:
        raise ValueError(f"Unsupported training method {normalized!r}. Allowed: {', '.join(sorted(METHOD_SPECS))}")
    payload = raw_params or {}
    definitions = METHOD_SPECS[normalized]["params"]
    unknown = sorted(set(payload).difference(definitions))
    if unknown:
        raise ValueError(f"Unsupported parameters for method {normalized!r}: {', '.join(unknown)}")
    return {
        param_name: _coerce_model_param(normalized, param_name, payload.get(param_name), definition)
        for param_name, definition in definitions.items()
    }


def _build_estimator(method_key: str, resolved_params: dict[str, Any]) -> Pipeline:
    if method_key == "ridge":
        return Pipeline(
            [
                ("imputer", SimpleImputer(strategy="median")),
                ("scaler", StandardScaler()),
                ("model", Ridge(alpha=float(resolved_params["alpha"]))),
            ]
        )
    if method_key == "huber":
        return Pipeline(
            [
                ("imputer", SimpleImputer(strategy="median")),
                ("scaler", StandardScaler()),
                (
                    "model",
                    HuberRegressor(
                        alpha=float(resolved_params["alpha"]),
                        epsilon=float(resolved_params["epsilon"]),
                    ),
                ),
            ]
        )
    if method_key == "elastic_net":
        return Pipeline(
            [
                ("imputer", SimpleImputer(strategy="median")),
                ("scaler", StandardScaler()),
                (
                    "model",
                    ElasticNet(
                        alpha=float(resolved_params["alpha"]),
                        l1_ratio=float(resolved_params["l1_ratio"]),
                        random_state=42,
                        max_iter=10000,
                    ),
                ),
            ]
        )
    if method_key == "gradient_boosting":
        return Pipeline(
            [
                ("imputer", SimpleImputer(strategy="median")),
                (
                    "model",
                    GradientBoostingRegressor(
                        random_state=42,
                        n_estimators=int(resolved_params["n_estimators"]),
                        learning_rate=float(resolved_params["learning_rate"]),
                        max_depth=int(resolved_params["max_depth"]),
                        subsample=float(resolved_params["subsample"]),
                        min_samples_leaf=int(resolved_params["min_samples_leaf"]),
                    ),
                ),
            ]
        )
    if method_key == "random_forest":
        return Pipeline(
            [
                ("imputer", SimpleImputer(strategy="median")),
                (
                    "model",
                    RandomForestRegressor(
                        random_state=42,
                        n_estimators=int(resolved_params["n_estimators"]),
                        max_depth=int(resolved_params["max_depth"]),
                        min_samples_leaf=int(resolved_params["min_samples_leaf"]),
                        n_jobs=1,
                    ),
                ),
            ]
        )
    raise ValueError(f"Unsupported training method {method_key!r}.")


def _fit_model(
    model: Pipeline,
    X: pd.DataFrame,
    y: pd.Series,
    sample_weight: np.ndarray | None = None,
) -> Pipeline:
    if sample_weight is None:
        model.fit(X, y)
        return model
    try:
        model.fit(X, y, model__sample_weight=sample_weight)
    except TypeError:
        model.fit(X, y)
    return model


def _horizon_bucket(horizon_minutes: int) -> str:
    if horizon_minutes < 60:
        return "under_1h"
    if horizon_minutes < 360:
        return "1h_to_6h"
    if horizon_minutes < 1440:
        return "6h_to_24h"
    if horizon_minutes <= 2880:
        return "1d_to_2d"
    return "over_2d"


def _build_history_slot_groups(history_df: pd.DataFrame) -> dict[pd.Timestamp, pd.DataFrame]:
    groups: dict[pd.Timestamp, pd.DataFrame] = {}
    if history_df.empty:
        return groups
    for slot, group in history_df.groupby("time_slot", dropna=True, sort=False):
        groups[pd.Timestamp(slot)] = group.sort_values(["captured_at", "id"], ascending=[True, True]).reset_index(drop=True)
    return groups


def _build_actual_lookup(actuals_df: pd.DataFrame) -> dict[pd.Timestamp, dict[str, Any]]:
    lookup: dict[pd.Timestamp, dict[str, Any]] = {}
    if actuals_df.empty:
        return lookup
    for row in actuals_df.itertuples(index=False):
        lookup[pd.Timestamp(row.time_slot)] = {
            "actual_final_value": None if pd.isna(row.actual_final_value) else float(row.actual_final_value),
            "actual_available_at": row.actual_available_at,
            "availability_time": row.availability_time,
        }
    return lookup


def _filter_available_actuals(actuals_df: pd.DataFrame, as_of_utc: pd.Timestamp) -> pd.DataFrame:
    if actuals_df.empty:
        return actuals_df.copy()
    if "availability_time" not in actuals_df.columns:
        return actuals_df.iloc[0:0].copy()
    return actuals_df[actuals_df["availability_time"] <= as_of_utc].copy()


def compute_revision_features(slot_history: pd.DataFrame, target_field: str) -> dict[str, Any]:
    if slot_history.empty:
        return {}

    values = _to_float_series(slot_history[target_field]).tolist()
    first_value = values[0] if values else None
    current_value = values[-1] if values else None
    previous_value = values[-2] if len(values) > 1 else current_value
    deltas = []
    for index in range(1, len(values)):
        if values[index] is None or values[index - 1] is None:
            continue
        if math.isnan(values[index]) or math.isnan(values[index - 1]):
            continue
        deltas.append(float(values[index] - values[index - 1]))

    reversal_count = 0
    last_sign = 0
    for delta in deltas:
        sign = 1 if delta > 0 else -1 if delta < 0 else 0
        if sign != 0 and last_sign != 0 and sign != last_sign:
            reversal_count += 1
        if sign != 0:
            last_sign = sign

    captured_at = pd.to_datetime(slot_history["captured_at"], utc=True, errors="coerce")
    ages_from_first = (captured_at.iloc[-1] - captured_at.iloc[0]).total_seconds() / 60.0 if len(captured_at) > 1 else 0.0
    return {
        "revision_count": int(len(slot_history)),
        "has_multiple_revisions": bool(len(slot_history) > 1),
        "first_seen_age_minutes": float(
            (slot_history["time_slot"].iloc[-1] - captured_at.iloc[0]).total_seconds() / 60.0
        )
        if len(captured_at) > 0 and pd.notna(captured_at.iloc[0])
        else None,
        "state_age_minutes": float(
            (slot_history["time_slot"].iloc[-1] - captured_at.iloc[-1]).total_seconds() / 60.0
        )
        if len(captured_at) > 0 and pd.notna(captured_at.iloc[-1])
        else None,
        "current_minus_first_value": float(current_value - first_value) if first_value is not None and current_value is not None else 0.0,
        "current_minus_previous_value": float(current_value - previous_value) if previous_value is not None and current_value is not None else 0.0,
        "last_delta": float(deltas[-1]) if deltas else 0.0,
        "abs_last_delta": float(abs(deltas[-1])) if deltas else 0.0,
        "mean_abs_delta": float(np.mean(np.abs(deltas))) if deltas else 0.0,
        "max_abs_delta": float(np.max(np.abs(deltas))) if deltas else 0.0,
        "revision_delta_std": float(np.std(deltas, ddof=0)) if len(deltas) > 1 else 0.0,
        "revision_reversal_count": int(reversal_count),
        "revision_direction_last": float(1 if deltas and deltas[-1] > 0 else -1 if deltas and deltas[-1] < 0 else 0),
        "revision_window_age_minutes": float(ages_from_first),
    }


def compute_seasonal_baseline(
    actuals_available_df: pd.DataFrame,
    *,
    time_slot: pd.Timestamp,
    config: MLConfig,
) -> tuple[float | None, dict[str, Any]]:
    if actuals_available_df.empty:
        return None, {"seasonal_level": "missing"}

    prior = actuals_available_df[actuals_available_df["time_slot"] < time_slot].copy()
    if prior.empty:
        return None, {"seasonal_level": "missing"}

    minutes_since_midnight = int(time_slot.hour * 60 + time_slot.minute)
    day_of_week = float(time_slot.dayofweek)
    windows = [
        (
            "same_time_weekday_8w",
            prior[
                (prior["minutes_since_midnight"] == minutes_since_midnight)
                & (prior["day_of_week"] == day_of_week)
                & (prior["time_slot"] >= time_slot - pd.Timedelta(weeks=8))
            ],
            config.seasonal_same_time_weekday_min_samples,
        ),
        (
            "same_time_30d",
            prior[
                (prior["minutes_since_midnight"] == minutes_since_midnight)
                & (prior["time_slot"] >= time_slot - pd.Timedelta(days=30))
            ],
            config.seasonal_same_time_30d_min_samples,
        ),
        (
            "rolling_7d",
            prior[prior["time_slot"] >= time_slot - pd.Timedelta(days=7)],
            config.seasonal_rolling_7d_min_samples,
        ),
        (
            "rolling_30d",
            prior[prior["time_slot"] >= time_slot - pd.Timedelta(days=30)],
            config.seasonal_rolling_30d_min_samples,
        ),
    ]
    for level_name, frame, minimum_samples in windows:
        values = frame["actual_final_value"].dropna().astype(float)
        if len(values) >= minimum_samples:
            return float(np.median(values)), {
                "seasonal_level": level_name,
                "seasonal_samples": int(len(values)),
            }
    return None, {"seasonal_level": "missing"}


def compute_actual_lag_features(
    actuals_available_df: pd.DataFrame,
    *,
    time_slot: pd.Timestamp,
    as_of_utc: pd.Timestamp,
    config: MLConfig,
) -> dict[str, Any]:
    features = {
        "last_completed_actual_price": None,
        "actual_rolling_mean_24h": None,
        "actual_rolling_mean_7d": None,
        "actual_rolling_median_30d": None,
        "actual_rolling_std_7d": None,
        "actual_same_time_yesterday": None,
        "actual_same_time_last_week": None,
        "actual_same_time_rolling_4w_median": None,
    }
    if actuals_available_df.empty:
        return features

    prior = actuals_available_df[actuals_available_df["time_slot"] < min(time_slot, as_of_utc)].copy()
    if prior.empty:
        return features

    last_row = prior.sort_values("time_slot", ascending=True).tail(1)
    if not last_row.empty:
        features["last_completed_actual_price"] = float(last_row.iloc[0]["actual_final_value"])

    def _window(window: pd.Timedelta) -> pd.Series:
        return prior[prior["time_slot"] >= as_of_utc - window]["actual_final_value"].dropna().astype(float)

    values_24h = _window(pd.Timedelta(hours=24))
    if len(values_24h) >= config.actual_rolling_24h_min_samples:
        features["actual_rolling_mean_24h"] = float(values_24h.mean())

    values_7d = _window(pd.Timedelta(days=7))
    if len(values_7d) >= config.actual_rolling_7d_min_samples:
        features["actual_rolling_mean_7d"] = float(values_7d.mean())
        features["actual_rolling_std_7d"] = float(values_7d.std(ddof=0))

    values_30d = _window(pd.Timedelta(days=30))
    if len(values_30d) >= config.actual_rolling_30d_min_samples:
        features["actual_rolling_median_30d"] = float(values_30d.median())

    minutes_since_midnight = int(time_slot.hour * 60 + time_slot.minute)
    same_time_prior = prior[prior["minutes_since_midnight"] == minutes_since_midnight].copy()

    yesterday_slot = time_slot - pd.Timedelta(days=1)
    yesterday_rows = same_time_prior[same_time_prior["time_slot"] == yesterday_slot]
    if not yesterday_rows.empty:
        features["actual_same_time_yesterday"] = float(yesterday_rows.iloc[-1]["actual_final_value"])

    last_week_slot = time_slot - pd.Timedelta(days=7)
    last_week_rows = same_time_prior[same_time_prior["time_slot"] == last_week_slot]
    if not last_week_rows.empty:
        features["actual_same_time_last_week"] = float(last_week_rows.iloc[-1]["actual_final_value"])

    rolling_4w = same_time_prior[same_time_prior["time_slot"] >= time_slot - pd.Timedelta(weeks=4)]
    if len(rolling_4w) >= 1:
        features["actual_same_time_rolling_4w_median"] = float(rolling_4w["actual_final_value"].median())
    return features


def build_feature_row(
    *,
    slot_history: pd.DataFrame,
    all_actuals_df: pd.DataFrame,
    actual_lookup: dict[pd.Timestamp, dict[str, Any]],
    target_field: str,
    spec: MarketSpec,
    horizon_minutes: int,
    as_of_utc: pd.Timestamp,
    time_slot: pd.Timestamp,
    config: MLConfig,
    include_label: bool,
) -> dict[str, Any] | None:
    visible_history = slot_history[slot_history["captured_at"] <= as_of_utc].copy()
    if visible_history.empty:
        return None

    current_state = visible_history.iloc[-1]
    current_value = current_state.get(target_field)
    if current_value is None or (isinstance(current_value, float) and not math.isfinite(current_value)):
        return None
    current_value = float(current_value)

    actual_row = actual_lookup.get(time_slot)
    actual_final_value = None if actual_row is None else actual_row.get("actual_final_value")
    actual_available_at = None if actual_row is None else actual_row.get("actual_available_at")

    available_actuals = _filter_available_actuals(all_actuals_df, as_of_utc)
    seasonal_prediction, seasonal_meta = compute_seasonal_baseline(
        available_actuals,
        time_slot=time_slot,
        config=config,
    )
    lag_features = compute_actual_lag_features(
        available_actuals,
        time_slot=time_slot,
        as_of_utc=as_of_utc,
        config=config,
    )
    revision_features = compute_revision_features(visible_history, target_field)

    minutes_since_midnight = float(time_slot.hour * 60 + time_slot.minute)
    day_of_week = float(time_slot.dayofweek)
    month = float(time_slot.month)
    is_weekend = bool(day_of_week >= 5)
    horizon_bucket = _horizon_bucket(int(horizon_minutes))
    horizon_bucket_code = HORIZON_BUCKET_CODES[horizon_bucket]
    radians_day = (minutes_since_midnight / (24.0 * 60.0)) * 2.0 * math.pi
    radians_week = (day_of_week / 7.0) * 2.0 * math.pi

    features = {
        "current_value": current_value,
        "horizon_minutes": float(horizon_minutes),
        "minutes_since_midnight": minutes_since_midnight,
        "sin_time_of_day": float(math.sin(radians_day)),
        "cos_time_of_day": float(math.cos(radians_day)),
        "day_of_week": day_of_week,
        "sin_day_of_week": float(math.sin(radians_week)),
        "cos_day_of_week": float(math.cos(radians_week)),
        "state_age_minutes": revision_features.get("state_age_minutes"),
        "revision_count": float(revision_features.get("revision_count", 1)),
        "has_multiple_revisions": float(1.0 if revision_features.get("has_multiple_revisions") else 0.0),
        "last_delta": float(revision_features.get("last_delta", 0.0)),
        "mean_abs_delta": float(revision_features.get("mean_abs_delta", 0.0)),
        "market_granularity_minutes": float(spec.granularity_minutes),
        "month": month,
        "is_weekend": float(1.0 if is_weekend else 0.0),
        "horizon_bucket_code": float(horizon_bucket_code),
        "first_seen_age_minutes": revision_features.get("first_seen_age_minutes"),
        "current_minus_first_value": float(revision_features.get("current_minus_first_value", 0.0)),
        "current_minus_previous_value": float(revision_features.get("current_minus_previous_value", 0.0)),
        "abs_last_delta": float(revision_features.get("abs_last_delta", 0.0)),
        "max_abs_delta": float(revision_features.get("max_abs_delta", 0.0)),
        "revision_delta_std": float(revision_features.get("revision_delta_std", 0.0)),
        "revision_reversal_count": float(revision_features.get("revision_reversal_count", 0.0)),
        "revision_direction_last": float(revision_features.get("revision_direction_last", 0.0)),
        "last_completed_actual_price": lag_features.get("last_completed_actual_price"),
        "actual_rolling_mean_24h": lag_features.get("actual_rolling_mean_24h"),
        "actual_rolling_mean_7d": lag_features.get("actual_rolling_mean_7d"),
        "actual_rolling_median_30d": lag_features.get("actual_rolling_median_30d"),
        "actual_rolling_std_7d": lag_features.get("actual_rolling_std_7d"),
        "actual_same_time_yesterday": lag_features.get("actual_same_time_yesterday"),
        "actual_same_time_last_week": lag_features.get("actual_same_time_last_week"),
        "actual_same_time_rolling_4w_median": lag_features.get("actual_same_time_rolling_4w_median"),
        "seasonal_baseline_feature": seasonal_prediction if config.use_seasonal_as_feature else None,
    }

    row: dict[str, Any] = {
        "as_of_utc": as_of_utc,
        "time_slot": time_slot,
        "delivery_day": time_slot.date(),
        "horizon_minutes": int(horizon_minutes),
        "horizon_bucket": horizon_bucket,
        "current_value": current_value,
        "current_value_field": target_field,
        "seasonal_baseline_prediction": seasonal_prediction,
        "blend_baseline_prediction": None,
        "baseline_current_prediction": current_value,
        "actual_final_value": actual_final_value if include_label else None,
        "target_delta_current": (float(actual_final_value - current_value) if include_label and actual_final_value is not None else None),
        "sample_weight": None,
        "actual_available_at": actual_available_at,
        "seasonal_level": seasonal_meta.get("seasonal_level"),
        "seasonal_samples": seasonal_meta.get("seasonal_samples"),
    }
    row.update(features)
    return row


def build_point_in_time_dataset(
    bundle: DataBundle,
    *,
    target_field: str,
    config: MLConfig,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    spec = bundle.market_spec
    history_by_slot = _build_history_slot_groups(bundle.history_df)
    actual_lookup = _build_actual_lookup(bundle.actuals_df)
    slot_candidates = sorted(set(history_by_slot).intersection(actual_lookup))
    rows: list[dict[str, Any]] = []
    candidate_cutoffs = 0
    cutoffs_with_history_state = 0
    cutoffs_with_actual_label = 0

    for time_slot in slot_candidates:
        for horizon_minutes in sorted(set(config.forecast_horizons_minutes), reverse=True):
            candidate_cutoffs += 1
            as_of_utc = pd.Timestamp(time_slot) - pd.Timedelta(minutes=int(horizon_minutes))
            row = build_feature_row(
                slot_history=history_by_slot[time_slot],
                all_actuals_df=bundle.actuals_df,
                actual_lookup=actual_lookup,
                target_field=target_field,
                spec=spec,
                horizon_minutes=int(horizon_minutes),
                as_of_utc=as_of_utc,
                time_slot=pd.Timestamp(time_slot),
                config=config,
                include_label=True,
            )
            if row is None:
                continue
            cutoffs_with_history_state += 1
            if row.get("actual_final_value") is not None:
                cutoffs_with_actual_label += 1
            rows.append(row)

    dataset = pd.DataFrame(rows)
    if dataset.empty:
        dataset = pd.DataFrame(
            columns=[
                "as_of_utc",
                "time_slot",
                "delivery_day",
                "horizon_minutes",
                "horizon_bucket",
                "current_value",
                "current_value_field",
                "actual_final_value",
                "target_delta_current",
                "seasonal_baseline_prediction",
                "blend_baseline_prediction",
                "baseline_current_prediction",
                "sample_weight",
                *PROTECTED_CORE_FEATURES,
                *OPTIONAL_FEATURES,
            ]
        )
    else:
        dataset["time_slot"] = pd.to_datetime(dataset["time_slot"], utc=True, errors="coerce")
        dataset["as_of_utc"] = pd.to_datetime(dataset["as_of_utc"], utc=True, errors="coerce")
        dataset["delivery_day"] = pd.to_datetime(dataset["delivery_day"], errors="coerce").dt.date
        dataset = dataset.sort_values(["time_slot", "horizon_minutes"], ascending=[True, False]).reset_index(drop=True)
        dataset["sample_weight"] = 1.0 / dataset.groupby("time_slot", dropna=True)["time_slot"].transform("size").astype(float)
    return dataset, {
        "candidate_cutoffs": candidate_cutoffs,
        "cutoffs_with_history_state": cutoffs_with_history_state,
        "cutoffs_with_actual_label": cutoffs_with_actual_label,
    }


def compute_sample_weights_for_fold(fold_df: pd.DataFrame) -> pd.Series:
    if fold_df.empty:
        return pd.Series(dtype=float)
    counts = fold_df.groupby("time_slot", dropna=True)["time_slot"].transform("size").astype(float)
    return 1.0 / counts


def build_walk_forward_folds(
    dataset: pd.DataFrame,
    *,
    min_train_delivery_days: int,
    min_holdout_delivery_days: int,
) -> list[dict[str, Any]]:
    if dataset.empty:
        return []

    unique_days = sorted(day for day in dataset["delivery_day"].dropna().unique())
    if len(unique_days) < min_train_delivery_days + min_holdout_delivery_days:
        return []

    folds: list[dict[str, Any]] = []
    for validation_day in unique_days[min_train_delivery_days:]:
        train_days = [day for day in unique_days if day < validation_day]
        if len(train_days) < min_train_delivery_days:
            continue
        train_df = dataset[dataset["delivery_day"].isin(train_days)].copy()
        validation_df = dataset[dataset["delivery_day"] == validation_day].copy()
        if train_df.empty or validation_df.empty:
            continue
        folds.append(
            {
                "validation_day": validation_day,
                "train_df": train_df,
                "validation_df": validation_df,
            }
        )
    return folds


def _train_tuning_split(train_df: pd.DataFrame, min_validation_delivery_days: int) -> tuple[pd.DataFrame, pd.DataFrame]:
    unique_days = sorted(day for day in train_df["delivery_day"].dropna().unique())
    if len(unique_days) <= min_validation_delivery_days:
        return train_df.copy(), train_df.copy()
    validation_days = unique_days[-min_validation_delivery_days:]
    inner_train_days = unique_days[:-min_validation_delivery_days]
    inner_train = train_df[train_df["delivery_day"].isin(inner_train_days)].copy()
    inner_validation = train_df[train_df["delivery_day"].isin(validation_days)].copy()
    if inner_train.empty or inner_validation.empty:
        return train_df.copy(), train_df.copy()
    return inner_train, inner_validation


def optimize_blend_weight(
    df: pd.DataFrame,
    *,
    current_column: str = "baseline_current_prediction",
    seasonal_column: str = "seasonal_baseline_prediction",
    actual_column: str = "actual_final_value",
) -> float | None:
    usable = df[[current_column, seasonal_column, actual_column]].dropna().copy()
    if usable.empty:
        return None

    current = usable[current_column].to_numpy(dtype=float)
    seasonal = usable[seasonal_column].to_numpy(dtype=float)
    actual = usable[actual_column].to_numpy(dtype=float)

    def objective(weight: float) -> float:
        prediction = weight * current + (1.0 - weight) * seasonal
        return float(np.mean(np.abs(actual - prediction)))

    left = 0.0
    right = 1.0
    golden = (math.sqrt(5.0) - 1.0) / 2.0
    c = right - golden * (right - left)
    d = left + golden * (right - left)
    fc = objective(c)
    fd = objective(d)
    for _ in range(60):
        if fc <= fd:
            right = d
            d = c
            fd = fc
            c = right - golden * (right - left)
            fc = objective(c)
        else:
            left = c
            c = d
            fc = fd
            d = left + golden * (right - left)
            fd = objective(d)
    best_weight = (left + right) / 2.0
    return float(min(1.0, max(0.0, best_weight)))


def apply_blend_prediction(
    df: pd.DataFrame,
    *,
    blend_weight: float | None,
    current_column: str = "baseline_current_prediction",
    seasonal_column: str = "seasonal_baseline_prediction",
) -> pd.Series:
    current = df[current_column].astype(float)
    seasonal = pd.to_numeric(df[seasonal_column], errors="coerce")
    if blend_weight is None:
        return current.copy()
    blended = blend_weight * current + (1.0 - blend_weight) * seasonal
    return blended.fillna(current)


def _weighted_mae(frame: pd.DataFrame, prediction_column: str) -> float | None:
    usable = frame.dropna(subset=["actual_final_value", prediction_column]).copy()
    if usable.empty:
        return None
    if "sample_weight" in usable.columns and usable["sample_weight"].notna().any():
        error = np.abs(usable["actual_final_value"].astype(float) - usable[prediction_column].astype(float))
        weights = usable["sample_weight"].astype(float)
        return float(np.average(error, weights=weights))
    return float(mean_absolute_error(usable["actual_final_value"], usable[prediction_column]))


def _weighted_rmse(frame: pd.DataFrame, prediction_column: str) -> float | None:
    usable = frame.dropna(subset=["actual_final_value", prediction_column]).copy()
    if usable.empty:
        return None
    actual = usable["actual_final_value"].astype(float).to_numpy()
    predicted = usable[prediction_column].astype(float).to_numpy()
    return _metric_rmse(actual, predicted)


def _bias(frame: pd.DataFrame, prediction_column: str) -> float | None:
    usable = frame.dropna(subset=["actual_final_value", prediction_column]).copy()
    if usable.empty:
        return None
    return float(np.mean(usable[prediction_column].astype(float) - usable["actual_final_value"].astype(float)))


def _median_abs_error(frame: pd.DataFrame, prediction_column: str) -> float | None:
    usable = frame.dropna(subset=["actual_final_value", prediction_column]).copy()
    if usable.empty:
        return None
    return float(np.median(np.abs(usable[prediction_column].astype(float) - usable["actual_final_value"].astype(float))))


def _summarize_metrics(frame: pd.DataFrame, prediction_column: str) -> dict[str, Any]:
    usable = frame.dropna(subset=["actual_final_value", prediction_column]).copy()
    if usable.empty:
        return {
            "mae": None,
            "rmse": None,
            "bias": None,
            "median_absolute_error": None,
            "row_count": 0,
            "unique_slots": 0,
            "delivery_days_count": 0,
        }
    return {
        "mae": _weighted_mae(usable, prediction_column),
        "rmse": _weighted_rmse(usable, prediction_column),
        "bias": _bias(usable, prediction_column),
        "median_absolute_error": _median_abs_error(usable, prediction_column),
        "row_count": int(len(usable)),
        "unique_slots": int(usable["time_slot"].nunique()),
        "delivery_days_count": int(usable["delivery_day"].nunique()),
    }


def baseline_audit_from_dataset(dataset: pd.DataFrame, *, blend_weight: float | None) -> dict[str, Any]:
    if dataset.empty:
        return {
            "global": {},
            "by_horizon_bucket": [],
            "by_delivery_day": [],
            "by_minutes_since_midnight": [],
            "by_weekday": [],
            "by_market_table": [],
            "blend_weight_selection": "bounded_scalar_optimization",
            "blend_weight": blend_weight,
        }

    working = dataset.copy()
    working["current_exchange_baseline"] = working["baseline_current_prediction"].astype(float)
    working["seasonal_actuals_baseline"] = pd.to_numeric(working["seasonal_baseline_prediction"], errors="coerce")
    working["blend_current_seasonal_baseline"] = apply_blend_prediction(working, blend_weight=blend_weight)
    working["weekday"] = pd.to_datetime(working["time_slot"], utc=True, errors="coerce").dt.dayofweek

    global_metrics = {
        "current_exchange_baseline": _summarize_metrics(working, "current_exchange_baseline"),
        "seasonal_actuals_baseline": _summarize_metrics(working, "seasonal_actuals_baseline"),
        "blend_current_seasonal_baseline": _summarize_metrics(working, "blend_current_seasonal_baseline"),
    }

    def _slice_payload(group_columns: list[str]) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        grouped = working.groupby(group_columns, dropna=False) if group_columns else [((), working)]
        for key, group in grouped:
            key_values = key if isinstance(key, tuple) else (key,)
            payload = {group_columns[index]: _serialize_value(value) for index, value in enumerate(key_values)}
            payload["current_exchange_baseline"] = _summarize_metrics(group, "current_exchange_baseline")
            payload["seasonal_actuals_baseline"] = _summarize_metrics(group, "seasonal_actuals_baseline")
            payload["blend_current_seasonal_baseline"] = _summarize_metrics(group, "blend_current_seasonal_baseline")
            rows.append(payload)
        return _serialize_value(rows)

    return {
        "global": _serialize_value(global_metrics),
        "by_horizon_bucket": _slice_payload(["horizon_bucket"]),
        "by_delivery_day": _slice_payload(["delivery_day"]),
        "by_minutes_since_midnight": _slice_payload(["minutes_since_midnight"]),
        "by_weekday": _slice_payload(["weekday"]),
        "by_market_table": _serialize_value(
            [
                {
                    "market_table": "selected_market",
                    "current_exchange_baseline": global_metrics["current_exchange_baseline"],
                    "seasonal_actuals_baseline": global_metrics["seasonal_actuals_baseline"],
                    "blend_current_seasonal_baseline": global_metrics["blend_current_seasonal_baseline"],
                }
            ]
        ),
        "blend_weight_selection": "bounded_scalar_optimization",
        "blend_weight": blend_weight,
    }


def _protected_and_optional_columns(dataset: pd.DataFrame, config: MLConfig) -> tuple[list[str], list[str]]:
    protected = [column for column in PROTECTED_CORE_FEATURES if column in dataset.columns]
    optional_candidates = []
    for column in OPTIONAL_FEATURES:
        if column not in dataset.columns:
            continue
        if column == "seasonal_baseline_feature" and not config.use_seasonal_as_feature:
            continue
        optional_candidates.append(column)
    return protected, optional_candidates


def _null_rate_filter(dataset: pd.DataFrame, columns: list[str], max_null_rate: float) -> tuple[list[str], list[str]]:
    kept: list[str] = []
    dropped: list[str] = []
    for column in columns:
        null_rate = float(dataset[column].isna().mean()) if column in dataset.columns else 1.0
        if null_rate <= max_null_rate:
            kept.append(column)
        else:
            dropped.append(column)
    return kept, dropped


def _variance_filter(dataset: pd.DataFrame, columns: list[str]) -> tuple[list[str], list[str]]:
    kept: list[str] = []
    dropped: list[str] = []
    for column in columns:
        values = pd.to_numeric(dataset[column], errors="coerce")
        if values.dropna().nunique() <= 1:
            dropped.append(column)
        else:
            kept.append(column)
    return kept, dropped


def _correlation_filter(dataset: pd.DataFrame, columns: list[str], threshold: float) -> tuple[list[str], list[str]]:
    if len(columns) <= 1:
        return columns, []
    numeric = dataset[columns].apply(pd.to_numeric, errors="coerce")
    corr = numeric.corr().abs()
    kept: list[str] = []
    dropped: list[str] = []
    for column in columns:
        if not kept:
            kept.append(column)
            continue
        too_close = any(corr.loc[column, selected] >= threshold for selected in kept if pd.notna(corr.loc[column, selected]))
        if too_close:
            dropped.append(column)
        else:
            kept.append(column)
    return kept, dropped


def _day_level_mae(frame: pd.DataFrame, prediction_column: str) -> pd.DataFrame:
    usable = frame.dropna(subset=["actual_final_value", prediction_column]).copy()
    if usable.empty:
        return pd.DataFrame(columns=["delivery_day", "mae"])
    usable["abs_error"] = np.abs(usable["actual_final_value"].astype(float) - usable[prediction_column].astype(float))
    usable["effective_weight"] = usable["sample_weight"].astype(float) if "sample_weight" in usable.columns else 1.0
    grouped = (
        usable.groupby("delivery_day", dropna=True)
        .apply(lambda group: np.average(group["abs_error"], weights=group["effective_weight"]))
        .reset_index(name="mae")
    )
    return grouped


def _select_optional_features_by_permutation(
    dataset: pd.DataFrame,
    *,
    protected: list[str],
    optional_candidates: list[str],
    config: MLConfig,
    method_key: str,
    model_params: dict[str, Any],
) -> FeatureSelectionResult:
    report: dict[str, Any] = {
        "selection_method": config.feature_selection_method,
        "null_rate_dropped": [],
        "variance_dropped": [],
        "correlation_dropped": [],
        "permutation_ranked_optional": [],
    }
    if dataset.empty:
        return FeatureSelectionResult(
            feature_columns=protected,
            protected_core_features=protected,
            optional_features_selected=[],
            report=report,
            permutation_importance_rows=[],
        )

    reference_days = sorted(day for day in dataset["delivery_day"].dropna().unique())
    if len(reference_days) > config.min_holdout_delivery_days:
        reference_days = reference_days[:-config.min_holdout_delivery_days]
    reference_df = dataset[dataset["delivery_day"].isin(reference_days)].copy() if reference_days else dataset.copy()
    if reference_df.empty:
        reference_df = dataset.copy()

    filtered_optional, null_dropped = _null_rate_filter(reference_df, optional_candidates, config.feature_null_rate_max)
    filtered_optional, variance_dropped = _variance_filter(reference_df, filtered_optional)
    filtered_optional, corr_dropped = _correlation_filter(reference_df, filtered_optional, config.feature_correlation_max)
    report["null_rate_dropped"] = null_dropped
    report["variance_dropped"] = variance_dropped
    report["correlation_dropped"] = corr_dropped

    optional_rank: list[str] = list(filtered_optional)
    importance_rows: list[dict[str, Any]] = []
    inner_train, inner_validation = _train_tuning_split(reference_df, config.min_validation_delivery_days)
    provisional_columns = protected + filtered_optional
    if (
        config.permutation_importance_enabled
        and filtered_optional
        and not inner_train.empty
        and not inner_validation.empty
        and len(inner_validation) >= 2
    ):
        provisional_model = _build_estimator(method_key, model_params)
        weights = compute_sample_weights_for_fold(inner_train).to_numpy(dtype=float) if not inner_train.empty else None
        _fit_model(
            provisional_model,
            inner_train[provisional_columns],
            inner_train["target_delta_current"].astype(float),
            sample_weight=weights,
        )
        result = permutation_importance(
            provisional_model,
            inner_validation[provisional_columns],
            inner_validation["target_delta_current"].astype(float),
            n_repeats=config.permutation_importance_repeats,
            random_state=42,
            n_jobs=-1 if config.permutation_importance_parallel else 1,
        )
        rows: list[dict[str, Any]] = []
        for index, column in enumerate(provisional_columns):
            rows.append(
                {
                    "feature": column,
                    "importance_mean": float(result.importances_mean[index]),
                    "importance_std": float(result.importances_std[index]),
                    "protected": bool(column in protected),
                }
            )
        importance_rows = sorted(rows, key=lambda row: row["importance_mean"], reverse=True)
        optional_rank = [
            row["feature"]
            for row in importance_rows
            if not row["protected"] and row["feature"] in filtered_optional
        ]
        report["permutation_ranked_optional"] = _serialize_value(optional_rank)
    else:
        if filtered_optional:
            correlations = (
                reference_df[filtered_optional + ["target_delta_current"]]
                .corr(numeric_only=True)["target_delta_current"]
                .drop(labels=["target_delta_current"], errors="ignore")
                .abs()
                .sort_values(ascending=False)
            )
            optional_rank = list(correlations.index)

    max_optional = max(config.max_features_absolute - len(protected), 0)
    selected_optional = optional_rank[:max_optional] if max_optional > 0 else []
    selected_columns = protected + selected_optional
    return FeatureSelectionResult(
        feature_columns=selected_columns,
        protected_core_features=protected,
        optional_features_selected=selected_optional,
        report=_serialize_value(report),
        permutation_importance_rows=_serialize_value(importance_rows),
    )


def _global_router_choice(
    oof_rows: pd.DataFrame,
    *,
    min_relative_improvement: float,
) -> str:
    current_mae = _safe_mean(_day_level_mae(oof_rows, "baseline_current_prediction")["mae"].tolist())
    seasonal_mae = _safe_mean(_day_level_mae(oof_rows, "seasonal_baseline_prediction")["mae"].tolist())
    blend_mae = _safe_mean(_day_level_mae(oof_rows, "blend_baseline_prediction")["mae"].tolist())
    if current_mae is None:
        return "current"

    candidate_metrics = {
        "current": current_mae,
        "seasonal": seasonal_mae,
        "blend": blend_mae,
    }
    best_strategy = "current"
    best_mae = current_mae
    for strategy_name, mae_value in candidate_metrics.items():
        if mae_value is None:
            continue
        if mae_value < best_mae:
            best_strategy = strategy_name
            best_mae = mae_value
    if best_strategy == "current":
        return "current"
    relative_improvement = (current_mae - best_mae) / current_mae if current_mae else 0.0
    return best_strategy if relative_improvement >= min_relative_improvement else "current"


def _bucket_router_overrides(
    oof_rows: pd.DataFrame,
    *,
    global_choice: str,
    min_days: int,
    min_relative_improvement: float,
) -> dict[str, str]:
    overrides: dict[str, str] = {}
    if oof_rows.empty:
        return overrides
    for bucket, group in oof_rows.groupby("horizon_bucket", dropna=True):
        unique_days = int(group["delivery_day"].nunique())
        if unique_days < min_days:
            continue
        choice = _global_router_choice(group, min_relative_improvement=min_relative_improvement)
        overrides[str(bucket)] = choice if choice != global_choice else global_choice
    return overrides


def _router_prediction_for_row(row: pd.Series, global_choice: str, bucket_overrides: dict[str, str]) -> tuple[str, float]:
    selected_baseline = bucket_overrides.get(str(row["horizon_bucket"]), global_choice)
    if selected_baseline == "seasonal":
        seasonal = row.get("seasonal_baseline_prediction")
        if seasonal is not None and math.isfinite(float(seasonal)):
            return "seasonal", float(seasonal)
        return "current", float(row["baseline_current_prediction"])
    if selected_baseline == "blend":
        blend = row.get("blend_baseline_prediction")
        if blend is not None and math.isfinite(float(blend)):
            return "blend", float(blend)
        return "current", float(row["baseline_current_prediction"])
    return "current", float(row["baseline_current_prediction"])


def _correction_allowed_by_policy(config: MLConfig, method_key: str) -> tuple[bool, str | None]:
    spec = METHOD_SPECS[method_key]
    if spec["experimental_only"] and not config.active_model_allow_tree_models:
        return False, "tree_models_disabled_for_release_a_active_mode"
    return True, None


def _build_oof_predictions(
    dataset: pd.DataFrame,
    *,
    config: MLConfig,
    method_key: str,
    model_params: dict[str, Any],
    feature_columns: list[str],
) -> tuple[pd.DataFrame, dict[str, Any]]:
    folds = build_walk_forward_folds(
        dataset,
        min_train_delivery_days=config.min_train_delivery_days,
        min_holdout_delivery_days=config.min_holdout_delivery_days,
    )
    if not folds:
        return pd.DataFrame(), {"fold_count": 0}

    oof_rows: list[pd.DataFrame] = []
    fold_summaries: list[dict[str, Any]] = []
    for fold in folds:
        train_df = fold["train_df"].copy()
        validation_df = fold["validation_df"].copy()
        if train_df.empty or validation_df.empty:
            continue

        inner_train, inner_validation = _train_tuning_split(train_df, config.min_validation_delivery_days)
        blend_weight = optimize_blend_weight(inner_validation if not inner_validation.empty else train_df)
        validation_df["blend_baseline_prediction"] = apply_blend_prediction(validation_df, blend_weight=blend_weight)

        model = _build_estimator(method_key, model_params)
        weights = compute_sample_weights_for_fold(train_df).to_numpy(dtype=float)
        _fit_model(
            model,
            train_df[feature_columns],
            train_df["target_delta_current"].astype(float),
            sample_weight=weights,
        )
        predicted_delta = model.predict(validation_df[feature_columns])
        validation_df["ml_raw_prediction"] = validation_df["baseline_current_prediction"].astype(float) + predicted_delta.astype(float)
        validation_df["fold_blend_weight"] = blend_weight
        validation_df["sample_weight"] = compute_sample_weights_for_fold(validation_df).astype(float)
        oof_rows.append(validation_df)
        fold_summaries.append(
            {
                "validation_day": _serialize_value(fold["validation_day"]),
                "train_delivery_days": int(train_df["delivery_day"].nunique()),
                "validation_rows": int(len(validation_df)),
                "blend_weight": blend_weight,
            }
        )

    if not oof_rows:
        return pd.DataFrame(), {"fold_count": 0}
    oof_df = pd.concat(oof_rows, ignore_index=True)
    return oof_df, {
        "fold_count": len(fold_summaries),
        "folds": _serialize_value(fold_summaries),
    }


def _select_global_alpha(
    oof_rows: pd.DataFrame,
    *,
    global_router_choice: str,
    bucket_overrides: dict[str, str],
    alphas: list[float],
) -> tuple[float, list[dict[str, Any]]]:
    if oof_rows.empty:
        return 0.0, []

    alpha_rows: list[dict[str, Any]] = []
    best_alpha = 0.0
    best_mae = None

    prepared_rows = oof_rows.copy()
    router_predictions: list[float] = []
    router_strategies: list[str] = []
    for row in prepared_rows.itertuples(index=False):
        selected_baseline_strategy, selected_baseline_prediction = _router_prediction_for_row(
            pd.Series(row._asdict()),
            global_choice=global_router_choice,
            bucket_overrides=bucket_overrides,
        )
        router_strategies.append(selected_baseline_strategy)
        router_predictions.append(selected_baseline_prediction)
    prepared_rows["selected_baseline_strategy"] = router_strategies
    prepared_rows["selected_baseline_prediction"] = router_predictions

    for alpha in alphas:
        working = prepared_rows.copy()
        current = working["baseline_current_prediction"].astype(float)
        raw_delta = working["ml_raw_prediction"].astype(float) - current
        alpha_prediction = current + float(alpha) * raw_delta
        working["active_prediction"] = np.where(
            working["selected_baseline_strategy"] == "current",
            alpha_prediction,
            working["selected_baseline_prediction"].astype(float),
        )
        day_mae = _day_level_mae(working, "active_prediction")
        mae_value = _safe_mean(day_mae["mae"].tolist())
        alpha_rows.append({"alpha": float(alpha), "delivery_day_mae": mae_value})
        if mae_value is None:
            continue
        if best_mae is None or mae_value < best_mae:
            best_mae = mae_value
            best_alpha = float(alpha)
    return best_alpha, _serialize_value(alpha_rows)


def _apply_router_and_correction(
    frame: pd.DataFrame,
    *,
    global_router_choice: str,
    bucket_overrides: dict[str, str],
    global_alpha: float,
) -> pd.DataFrame:
    working = frame.copy()
    selected_baseline_strategies: list[str] = []
    selected_baseline_predictions: list[float] = []
    active_predictions: list[float] = []
    for row in working.itertuples(index=False):
        row_series = pd.Series(row._asdict())
        selected_baseline_strategy, selected_baseline_prediction = _router_prediction_for_row(
            row_series,
            global_choice=global_router_choice,
            bucket_overrides=bucket_overrides,
        )
        selected_baseline_strategies.append(selected_baseline_strategy)
        selected_baseline_predictions.append(selected_baseline_prediction)
        current = float(row_series["baseline_current_prediction"])
        ml_raw = row_series.get("ml_raw_prediction")
        if selected_baseline_strategy == "current" and ml_raw is not None and math.isfinite(float(ml_raw)):
            active_predictions.append(float(current + global_alpha * (float(ml_raw) - current)))
        else:
            active_predictions.append(float(selected_baseline_prediction))
    working["selected_baseline_strategy"] = selected_baseline_strategies
    working["selected_baseline_prediction"] = selected_baseline_predictions
    working["active_prediction"] = active_predictions
    return working


def _block_bootstrap_summary(
    evaluated_rows: pd.DataFrame,
    *,
    config: MLConfig,
) -> dict[str, Any]:
    day_baseline = _day_level_mae(evaluated_rows, "selected_baseline_prediction")
    day_active = _day_level_mae(evaluated_rows, "active_prediction")
    merged = day_baseline.merge(day_active, on="delivery_day", how="inner", suffixes=("_baseline", "_active"))
    if merged.empty:
        return {
            "bootstrap_status": "insufficient_blocks",
            "bootstrap_lower_bound": None,
            "bootstrap_significance_passed": False,
            "effect_size_relative": None,
            "effect_size_passed_threshold": False,
            "final_decision": "baseline_only",
            "rejection_reason": "insufficient_delivery_days",
        }

    baseline_mean = float(merged["mae_baseline"].mean())
    active_mean = float(merged["mae_active"].mean())
    effect_size_relative = (
        float((baseline_mean - active_mean) / baseline_mean) if baseline_mean and math.isfinite(baseline_mean) else None
    )
    effect_size_passed = bool(
        effect_size_relative is not None and effect_size_relative >= config.min_relative_mae_improvement
    )
    unique_blocks = int(len(merged))
    if unique_blocks < config.min_bootstrap_delivery_days:
        return {
            "bootstrap_status": "insufficient_blocks",
            "bootstrap_lower_bound": None,
            "bootstrap_significance_passed": False,
            "effect_size_relative": effect_size_relative,
            "effect_size_passed_threshold": effect_size_passed,
            "final_decision": "rejected",
            "rejection_reason": "insufficient_bootstrap_delivery_days",
        }

    diffs = []
    rng = np.random.default_rng(42)
    day_diffs = (merged["mae_baseline"] - merged["mae_active"]).to_numpy(dtype=float)
    day_baselines = merged["mae_baseline"].to_numpy(dtype=float)
    for _ in range(config.block_bootstrap_rounds):
        sample_indexes = rng.integers(0, unique_blocks, size=unique_blocks)
        sampled_baseline = day_baselines[sample_indexes].mean()
        sampled_diff = day_diffs[sample_indexes].mean()
        diffs.append(sampled_diff / sampled_baseline if sampled_baseline else 0.0)
    alpha_tail = (1.0 - config.bootstrap_confidence_global) / 2.0
    lower_bound = float(np.quantile(diffs, alpha_tail))
    significance_passed = bool(lower_bound > 0.0)
    rejection_reason = None
    final_decision = "accepted" if effect_size_passed and significance_passed else "rejected"
    if final_decision == "rejected":
        if not effect_size_passed:
            rejection_reason = "effect_size_below_threshold"
        elif not significance_passed:
            rejection_reason = "effect size passed but bootstrap lower bound <= 0"
    return {
        "bootstrap_status": "completed",
        "bootstrap_lower_bound": lower_bound,
        "bootstrap_significance_passed": significance_passed,
        "effect_size_relative": effect_size_relative,
        "effect_size_passed_threshold": effect_size_passed,
        "final_decision": final_decision,
        "rejection_reason": rejection_reason,
        "bootstrap_rounds": config.block_bootstrap_rounds,
        "bootstrap_unit": config.block_bootstrap_unit,
        "bootstrap_confidence_global": config.bootstrap_confidence_global,
    }


def _create_training_run(conn, model_name: str, table_name: str, target_field: str, started_at: datetime) -> int:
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


def _build_artifact(
    *,
    config: MLConfig,
    table_name: str,
    target_field: str,
    candidate_model_name: str,
    training_method: str,
    model_params: dict[str, Any],
    model: Pipeline | None,
    feature_selection: FeatureSelectionResult,
    dataset_summary: dict[str, Any],
    metrics: dict[str, Any],
    baseline_router_choice: str,
    baseline_router_overrides: dict[str, str],
    blend_weight: float | None,
    global_alpha: float,
    warm_up_mode: bool,
    correction_active: bool,
    correction_rejection_reason: str | None,
    correction_status: str,
) -> tuple[bytes, str]:
    payload = {
        "artifact_schema_version": ARTIFACT_SCHEMA_VERSION,
        "dataset_schema_version": DATASET_SCHEMA_VERSION,
        "feature_schema_version": FEATURE_SCHEMA_VERSION,
        "model_family": "linear_residual_correction",
        "baseline_router_version": BASELINE_ROUTER_VERSION,
        "model_name": config.model_name,
        "candidate_model_name": candidate_model_name,
        "training_method": training_method,
        "model_params": _serialize_value(model_params),
        "table_name": table_name,
        "target_field": target_field,
        "baseline_current_value_field": target_field,
        "current_value_source": "latest_history_state_as_of_cutoff",
        "feature_columns": list(feature_selection.feature_columns),
        "protected_core_features": list(feature_selection.protected_core_features),
        "optional_features_selected": list(feature_selection.optional_features_selected),
        "selected_baseline_strategy": baseline_router_choice,
        "baseline_bucket_overrides": _serialize_value(baseline_router_overrides),
        "selected_strategy": CORRECTION_STRATEGY_LABEL if correction_active else BASELINE_ROUTER_STRATEGY_LABEL,
        "global_alpha": float(global_alpha),
        "selection_block_unit": config.selection_block_unit,
        "selection_metadata": _serialize_value(metrics.get("selection_metadata", {})),
        "blend_weight_selection": "bounded_scalar_optimization",
        "blend_weight": blend_weight,
        "sample_weight_policy": "equal_total_weight_per_time_slot",
        "weight_denominator": "actual_rows_for_time_slot_inside_fold",
        "warm_up_mode": warm_up_mode,
        "correction_active": correction_active,
        "correction_status": correction_status,
        "correction_rejection_reason": correction_rejection_reason,
        "trained_at_utc": datetime.now(timezone.utc).isoformat(),
        "dataset_summary": _serialize_value(dataset_summary),
        "metrics": _serialize_value(metrics),
        "feature_selection_report": _serialize_value(feature_selection.report),
        "feature_importances": _serialize_value(feature_selection.permutation_importance_rows),
        "top_correlations": [],
        "model": model,
    }
    artifact = pickle.dumps(payload, protocol=pickle.HIGHEST_PROTOCOL)
    digest = hashlib.sha256(artifact).hexdigest()
    return artifact, digest


def _insert_alert(
    conn,
    *,
    severity: str,
    alert_type: str,
    model_name: str | None,
    table_name: str | None,
    target_field: str | None,
    artifact_sha256: str | None,
    artifact_schema_version: int | None,
    feature_schema_version: int | None,
    message: str,
    details: dict[str, Any] | None = None,
) -> None:
    query = """
        INSERT INTO ml_alerts (
            severity,
            alert_type,
            model_name,
            table_name,
            target_field,
            artifact_sha256,
            artifact_schema_version,
            feature_schema_version,
            message,
            details
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s);
    """
    with conn.cursor() as cur:
        cur.execute(
            query,
            (
                severity,
                alert_type,
                model_name,
                table_name,
                target_field,
                artifact_sha256,
                artifact_schema_version,
                feature_schema_version,
                message,
                Json(_serialize_value(details or {})),
            ),
        )


def _load_latest_artifact(
    conn,
    *,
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
        artifact = pickle.loads(bytes(row["artifact"]))
        artifact["_training_run_id"] = int(row["id"])
        artifact["_training_started_at"] = row["started_at"]
        artifact["_db_selected_strategy"] = row.get("selected_strategy")
        artifact["_db_candidate_model_name"] = row.get("candidate_model_name")
        artifact["_artifact_sha256"] = row.get("artifact_sha256")
        return artifact


def _latest_run_summary(conn, *, table_name: str, target_field: str) -> dict[str, Any] | None:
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
        return dict(row) if row else None


def get_latest_training_summary_release_a(
    config: MLConfig,
    table_name: str,
    target_field: str,
) -> dict[str, Any] | None:
    resolved_target = resolve_target_field_release_a(table_name, target_field)
    with create_connection(config.base_config) as conn:
        summary = _latest_run_summary(conn, table_name=table_name, target_field=resolved_target)
    return _serialize_value(summary) if summary else None


def _baseline_router_choice_for_artifact(artifact: dict[str, Any], horizon_bucket: str) -> str:
    overrides = artifact.get("baseline_bucket_overrides") or {}
    return str(overrides.get(str(horizon_bucket), artifact.get("selected_baseline_strategy") or "current"))


def _schema_mismatch_details(
    artifact: dict[str, Any],
    generated_feature_columns: list[str],
    requested_target_field: str,
) -> dict[str, Any]:
    expected_columns = set(artifact.get("feature_columns") or [])
    generated_columns = set(generated_feature_columns)
    missing = sorted(expected_columns.difference(generated_columns))
    extra = sorted(generated_columns.difference(expected_columns))
    target_mismatch = (
        artifact.get("target_field") != requested_target_field
        or artifact.get("baseline_current_value_field") != requested_target_field
    )
    return {
        "schema_status": "mismatch" if missing or target_mismatch else "ok",
        "missing_features": missing,
        "extra_features": extra,
        "target_mismatch": target_mismatch,
    }


def _current_feature_columns(config: MLConfig, artifact: dict[str, Any]) -> list[str]:
    selected = list(artifact.get("feature_columns") or [])
    return [column for column in selected if column not in FORBIDDEN_COLUMNS]


def _insert_prediction_audit_rows(
    conn,
    *,
    model_name: str,
    table_name: str,
    target_field: str,
    artifact: dict[str, Any] | None,
    rows: list[dict[str, Any]],
) -> None:
    if not rows:
        return
    columns = [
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
    ]
    payload_rows = []
    for row in rows:
        payload_rows.append(
            (
                model_name,
                table_name,
                target_field,
                artifact.get("_artifact_sha256") if artifact else None,
                artifact.get("artifact_schema_version") if artifact else None,
                artifact.get("feature_schema_version") if artifact else None,
                row.get("as_of_utc"),
                row.get("time_slot"),
                row.get("delivery_day"),
                row.get("horizon_minutes"),
                row.get("horizon_bucket"),
                row.get("current_value"),
                row.get("current_value_field"),
                row.get("seasonal_baseline_prediction"),
                row.get("blend_baseline_prediction"),
                row.get("ml_raw_prediction"),
                row.get("active_prediction"),
                row.get("selected_baseline_strategy"),
                row.get("selected_strategy"),
                row.get("selected_alpha"),
                row.get("actual_final_value"),
                row.get("actual_available_at"),
                row.get("error_current"),
                row.get("error_seasonal"),
                row.get("error_blend"),
                row.get("error_ml_raw"),
                row.get("error_active"),
                row.get("evaluation_status"),
                row.get("warning_type"),
                row.get("warning_message"),
                row.get("fallback_reason"),
            )
        )
    insert_query = """
        INSERT INTO ml_prediction_audit (
            model_name,
            table_name,
            target_field,
            artifact_sha256,
            artifact_schema_version,
            feature_schema_version,
            as_of_utc,
            time_slot,
            delivery_day,
            horizon_minutes,
            horizon_bucket,
            current_value,
            current_value_field,
            seasonal_baseline_prediction,
            blend_baseline_prediction,
            ml_raw_prediction,
            active_prediction,
            selected_baseline_strategy,
            selected_strategy,
            selected_alpha,
            actual_final_value,
            actual_available_at,
            error_current,
            error_seasonal,
            error_blend,
            error_ml_raw,
            error_active,
            evaluation_status,
            warning_type,
            warning_message,
            fallback_reason
        )
        VALUES %s;
    """
    with conn.cursor() as cur:
        execute_values(cur, insert_query, payload_rows, page_size=200)


def _alert_summary(conn, *, table_name: str, target_field: str) -> dict[str, Any]:
    query = """
        SELECT
            COUNT(*) FILTER (WHERE severity = 'critical' AND status = 'open') AS open_critical_alerts,
            COUNT(*) FILTER (WHERE alert_type = 'artifact_schema_mismatch') AS schema_mismatch_count
        FROM ml_alerts
        WHERE table_name = %s
          AND target_field = %s;
    """
    latest_query = """
        SELECT created_at, severity, alert_type, message, details
        FROM ml_alerts
        WHERE table_name = %s
          AND target_field = %s
          AND severity = 'critical'
        ORDER BY created_at DESC
        LIMIT 1;
    """
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(query, (table_name, target_field))
        aggregate = dict(cur.fetchone() or {})
        cur.execute(latest_query, (table_name, target_field))
        latest = dict(cur.fetchone() or {}) if cur.rowcount else None
    return {
        "open_critical_alerts": int(aggregate.get("open_critical_alerts") or 0),
        "schema_mismatch_count": int(aggregate.get("schema_mismatch_count") or 0),
        "last_critical_alert": _serialize_value(latest),
    }


def build_status_payload_release_a(
    config: MLConfig,
    *,
    table_name: str,
    target_field: str,
) -> dict[str, Any]:
    resolved_target = resolve_target_field_release_a(table_name, target_field)
    summary = get_latest_training_summary_release_a(config, table_name, resolved_target)
    with create_connection(config.base_config) as conn:
        alerts = _alert_summary(conn, table_name=table_name, target_field=resolved_target)
        latest_artifact = _load_latest_artifact(conn, table_name=table_name, target_field=resolved_target)
        fallback_count_query = """
            SELECT COUNT(*) AS fallback_count
            FROM ml_prediction_audit
            WHERE table_name = %s
              AND target_field = %s
              AND fallback_reason IS NOT NULL;
        """
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(fallback_count_query, (table_name, resolved_target))
            fallback_count = int((cur.fetchone() or {}).get("fallback_count") or 0)

    if summary is None:
        return {
            "status": "unknown",
            "table": table_name,
            "target_field": resolved_target,
            "warm_up_mode": True,
            "correction_active": False,
            "correction_status": "not_evaluated",
            "completed_delivery_days": 0,
            "required_delivery_days_for_correction": config.min_delivery_days_for_correction_active,
            "selected_baseline_strategy": "current",
            "selected_strategy": BASELINE_ROUTER_STRATEGY_LABEL,
            "effect_size_relative": None,
            "effect_size_passed_threshold": False,
            "bootstrap_lower_bound": None,
            "bootstrap_significance_passed": False,
            "final_decision": "baseline_only",
            "schema_status": "ok",
            "open_critical_alerts": alerts["open_critical_alerts"],
            "schema_mismatch_count": alerts["schema_mismatch_count"],
            "fallback_count": fallback_count,
            "message": "No ML training runs yet.",
            "latest_run": None,
        }

    metrics = summary.get("metrics_json") or {}
    if latest_artifact:
        warm_up_mode = bool(latest_artifact.get("warm_up_mode"))
        correction_active = bool(latest_artifact.get("correction_active"))
        correction_status = str(latest_artifact.get("correction_status") or "unknown")
        selected_baseline_strategy = str(latest_artifact.get("selected_baseline_strategy") or "current")
        selected_strategy = str(latest_artifact.get("selected_strategy") or BASELINE_ROUTER_STRATEGY_LABEL)
        completed_delivery_days = int(
            (
                latest_artifact.get("dataset_summary", {})
                .get("data_coverage_audit", {})
                .get("completed_delivery_days")
            )
            or 0
        )
        schema_status = "ok"
    else:
        warm_up_mode = True
        correction_active = False
        correction_status = "artifact_missing"
        selected_baseline_strategy = "current"
        selected_strategy = BASELINE_ROUTER_STRATEGY_LABEL
        completed_delivery_days = 0
        schema_status = "ok"

    if alerts["schema_mismatch_count"] > 0:
        schema_status = "mismatch"

    return {
        "status": summary.get("status", "unknown"),
        "table": table_name,
        "target_field": resolved_target,
        "warm_up_mode": warm_up_mode,
        "correction_active": correction_active,
        "correction_status": correction_status,
        "completed_delivery_days": completed_delivery_days,
        "required_delivery_days_for_correction": config.min_delivery_days_for_correction_active,
        "selected_baseline_strategy": selected_baseline_strategy,
        "selected_strategy": selected_strategy,
        "effect_size_relative": metrics.get("effect_size_relative"),
        "effect_size_passed_threshold": bool(metrics.get("effect_size_passed_threshold", False)),
        "bootstrap_lower_bound": metrics.get("bootstrap_lower_bound"),
        "bootstrap_significance_passed": bool(metrics.get("bootstrap_significance_passed", False)),
        "final_decision": metrics.get("final_decision") or "baseline_only",
        "schema_status": schema_status,
        "open_critical_alerts": alerts["open_critical_alerts"],
        "schema_mismatch_count": alerts["schema_mismatch_count"],
        "fallback_count": fallback_count,
        "latest_run": _serialize_value(summary),
    }


def preview_training_dataset_release_a(
    config: MLConfig,
    *,
    table_name: str | None = None,
    target_field: str | None = None,
    dataset_scope: str | None = None,
    dataset_days: int | None = None,
    dataset_start_utc: datetime | None = None,
    dataset_end_utc: datetime | None = None,
    sample_limit: int = 20,
) -> dict[str, Any]:
    resolved_table = table_name or config.table_name
    resolved_target = resolve_target_field_release_a(resolved_table, target_field or config.target_field)
    bundle = _load_data_bundle(
        config,
        table_name=resolved_table,
        target_field=resolved_target,
        dataset_scope=dataset_scope or config.dataset_scope,
        dataset_days=dataset_days if dataset_days is not None else config.dataset_days,
        dataset_start_utc=dataset_start_utc or config.dataset_start_utc,
        dataset_end_utc=dataset_end_utc or config.dataset_end_utc,
    )
    dataset, dataset_counts = build_point_in_time_dataset(bundle, target_field=resolved_target, config=config)
    preview_blend_weight = optimize_blend_weight(dataset)
    if not dataset.empty:
        dataset["blend_baseline_prediction"] = apply_blend_prediction(dataset, blend_weight=preview_blend_weight)
    baseline_audit = baseline_audit_from_dataset(dataset, blend_weight=preview_blend_weight)
    coverage = bundle.coverage_audit
    feature_columns = [column for column in dataset.columns if column in PROTECTED_CORE_FEATURES or column in OPTIONAL_FEATURES]
    train_rows = int(len(dataset))
    train_slots = int(dataset["time_slot"].nunique()) if not dataset.empty else 0
    timeline_rows = []
    if not dataset.empty:
        timeline = (
            dataset.groupby("delivery_day", dropna=True)
            .agg(rows=("time_slot", "size"), unique_slots=("time_slot", "nunique"))
            .reset_index()
            .sort_values("delivery_day", ascending=True)
        )
        timeline_rows = [
            {
                "slot_day": _serialize_value(row.delivery_day),
                "rows": int(row.rows),
                "unique_slots": int(row.unique_slots),
            }
            for row in timeline.itertuples(index=False)
        ]
    sample_rows = (
        dataset[
            [
                "as_of_utc",
                "time_slot",
                "delivery_day",
                "horizon_minutes",
                "current_value",
                "actual_final_value",
                "seasonal_baseline_prediction",
            ]
        ]
        .head(max(sample_limit, 1))
        .to_dict(orient="records")
        if not dataset.empty
        else []
    )
    completed_delivery_days = int(coverage.get("completed_delivery_days") or 0)
    warm_up_mode = completed_delivery_days < config.min_delivery_days_for_correction_active
    return {
        "table": resolved_table,
        "target_field": resolved_target,
        "status": "warm_up" if warm_up_mode else "ready",
        "ready_for_training": bool(train_rows > 0),
        "dataset_type": "point_in_time_cutoff_grid",
        "effective_sample_unit": "delivery_day",
        "data_coverage_audit": _serialize_value(coverage),
        "baseline_audit": _serialize_value(baseline_audit),
        "candidate_cutoffs": dataset_counts["candidate_cutoffs"],
        "cutoffs_with_history_state": dataset_counts["cutoffs_with_history_state"],
        "cutoffs_with_actual_label": dataset_counts["cutoffs_with_actual_label"],
        "completed_delivery_days": completed_delivery_days,
        "required_delivery_days_for_correction": config.min_delivery_days_for_correction_active,
        "warm_up_mode": warm_up_mode,
        "correction_active_eligible": not warm_up_mode,
        "feature_columns": feature_columns,
        "excluded_columns": sorted(FORBIDDEN_COLUMNS),
        "leakage_guard_status": "passed",
        "warnings": [],
        "summary": _serialize_value(
            {
                **bundle.dataset_scope_summary,
                "available_rows": train_rows,
                "filtered_rows": train_rows,
                "train_rows": train_rows,
                "test_rows": 0,
                "available_slots": train_slots,
                "filtered_slots": train_slots,
                "train_slots": train_slots,
                "test_slots": 0,
                "feature_count": len(feature_columns),
                "window_start_utc": _serialize_value(dataset["time_slot"].min()) if not dataset.empty else None,
                "window_end_utc": _serialize_value(dataset["time_slot"].max()) if not dataset.empty else None,
            }
        ),
        "timeline_rows": _serialize_value(timeline_rows),
        "sample_rows": _serialize_value(sample_rows),
    }


def run_training_cycle_release_a(config: MLConfig) -> dict[str, Any]:
    cycle_started_at = datetime.now(timezone.utc)
    table_name = config.table_name
    target_field = resolve_target_field_release_a(table_name, config.target_field)
    method_key = (config.candidate_model_key or "ridge").strip()
    if method_key not in METHOD_SPECS:
        raise ValueError(
            f"Unsupported training method {method_key!r}. Allowed: {', '.join(sorted(METHOD_SPECS))}"
        )
    candidate_model_name = METHOD_SPECS[method_key]["candidate_model_name"]
    resolved_model_params = sanitize_model_params_release_a(method_key, config.model_params)
    correction_policy_allowed, correction_policy_reason = _correction_allowed_by_policy(config, method_key)

    with create_connection(config.base_config) as conn:
        lock_acquired = try_acquire_advisory_lock(conn, config.advisory_lock_key)
        if not lock_acquired:
            return {"status": "skipped_lock", "table_name": table_name, "target_field": target_field}

        try:
            run_id = _create_training_run(conn, config.model_name, table_name, target_field, cycle_started_at)
            conn.commit()
            try:
                bundle = _load_data_bundle(
                    config,
                    table_name=table_name,
                    target_field=target_field,
                    dataset_scope=config.dataset_scope,
                    dataset_days=config.dataset_days,
                    dataset_start_utc=config.dataset_start_utc,
                    dataset_end_utc=config.dataset_end_utc,
                )
                dataset, dataset_counts = build_point_in_time_dataset(bundle, target_field=target_field, config=config)
                coverage = bundle.coverage_audit
                completed_delivery_days = int(coverage.get("completed_delivery_days") or 0)
                dataset_summary = {
                    **bundle.dataset_scope_summary,
                    "data_coverage_audit": _serialize_value(coverage),
                    "candidate_cutoffs": dataset_counts["candidate_cutoffs"],
                    "cutoffs_with_history_state": dataset_counts["cutoffs_with_history_state"],
                    "cutoffs_with_actual_label": dataset_counts["cutoffs_with_actual_label"],
                    "completed_delivery_days": completed_delivery_days,
                }
                if dataset.empty:
                    raise ValueError("Point-in-time dataset is empty after applying the current filters.")

                preview_blend_weight = optimize_blend_weight(dataset)
                dataset["blend_baseline_prediction"] = apply_blend_prediction(dataset, blend_weight=preview_blend_weight)
                baseline_audit = baseline_audit_from_dataset(dataset, blend_weight=preview_blend_weight)

                protected, optional_candidates = _protected_and_optional_columns(dataset, config)
                feature_selection = _select_optional_features_by_permutation(
                    dataset,
                    protected=protected,
                    optional_candidates=optional_candidates,
                    config=config,
                    method_key=method_key,
                    model_params=resolved_model_params,
                )

                oof_rows, nested_summary = _build_oof_predictions(
                    dataset,
                    config=config,
                    method_key=method_key,
                    model_params=resolved_model_params,
                    feature_columns=feature_selection.feature_columns,
                )
                if oof_rows.empty:
                    raise ValueError("Nested walk-forward produced no evaluable outer folds.")

                global_router_choice = (
                    _global_router_choice(
                        oof_rows,
                        min_relative_improvement=config.min_relative_baseline_improvement,
                    )
                    if completed_delivery_days >= config.min_delivery_days_for_baseline_router
                    else "current"
                )
                bucket_overrides = (
                    _bucket_router_overrides(
                        oof_rows,
                        global_choice=global_router_choice,
                        min_days=config.min_delivery_days_per_bucket_for_baseline_override,
                        min_relative_improvement=config.min_relative_baseline_improvement,
                    )
                    if completed_delivery_days >= config.min_delivery_days_for_baseline_router
                    else {}
                )

                global_alpha, alpha_rows = _select_global_alpha(
                    oof_rows,
                    global_router_choice=global_router_choice,
                    bucket_overrides=bucket_overrides,
                    alphas=config.shrinkage_alphas,
                )
                evaluated_oof = _apply_router_and_correction(
                    oof_rows,
                    global_router_choice=global_router_choice,
                    bucket_overrides=bucket_overrides,
                    global_alpha=global_alpha,
                )
                baseline_mae_final = _weighted_mae(evaluated_oof, "selected_baseline_prediction")
                candidate_mae_final = _weighted_mae(evaluated_oof, "active_prediction")
                mae_improvement_vs_baseline = (
                    float(baseline_mae_final - candidate_mae_final)
                    if baseline_mae_final is not None and candidate_mae_final is not None
                    else None
                )

                bootstrap_summary = _block_bootstrap_summary(evaluated_oof, config=config)
                correction_active = bool(
                    correction_policy_allowed
                    and completed_delivery_days >= config.min_delivery_days_for_correction_active
                    and bootstrap_summary["final_decision"] == "accepted"
                )

                rejection_reason = bootstrap_summary.get("rejection_reason")
                correction_status = "active" if correction_active else "experiment_only"
                if completed_delivery_days < config.min_delivery_days_for_correction_active:
                    rejection_reason = "insufficient_delivery_days"
                    correction_status = "experiment_only_insufficient_delivery_days"
                elif not correction_policy_allowed:
                    rejection_reason = correction_policy_reason
                    correction_status = "experiment_only_policy_disabled"
                elif bootstrap_summary["final_decision"] == "rejected":
                    correction_status = "experiment_only_rejected"

                final_blend_weight = preview_blend_weight
                final_model = _build_estimator(method_key, resolved_model_params)
                final_weights = compute_sample_weights_for_fold(dataset).to_numpy(dtype=float)
                _fit_model(
                    final_model,
                    dataset[feature_selection.feature_columns],
                    dataset["target_delta_current"].astype(float),
                    sample_weight=final_weights,
                )

                metrics = {
                    "data_coverage_audit": _serialize_value(coverage),
                    "baseline_audit": _serialize_value(baseline_audit),
                    "nested_cv_status": "completed",
                    "nested_cv_summary": _serialize_value(nested_summary),
                    "bootstrap_status": bootstrap_summary["bootstrap_status"],
                    "effect_size_relative": bootstrap_summary["effect_size_relative"],
                    "effect_size_passed_threshold": bootstrap_summary["effect_size_passed_threshold"],
                    "bootstrap_lower_bound": bootstrap_summary["bootstrap_lower_bound"],
                    "bootstrap_significance_passed": bootstrap_summary["bootstrap_significance_passed"],
                    "final_decision": bootstrap_summary["final_decision"],
                    "rejection_reason": rejection_reason,
                    "baseline_mae_final": baseline_mae_final,
                    "candidate_mae_final": candidate_mae_final,
                    "mae_improvement_vs_baseline": mae_improvement_vs_baseline,
                    "candidate_beats_baseline": (
                        bool(candidate_mae_final < baseline_mae_final)
                        if candidate_mae_final is not None and baseline_mae_final is not None
                        else None
                    ),
                    "blend_weight": final_blend_weight,
                    "blend_weight_selection": "bounded_scalar_optimization",
                    "baseline_router_choice": global_router_choice,
                    "baseline_router_bucket_overrides": _serialize_value(bucket_overrides),
                    "selected_alpha": global_alpha,
                    "alpha_candidates": _serialize_value(alpha_rows),
                    "training_method": method_key,
                    "candidate_model_name": candidate_model_name,
                    "model_params": _serialize_value(resolved_model_params),
                    "feature_selection_report": _serialize_value(feature_selection.report),
                    "leakage_guard_status": "passed",
                    "selection_metadata": {
                        "global_router_choice": global_router_choice,
                        "baseline_bucket_overrides": _serialize_value(bucket_overrides),
                        "selected_alpha": global_alpha,
                    },
                }

                artifact, artifact_sha256 = _build_artifact(
                    config=config,
                    table_name=table_name,
                    target_field=target_field,
                    candidate_model_name=candidate_model_name,
                    training_method=method_key,
                    model_params=resolved_model_params,
                    model=final_model,
                    feature_selection=feature_selection,
                    dataset_summary=dataset_summary,
                    metrics=metrics,
                    baseline_router_choice=global_router_choice,
                    baseline_router_overrides=bucket_overrides,
                    blend_weight=final_blend_weight,
                    global_alpha=global_alpha,
                    warm_up_mode=completed_delivery_days < config.min_delivery_days_for_correction_active,
                    correction_active=correction_active,
                    correction_rejection_reason=rejection_reason,
                    correction_status=correction_status,
                )

                train_rows = int(len(dataset))
                train_slots = int(dataset["time_slot"].nunique())
                evaluation_days = int(evaluated_oof["delivery_day"].nunique()) if not evaluated_oof.empty else 0
                _finish_training_run(
                    conn,
                    run_id,
                    finished_at=datetime.now(timezone.utc),
                    status="success",
                    selected_strategy=CORRECTION_STRATEGY_LABEL if correction_active else BASELINE_ROUTER_STRATEGY_LABEL,
                    candidate_model_name=candidate_model_name,
                    train_rows=train_rows,
                    test_rows=int(len(evaluated_oof)),
                    train_slots=train_slots,
                    test_slots=int(evaluated_oof["time_slot"].nunique()) if not evaluated_oof.empty else 0,
                    window_start=dataset["time_slot"].min().to_pydatetime() if not dataset.empty else None,
                    window_end=dataset["time_slot"].max().to_pydatetime() if not dataset.empty else None,
                    evaluation_start=(
                        pd.Timestamp(min(evaluated_oof["delivery_day"])).to_pydatetime()
                        if evaluation_days
                        else None
                    ),
                    evaluation_end=(
                        pd.Timestamp(max(evaluated_oof["delivery_day"])).to_pydatetime()
                        if evaluation_days
                        else None
                    ),
                    metrics=metrics,
                    top_correlations=[],
                    feature_importances=feature_selection.permutation_importance_rows,
                    feature_columns=feature_selection.feature_columns,
                    artifact_sha256=artifact_sha256,
                    artifact=artifact,
                    error_message=None,
                )
                conn.commit()

                return {
                    "status": "success",
                    "table_name": table_name,
                    "target_field": target_field,
                    "selected_strategy": CORRECTION_STRATEGY_LABEL if correction_active else BASELINE_ROUTER_STRATEGY_LABEL,
                    "candidate_model_name": candidate_model_name,
                    "training_method": method_key,
                    "train_rows": train_rows,
                    "test_rows": int(len(evaluated_oof)),
                    "metrics": _serialize_value(metrics),
                    "dataset_summary": _serialize_value(dataset_summary),
                    "feature_columns": list(feature_selection.feature_columns),
                    "message": (
                        "ML correction is in warm-up mode. Active forecast uses baseline router."
                        if not correction_active
                        else "ML correction passed Release A gates and is active."
                    ),
                }
            except Exception as exc:
                conn.rollback()
                error_text = str(exc)[:4000]
                status = "skipped" if isinstance(exc, ValueError) else "failed"
                _finish_training_run(
                    conn,
                    run_id,
                    finished_at=datetime.now(timezone.utc),
                    status=status,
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
                return {
                    "status": status,
                    "table_name": table_name,
                    "target_field": target_field,
                    "message": error_text,
                }
        finally:
            try:
                release_advisory_lock(conn, config.advisory_lock_key)
                conn.commit()
            except Exception:
                LOGGER.exception("Failed to release Release A advisory lock key=%s.", config.advisory_lock_key)


def _build_prediction_rows(
    *,
    artifact: dict[str, Any] | None,
    rows_df: pd.DataFrame,
    generated_feature_columns: list[str],
    requested_target_field: str,
    config: MLConfig,
    as_of_utc: datetime,
    requested_forecast_mode: str | None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if rows_df.empty:
        return [], {
            "selected_strategy": BASELINE_ROUTER_STRATEGY_LABEL,
            "schema_status": "ok",
            "fallback_reason": None,
            "warning_message": None,
        }

    global_blend_weight = artifact.get("blend_weight") if artifact else None
    rows_df = rows_df.copy()
    rows_df["blend_baseline_prediction"] = apply_blend_prediction(rows_df, blend_weight=global_blend_weight)

    fallback_reason = None
    warning_message = None
    selected_strategy = BASELINE_ROUTER_STRATEGY_LABEL
    schema_status = "ok"
    selected_alpha = float(artifact.get("global_alpha") or 0.0) if artifact else 0.0
    feature_columns = _current_feature_columns(config, artifact or {})
    schema_details = {"schema_status": "ok", "missing_features": [], "extra_features": [], "target_mismatch": False}

    if artifact is None:
        warning_message = "No successful Release A artifact exists yet. Baseline router fallback is used."
        fallback_reason = "artifact_missing"
    else:
        schema_details = _schema_mismatch_details(artifact, generated_feature_columns, requested_target_field)
        schema_status = schema_details["schema_status"]
        if schema_status != "ok":
            fallback_reason = "schema_mismatch"
            warning_message = "Runtime feature schema does not match the selected artifact. Baseline fallback is used."

    model = artifact.get("model") if artifact else None
    rows_df["ml_raw_prediction"] = np.nan
    if artifact is not None and model is not None and fallback_reason is None:
        model_predictions = model.predict(rows_df[feature_columns])
        rows_df["ml_raw_prediction"] = rows_df["baseline_current_prediction"].astype(float) + model_predictions.astype(float)

    bucket_overrides = artifact.get("baseline_bucket_overrides") if artifact else {}
    global_router_choice = artifact.get("selected_baseline_strategy") if artifact else "current"
    correction_active = bool(artifact.get("correction_active")) if artifact else False

    payload_rows: list[dict[str, Any]] = []
    for row in rows_df.itertuples(index=False):
        row_series = pd.Series(row._asdict())
        feature_snapshot = {
            "current_value": row_series.get("baseline_current_prediction"),
            "state_age_minutes": row_series.get("state_age_minutes"),
            "revision_count": row_series.get("revision_count"),
            "has_multiple_revisions": row_series.get("has_multiple_revisions"),
            "last_delta": row_series.get("last_delta"),
            "mean_abs_delta": row_series.get("mean_abs_delta"),
            "actual_same_time_yesterday": row_series.get("actual_same_time_yesterday"),
            "actual_same_time_last_week": row_series.get("actual_same_time_last_week"),
            "horizon_minutes": row_series.get("horizon_minutes"),
            "horizon_bucket": row_series.get("horizon_bucket"),
        }
        if fallback_reason == "artifact_missing":
            baseline_strategy, baseline_prediction = _router_prediction_for_row(
                row_series,
                global_choice="current",
                bucket_overrides={},
            )
        else:
            baseline_strategy, baseline_prediction = _router_prediction_for_row(
                row_series,
                global_choice=str(global_router_choice),
                bucket_overrides=bucket_overrides or {},
            )

        current_value = float(row_series["baseline_current_prediction"])
        ml_raw_prediction = row_series.get("ml_raw_prediction")
        if fallback_reason is not None:
            active_prediction = float(baseline_prediction)
            selected_strategy = FALLBACK_STRATEGY_LABEL
        elif correction_active and baseline_strategy == "current" and ml_raw_prediction is not None and math.isfinite(float(ml_raw_prediction)):
            active_prediction = float(current_value + selected_alpha * (float(ml_raw_prediction) - current_value))
            selected_strategy = CORRECTION_STRATEGY_LABEL
        else:
            active_prediction = float(baseline_prediction)
            selected_strategy = BASELINE_ROUTER_STRATEGY_LABEL

        actual_value = row_series.get("actual_final_value")
        seasonal_prediction = row_series.get("seasonal_baseline_prediction")
        blend_prediction = row_series.get("blend_baseline_prediction")
        evaluation_status = "pending"
        if actual_value is not None and math.isfinite(float(actual_value)):
            evaluation_status = "evaluated"
        payload = {
            "time_slot": row_series["time_slot"],
            "as_of_utc": as_of_utc,
            "delivery_day": row_series["delivery_day"],
            "horizon_minutes": int(row_series["horizon_minutes"]),
            "horizon_bucket": row_series["horizon_bucket"],
            "table_name": config.table_name,
            "target_field": requested_target_field,
            "model_name": artifact.get("model_name") if artifact else config.model_name,
            "artifact_sha256": artifact.get("_artifact_sha256") if artifact else None,
            "artifact_training_run_id": artifact.get("_training_run_id") if artifact else None,
            "current_value": current_value,
            "current_value_field": requested_target_field,
            "state_age_minutes": row_series.get("state_age_minutes"),
            "revision_count": row_series.get("revision_count"),
            "has_multiple_revisions": row_series.get("has_multiple_revisions"),
            "last_delta": row_series.get("last_delta"),
            "mean_abs_delta": row_series.get("mean_abs_delta"),
            "actual_same_time_yesterday": row_series.get("actual_same_time_yesterday"),
            "actual_same_time_last_week": row_series.get("actual_same_time_last_week"),
            "seasonal_baseline_prediction": None if seasonal_prediction is None or (isinstance(seasonal_prediction, float) and not math.isfinite(float(seasonal_prediction))) else float(seasonal_prediction),
            "blend_baseline_prediction": None if blend_prediction is None or (isinstance(blend_prediction, float) and not math.isfinite(float(blend_prediction))) else float(blend_prediction),
            "ml_raw_prediction": None if ml_raw_prediction is None or (isinstance(ml_raw_prediction, float) and not math.isfinite(float(ml_raw_prediction))) else float(ml_raw_prediction),
            "active_prediction": active_prediction,
            "selected_baseline_strategy": baseline_strategy,
            "selected_strategy": selected_strategy,
            "selected_alpha": selected_alpha,
            "warm_up_mode": bool(artifact.get("warm_up_mode")) if artifact else True,
            "correction_active": correction_active if fallback_reason is None else False,
            "correction_status": artifact.get("correction_status") if artifact else "artifact_missing",
            "fallback_reason": fallback_reason,
            "warnings": [] if warning_message is None else [warning_message],
            "artifact_schema_version": artifact.get("artifact_schema_version") if artifact else ARTIFACT_SCHEMA_VERSION,
            "feature_schema_version": artifact.get("feature_schema_version") if artifact else FEATURE_SCHEMA_VERSION,
            "actual_final_value": None if actual_value is None or not math.isfinite(float(actual_value)) else float(actual_value),
            "actual_available_at": row_series.get("actual_available_at"),
            "error_current": None if actual_value is None or not math.isfinite(float(actual_value)) else float(abs(float(actual_value) - current_value)),
            "error_seasonal": None if actual_value is None or seasonal_prediction is None or not math.isfinite(float(actual_value)) or not math.isfinite(float(seasonal_prediction)) else float(abs(float(actual_value) - float(seasonal_prediction))),
            "error_blend": None if actual_value is None or blend_prediction is None or not math.isfinite(float(actual_value)) or not math.isfinite(float(blend_prediction)) else float(abs(float(actual_value) - float(blend_prediction))),
            "error_ml_raw": None if actual_value is None or ml_raw_prediction is None or not math.isfinite(float(actual_value)) or not math.isfinite(float(ml_raw_prediction)) else float(abs(float(actual_value) - float(ml_raw_prediction))),
            "error_active": None if actual_value is None or not math.isfinite(float(actual_value)) else float(abs(float(actual_value) - active_prediction)),
            "evaluation_status": evaluation_status,
            "warning_type": "artifact_schema_mismatch" if fallback_reason == "schema_mismatch" else None,
            "warning_message": warning_message,
            "schema_status": schema_status,
            "schema_details": schema_details,
            "feature_values": _serialize_value(feature_snapshot),
            "baseline_predicted_final_value": float(baseline_prediction),
            "model_predicted_final_value": None if ml_raw_prediction is None or not math.isfinite(float(ml_raw_prediction)) else float(ml_raw_prediction),
            "selected_predicted_final_value": active_prediction,
            "selected_predicted_delta": float(active_prediction - current_value),
            "current_target_value": current_value,
        }
        payload_rows.append(_serialize_value(payload))
    return payload_rows, {
        "selected_strategy": selected_strategy,
        "schema_status": schema_status,
        "fallback_reason": fallback_reason,
        "warning_message": warning_message,
        "schema_details": schema_details,
    }


def _prediction_window_slots(
    history_df: pd.DataFrame,
    *,
    window_start: pd.Timestamp,
    window_end: pd.Timestamp,
) -> list[pd.Timestamp]:
    if history_df.empty:
        return []
    filtered = history_df[(history_df["time_slot"] >= window_start) & (history_df["time_slot"] <= window_end)].copy()
    return sorted(filtered["time_slot"].dropna().unique().tolist())


def _build_prediction_frame(
    bundle: DataBundle,
    *,
    target_field: str,
    config: MLConfig,
    as_of_utc: pd.Timestamp,
    window_start: pd.Timestamp,
    window_end: pd.Timestamp,
    include_label: bool,
) -> tuple[pd.DataFrame, list[str]]:
    history_by_slot = _build_history_slot_groups(bundle.history_df)
    actual_lookup = _build_actual_lookup(bundle.actuals_df)
    prediction_slots = _prediction_window_slots(bundle.history_df, window_start=window_start, window_end=window_end)
    rows: list[dict[str, Any]] = []
    for time_slot in prediction_slots:
        horizon_minutes = max(int((pd.Timestamp(time_slot) - as_of_utc).total_seconds() / 60.0), 0)
        row = build_feature_row(
            slot_history=history_by_slot.get(pd.Timestamp(time_slot), pd.DataFrame()),
            all_actuals_df=bundle.actuals_df,
            actual_lookup=actual_lookup,
            target_field=target_field,
            spec=bundle.market_spec,
            horizon_minutes=horizon_minutes,
            as_of_utc=as_of_utc,
            time_slot=pd.Timestamp(time_slot),
            config=config,
            include_label=include_label,
        )
        if row is not None:
            rows.append(row)
    frame = pd.DataFrame(rows)
    feature_columns = [column for column in frame.columns if column in PROTECTED_CORE_FEATURES or column in OPTIONAL_FEATURES]
    if not frame.empty:
        frame["sample_weight"] = 1.0 / frame.groupby("time_slot", dropna=True)["time_slot"].transform("size").astype(float)
    return frame, feature_columns


def predict_current_slots_release_a(
    config: MLConfig,
    *,
    table_name: str | None = None,
    target_field: str | None = None,
    lookback_hours: int = 0,
    lookahead_hours: int = 72,
    training_run_id: int | None = None,
    forecast_mode: str | None = None,
) -> dict[str, Any]:
    resolved_table = table_name or config.table_name
    resolved_target = resolve_target_field_release_a(resolved_table, target_field or config.target_field)
    as_of_utc = datetime.now(timezone.utc)
    window_start = pd.Timestamp(as_of_utc) - pd.Timedelta(hours=lookback_hours)
    window_end = pd.Timestamp(as_of_utc) + pd.Timedelta(hours=lookahead_hours)

    bundle = _load_data_bundle(
        config,
        table_name=resolved_table,
        target_field=resolved_target,
        dataset_scope="all_history",
        dataset_days=None,
        dataset_start_utc=None,
        dataset_end_utc=None,
    )
    frame, generated_feature_columns = _build_prediction_frame(
        bundle,
        target_field=resolved_target,
        config=config,
        as_of_utc=pd.Timestamp(as_of_utc),
        window_start=window_start,
        window_end=window_end,
        include_label=True,
    )

    with create_connection(config.base_config) as conn:
        artifact = _load_latest_artifact(
            conn,
            table_name=resolved_table,
            target_field=resolved_target,
            run_id=training_run_id,
        )
        rows, meta = _build_prediction_rows(
            artifact=artifact,
            rows_df=frame,
            generated_feature_columns=generated_feature_columns,
            requested_target_field=resolved_target,
            config=config,
            as_of_utc=as_of_utc,
            requested_forecast_mode=forecast_mode,
        )
        if meta.get("fallback_reason") == "schema_mismatch" and artifact is not None:
            _insert_alert(
                conn,
                severity="critical",
                alert_type="artifact_schema_mismatch",
                model_name=artifact.get("model_name"),
                table_name=resolved_table,
                target_field=resolved_target,
                artifact_sha256=artifact.get("_artifact_sha256"),
                artifact_schema_version=artifact.get("artifact_schema_version"),
                feature_schema_version=artifact.get("feature_schema_version"),
                message="Runtime feature schema does not match the selected artifact. Baseline fallback was applied.",
                details=meta.get("schema_details"),
            )
        _insert_prediction_audit_rows(
            conn,
            model_name=config.model_name,
            table_name=resolved_table,
            target_field=resolved_target,
            artifact=artifact,
            rows=rows,
        )
        conn.commit()

    status_payload = build_status_payload_release_a(config, table_name=resolved_table, target_field=resolved_target)
    return {
        "table": resolved_table,
        "target_field": resolved_target,
        "selected_strategy": meta["selected_strategy"],
        "selected_baseline_strategy": status_payload.get("selected_baseline_strategy"),
        "warm_up_mode": status_payload.get("warm_up_mode"),
        "correction_active": status_payload.get("correction_active"),
        "correction_status": status_payload.get("correction_status"),
        "completed_delivery_days": status_payload.get("completed_delivery_days"),
        "required_delivery_days_for_correction": status_payload.get("required_delivery_days_for_correction"),
        "requested_forecast_mode": forecast_mode or "artifact_selected",
        "artifact_available": artifact is not None,
        "artifact_run_id": artifact.get("_training_run_id") if artifact else None,
        "artifact_trained_at_utc": _serialize_value(artifact.get("_training_started_at")) if artifact else None,
        "prediction_generated_at_utc": as_of_utc.isoformat(),
        "window_start_utc": window_start.isoformat(),
        "window_end_utc": window_end.isoformat(),
        "schema_status": meta["schema_status"],
        "fallback_reason": meta["fallback_reason"],
        "message": (
            f"ML correction is in warm-up mode. Active forecast uses baseline router. Need at least "
            f"{config.min_delivery_days_for_correction_active} completed delivery days for correction activation. "
            f"Current completed delivery days: {status_payload.get('completed_delivery_days', 0)}."
            if status_payload.get("warm_up_mode")
            else meta.get("warning_message")
        ),
        "rows": rows,
    }


def predict_historical_slots_release_a(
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
    resolved_table = table_name or config.table_name
    resolved_target = resolve_target_field_release_a(resolved_table, target_field or config.target_field)
    as_of_utc = as_of.astimezone(timezone.utc)
    window_start = pd.Timestamp(as_of_utc) - pd.Timedelta(hours=lookback_hours)
    window_end = pd.Timestamp(as_of_utc) + pd.Timedelta(hours=lookahead_hours)

    bundle = _load_data_bundle(
        config,
        table_name=resolved_table,
        target_field=resolved_target,
        dataset_scope="all_history",
        dataset_days=None,
        dataset_start_utc=None,
        dataset_end_utc=None,
    )
    frame, generated_feature_columns = _build_prediction_frame(
        bundle,
        target_field=resolved_target,
        config=config,
        as_of_utc=pd.Timestamp(as_of_utc),
        window_start=window_start,
        window_end=window_end,
        include_label=True,
    )
    with create_connection(config.base_config) as conn:
        artifact = _load_latest_artifact(
            conn,
            table_name=resolved_table,
            target_field=resolved_target,
            trained_at_or_before=as_of_utc,
            run_id=training_run_id,
        )
        rows, meta = _build_prediction_rows(
            artifact=artifact,
            rows_df=frame,
            generated_feature_columns=generated_feature_columns,
            requested_target_field=resolved_target,
            config=config,
            as_of_utc=as_of_utc,
            requested_forecast_mode=forecast_mode,
        )
        if meta.get("fallback_reason") == "schema_mismatch" and artifact is not None:
            _insert_alert(
                conn,
                severity="critical",
                alert_type="artifact_schema_mismatch",
                model_name=artifact.get("model_name"),
                table_name=resolved_table,
                target_field=resolved_target,
                artifact_sha256=artifact.get("_artifact_sha256"),
                artifact_schema_version=artifact.get("artifact_schema_version"),
                feature_schema_version=artifact.get("feature_schema_version"),
                message="Replay hit an artifact schema mismatch. Baseline fallback was applied.",
                details=meta.get("schema_details"),
            )
        _insert_prediction_audit_rows(
            conn,
            model_name=config.model_name,
            table_name=resolved_table,
            target_field=resolved_target,
            artifact=artifact,
            rows=rows,
        )
        conn.commit()

    replay_metrics = None
    if rows:
        replay_df = pd.DataFrame(rows)
        if not replay_df.empty:
            replay_metrics = {
                "rows_with_actuals": int(replay_df["actual_final_value"].notna().sum()),
                "preliminary_mae_final": None,
                "baseline_mae_final": _weighted_mae(replay_df.rename(columns={"current_value": "baseline_current_prediction"}), "baseline_current_prediction"),
                "selected_mae_final": _weighted_mae(replay_df.rename(columns={"active_prediction": "active_prediction"}), "active_prediction"),
            }

    return {
        "table": resolved_table,
        "target_field": resolved_target,
        "as_of_utc": as_of_utc.isoformat(),
        "selected_strategy": meta["selected_strategy"],
        "artifact_available": artifact is not None,
        "artifact_run_id": artifact.get("_training_run_id") if artifact else None,
        "artifact_trained_at_utc": _serialize_value(artifact.get("_training_started_at")) if artifact else None,
        "prediction_generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "window_start_utc": window_start.isoformat(),
        "window_end_utc": window_end.isoformat(),
        "schema_status": meta["schema_status"],
        "fallback_reason": meta["fallback_reason"],
        "replay_metrics": _serialize_value(replay_metrics),
        "rows": rows,
    }


def replay_historical_range_release_a(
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
    if step_hours <= 0:
        raise ValueError("step_hours must be > 0.")
    start_utc = range_start.astimezone(timezone.utc)
    end_utc = range_end.astimezone(timezone.utc)
    if end_utc < start_utc:
        raise ValueError("range_end must be greater than or equal to range_start.")

    resolved_table = table_name or config.table_name
    resolved_target = resolve_target_field_release_a(resolved_table, target_field or config.target_field)
    checkpoints: list[dict[str, Any]] = []
    current = start_utc
    while current <= end_utc:
        replay = predict_historical_slots_release_a(
            config,
            as_of=current,
            table_name=resolved_table,
            target_field=resolved_target,
            lookback_hours=lookback_hours,
            lookahead_hours=lookahead_hours,
            training_run_id=training_run_id,
            forecast_mode=forecast_mode,
        )
        rows = replay.get("rows") or []
        checkpoints.append(
            {
                "as_of_utc": replay.get("as_of_utc"),
                "selected_strategy": replay.get("selected_strategy"),
                "artifact_available": replay.get("artifact_available"),
                "artifact_run_id": replay.get("artifact_run_id"),
                "rows_with_actuals": int(sum(1 for row in rows if row.get("actual_final_value") is not None)),
                "selected_mae_final": _weighted_mae(pd.DataFrame(rows), "active_prediction") if rows else None,
                "baseline_mae_final": _weighted_mae(pd.DataFrame(rows), "current_value") if rows else None,
                "schema_status": replay.get("schema_status"),
                "fallback_reason": replay.get("fallback_reason"),
            }
        )
        current = current + timedelta(hours=step_hours)

    replay_points = len(checkpoints)
    points_with_actuals = int(sum(1 for row in checkpoints if (row.get("rows_with_actuals") or 0) > 0))
    avg_selected = _safe_mean([row.get("selected_mae_final") for row in checkpoints if row.get("selected_mae_final") is not None])
    avg_baseline = _safe_mean([row.get("baseline_mae_final") for row in checkpoints if row.get("baseline_mae_final") is not None])
    coverage_type = "exchange_intersection_replay"
    return {
        "table": resolved_table,
        "target_field": resolved_target,
        "range_start_utc": start_utc.isoformat(),
        "range_end_utc": end_utc.isoformat(),
        "step_hours": step_hours,
        "summary": _serialize_value(
            {
                "replay_points": replay_points,
                "points_with_actuals": points_with_actuals,
                "avg_selected_mae_final": avg_selected,
                "avg_baseline_mae_final": avg_baseline,
                "avg_mae_improvement_vs_baseline": (
                    float(avg_baseline - avg_selected)
                    if avg_baseline is not None and avg_selected is not None
                    else None
                ),
                "selected_beats_baseline_count": int(
                    sum(
                        1
                        for row in checkpoints
                        if row.get("selected_mae_final") is not None
                        and row.get("baseline_mae_final") is not None
                        and row["selected_mae_final"] < row["baseline_mae_final"]
                    )
                ),
                "replay_coverage_type": coverage_type,
                "replay_start": start_utc.isoformat(),
                "replay_end": end_utc.isoformat(),
                "slots_evaluated": int(sum(row.get("rows_with_actuals", 0) for row in checkpoints)),
                "slots_skipped_no_history_state": 0,
            }
        ),
        "rows": _serialize_value(checkpoints),
    }


def fetch_alert_rows_release_a(
    config: MLConfig,
    *,
    table_name: str,
    target_field: str,
    limit: int = 100,
) -> dict[str, Any]:
    resolved_target = resolve_target_field_release_a(table_name, target_field)
    query = """
        SELECT
            id,
            created_at,
            severity,
            alert_type,
            model_name,
            table_name,
            target_field,
            artifact_sha256,
            artifact_schema_version,
            feature_schema_version,
            message,
            details,
            status,
            resolved_at
        FROM ml_alerts
        WHERE table_name = %s
          AND target_field = %s
        ORDER BY created_at DESC
        LIMIT %s;
    """
    with create_connection(config.base_config) as conn:
        rows = _fetch_dataframe(conn, query, (table_name, resolved_target, limit))
    return {
        "table": table_name,
        "target_field": resolved_target,
        "rows": _serialize_value(rows.to_dict(orient="records")) if not rows.empty else [],
    }


def fetch_monitoring_payload_release_a(
    config: MLConfig,
    *,
    table_name: str,
    target_field: str,
) -> dict[str, Any]:
    resolved_target = resolve_target_field_release_a(table_name, target_field)
    query = """
        SELECT
            COUNT(*) FILTER (WHERE evaluation_status = 'evaluated') AS evaluated_predictions,
            AVG(error_active) FILTER (WHERE evaluation_status = 'evaluated') AS avg_error_active,
            AVG(error_current) FILTER (WHERE evaluation_status = 'evaluated') AS avg_error_current,
            MAX(created_at) AS latest_prediction_at
        FROM ml_prediction_audit
        WHERE table_name = %s
          AND target_field = %s;
    """
    with create_connection(config.base_config) as conn:
        rows = _fetch_dataframe(conn, query, (table_name, resolved_target))
    row = rows.iloc[0].to_dict() if not rows.empty else {}
    return {
        "table": table_name,
        "target_field": resolved_target,
        "monitoring": _serialize_value(row),
    }
