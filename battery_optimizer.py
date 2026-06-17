"""LP-based battery charge/discharge optimizer (15-min slots by default).

Maximize arbitrage profit subject to physical battery constraints.
No ML inside — prices are supplied by the caller.

Solvers: PuLP (preferred, optional install) → scipy.optimize.linprog (built-in fallback).
"""
from __future__ import annotations

import math
from dataclasses import dataclass

__all__ = ["BatterySpec", "ScheduleResult", "optimize_schedule"]


@dataclass(frozen=True)
class BatterySpec:
    energy_nominal_kwh: float
    power_max_kw: float
    soc_min_kwh: float
    soc_max_kwh: float
    eta_roundtrip: float = 0.88
    cycle_cost_per_kwh: float = 0.0


@dataclass
class ScheduleResult:
    charge_kw: list[float]
    discharge_kw: list[float]
    soc_kwh: list[float]
    slot_minutes: int
    objective_value: float
    total_charge_kwh: float
    total_discharge_kwh: float
    full_cycles: float
    status: str


def optimize_schedule(
    prices: list[float],
    spec: BatterySpec,
    slot_minutes: int = 15,
    soc_initial_kwh: float | None = None,
    soc_final_kwh: float | None = None,
) -> ScheduleResult:
    """Return the profit-maximising charge/discharge schedule.

    Args:
        prices: energy price per unit for each time slot (any consistent unit,
                e.g. BGN/MWh from ibex_actual_prices).
        spec: physical battery parameters.
        slot_minutes: slot duration in minutes (default 15).
        soc_initial_kwh: SoC at start of horizon (default: spec.soc_min_kwh).
        soc_final_kwh: required SoC at end of horizon (default: unconstrained).

    Returns:
        ScheduleResult with charge_kw / discharge_kw as grid-side power, kW.
        objective_value is in price_unit * kWh (e.g. BGN if price in BGN/kWh,
        or BGN/1000 if price in BGN/MWh — same ratio as profitability.py).
    """
    if not prices:
        return ScheduleResult(
            charge_kw=[],
            discharge_kw=[],
            soc_kwh=[],
            slot_minutes=slot_minutes,
            objective_value=0.0,
            total_charge_kwh=0.0,
            total_discharge_kwh=0.0,
            full_cycles=0.0,
            status="optimal",
        )

    try:
        return _solve_pulp(prices, spec, slot_minutes, soc_initial_kwh, soc_final_kwh)
    except ImportError:
        return _solve_scipy(prices, spec, slot_minutes, soc_initial_kwh, soc_final_kwh)


# ---------------------------------------------------------------------------
# PuLP solver
# ---------------------------------------------------------------------------

def _solve_pulp(
    prices: list[float],
    spec: BatterySpec,
    slot_minutes: int,
    soc_initial_kwh: float | None,
    soc_final_kwh: float | None,
) -> ScheduleResult:
    import pulp  # type: ignore[import]

    T = len(prices)
    dt = slot_minutes / 60.0
    eta_c = math.sqrt(spec.eta_roundtrip)
    eta_d = math.sqrt(spec.eta_roundtrip)
    soc0 = soc_initial_kwh if soc_initial_kwh is not None else spec.soc_min_kwh

    prob = pulp.LpProblem("battery_dispatch", pulp.LpMaximize)

    c = [pulp.LpVariable(f"c_{t}", lowBound=0, upBound=spec.power_max_kw) for t in range(T)]
    d = [pulp.LpVariable(f"d_{t}", lowBound=0, upBound=spec.power_max_kw) for t in range(T)]
    soc = [
        pulp.LpVariable(f"soc_{t}", lowBound=spec.soc_min_kwh, upBound=spec.soc_max_kwh)
        for t in range(T)
    ]

    prob += pulp.lpSum(
        (d[t] - c[t]) * prices[t] * dt - spec.cycle_cost_per_kwh * d[t] * dt
        for t in range(T)
    )

    for t in range(T):
        soc_prev = soc0 if t == 0 else soc[t - 1]
        prob += soc[t] == soc_prev + c[t] * eta_c * dt - d[t] * (1.0 / eta_d) * dt

    if soc_final_kwh is not None:
        prob += soc[T - 1] == soc_final_kwh

    prob.solve(pulp.PULP_CBC_CMD(msg=0))

    if prob.status != 1:
        status = pulp.LpStatus[prob.status].lower()
        return _empty_result(T, soc0, slot_minutes, status)

    charge_kw = [max(0.0, pulp.value(c[t])) for t in range(T)]
    discharge_kw = [max(0.0, pulp.value(d[t])) for t in range(T)]
    soc_kwh = [pulp.value(soc[t]) for t in range(T)]
    return _build_result(charge_kw, discharge_kw, soc_kwh, dt, spec, slot_minutes,
                         float(pulp.value(prob.objective)), "optimal")


