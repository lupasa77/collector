from __future__ import annotations

import unittest
from datetime import date, datetime, timezone

from mladen_reader import SlotRecord, read_mladen_operation


class FakeCursor:
    def __init__(self, conn):
        self.conn = conn
        self.rows = []

    def execute(self, query, params=()):
        text = " ".join(str(query).split())
        if text.startswith("SELECT 1 FROM public.archive WHERE topic LIKE"):
            prefix = params[0][:-1]
            self.rows = [(1,)] if any(topic.startswith(prefix) for topic in self.conn.rows_by_topic) else []
        elif text.startswith("SELECT 1 FROM public.archive WHERE topic ="):
            self.rows = [(1,)] if params[0] in self.conn.rows_by_topic else []
        elif text.startswith("SELECT tmstamp, value, quality"):
            topic, start, end = params
            self.rows = [
                row
                for row in self.conn.rows_by_topic.get(topic, [])
                if start <= row["tmstamp"] < end
            ]
        elif text.startswith("SELECT value FROM public.archive WHERE topic"):
            topic, quality = params
            self.rows = [
                row
                for row in self.conn.rows_by_topic.get(topic, [])
                if row.get("quality") == quality and row.get("value") is not None
            ][-1:]
        elif text.startswith("SELECT MAX(ABS(value)) FROM public.archive WHERE topic"):
            topic, quality = params
            values = [
                abs(row["value"])
                for row in self.conn.rows_by_topic.get(topic, [])
                if row.get("quality") == quality and row.get("value") is not None
            ]
            self.rows = [(max(values),)] if values else [(None,)]
        else:
            raise AssertionError(f"Unexpected query: {query}")

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return list(self.rows)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class FakeConnection:
    def __init__(self, rows_by_topic):
        self.rows_by_topic = rows_by_topic

    def cursor(self, cursor_factory=None):
        return FakeCursor(self)


class MladenReaderTests(unittest.TestCase):
    def test_reads_96_utc_slots_and_integrates_positive_and_negative_power(self) -> None:
        conn = FakeConnection(
            {
                "P0001H01/CMU001/Ptot": [
                    {"tmstamp": datetime(2026, 6, 9, 0, 0), "value": 10.0, "quality": 0},
                    {"tmstamp": datetime(2026, 6, 9, 0, 5), "value": -5.0, "quality": 0},
                    {"tmstamp": datetime(2026, 6, 9, 0, 10), "value": 20.0, "quality": 0},
                ],
                "P0001H01/CMU001/StorageSOC": [
                    {"tmstamp": datetime(2026, 6, 9, 0, 10), "value": 55.0, "quality": 0},
                ],
            }
        )

        rows = read_mladen_operation(conn, date(2026, 6, 9), date(2026, 6, 9))

        self.assertEqual(len(rows), 96)
        self.assertEqual(
            rows[0],
            SlotRecord(
                slot_start_utc=datetime(2026, 6, 9, 0, 0, tzinfo=timezone.utc),
                charge_kwh=2.5,
                discharge_kwh=5.0 / 12.0,
                charge_kw=10.0,
                discharge_kw=5.0 / 3.0,
                soc_pct=55.0,
                quality_ok=True,
            ),
        )
        self.assertFalse(rows[1].quality_ok)

    def test_default_path_falls_back_to_discovered_prefix(self) -> None:
        conn = FakeConnection(
            {
                "P0001H01/CMU001/Ptot": [
                    {"tmstamp": datetime(2026, 6, 9, 0, 0), "value": 12.0, "quality": 0},
                ],
            }
        )

        rows = read_mladen_operation(conn, date(2026, 6, 9), date(2026, 6, 9))

        self.assertEqual(rows[0].charge_kwh, 3.0)
        self.assertTrue(rows[0].quality_ok)

    def test_idle_threshold_zeroes_near_zero_average_power(self) -> None:
        conn = FakeConnection(
            {
                "P0001H01/CMU001/Ptot": [
                    {"tmstamp": datetime(2026, 6, 9, 3, 45), "value": -0.27, "quality": 0},
                    {"tmstamp": datetime(2026, 6, 9, 3, 50), "value": -0.29, "quality": 0},
                    {"tmstamp": datetime(2026, 6, 9, 3, 55), "value": -0.28, "quality": 0},
                    {"tmstamp": datetime(2026, 6, 9, 4, 15), "value": -30.0, "quality": 0},
                ],
            }
        )

        rows = read_mladen_operation(
            conn,
            date(2026, 6, 9),
            date(2026, 6, 9),
            idle_threshold_kw=1.0,
        )

        idle_slot = rows[15]
        active_slot = rows[17]
        self.assertEqual(idle_slot.discharge_kwh, 0.0)
        self.assertTrue(idle_slot.quality_ok)
        self.assertEqual(active_slot.discharge_kwh, 7.5)

    def test_watt_scaled_ptot_is_normalized_to_kw_before_integration(self) -> None:
        conn = FakeConnection(
            {
                "P0104H01/CMU001/Ptot": [
                    {"tmstamp": datetime(2026, 6, 9, 0, 0), "value": 97000.0, "quality": 0},
                    {"tmstamp": datetime(2026, 6, 9, 0, 5), "value": -48000.0, "quality": 0},
                    {"tmstamp": datetime(2026, 6, 9, 0, 10), "value": 95000.0, "quality": 0},
                ],
            }
        )

        rows = read_mladen_operation(conn, date(2026, 6, 9), date(2026, 6, 9))

        self.assertAlmostEqual(rows[0].charge_kwh, 16.0)
        self.assertAlmostEqual(rows[0].discharge_kwh, 4.0)


if __name__ == "__main__":
    unittest.main()
