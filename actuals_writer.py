from __future__ import annotations

from datetime import datetime, timezone
import logging
import time

from actuals_common import (
    create_actuals_writer_run,
    ensure_actuals_schema,
    fetch_existing_actuals_map,
    fetch_latest_closed_history_rows,
    finish_actuals_writer_run,
    load_actuals_config,
    release_advisory_lock,
    select_forward_candidates,
    setup_actuals_logging,
    try_acquire_advisory_lock,
    upsert_forward_rows,
)
from db import create_connection


LOGGER = logging.getLogger("ibex-actuals-writer")


def run_cycle() -> None:
    config = load_actuals_config()
    cycle_started_at = datetime.now(timezone.utc)

    LOGGER.info(
        "Cycle started. source_table=%s history_table=%s target_field=%s actuals_table=%s lock_key=%s",
        config.source_table,
        config.history_table,
        config.target_field,
        config.actuals_table,
        config.writer_lock_key,
    )

    with create_connection(config.base_config) as conn:
        ensure_actuals_schema(conn, config)
        conn.commit()

        lock_acquired = try_acquire_advisory_lock(conn, config.writer_lock_key)
        if not lock_acquired:
            LOGGER.info(
                "Cycle skipped: advisory lock %s is held by another actuals writer instance.",
                config.writer_lock_key,
            )
            return

        try:
            run_id = create_actuals_writer_run(conn, config.writer_name, cycle_started_at)
            conn.commit()

            rows_inserted = 0
            rows_updated = 0
            try:
                latest_history_rows = fetch_latest_closed_history_rows(conn, config, cycle_started_at)
                existing_actuals_by_slot = fetch_existing_actuals_map(
                    conn,
                    config,
                    [row["time_slot"] for row in latest_history_rows],
                )
                candidates, rows_inserted, rows_updated = select_forward_candidates(
                    latest_history_rows,
                    existing_actuals_by_slot,
                )
                upsert_forward_rows(conn, config, candidates, cycle_started_at)
                finish_actuals_writer_run(
                    conn,
                    run_id,
                    finished_at=datetime.now(timezone.utc),
                    status="success",
                    rows_inserted=rows_inserted,
                    rows_updated=rows_updated,
                    error_message=None,
                )
                conn.commit()
                LOGGER.info(
                    "Cycle finished. candidates=%s inserted=%s updated=%s",
                    len(candidates),
                    rows_inserted,
                    rows_updated,
                )
            except Exception as exc:
                conn.rollback()
                error_text = str(exc)[:4000]
                try:
                    finish_actuals_writer_run(
                        conn,
                        run_id,
                        finished_at=datetime.now(timezone.utc),
                        status="failed",
                        rows_inserted=0,
                        rows_updated=0,
                        error_message=error_text,
                    )
                    conn.commit()
                except Exception:
                    LOGGER.exception("Failed to update actuals_writer_runs after cycle error.")
                raise
        finally:
            try:
                release_advisory_lock(conn, config.writer_lock_key)
                conn.commit()
            except Exception:
                LOGGER.exception(
                    "Failed to release advisory lock key=%s.",
                    config.writer_lock_key,
                )


def main() -> None:
    config = load_actuals_config()
    setup_actuals_logging(config.base_config.log_level)
    LOGGER.info(
        "Actuals writer started with interval=%ss lock_key=%s source_table=%s target_field=%s",
        config.writer_interval_seconds,
        config.writer_lock_key,
        config.source_table,
        config.target_field,
    )

    while True:
        try:
            run_cycle()
        except Exception:
            LOGGER.exception("Cycle failed.")
        time.sleep(config.writer_interval_seconds)


if __name__ == "__main__":
    main()
