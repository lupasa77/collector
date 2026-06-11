from __future__ import annotations

import os
import statistics
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch

from profile_pipeline import build_profile_forecast, generate_forecast


class FakeCursor:
    def __init__(self, rows):
        self._rows = list(rows)
        self.executed: list[dict[str, object]] = []

    def execute(self, query, params=()):
        self.executed.append({"query": str(query), "params": params})

    def fetchall(self):
        return list(self._rows)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class FakeConnection:
    def __init__(self, rows):
        self.cursor_obj = FakeCursor(rows)

    def cursor(self, cursor_factory=None):
        return self.cursor_obj


class ForecastCursor:
    def __init__(self, fetchone_values, fetchall_values):
        self._fetchone_values = list(fetchone_values)
        self._fetchall_values = list(fetchall_values)
        self.executed: list[dict[str, object]] = []

    def execute(self, query, params=()):
        self.executed.append({"query": str(query), "params": params})

    def fetchone(self):
        if self._fetchone_values:
            return self._fetchone_values.pop(0)
        return None

    def fetchall(self):
        if self._fetchall_values:
            return list(self._fetchall_values.pop(0))
        return []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class ForecastConnection:
    def __init__(self, fetchone_values, fetchall_values):
        self.cursor_obj = ForecastCursor(fetchone_values, fetchall_values)
        self.committed = False

    def cursor(self, cursor_factory=None):
        return self.cursor_obj

    def commit(self):
        self.committed = True


def make_day_rows(delivery_date: date, base_price: float, hours: range | None = None) -> list[dict[str, object]]:
    hour_range = hours if hours is not None else range(24)
    return [
        {
            "time_slot": datetime(
                delivery_date.year,
                delivery_date.month,
                delivery_date.day,
                hour,
                tzinfo=timezone.utc,
            ),
            "price": float(base_price + hour),
        }
        for hour in hour_range
    ]


