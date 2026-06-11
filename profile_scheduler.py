"""Profile pipeline scheduler — builds profiles and fixes forecasts every N seconds."""
from __future__ import annotations

import logging
import os
import time
from datetime import datetime, timezone

from config import load_config, load_local_env, setup_logging
from db import create_connection, release_advisory_lock, try_acquire_advisory_lock
from profile_pipeline import (
    build_profiles,
    ensure_schema,
    generate_forecast,
    load_profile_config,
)

LOGGER = logging.getLogger("ibex-profile-scheduler")


def run_cycle() -> None:
    cfg = load_profile_config()
    now_utc = datetime.now(timezone.utc)
    now_local = now_utc.astimezone(cfg.cutoff_timezone)

    if now_local.hour < cfg.cutoff_hour_local:
        LOGGER.debug(
            "Before cutoff (%02d:xx local < %02d:00), skipping",
            now_local.hour,
            cfg.cutoff_hour_local,
        )
        return

    conn = create_connection(load_config())
    try:
        ensure_schema(conn)
        if not try_acquire_advisory_lock(conn, cfg.lock_key):
            LOGGER.info("Another instance holds lock %d, skipping cycle", cfg.lock_key)
            return
        try:
            build_profiles(conn, cutoff_utc=now_utc)
            generate_forecast(conn, cutoff_utc=now_utc)
        finally:
            release_advisory_lock(conn, cfg.lock_key)
    finally:
        conn.close()


def main() -> None:
    load_local_env()
    setup_logging(os.getenv("LOG_LEVEL", "INFO"))
    cfg = load_profile_config()
    LOGGER.info(
        "Profile scheduler started (interval=%ds, cutoff=%s %02d:00)",
        cfg.scheduler_interval_seconds,
        cfg.cutoff_timezone,
        cfg.cutoff_hour_local,
    )
    while True:
        try:
            run_cycle()
        except Exception:
            LOGGER.exception("Cycle failed")
        time.sleep(cfg.scheduler_interval_seconds)


if __name__ == "__main__":
    main()
