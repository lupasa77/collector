from __future__ import annotations

import argparse
from datetime import datetime, timezone
import logging
from typing import Any

from actuals_common import (
    build_backfill_rows,
    detect_gap_sequences,
    ensure_actuals_schema,
    fetch_all_actual_time_slots,
    fetch_actuals_table_summary,
    fetch_closed_source_rows,
    fetch_latest_closed_history_rows,
    insert_backfill_rows,
    load_actuals_config,
    merge_backfill_sources,
    setup_actuals_logging,
)
from db import create_connection


LOGGER = logging.getLogger("ibex-actuals-backfill")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "One-off historical backfill for ibex_actual_prices. "
            "History rows win when available; source table fills the older uncovered range."
        )
    )
    parser.add_argument(
        "--publish-lag-minutes",
        type=int,
        default=None,
        help="Conservative published_at lag from time_slot. Defaults to market-specific safe lag.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Compute the backfill report without writing into the actuals table.",
    )
    return parser


def _serialize_summary(summary: dict[str, Any]) -> list[str]:
    lines = [
        f"candidate_rows={summary['candidate_rows']}",
        f"prepared_rows={summary['prepared_rows']}",
        f"inserted_rows={summary['inserted_rows']}",
        f"existing_rows_after={summary['existing_rows_after']}",
        f"history_rows={summary['history_rows']}",
        f"source_rows={summary['source_rows']}",
        f"history_wins={summary['history_wins']}",
        f"source_fallback_rows={summary['source_fallback_rows']}",
        f"invalid_published_at_rows={summary['invalid_published_at_rows']}",
        f"period_min_time_slot={summary['period_min_time_slot']}",
        f"period_max_time_slot={summary['period_max_time_slot']}",
        f"gap_count={summary['gap_count']}",
        f"missing_slot_count={summary['missing_slot_count']}",
    ]
    samples = summary.get("gap_samples") or []
    if samples:
        lines.append(f"gap_samples={samples}")
    return lines


def run_backfill(*, publish_lag_minutes: int | None = None, dry_run: bool = False) -> dict[str, Any]:
    config = load_actuals_config()
    setup_actuals_logging(config.base_config.log_level)
    now_utc = datetime.now(timezone.utc)
    lag_minutes = publish_lag_minutes or config.backfill_publish_lag_minutes

    LOGGER.info(
        "Backfill started. source_table=%s history_table=%s target_field=%s lag=%sm dry_run=%s",
        config.source_table,
        config.history_table,
        config.target_field,
        lag_minutes,
        dry_run,
    )

    with create_connection(config.base_config) as conn:
        ensure_actuals_schema(conn, config)
        conn.commit()

        before_summary = fetch_actuals_table_summary(conn, config)
        history_rows = fetch_latest_closed_history_rows(conn, config, now_utc)
        source_rows = fetch_closed_source_rows(conn, config, now_utc)
        merged_rows = merge_backfill_sources(history_rows, source_rows)
        prepared_rows, violations = build_backfill_rows(merged_rows, lag_minutes)

        if not dry_run:
            insert_backfill_rows(conn, config, prepared_rows)
            conn.commit()

        after_summary = fetch_actuals_table_summary(conn, config)
        actual_time_slots = fetch_all_actual_time_slots(conn, config)

    history_slots = {row["time_slot"] for row in history_rows if row.get("time_slot") is not None}
    report_time_slots = actual_time_slots or [row["time_slot"] for row in prepared_rows]
    gap_report = detect_gap_sequences(report_time_slots, config.granularity_minutes)
    summary = {
        "candidate_rows": len(merged_rows),
        "prepared_rows": len(prepared_rows),
        "inserted_rows": int(after_summary["row_count"]) - int(before_summary["row_count"]) if not dry_run else 0,
        "existing_rows_after": int(after_summary["row_count"]),
        "history_rows": len(history_rows),
        "source_rows": len(source_rows),
        "history_wins": sum(1 for row in prepared_rows if row.get("source_kind") == "history_latest"),
        "source_fallback_rows": sum(1 for row in prepared_rows if row.get("source_kind") == "source_table"),
        "invalid_published_at_rows": len(violations) + int(after_summary["invalid_published_at_rows"]),
        "period_min_time_slot": report_time_slots[0].isoformat() if report_time_slots else None,
        "period_max_time_slot": report_time_slots[-1].isoformat() if report_time_slots else None,
        "gap_count": gap_report["gap_count"],
        "missing_slot_count": gap_report["missing_slot_count"],
        "gap_samples": gap_report["samples"],
        "dry_run": dry_run,
        "used_publish_lag_minutes": lag_minutes,
        "history_overlap_rows": len(history_slots),
    }

    LOGGER.info("Backfill finished.")
    for line in _serialize_summary(summary):
        LOGGER.info("  %s", line)
    return summary


def main() -> None:
    parser = _build_parser()
    args = parser.parse_args()
    summary = run_backfill(
        publish_lag_minutes=args.publish_lag_minutes,
        dry_run=bool(args.dry_run),
    )
    print("Backfill report:")
    for line in _serialize_summary(summary):
        print(f"  {line}")


if __name__ == "__main__":
    main()