class ProfileForecastTests(unittest.TestCase):
    def test_build_profile_forecast_uses_historical_medians_for_2025_date(self) -> None:
        delivery_date = date(2025, 5, 20)
        rows: list[dict[str, object]] = []
        similar_day_bases: list[float] = []
        offset = 1

        while len(similar_day_bases) < 11:
            current_date = delivery_date - timedelta(days=offset)
            offset += 1
            if current_date.weekday() >= 5:
                rows.extend(make_day_rows(current_date, 5000.0))
                continue
            base_price = 100.0 + len(similar_day_bases)
            similar_day_bases.append(base_price)
            rows.extend(make_day_rows(current_date, base_price))

        incomplete_day = delivery_date - timedelta(days=offset)
        while incomplete_day.weekday() >= 5:
            offset += 1
            incomplete_day = delivery_date - timedelta(days=offset)
        rows.extend(make_day_rows(incomplete_day, 999.0, hours=range(23)))

        old_day = delivery_date - timedelta(days=90)
        if old_day.weekday() < 5:
            rows.extend(make_day_rows(old_day, 9999.0))

        conn = FakeConnection(rows)
        with patch.dict(
            os.environ,
            {"PROFILE_FORECAST_LOOKBACK_DAYS": "56", "PROFILE_FORECAST_MIN_SIMILAR_DAYS": "10"},
            clear=False,
        ):
            forecast = build_profile_forecast(conn, delivery_date)

        expected = [
            float(statistics.median([base + hour for base in similar_day_bases]))
            for hour in range(24)
        ]
        self.assertEqual(forecast, expected)

        executed = conn.cursor_obj.executed
        self.assertEqual(len(executed), 1)
        normalized_sql = " ".join(str(executed[0]["query"]).split())
        self.assertIn("time_slot::date < %s", normalized_sql)
        self.assertEqual(
            executed[0]["params"],
            (delivery_date - timedelta(days=57), delivery_date),
        )

    def test_build_profile_forecast_returns_none_when_history_is_too_short(self) -> None:
        delivery_date = date(2026, 5, 19)
        rows: list[dict[str, object]] = []
        offset = 1

        similar_days_added = 0
        while similar_days_added < 9:
            current_date = delivery_date - timedelta(days=offset)
            offset += 1
            if current_date.weekday() >= 5:
                continue
            rows.extend(make_day_rows(current_date, 200.0 + similar_days_added))
            similar_days_added += 1

        with patch.dict(
            os.environ,
            {"PROFILE_FORECAST_LOOKBACK_DAYS": "56", "PROFILE_FORECAST_MIN_SIMILAR_DAYS": "10"},
            clear=False,
        ):
            forecast = build_profile_forecast(FakeConnection(rows), delivery_date)
        self.assertIsNone(forecast)

    def test_build_profile_forecast_raises_when_delivery_day_leaks_into_history(self) -> None:
        delivery_date = date(2026, 5, 6)
        conn = FakeConnection(make_day_rows(delivery_date, 3177.0))

        with patch.dict(
            os.environ,
            {"PROFILE_FORECAST_LOOKBACK_DAYS": "56", "PROFILE_FORECAST_MIN_SIMILAR_DAYS": "10"},
            clear=False,
        ):
            with self.assertRaisesRegex(ValueError, "Leakage detected"):
                build_profile_forecast(conn, delivery_date)

        normalized_sql = " ".join(str(conn.cursor_obj.executed[0]["query"]).split())
        self.assertIn("time_slot::date < %s", normalized_sql)

    def test_build_profile_forecast_raises_when_cutoff_would_see_future(self) -> None:
        delivery_date = date(2026, 5, 6)
        conn = FakeConnection([])

        with self.assertRaisesRegex(ValueError, "Leakage detected"):
            build_profile_forecast(
                conn,
                delivery_date,
                as_of_cutoff=datetime(2026, 5, 11, 0, 0, tzinfo=timezone.utc),
            )

    def test_build_profile_forecast_raises_when_published_after_cutoff_leaks(self) -> None:
        delivery_date = date(2026, 5, 6)
        historical_date = date(2026, 5, 5)
        rows = make_day_rows(historical_date, 100.0)
        rows[0]["published_at"] = datetime(2026, 5, 5, 13, 0, tzinfo=timezone.utc)
        conn = FakeConnection(rows)

        with patch.dict(
            os.environ,
            {"PROFILE_FORECAST_LOOKBACK_DAYS": "56", "PROFILE_FORECAST_MIN_SIMILAR_DAYS": "10"},
            clear=False,
        ):
            with self.assertRaisesRegex(ValueError, "Leakage detected"):
                build_profile_forecast(
                    conn,
                    delivery_date,
                    as_of_cutoff=datetime(2026, 5, 5, 12, 0, tzinfo=timezone.utc),
                )

        normalized_sql = " ".join(str(conn.cursor_obj.executed[0]["query"]).split())
        self.assertIn("published_at <= %s", normalized_sql)

    def test_generate_forecast_rebuilds_profiles_when_missing(self) -> None:
        cutoff_utc = datetime(2026, 6, 4, 9, 0, tzinfo=timezone.utc)
        conn = ForecastConnection(
            fetchone_values=[None],
            fetchall_values=[
                [
                    {"hour_utc": hour, "price_median": float(100 + hour), "sample_days": 12}
                    for hour in range(24)
                ]
            ],
        )

        with patch("profile_pipeline._pick_profile_group", side_effect=[("weekday", "missing"), ("weekday", "base")]) as pick_mock, patch(
            "profile_pipeline.build_profiles",
            return_value={"status": "ok", "profiles_built": 2},
        ) as rebuild_mock:
            result = generate_forecast(conn, cutoff_utc)

        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["profile_group_used"], "weekday")
        self.assertTrue(result["rebuild_attempted"])
        self.assertEqual(result["rebuild_result"], {"status": "ok", "profiles_built": 2})
        self.assertEqual(pick_mock.call_count, 2)
        rebuild_mock.assert_called_once_with(conn, cutoff_utc=cutoff_utc)
        self.assertTrue(conn.committed)

    def test_generate_forecast_returns_message_when_profiles_still_missing_after_rebuild(self) -> None:
        cutoff_utc = datetime(2026, 6, 4, 9, 0, tzinfo=timezone.utc)
        conn = ForecastConnection(fetchone_values=[None], fetchall_values=[])

        with patch("profile_pipeline._pick_profile_group", side_effect=[("weekday", "missing"), ("weekday", "missing")]), patch(
            "profile_pipeline.build_profiles",
            return_value={"status": "no_data", "profiles_built": 0},
        ):
            result = generate_forecast(conn, cutoff_utc)

        self.assertEqual(result["status"], "no_profile")
        self.assertTrue(result["rebuild_attempted"])
        self.assertEqual(result["rebuild_result"], {"status": "no_data", "profiles_built": 0})
        self.assertIn("Profiles are not available yet", result["message"])


if __name__ == "__main__":
    unittest.main()
