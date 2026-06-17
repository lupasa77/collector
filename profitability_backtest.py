from __future__ import annotations

import os
import random
from dataclasses import asdict, dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from psycopg2.extras import Json, RealDictCursor

from battery_optimizer import BatterySpec, ScheduleResult, optimize_schedule
from ml_config import load_ml_config
from ml_pipeline import predict_historical_slots
from mladen_reader import SLOT_MINUTES, read_mladen_operation
from profile_pipeline import build_profile_forecast


SPEC_120_50 = BatterySpec(
    energy_nominal_kwh=120.0,
    power_max_kw=50.0,
    soc_min_kwh=0.0,
    soc_max_kwh=120.0,
    eta_roundtrip=0.88,
)
STRATEGY_ORDER = ("perfect", "ml", "profile", "yesterday", "mladen", "random")
FORECAST_STRATEGIES = ("perfect", "ml", "profile", "yesterday", "random")
PRICE_SCALE_ENV = "PROFITABILITY_PRICE_SCALE"


@dataclass(frozen=True)
class StrategyResult:
    name: str
    daily: dict[date, float]
    total: float
    daily_mean: float
    pct_of_perfect: float | None
    days_won_vs_mladen: int
    worst_day_diff: float | None
    best_day_diff: float | None


def ensure_schema(conn) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS profitability_runs (
                id BIGSERIAL PRIMARY KEY,
                from_date DATE NOT NULL,
                to_date DATE NOT NULL,
                battery_json JSONB NOT NULL,
                price_scale DOUBLE PRECISION NOT NULL,
                seed INTEGER NOT NULL,
                skipped_days_json JSONB NOT NULL DEFAULT '[]'::jsonb,
                created_at TIMESTAMPTZ NOT NULL DEFAULT now()
            );
            """
        )
        cur.execute("COMMENT ON TABLE profitability_runs IS 'tag: ai';")
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS profitability_results (
                id BIGSERIAL PRIMARY KEY,
                run_id BIGINT NOT NULL REFERENCES profitability_runs(id) ON DELETE CASCADE,
                strategy TEXT NOT NULL,
                delivery_date DATE NOT NULL,
                revenue DOUBLE PRECISION NOT NULL,
                soc_start_kwh DOUBLE PRECISION,
                soc_end_kwh DOUBLE PRECISION,
                full_cycles DOUBLE PRECISION,
                UNIQUE(run_id, strategy, delivery_date)
            );
            """
        )
        cur.execute("COMMENT ON TABLE profitability_results IS 'tag: ai';")
        cur.execute(
            "CREATE INDEX IF NOT EXISTS idx_profitability_runs_created_at ON profitability_runs (created_at DESC);"
        )
        cur.execute(
            "CREATE INDEX IF NOT EXISTS idx_profitability_results_run_strategy ON profitability_results (run_id, strategy);"
        )
    conn.commit()


def evaluate_schedule(schedule: ScheduleResult, settlement_prices: list[float], price_scale: float | None = None) -> float:
    if len(schedule.charge_kw) != len(settlement_prices) or len(schedule.discharge_kw) != len(settlement_prices):
        raise ValueError("Schedule and price vector lengths must match.")
    scale = price_scale if price_scale is not None else get_price_scale()
    dt = schedule.slot_minutes / 60.0
    return sum(
        (schedule.discharge_kw[i] - schedule.charge_kw[i]) * dt * settlement_prices[i] / scale
        for i in range(len(settlement_prices))
    )


def get_price_scale() -> float:
    raw = os.getenv(PRICE_SCALE_ENV, "1000")
    try:
        value = float(raw)
    except ValueError as exc:
        raise RuntimeError(f"{PRICE_SCALE_ENV} must be numeric.") from exc
    if value <= 0:
        raise RuntimeError(f"{PRICE_SCALE_ENV} must be positive.")
    return value


