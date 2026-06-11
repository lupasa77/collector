from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import os
from typing import Any

from config import Config, load_config


def _get_env(name: str, default: str) -> str:
    value = os.getenv(name, default).strip()
    return value or default


def _get_optional_env(name: str) -> str | None:
    value = os.getenv(name)
    if value is None:
        return None
    normalized = value.strip()
    return normalized or None


def _get_env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    normalized = raw.strip().lower()
    if normalized in {"1", "true", "yes", "y", "on"}:
        return True
    if normalized in {"0", "false", "no", "n", "off"}:
        return False
    raise ValueError(f"Environment variable {name} must be a boolean.")


def _get_env_int(name: str, default: int, minimum: int) -> int:
    raw = os.getenv(name, str(default))
    try:
        value = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Environment variable {name} must be an integer.") from exc

    if value < minimum:
        raise ValueError(f"Environment variable {name} must be >= {minimum}.")
    return value


def _get_env_float(name: str, default: float, minimum: float) -> float:
    raw = os.getenv(name, str(default))
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Environment variable {name} must be a float.") from exc

    if value < minimum:
        raise ValueError(f"Environment variable {name} must be >= {minimum}.")
    return value


def _get_env_optional_float(name: str) -> float | None:
    raw = _get_optional_env(name)
    if raw is None:
        return None
    try:
        return float(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Environment variable {name} must be a float.") from exc


def _get_env_optional_int(name: str, minimum: int = 0) -> int | None:
    raw = _get_optional_env(name)
    if raw is None:
        return None
    try:
        value = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Environment variable {name} must be an integer.") from exc
    if value < minimum:
        raise ValueError(f"Environment variable {name} must be >= {minimum}.")
    return value


def _get_env_int_list(name: str, default: str, minimum: int = 0) -> list[int]:
    raw = _get_env(name, default)
    values: list[int] = []
    for chunk in raw.split(","):
        normalized = chunk.strip()
        if not normalized:
            continue
        try:
            value = int(normalized)
        except ValueError as exc:
            raise ValueError(f"Environment variable {name} must contain integers.") from exc
        if value < minimum:
            raise ValueError(f"Environment variable {name} must contain values >= {minimum}.")
        values.append(value)
    if not values:
        raise ValueError(f"Environment variable {name} must contain at least one integer.")
    return values


def _get_env_float_list(name: str, default: str, minimum: float = 0.0) -> list[float]:
    raw = _get_env(name, default)
    values: list[float] = []
    for chunk in raw.split(","):
        normalized = chunk.strip()
        if not normalized:
            continue
        try:
            value = float(normalized)
        except ValueError as exc:
            raise ValueError(f"Environment variable {name} must contain floats.") from exc
        if value < minimum:
            raise ValueError(f"Environment variable {name} must contain values >= {minimum}.")
        values.append(value)
    if not values:
        raise ValueError(f"Environment variable {name} must contain at least one float.")
    return values


@dataclass(frozen=True)
class MLConfig:
    base_config: Config
    model_name: str
    table_name: str
    target_field: str
    retrain_interval_seconds: int
    evaluation_days: int
    min_train_rows: int
    min_unique_slots: int
    advisory_lock_key: int
    candidate_model_key: str = "ridge"
    dataset_scope: str = "all_history"
    dataset_days: int | None = None
    dataset_start_utc: datetime | None = None
    dataset_end_utc: datetime | None = None
    model_params: dict[str, Any] = field(default_factory=dict)
    dataset_mode: str = "point_in_time"
    final_value_source: str = "actuals_table"
    actuals_table: str = "ibex_actual_prices"
    actuals_time_slot_field: str = "time_slot"
    actuals_target_field: str = "price"
    actuals_available_at_field: str | None = None
    actuals_market_field: str | None = None
    actuals_market_value: str | None = None
    actuals_safe_lag_minutes_dayahead: int | None = None
    actuals_safe_lag_minutes_intraday: int | None = None
    actuals_safe_lag_minutes_intraday_15: int | None = None
    require_actuals_available_at_for_production: bool = True
    allow_actuals_safe_lag_fallback: bool = False
    forecast_horizons_minutes: list[int] = field(default_factory=lambda: [2880, 1440, 720, 360, 180, 60, 30, 15])
    validation_mode: str = "walk_forward_nested"
    selection_block_unit: str = "delivery_day"
    parallel_folds: bool = True
    parallel_workers: str = "auto"
    nested_cv_enabled: bool = True
    min_train_delivery_days: int = 14
    min_validation_delivery_days: int = 7
    min_holdout_delivery_days: int = 7
    min_delivery_days_for_correction_active: int = 21
    baseline_router_enabled: bool = True
    min_delivery_days_for_baseline_router: int = 14
    min_delivery_days_per_bucket_for_baseline_override: int = 14
    min_relative_baseline_improvement: float = 0.03
    baseline_blend_optimization: str = "bounded_scalar"
    min_relative_mae_improvement: float = 0.05
    enable_block_bootstrap: bool = True
    block_bootstrap_rounds: int = 5000
    block_bootstrap_unit: str = "delivery_day"
    min_bootstrap_delivery_days: int = 21
    bootstrap_parallel: bool = True
    bootstrap_confidence_global: float = 0.95
    shrinkage_alphas: list[float] = field(default_factory=lambda: [i / 10.0 for i in range(11)])
    enable_per_horizon_alpha: bool = False
    use_seasonal_as_feature: bool = False
    seasonal_same_time_weekday_min_samples: int = 4
    seasonal_same_time_30d_min_samples: int = 8
    seasonal_rolling_7d_min_samples: int = 24
    seasonal_rolling_30d_min_samples: int = 96
    actual_rolling_24h_min_samples: int = 12
    actual_rolling_7d_min_samples: int = 96
    actual_rolling_30d_min_samples: int = 384
    active_model_allow_tree_models: bool = False
    experimental_gpu_models_enabled: bool = False
    feature_selection_method: str = "curated_filter_permutation"
    max_features_absolute: int = 30
    feature_null_rate_max: float = 0.40
    feature_correlation_max: float = 0.95
    permutation_importance_enabled: bool = True
    permutation_importance_repeats: int = 100
    permutation_importance_parallel: bool = True
    win_rate_epsilon: float = 0.01
    replay_parallel: bool = True
    drift_alert_mode: str = "log_only"
    min_evaluated_days_for_drift_alerts: int = 60


def load_ml_config() -> MLConfig:
    base_config = load_config()
    return MLConfig(
        base_config=base_config,
        model_name=_get_env("ML_MODEL_NAME", "ibex_release_a_correction_v1"),
        table_name=_get_env("ML_TABLE_NAME", "ibex_during_15"),
        target_field=_get_env("ML_TARGET_FIELD", "last_price"),
        retrain_interval_seconds=_get_env_int("ML_RETRAIN_INTERVAL_SECONDS", 21600, 60),
        evaluation_days=_get_env_int("ML_EVALUATION_DAYS", 3, 1),
        min_train_rows=_get_env_int("ML_MIN_TRAIN_ROWS", 2000, 100),
        min_unique_slots=_get_env_int("ML_MIN_UNIQUE_SLOTS", 200, 10),
        advisory_lock_key=_get_env_int("ML_LOCK_KEY", 9042027, 1),
        candidate_model_key=_get_env("ML_CANDIDATE_MODEL_KEY", "ridge"),
        dataset_scope=_get_env("ML_DATASET_SCOPE", "all_history"),
        dataset_days=_get_env_optional_int("ML_DATASET_DAYS", 1),
        dataset_start_utc=None,
        dataset_end_utc=None,
        model_params={},
        dataset_mode=_get_env("ML_DATASET_MODE", "point_in_time"),
        final_value_source=_get_env("ML_FINAL_VALUE_SOURCE", "actuals_table"),
        actuals_table=_get_env("ML_ACTUALS_TABLE", "ibex_actual_prices"),
        actuals_time_slot_field=_get_env("ML_ACTUALS_TIME_SLOT_FIELD", "time_slot"),
        actuals_target_field=_get_env("ML_ACTUALS_TARGET_FIELD", "price"),
        actuals_available_at_field=_get_optional_env("ML_ACTUALS_AVAILABLE_AT_FIELD"),
        actuals_market_field=_get_optional_env("ML_ACTUALS_MARKET_FIELD"),
        actuals_market_value=_get_optional_env("ML_ACTUALS_MARKET_VALUE"),
        actuals_safe_lag_minutes_dayahead=_get_env_optional_int("ML_ACTUALS_SAFE_LAG_MINUTES_DAYAHEAD", 0),
        actuals_safe_lag_minutes_intraday=_get_env_optional_int("ML_ACTUALS_SAFE_LAG_MINUTES_INTRADAY", 0),
        actuals_safe_lag_minutes_intraday_15=_get_env_optional_int("ML_ACTUALS_SAFE_LAG_MINUTES_INTRADAY_15", 0),
        require_actuals_available_at_for_production=_get_env_bool("ML_REQUIRE_ACTUALS_AVAILABLE_AT_FOR_PRODUCTION", True),
        allow_actuals_safe_lag_fallback=_get_env_bool("ML_ALLOW_ACTUALS_SAFE_LAG_FALLBACK", False),
        forecast_horizons_minutes=_get_env_int_list(
            "ML_FORECAST_HORIZONS_MINUTES",
            "2880,1440,720,360,180,60,30,15",
            minimum=1,
        ),
        validation_mode=_get_env("ML_VALIDATION_MODE", "walk_forward_nested"),
        selection_block_unit=_get_env("ML_SELECTION_BLOCK_UNIT", "delivery_day"),
        parallel_folds=_get_env_bool("ML_PARALLEL_FOLDS", True),
        parallel_workers=_get_env("ML_PARALLEL_WORKERS", "auto"),
        nested_cv_enabled=_get_env_bool("ML_NESTED_CV_ENABLED", True),
        min_train_delivery_days=_get_env_int("ML_MIN_TRAIN_DELIVERY_DAYS", 14, 1),
        min_validation_delivery_days=_get_env_int("ML_MIN_VALIDATION_DELIVERY_DAYS", 7, 1),
        min_holdout_delivery_days=_get_env_int("ML_MIN_HOLDOUT_DELIVERY_DAYS", 7, 1),
        min_delivery_days_for_correction_active=_get_env_int("ML_MIN_DELIVERY_DAYS_FOR_CORRECTION_ACTIVE", 21, 1),
        baseline_router_enabled=_get_env_bool("ML_BASELINE_ROUTER_ENABLED", True),
        min_delivery_days_for_baseline_router=_get_env_int("ML_MIN_DELIVERY_DAYS_FOR_BASELINE_ROUTER", 14, 1),
        min_delivery_days_per_bucket_for_baseline_override=_get_env_int(
            "ML_MIN_DELIVERY_DAYS_PER_BUCKET_FOR_BASELINE_OVERRIDE",
            14,
            1,
        ),
        min_relative_baseline_improvement=_get_env_float("ML_MIN_RELATIVE_BASELINE_IMPROVEMENT", 0.03, 0.0),
        baseline_blend_optimization=_get_env("ML_BASELINE_BLEND_OPTIMIZATION", "bounded_scalar"),
        min_relative_mae_improvement=_get_env_float("ML_MIN_RELATIVE_MAE_IMPROVEMENT", 0.05, 0.0),
        enable_block_bootstrap=_get_env_bool("ML_ENABLE_BLOCK_BOOTSTRAP", True),
        block_bootstrap_rounds=_get_env_int("ML_BLOCK_BOOTSTRAP_ROUNDS", 5000, 1),
        block_bootstrap_unit=_get_env("ML_BLOCK_BOOTSTRAP_UNIT", "delivery_day"),
        min_bootstrap_delivery_days=_get_env_int("ML_MIN_BOOTSTRAP_DELIVERY_DAYS", 21, 1),
        bootstrap_parallel=_get_env_bool("ML_BOOTSTRAP_PARALLEL", True),
        bootstrap_confidence_global=_get_env_float("ML_BOOTSTRAP_CONFIDENCE_GLOBAL", 0.95, 0.5),
        shrinkage_alphas=_get_env_float_list("ML_SHRINKAGE_ALPHAS", "0.0,0.1,0.2,0.3,0.4,0.5,0.6,0.7,0.8,0.9,1.0", minimum=0.0),
        enable_per_horizon_alpha=_get_env_bool("ML_ENABLE_PER_HORIZON_ALPHA", False),
        use_seasonal_as_feature=_get_env_bool("ML_USE_SEASONAL_AS_FEATURE", False),
        seasonal_same_time_weekday_min_samples=_get_env_int("ML_SEASONAL_SAME_TIME_WEEKDAY_MIN_SAMPLES", 4, 1),
        seasonal_same_time_30d_min_samples=_get_env_int("ML_SEASONAL_SAME_TIME_30D_MIN_SAMPLES", 8, 1),
        seasonal_rolling_7d_min_samples=_get_env_int("ML_SEASONAL_ROLLING_7D_MIN_SAMPLES", 24, 1),
        seasonal_rolling_30d_min_samples=_get_env_int("ML_SEASONAL_ROLLING_30D_MIN_SAMPLES", 96, 1),
        actual_rolling_24h_min_samples=_get_env_int("ML_ACTUAL_ROLLING_24H_MIN_SAMPLES", 12, 1),
        actual_rolling_7d_min_samples=_get_env_int("ML_ACTUAL_ROLLING_7D_MIN_SAMPLES", 96, 1),
        actual_rolling_30d_min_samples=_get_env_int("ML_ACTUAL_ROLLING_30D_MIN_SAMPLES", 384, 1),
        active_model_allow_tree_models=_get_env_bool("ML_ACTIVE_MODEL_ALLOW_TREE_MODELS", False),
        experimental_gpu_models_enabled=_get_env_bool("ML_EXPERIMENTAL_GPU_MODELS_ENABLED", False),
        feature_selection_method=_get_env("ML_FEATURE_SELECTION_METHOD", "curated_filter_permutation"),
        max_features_absolute=_get_env_int("ML_MAX_FEATURES_ABSOLUTE", 30, 1),
        feature_null_rate_max=_get_env_float("ML_FEATURE_NULL_RATE_MAX", 0.40, 0.0),
        feature_correlation_max=_get_env_float("ML_FEATURE_CORRELATION_MAX", 0.95, 0.0),
        permutation_importance_enabled=_get_env_bool("ML_PERMUTATION_IMPORTANCE_ENABLED", True),
        permutation_importance_repeats=_get_env_int("ML_PERMUTATION_IMPORTANCE_REPEATS", 100, 1),
        permutation_importance_parallel=_get_env_bool("ML_PERMUTATION_IMPORTANCE_PARALLEL", True),
        win_rate_epsilon=_get_env_float("ML_WIN_RATE_EPSILON", 0.01, 0.0),
        replay_parallel=_get_env_bool("ML_REPLAY_PARALLEL", True),
        drift_alert_mode=_get_env("ML_DRIFT_ALERT_MODE", "log_only"),
        min_evaluated_days_for_drift_alerts=_get_env_int("ML_MIN_EVALUATED_DAYS_FOR_DRIFT_ALERTS", 60, 1),
    )
