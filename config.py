import logging
import os
from dataclasses import dataclass
from pathlib import Path
from threading import Lock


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


_ENV_LOAD_LOCK = Lock()
_ENV_ALREADY_LOADED = False


def load_local_env(
    env_path: str | os.PathLike[str] | None = None,
    *,
    override: bool = False,
    force: bool = False,
) -> None:
    global _ENV_ALREADY_LOADED

    with _ENV_LOAD_LOCK:
        if _ENV_ALREADY_LOADED and env_path is None and not force:
            return

        path = Path(env_path) if env_path is not None else Path(__file__).resolve().parent / ".env"
        if not path.exists():
            if env_path is None:
                _ENV_ALREADY_LOADED = True
            return

        for raw_line in path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("export "):
                line = line[7:].strip()
            if "=" not in line:
                continue

            key, value = line.split("=", 1)
            normalized_key = key.strip()
            if not normalized_key:
                continue

            normalized_value = value.strip()
            if len(normalized_value) >= 2 and normalized_value[0] == normalized_value[-1] and normalized_value[0] in {"'", '"'}:
                normalized_value = normalized_value[1:-1]

            if override or normalized_key not in os.environ:
                os.environ[normalized_key] = normalized_value

        if env_path is None:
            _ENV_ALREADY_LOADED = True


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
    load_local_env()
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
