from __future__ import annotations

from dataclasses import dataclass
import os

from config import Config, load_config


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


def load_ml_config() -> MLConfig:
    base_config = load_config()
    return MLConfig(
        base_config=base_config,
        model_name=_get_env("ML_MODEL_NAME", "ibex_final_price_delta_v1"),
        table_name=_get_env("ML_TABLE_NAME", "ibex_during_15"),
        target_field=_get_env("ML_TARGET_FIELD", "last_price"),
        retrain_interval_seconds=_get_env_int("ML_RETRAIN_INTERVAL_SECONDS", 21600, 60),
        evaluation_days=_get_env_int("ML_EVALUATION_DAYS", 3, 1),
        min_train_rows=_get_env_int("ML_MIN_TRAIN_ROWS", 2000, 100),
        min_unique_slots=_get_env_int("ML_MIN_UNIQUE_SLOTS", 200, 10),
        advisory_lock_key=_get_env_int("ML_LOCK_KEY", 9042027, 1),
    )
