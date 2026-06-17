from __future__ import annotations

import unittest

from battery_optimizer import BatterySpec, ScheduleResult, optimize_schedule

# Typical 1 MWh / 500 kW battery with 88 % roundtrip
SPEC = BatterySpec(
    energy_nominal_kwh=1000.0,
    power_max_kw=500.0,
    soc_min_kwh=50.0,
    soc_max_kwh=950.0,
    eta_roundtrip=0.88,
)


class TestOptimizeSchedule(unittest.TestCase):

    # ------------------------------------------------------------------
    # basic structural checks
    # ------------------------------------------------------------------

    def test_empty_prices_returns_empty_result(self) -> None:
        r = optimize_schedule([], SPEC)
        self.assertEqual(r.status, "optimal")
        self.assertEqual(r.charge_kw, [])
        self.assertEqual(r.discharge_kw, [])
        self.assertAlmostEqual(r.objective_value, 0.0)

    def test_result_length_matches_prices(self) -> None:
        prices = [100.0] * 96
        r = optimize_schedule(prices, SPEC)
        self.assertEqual(len(r.charge_kw), 96)
        self.assertEqual(len(r.discharge_kw), 96)
        self.assertEqual(len(r.soc_kwh), 96)
        self.assertEqual(r.slot_minutes, 15)

    # ------------------------------------------------------------------
    # optimality: buy low, sell high
    # ------------------------------------------------------------------

    def test_charges_in_cheap_slot_discharges_in_expensive_slot(self) -> None:
        # 4 slots: cheap / neutral / neutral / expensive
        prices = [10.0, 50.0, 50.0, 200.0]
        spec = BatterySpec(
            energy_nominal_kwh=100.0,
            power_max_kw=100.0,
            soc_min_kwh=0.0,
            soc_max_kwh=100.0,
            eta_roundtrip=1.0,  # lossless for clarity
        )
        r = optimize_schedule(prices, spec, slot_minutes=60, soc_initial_kwh=0.0)
        self.assertEqual(r.status, "optimal")
        # Should charge in slot 0 (price=10) and discharge in slot 3 (price=200)
        self.assertGreater(r.charge_kw[0], 0.0)
        self.assertAlmostEqual(r.discharge_kw[0], 0.0, places=4)
        self.assertGreater(r.discharge_kw[3], 0.0)
        self.assertAlmostEqual(r.charge_kw[3], 0.0, places=4)
        self.assertGreater(r.objective_value, 0.0)

    def test_no_arbitrage_when_all_prices_equal(self) -> None:
        # With symmetric efficiency losses, equal prices → no action profitable
        prices = [100.0] * 4
        r = optimize_schedule(prices, SPEC, slot_minutes=60)
        self.assertEqual(r.status, "optimal")
        self.assertAlmostEqual(r.total_charge_kwh, 0.0, places=4)
        self.assertAlmostEqual(r.total_discharge_kwh, 0.0, places=4)

    # ------------------------------------------------------------------
    # SoC & power constraints
    # ------------------------------------------------------------------

    def test_soc_stays_within_bounds(self) -> None:
        prices = [float(i) for i in range(96)]
        r = optimize_schedule(prices, SPEC)
        for soc in r.soc_kwh:
            self.assertGreaterEqual(soc, SPEC.soc_min_kwh - 1e-6)
            self.assertLessEqual(soc, SPEC.soc_max_kwh + 1e-6)

    def test_power_stays_within_bounds(self) -> None:
        prices = [float(i) for i in range(96)]
        r = optimize_schedule(prices, SPEC)
        for c, d in zip(r.charge_kw, r.discharge_kw):
            self.assertGreaterEqual(c, -1e-6)
            self.assertLessEqual(c, SPEC.power_max_kw + 1e-6)
            self.assertGreaterEqual(d, -1e-6)
            self.assertLessEqual(d, SPEC.power_max_kw + 1e-6)

    def test_soc_final_constraint_respected(self) -> None:
        prices = [100.0, 200.0, 300.0, 400.0]
        spec = BatterySpec(
            energy_nominal_kwh=200.0,
            power_max_kw=200.0,
            soc_min_kwh=0.0,
            soc_max_kwh=200.0,
            eta_roundtrip=1.0,
        )
        target_final_soc = 100.0
        r = optimize_schedule(
            prices, spec, slot_minutes=60,
            soc_initial_kwh=0.0, soc_final_kwh=target_final_soc,
        )
        self.assertEqual(r.status, "optimal")
        self.assertAlmostEqual(r.soc_kwh[-1], target_final_soc, places=4)

    # ------------------------------------------------------------------
    # energy accounting
    # ------------------------------------------------------------------

    def test_total_kwh_computed_correctly(self) -> None:
        prices = [10.0, 200.0]
        spec = BatterySpec(
            energy_nominal_kwh=100.0,
            power_max_kw=80.0,
            soc_min_kwh=0.0,
            soc_max_kwh=100.0,
            eta_roundtrip=1.0,
        )
        r = optimize_schedule(prices, spec, slot_minutes=60, soc_initial_kwh=0.0)
        # total_charge_kwh = sum(charge_kw) * dt; dt=1 h for 60-min slots
        expected_charge = sum(r.charge_kw) * 1.0
        expected_discharge = sum(r.discharge_kw) * 1.0
        self.assertAlmostEqual(r.total_charge_kwh, expected_charge, places=6)
        self.assertAlmostEqual(r.total_discharge_kwh, expected_discharge, places=6)

    def test_full_cycles_calculation(self) -> None:
        prices = [10.0, 200.0]
        spec = BatterySpec(
            energy_nominal_kwh=100.0,
            power_max_kw=100.0,
            soc_min_kwh=0.0,
            soc_max_kwh=100.0,
            eta_roundtrip=1.0,
        )
        r = optimize_schedule(prices, spec, slot_minutes=60, soc_initial_kwh=0.0)
        usable = spec.soc_max_kwh - spec.soc_min_kwh
        self.assertAlmostEqual(r.full_cycles, r.total_discharge_kwh / usable, places=6)

    # ------------------------------------------------------------------
    # cycle cost
    # ------------------------------------------------------------------

    def test_cycle_cost_reduces_discharge(self) -> None:
        prices = [10.0, 200.0]
        spec_nocost = BatterySpec(
            energy_nominal_kwh=100.0, power_max_kw=100.0,
            soc_min_kwh=0.0, soc_max_kwh=100.0,
            eta_roundtrip=1.0, cycle_cost_per_kwh=0.0,
        )
        spec_costly = BatterySpec(
            energy_nominal_kwh=100.0, power_max_kw=100.0,
            soc_min_kwh=0.0, soc_max_kwh=100.0,
            eta_roundtrip=1.0, cycle_cost_per_kwh=300.0,  # penalty > spread → no dispatch
        )
        r_no = optimize_schedule(prices, spec_nocost, slot_minutes=60, soc_initial_kwh=0.0)
        r_hi = optimize_schedule(prices, spec_costly, slot_minutes=60, soc_initial_kwh=0.0)
        # high cycle cost kills the trade
        self.assertGreater(r_no.total_discharge_kwh, r_hi.total_discharge_kwh)

    # ------------------------------------------------------------------
    # roundtrip efficiency
    # ------------------------------------------------------------------

    def test_efficiency_loss_reduces_profit_vs_lossless(self) -> None:
        prices = [10.0, 200.0]
        spec_lossless = BatterySpec(
            energy_nominal_kwh=100.0, power_max_kw=100.0,
            soc_min_kwh=0.0, soc_max_kwh=100.0, eta_roundtrip=1.0,
        )
        spec_lossy = BatterySpec(
            energy_nominal_kwh=100.0, power_max_kw=100.0,
            soc_min_kwh=0.0, soc_max_kwh=100.0, eta_roundtrip=0.80,
        )
        r_ll = optimize_schedule(prices, spec_lossless, slot_minutes=60, soc_initial_kwh=0.0)
        r_ls = optimize_schedule(prices, spec_lossy, slot_minutes=60, soc_initial_kwh=0.0)
        self.assertGreater(r_ll.objective_value, r_ls.objective_value - 1e-6)


if __name__ == "__main__":
    unittest.main()