def run_backtest(
    conn,
    elhim_conn,
    from_date: date,
    to_date: date,
    battery: BatterySpec = SPEC_120_50,
    seed: int = 42,
    run_id: int | None = None,
) -> dict[str, Any]:
    if to_date < from_date:
        raise ValueError("to_date must be greater than or equal to from_date.")

    ensure_schema(conn)
    price_scale = get_price_scale()
    skipped_days: list[dict[str, Any]] = []
    daily: dict[str, dict[date, float]] = {name: {} for name in STRATEGY_ORDER}
    row_details: list[dict[str, Any]] = []
    soc_carry = {name: battery.soc_min_kwh for name in FORECAST_STRATEGIES}

    day = from_date
    while day <= to_date:
        settlement = get_settlement_prices(conn, day)
        mladen_schedule = read_mladen_schedule(elhim_conn, day, battery)
        ml_curve = get_ml_forecast_prices(day)
        profile_curve = _expand_hourly_curve(build_profile_forecast(conn, day, as_of_cutoff=_day_cutoff(day)))
        yesterday_curve = get_settlement_prices(conn, day - timedelta(days=1))
        missing = [
            name
            for name, curve in (
                ("settlement", settlement),
                ("mladen", mladen_schedule),
                ("ml", ml_curve),
                ("profile", profile_curve),
                ("yesterday", yesterday_curve),
            )
            if curve is None
        ]
        if missing:
            skipped_days.append({"date": day.isoformat(), "reasons": missing})
            day += timedelta(days=1)
            continue

        assert settlement is not None
        assert mladen_schedule is not None
        assert ml_curve is not None
        assert profile_curve is not None
        assert yesterday_curve is not None

        forecast_prices = {
            "perfect": settlement,
            "ml": ml_curve,
            "profile": profile_curve,
            "yesterday": yesterday_curve,
            "random": _random_price_curve(day, seed),
        }

        for strategy in FORECAST_STRATEGIES:
            soc_start = soc_carry[strategy]
            schedule = optimize_schedule(
                forecast_prices[strategy],
                battery,
                slot_minutes=SLOT_MINUTES,
                soc_initial_kwh=soc_start,
                soc_final_kwh=None,
            )
            revenue = evaluate_schedule(schedule, settlement, price_scale)
            soc_end = schedule.soc_kwh[-1] if schedule.soc_kwh else soc_start
            soc_carry[strategy] = soc_end
            daily[strategy][day] = revenue
            row_details.append(_result_row(strategy, day, revenue, soc_start, soc_end, schedule.full_cycles))

        mladen_revenue = evaluate_schedule(mladen_schedule, settlement, price_scale)
        daily["mladen"][day] = mladen_revenue
        row_details.append(
            _result_row(
                "mladen",
                day,
                mladen_revenue,
                None,
                mladen_schedule.soc_kwh[-1] if mladen_schedule.soc_kwh else None,
                mladen_schedule.full_cycles,
            )
        )
        day += timedelta(days=1)

    strategy_results = _build_strategy_results(daily)
    run_id = _store_run(conn, from_date, to_date, battery, price_scale, seed, skipped_days, row_details, run_id=run_id)
    return {
        "status": "success",
        "run_id": run_id,
        "from_date": from_date.isoformat(),
        "to_date": to_date.isoformat(),
        "price_scale": price_scale,
        "seed": seed,
        "skipped_days": skipped_days,
        "strategies": [_strategy_to_dict(result) for result in strategy_results],
    }


