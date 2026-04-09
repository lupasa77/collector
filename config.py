import logging
import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Config:
    db_host: str
    db_port: int
    db_name: str
    db_user: str
    db_password: str
    poll_interval_seconds: int
    lookback_days: int
    lookahead_days: int
    log_level: str
    collector_name: str
    source_timezone: str
    collector_lock_key: int


def _get_env(name: str, default: str | None = None, required: bool = False) -> str:
    value = os.getenv(name, default)
    if required and (value is None or value.strip() == ""):
        raise ValueError(f"Environment variable {name} is required.")
    if value is None:
        raise ValueError(f"Environment variable {name} is not set.")
    return value


def _get_env_int(name: str, default: int) -> int:
    raw = os.getenv(name, str(default))
    try:
        value = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Environment variable {name} must be an integer.") from exc
    if value < 0:
        raise ValueError(f"Environment variable {name} must be >= 0.")
    return value


def load_config() -> Config:
    poll_interval_seconds = _get_env_int("POLL_INTERVAL_SECONDS", 60)
    if poll_interval_seconds <= 0:
        raise ValueError("POLL_INTERVAL_SECONDS must be > 0.")

    return Config(
        db_host=_get_env("DB_HOST", required=True),
        db_port=_get_env_int("DB_PORT", 5432),
        db_name=_get_env("DB_NAME", required=True),
        db_user=_get_env("DB_USER", required=True),
        db_password=_get_env("DB_PASSWORD", required=True),
        poll_interval_seconds=poll_interval_seconds,
        lookback_days=_get_env_int("LOOKBACK_DAYS", 1),
        lookahead_days=_get_env_int("LOOKAHEAD_DAYS", 3),
        log_level=_get_env("LOG_LEVEL", "INFO").upper(),
        collector_name=_get_env("COLLECTOR_NAME", "ibex_history_collector"),
        source_timezone=_get_env("SOURCE_TIMEZONE", "UTC"),
        collector_lock_key=_get_env_int("COLLECTOR_LOCK_KEY", 9042026),
    )


def setup_logging(level_name: str) -> None:
    level = getattr(logging, level_name.upper(), logging.INFO)
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )
