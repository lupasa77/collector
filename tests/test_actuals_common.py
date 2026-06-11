from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from actuals_common import (
    build_backfill_rows,
    detect_gap_sequences,
    merge_backfill_sources,
    select_forward_candidates,
    slot_is_closed,
)


class ActualsCommonTests(unittest.TestCase):
    def test_slot_is_closed_uses_slot_end_not_slot_start(self) -> None:
        time_slot = datetime(2026, 5, 26, 12, 0, tzinfo=timezone.utc)
        self.assertFalse(
            slot_is_closed(
                time_slot,
                datetime(2026, 5, 26, 12, 14, tzinfo=timezone.utc),
                15,
            )
        )
        self.assertTrue(
            slot_is_closed(
                time_slot,
                datetime(2026, 5, 26, 12, 15, tzinfo=timezone.utc),
                15,
            )
        )

    def test_merge_backfill_sources_prefers_history_revision(self) -> None:
        slot = datetime(2026, 5, 26, 12, 0, tzinfo=timezone.utc)
        rows = merge_backfill_sources(
            history_rows=[{"time_slot": slot, "price": 200.0}],
            source_rows=[
                {"time_slot": slot, "price": 100.0},
                {"time_slot": slot - timedelta(minutes=15), "price": 90.0},
            ],
        )

        self.assertEqual(len(rows), 2)
        by_slot = {row["time_slot"]: row for row in rows}
        self.assertEqual(by_slot[slot]["price"], 200.0)
        self.assertEqual(by_slot[slot]["source_kind"], "history_latest")
        self.assertEqual(by_slot[slot - timedelta(minutes=15)]["source_kind"], "source_table")

    def test_build_backfill_rows_sets_published_at_from_lag(self) -> None:
        slot = datetime(2026, 5, 26, 12, 0, tzinfo=timezone.utc)
        prepared, violations = build_backfill_rows(
            [{"time_slot": slot, "price": 123.0, "source_kind": "history_latest"}],
            publish_lag_minutes=30,
        )

        self.assertEqual(len(prepared), 1)
        self.assertEqual(prepared[0]["published_at"], slot + timedelta(minutes=30))
        self.assertEqual(violations, [])

    def test_detect_gap_sequences_counts_missing_slots(self) -> None:
        slots = [
            datetime(2026, 5, 26, 12, 0, tzinfo=timezone.utc),
            datetime(2026, 5, 26, 12, 15, tzinfo=timezone.utc),
            datetime(2026, 5, 26, 13, 0, tzinfo=timezone.utc),
        ]
        report = detect_gap_sequences(slots, granularity_minutes=15)

        self.assertEqual(report["gap_count"], 1)
        self.assertEqual(report["missing_slot_count"], 2)

    def test_select_forward_candidates_separates_inserts_and_updates(self) -> None:
        slot_a = datetime(2026, 5, 26, 12, 0, tzinfo=timezone.utc)
        slot_b = datetime(2026, 5, 26, 12, 15, tzinfo=timezone.utc)
        slot_c = datetime(2026, 5, 26, 12, 30, tzinfo=timezone.utc)
        latest_history_rows = [
            {"time_slot": slot_a, "price": 100.0},
            {"time_slot": slot_b, "price": 200.0},
            {"time_slot": slot_c, "price": 300.0},
        ]
        existing_actuals = {
            slot_a: {"price": 100.0},
            slot_b: {"price": 190.0},
        }

        candidates, inserts, updates = select_forward_candidates(latest_history_rows, existing_actuals)

        self.assertEqual(inserts, 1)
        self.assertEqual(updates, 1)
        self.assertEqual({row["time_slot"] for row in candidates}, {slot_b, slot_c})


if __name__ == "__main__":
    unittest.main()