def read_mladen_schedule(conn, day_utc: date, battery: BatterySpec = SPEC_120_50) -> ScheduleResult | None:
    slots = read_mladen_operation(conn, day_utc, day_utc)
    if len(slots) != 96 or not all(slot.quality_ok for slot in slots):
        return None
    charge_kw = [slot.charge_kw for slot in slots]
    discharge_kw = [slot.discharge_kw for slot in slots]
    soc_kwh = [
        max(battery.soc_min_kwh, min(battery.soc_max_kwh, battery.soc_max_kwh * slot.soc_pct / 100.0))
        if slot.soc_pct is not None
        else battery.soc_min_kwh
        for slot in slots
    ]
    total_charge_kwh = sum(slot.charge_kwh for slot in slots)
    total_discharge_kwh = sum(slot.discharge_kwh for slot in slots)
    usable = battery.soc_max_kwh - battery.soc_min_kwh
    return ScheduleResult(
        charge_kw=charge_kw,
        discharge_kw=discharge_kw,
        soc_kwh=soc_kwh,
        slot_minutes=SLOT_MINUTES,
        objective_value=0.0,
        total_charge_kwh=total_charge_kwh,
        total_discharge_kwh=total_discharge_kwh,
        full_cycles=total_discharge_kwh / usable if usable > 0 else 0.0,
        status="actual",
    )


def get_settlement_prices(conn, day_utc: date) -> list[float] | None:
    day_start = datetime.combine(day_utc, time.min, tzinfo=timezone.utc)
    day_end = day_start + timedelta(days=1)
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """
            SELECT DISTINCT ON (time_slot) time_slot, price
            FROM ibex_dayahead_history
            WHERE time_slot >= %s
              AND time_slot < %s
              AND price IS NOT NULL
            ORDER BY time_slot ASC, captured_at DESC, id DESC
            """,
            (day_start, day_end),
        )
        rows = cur.fetchall()

    by_hour: dict[int, float] = {}
    for row in rows:
        ts = _to_utc(row["time_slot"])
        by_hour[ts.hour] = float(row["price"])
    if len(by_hour) != 24:
        return None
    return [by_hour[hour] for hour in range(24) for _ in range(4)]


def get_ml_forecast_prices(day_utc: date) -> list[float] | None:
    cutoff = _day_cutoff(day_utc)
    lookahead_hours = int((_utc_day_start(day_utc + timedelta(days=1)) - cutoff).total_seconds() // 3600) + 1
    try:
        payload = predict_historical_slots(
            config=load_ml_config(),
            as_of=cutoff,
            table_name="ibex_dayahead",
            target_field="price",
            lookback_hours=0,
            lookahead_hours=max(1, lookahead_hours),
        )
    except Exception:
        return None
    if not payload.get("artifact_available", True):
        return None

    by_hour: dict[int, float] = {}
    for row in payload.get("rows", []):
        raw_slot = row.get("time_slot")
        if raw_slot is None:
            continue
        slot = _parse_datetime(raw_slot)
        if slot.date() != day_utc:
            continue
        value = row.get("selected_predicted_final_value")
        if value is None:
            value = row.get("active_prediction")
        if value is not None:
            by_hour[slot.hour] = float(value)
    if len(by_hour) != 24:
        return None
    return [by_hour[hour] for hour in range(24) for _ in range(4)]


def list_runs(conn, limit: int = 50) -> list[dict[str, Any]]:
    ensure_schema(conn)
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """
            SELECT id, from_date, to_date, price_scale, seed, skipped_days_json, created_at
            FROM profitability_runs
            ORDER BY created_at DESC, id DESC
            LIMIT %s
            """,
            (limit,),
        )
        return [dict(row) for row in cur.fetchall()]


def create_pending_run(
    conn,
    from_date: date,
    to_date: date,
    battery: BatterySpec = SPEC_120_50,
    seed: int = 42,
) -> int:
    ensure_schema(conn)
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """
            INSERT INTO profitability_runs (from_date, to_date, battery_json, price_scale, seed, skipped_days_json)
            VALUES (%s, %s, %s, %s, %s, '[]'::jsonb)
            RETURNING id
            """,
            (from_date, to_date, Json(asdict(battery)), get_price_scale(), seed),
        )
        run_id = int(cur.fetchone()["id"])
    conn.commit()
    return run_id


def get_summary(conn, run_id: int) -> dict[str, Any]:
    ensure_schema(conn)
    run = _get_run(conn, run_id)
    rows = _get_result_rows(conn, run_id)
    if run is None:
        raise LookupError(f"Unknown profitability run id: {run_id}")
    daily = _daily_from_rows(rows)
    strategies = [_strategy_to_dict(result, include_daily=False) for result in _build_strategy_results(daily)]
    headline = _headline(run, strategies)
    return {"run": run, "headline": headline, "strategies": strategies}


def get_daily(conn, run_id: int) -> dict[str, Any]:
    ensure_schema(conn)
    run = _get_run(conn, run_id)
    if run is None:
        raise LookupError(f"Unknown profitability run id: {run_id}")
    rows = _get_result_rows(conn, run_id)
    by_date: dict[str, dict[str, float]] = {}
    for row in rows:
        day = row["delivery_date"].isoformat()
        by_date.setdefault(day, {})[row["strategy"]] = float(row["revenue"])
    return {
        "run": run,
        "rows": [{"date": day, **values} for day, values in sorted(by_date.items())],
    }


def _store_run(
    conn,
    from_date: date,
    to_date: date,
    battery: BatterySpec,
    price_scale: float,
    seed: int,
    skipped_days: list[dict[str, Any]],
    rows: list[dict[str, Any]],
    run_id: int | None = None,
) -> int:
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        if run_id is None:
            cur.execute(
                """
                INSERT INTO profitability_runs (from_date, to_date, battery_json, price_scale, seed, skipped_days_json)
                VALUES (%s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (from_date, to_date, Json(asdict(battery)), price_scale, seed, Json(skipped_days)),
            )
            run_id = int(cur.fetchone()["id"])
        else:
            cur.execute(
                """
                UPDATE profitability_runs
                SET from_date = %s,
                    to_date = %s,
                    battery_json = %s,
                    price_scale = %s,
                    seed = %s,
                    skipped_days_json = %s
                WHERE id = %s
                """,
                (from_date, to_date, Json(asdict(battery)), price_scale, seed, Json(skipped_days), run_id),
            )
            if cur.rowcount != 1:
                raise LookupError(f"Unknown profitability run id: {run_id}")
            cur.execute("DELETE FROM profitability_results WHERE run_id = %s", (run_id,))
        for row in rows:
            cur.execute(
                """
                INSERT INTO profitability_results
                    (run_id, strategy, delivery_date, revenue, soc_start_kwh, soc_end_kwh, full_cycles)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (run_id, strategy, delivery_date) DO UPDATE SET
                    revenue = EXCLUDED.revenue,
                    soc_start_kwh = EXCLUDED.soc_start_kwh,
                    soc_end_kwh = EXCLUDED.soc_end_kwh,
                    full_cycles = EXCLUDED.full_cycles
                """,
                (
                    run_id,
                    row["strategy"],
                    row["delivery_date"],
                    row["revenue"],
                    row["soc_start_kwh"],
                    row["soc_end_kwh"],
                    row["full_cycles"],
                ),
            )
    conn.commit()
    return run_id


def _get_run(conn, run_id: int) -> dict[str, Any] | None:
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """
            SELECT id, from_date, to_date, battery_json, price_scale, seed, skipped_days_json, created_at
            FROM profitability_runs
            WHERE id = %s
            """,
            (run_id,),
        )
        row = cur.fetchone()
    return dict(row) if row else None


def _get_result_rows(conn, run_id: int) -> list[dict[str, Any]]:
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """
            SELECT strategy, delivery_date, revenue, soc_start_kwh, soc_end_kwh, full_cycles
            FROM profitability_results
            WHERE run_id = %s
            ORDER BY delivery_date ASC, strategy ASC
            """,
            (run_id,),
        )
        return [dict(row) for row in cur.fetchall()]


def _build_strategy_results(daily: dict[str, dict[date, float]]) -> list[StrategyResult]:
    perfect_total = sum(daily.get("perfect", {}).values())
    mladen_daily = daily.get("mladen", {})
    results: list[StrategyResult] = []
    for name in STRATEGY_ORDER:
        values = daily.get(name, {})
        diffs = [value - mladen_daily[day] for day, value in values.items() if day in mladen_daily]
        total = sum(values.values())
        results.append(
            StrategyResult(
                name=name,
                daily=values,
                total=total,
                daily_mean=total / len(values) if values else 0.0,
                pct_of_perfect=(total / perfect_total) if perfect_total else None,
                days_won_vs_mladen=sum(1 for diff in diffs if diff > 0),
                worst_day_diff=min(diffs) if diffs else None,
                best_day_diff=max(diffs) if diffs else None,
            )
        )
    return results


def _daily_from_rows(rows: list[dict[str, Any]]) -> dict[str, dict[date, float]]:
    daily: dict[str, dict[date, float]] = {name: {} for name in STRATEGY_ORDER}
    for row in rows:
        daily.setdefault(row["strategy"], {})[row["delivery_date"]] = float(row["revenue"])
    return daily


def _strategy_to_dict(result: StrategyResult, include_daily: bool = True) -> dict[str, Any]:
    payload = {
        "name": result.name,
        "total": result.total,
        "daily_mean": result.daily_mean,
        "pct_of_perfect": result.pct_of_perfect,
        "days_won_vs_mladen": result.days_won_vs_mladen,
        "worst_day_diff": result.worst_day_diff,
        "best_day_diff": result.best_day_diff,
    }
    if include_daily:
        payload["daily"] = {day.isoformat(): value for day, value in sorted(result.daily.items())}
    return payload


def _headline(run: dict[str, Any], strategies: list[dict[str, Any]]) -> str | None:
    by_name = {row["name"]: row for row in strategies}
    ml = by_name.get("ml")
    mladen = by_name.get("mladen")
    perfect = by_name.get("perfect")
    if not ml or not mladen or not perfect:
        return None
    ml_total = float(ml["total"])
    mladen_total = float(mladen["total"])
    perfect_total = float(perfect["total"])
    pct_mladen = (ml_total / mladen_total * 100.0) if mladen_total else None
    pct_perfect = (ml_total / perfect_total * 100.0) if perfect_total else None
    if pct_mladen is None or pct_perfect is None:
        return None
    return (
        f"For {run['from_date']}..{run['to_date']}, ML strategy earned {ml_total:.2f} BGN, "
        f"{pct_mladen:.1f}% of Mladen and {pct_perfect:.1f}% of Perfect."
    )


def _result_row(
    strategy: str,
    delivery_date: date,
    revenue: float,
    soc_start_kwh: float | None,
    soc_end_kwh: float | None,
    full_cycles: float | None,
) -> dict[str, Any]:
    return {
        "strategy": strategy,
        "delivery_date": delivery_date,
        "revenue": revenue,
        "soc_start_kwh": soc_start_kwh,
        "soc_end_kwh": soc_end_kwh,
        "full_cycles": full_cycles,
    }


def _expand_hourly_curve(curve: list[float] | None) -> list[float] | None:
    if curve is None or len(curve) != 24:
        return None
    return [float(value) for value in curve for _ in range(4)]


def _random_price_curve(day_utc: date, seed: int) -> list[float]:
    rng = random.Random(f"{seed}:{day_utc.isoformat()}")
    return [rng.random() for _ in range(96)]


def _day_cutoff(day_utc: date) -> datetime:
    return _utc_day_start(day_utc) - timedelta(hours=12)


def _utc_day_start(day_utc: date) -> datetime:
    return datetime.combine(day_utc, time.min, tzinfo=timezone.utc)


def _to_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _parse_datetime(value: Any) -> datetime:
    if isinstance(value, datetime):
        return _to_utc(value)
    if isinstance(value, str):
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)
    raise ValueError(f"Unsupported datetime value: {value!r}")
