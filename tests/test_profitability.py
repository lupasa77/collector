from __future__ import annotations

import unittest
from datetime import datetime, timezone

from mladen_reader import SlotRecord
from profitability import compute_mladen_revenue


class FakeCursor:
    def __init__(self, rows):
        self.source_rows = rows
        self.rows = []

    def execute(self, query, params=()):
        start, end = params
        self.rows = [
            row
            for row in self.source_rows
            if start <= row["time_slot"].replace(tzinfo=timezone.utc) < end
        ]

    def fetchall(self):
        return list(self.rows)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class FakeConnection:
    def __init__(self, rows):
        self.rows = rows

    def cursor(self, cursor_factory=None):
        return FakeCursor(self.rows)


class ProfitabilityTests(unittest.TestCase):
    def test_compute_mladen_revenue_uses_actual_prices_converts_mwh_and_counts_missing_slots(self) -> None:
        slots = [
            SlotRecord(
                slot_start_utc=datetime(2026, 6, 9, 0, 0, tzinfo=timezone.utc),
                charge_kwh=10.0,
                discharge_kwh=0.0,
                charge_kw=40.0,
                discharge_kw=0.0,
                soc_pct=50.0,
                quality_ok=True,
            ),
            SlotRecord(
                slot_start_utc=datetime(2026, 6, 9, 0, 15, tzinfo=timezone.utc),
                charge_kwh=0.0,
                discharge_kwh=20.0,
                charge_kw=0.0,
                discharge_kw=80.0,
                soc_pct=40.0,
                quality_ok=True,
            ),
            SlotRecord(
                slot_start_utc=datetime(2026, 6, 9, 0, 30, tzinfo=timezone.utc),
                charge_kwh=0.0,
                discharge_kwh=5.0,
                charge_kw=0.0,
                discharge_kw=20.0,
                soc_pct=None,
                quality_ok=True,
            ),
        ]
        conn = FakeConnection(
            [
                {"time_slot": datetime(2026, 6, 9, 0, 0), "price": 100.0},
                {"time_slot": datetime(2026, 6, 9, 0, 15), "price": 200.0},
            ]
        )

        result = compute_mladen_revenue(conn, slots, rated_capacity=120.0, rated_power=50.0)

        self.assertEqual(result.slots_missing_price, 1)
        self.assertAlmostEqual(result.total_revenue, 3.0)
        self.assertAlmostEqual(result.total_charge_kwh, 10.0)
        self.assertAlmostEqual(result.total_discharge_kwh, 25.0)
        self.assertAlmostEqual(result.per_day[0].cycles, 25.0 / 120.0)
        self.assertEqual(result.rated_power, 50.0)


if __name__ == "__main__":
    unittest.main()