# ---------------------------------------------------------------------------
# scipy solver (fallback)
# ---------------------------------------------------------------------------

def _solve_scipy(
    prices: list[float],
    spec: BatterySpec,
    slot_minutes: int,
    soc_initial_kwh: float | None,
    soc_final_kwh: float | None,
) -> ScheduleResult:
    import numpy as np
    from scipy.optimize import linprog  # type: ignore[import]

    T = len(prices)
    dt = slot_minutes / 60.0
    eta_c = math.sqrt(spec.eta_roundtrip)
    eta_d = math.sqrt(spec.eta_roundtrip)
    soc0 = soc_initial_kwh if soc_initial_kwh is not None else spec.soc_min_kwh

    # Variable layout: [c_0..c_{T-1}, d_0..d_{T-1}, soc_0..soc_{T-1}]
    # linprog minimises, so negate revenue objective.
    c_obj = np.zeros(3 * T)
    for t in range(T):
        c_obj[t] = prices[t] * dt                                        # cost of charge
        c_obj[T + t] = (-prices[t] + spec.cycle_cost_per_kwh) * dt       # -revenue of discharge

    bounds = (
        [(0.0, spec.power_max_kw)] * T
        + [(0.0, spec.power_max_kw)] * T
        + [(spec.soc_min_kwh, spec.soc_max_kwh)] * T
    )

    # Equality constraints — SoC dynamics
    # soc[t] = soc[t-1] + c[t]*eta_c*dt - d[t]/eta_d*dt
    # → soc[t] - c[t]*eta_c*dt + d[t]/eta_d*dt - soc[t-1] = 0  (0 for t>0, soc0 for t=0)
    rows: list[np.ndarray] = []
    b_eq: list[float] = []
    for t in range(T):
        row = np.zeros(3 * T)
        row[t] = -eta_c * dt          # c[t]
        row[T + t] = dt / eta_d       # d[t]
        row[2 * T + t] = 1.0          # soc[t]
        if t > 0:
            row[2 * T + t - 1] = -1.0  # -soc[t-1]
        rows.append(row)
        b_eq.append(soc0 if t == 0 else 0.0)

    if soc_final_kwh is not None:
        row = np.zeros(3 * T)
        row[2 * T + T - 1] = 1.0
        rows.append(row)
        b_eq.append(soc_final_kwh)

    A_eq = np.array(rows)
    b_eq_arr = np.array(b_eq)

    res = linprog(c_obj, A_eq=A_eq, b_eq=b_eq_arr, bounds=bounds, method="highs")

    if res.status != 0:
        _SCIPY_STATUS = {1: "infeasible", 2: "unbounded", 3: "iteration_limit", 4: "numerical_error"}
        status = _SCIPY_STATUS.get(res.status, f"scipy_status_{res.status}")
        return _empty_result(T, soc0, slot_minutes, status)

    x = res.x
    charge_kw = [max(0.0, float(x[t])) for t in range(T)]
    discharge_kw = [max(0.0, float(x[T + t])) for t in range(T)]
    soc_kwh = [float(x[2 * T + t]) for t in range(T)]
    return _build_result(charge_kw, discharge_kw, soc_kwh, dt, spec, slot_minutes,
                         float(-res.fun), "optimal")


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _build_result(
    charge_kw: list[float],
    discharge_kw: list[float],
    soc_kwh: list[float],
    dt: float,
    spec: BatterySpec,
    slot_minutes: int,
    objective_value: float,
    status: str,
) -> ScheduleResult:
    total_charge_kwh = sum(charge_kw) * dt
    total_discharge_kwh = sum(discharge_kw) * dt
    usable_kwh = spec.soc_max_kwh - spec.soc_min_kwh
    full_cycles = total_discharge_kwh / usable_kwh if usable_kwh > 0 else 0.0
    return ScheduleResult(
        charge_kw=charge_kw,
        discharge_kw=discharge_kw,
        soc_kwh=soc_kwh,
        slot_minutes=slot_minutes,
        objective_value=objective_value,
        total_charge_kwh=total_charge_kwh,
        total_discharge_kwh=total_discharge_kwh,
        full_cycles=full_cycles,
        status=status,
    )


def _empty_result(T: int, soc0: float, slot_minutes: int, status: str) -> ScheduleResult:
    return ScheduleResult(
        charge_kw=[0.0] * T,
        discharge_kw=[0.0] * T,
        soc_kwh=[soc0] * T,
        slot_minutes=slot_minutes,
        objective_value=0.0,
        total_charge_kwh=0.0,
        total_discharge_kwh=0.0,
        full_cycles=0.0,
        status=status,
    )
