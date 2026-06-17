from __future__ import annotations

import unittest
from datetime import date

from battery_optimizer import ScheduleResult
from profitability_backtest import (
    _build_strategy_results,
    _strategy_to_dict,
    evaluate_schedule,
)


class ProfitabilityBacktestTests(unittest.TestCase):
    def test_evaluate_schedule_uses_discharge_minus_charge_and_price_scale(self) -> None:
        schedule = ScheduleResult(
            charge_kw=[40.0, 0.0],
            discharge_kw=[0.0, 20.0],
            soc_kwh=[10.0, 5.0],
            slot_minutes=15,
            objective_value=0.0,
            total_charge_kwh=10.0,
            total_discharge_kwh=5.0,
            full_cycles=0.1,
            status="optimal",
        )

        revenue = evaluate_schedule(schedule, [100.0, 200.0], price_scale=1000.0)

        self.assertAlmostEqual(revenue, 0.0)

    def test_strategy_results_compare_to_perfect_and_mladen(self) -> None:
        day1 = date(2026, 6, 9)
        day2 = date(2026, 6, 10)
        results = _build_strategy_results(
            {
                "perfect": {day1: 10.0, day2: 20.0},
                "ml": {day1: 8.0, day2: 10.0},
                "mladen": {day1: 7.0, day2: 11.0},
            }
        )

        ml = next(row for row in results if row.name == "ml")
        payload = _strategy_to_dict(ml)

        self.assertAlmostEqual(payload["total"], 18.0)
        self.assertAlmostEqual(payload["pct_of_perfect"], 0.6)
        self.assertEqual(payload["days_won_vs_mladen"], 1)
        self.assertAlmostEqual(payload["worst_day_diff"], -1.0)
        self.assertAlmostEqual(payload["best_day_diff"], 1.0)
        self.assertEqual(payload["daily"], {"2026-06-09": 8.0, "2026-06-10": 10.0})


if __name__ == "__main__":
    unittest.main()
