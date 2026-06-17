from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any

from psycopg2.extras import RealDictCursor

from mladen_reader import SlotRecord


PRICE_TABLE = "ibex_actual_prices"
MWH_TO_KWH = 1000.0


@dataclass(frozen=True)
class RevenueSlot:
    slot_start_utc: datetime
    charge_kwh: float
    discharge_kwh: float
    price: float | None
    revenue_slot: float
    soc_pct: float | None


@dataclass(frozen=True)
class RevenueDay:
    date: date
    charge_kwh: float
    discharge_kwh: float
    revenue_day: float
    cycles: float | None


@dataclass(frozen=True)
class RevenueResult:
    per_slot: list[RevenueSlot]
    per_day: list[RevenueDay]
    total_revenue: float
    total_charge_kwh: float
    total_discharge_kwh: float
    days_count: int
    slots_missing_price: int
    rated_capacity: float | None = None
    rated_power: float | None = None
    currency: str = "BGN"
    price_unit: str = "BGN/MWh"


def compute_mladen_revenue(
    ibex_conn,
    slots: list[SlotRecord],
    rated_capacity: float | None = None,
    rated_power: float | None = None,
) -> RevenueResult:
    prices = _fetch_actual_prices(ibex_conn, slots)
    per_slot: list[RevenueSlot] = []
    per_day_acc: dict[date, dict[str, float]] = defaultdict(lambda: {"charge": 0.0, "discharge": 0.0, "revenue": 0.0})
    slots_missing_price = 0

    for slot in slots:
        price = prices.get(slot.slot_start_utc)
        if price is None:
            revenue_slot = 0.0
            slots_missing_price += 1
        else:
            revenue_slot = (slot.discharge_kwh - slot.charge_kwh) * price / MWH_TO_KWH

        slot_day = slot.slot_start_utc.astimezone(timezone.utc).date()
        acc = per_day_acc[slot_day]
        acc["charge"] += slot.charge_kwh
        acc["discharge"] += slot.discharge_kwh
        acc["revenue"] += revenue_slot

        per_slot.append(
            RevenueSlot(
                slot_start_utc=slot.slot_start_utc,
                charge_kwh=slot.charge_kwh,
                discharge_kwh=slot.discharge_kwh,
                price=price,
                revenue_slot=revenue_slot,
                soc_pct=slot.soc_pct,
            )
        )

    per_day = [
        RevenueDay(
            date=day,
            charge_kwh=values["charge"],
            discharge_kwh=values["discharge"],
            revenue_day=values["revenue"],
            cycles=(values["discharge"] / rated_capacity) if rated_capacity and rated_capacity > 0 else None,
        )
        for day, values in sorted(per_day_acc.items())
    ]

    return RevenueResult(
        per_slot=per_slot,
        per_day=per_day,
        total_revenue=sum(day.revenue_day for day in per_day),
        total_charge_kwh=sum(day.charge_kwh for day in per_day),
        total_discharge_kwh=sum(day.discharge_kwh for day in per_day),
        days_count=len(per_day),
        slots_missing_price=slots_missing_price,
        rated_capacity=rated_capacity,
        rated_power=rated_power,
    )


def revenue_result_to_dict(result: RevenueResult) -> dict[str, Any]:
    return {
        "per_slot": [
            {
                "slot_start_utc": row.slot_start_utc,
                "charge_kwh": row.charge_kwh,
                "discharge_kwh": row.discharge_kwh,
                "price": row.price,
                "revenue_slot": row.revenue_slot,
                "soc_pct": row.soc_pct,
            }
            for row in result.per_slot
        ],
        "per_day": [
            {
                "date": row.date.isoformat(),
                "charge_kwh": row.charge_kwh,
                "discharge_kwh": row.discharge_kwh,
                "revenue_day": row.revenue_day,
                "cycles": row.cycles,
            }
            for row in result.per_day
        ],
        "total_revenue": result.total_revenue,
        "total_charge_kwh": result.total_charge_kwh,
        "total_discharge_kwh": result.total_discharge_kwh,
        "days_count": result.days_count,
        "slots_missing_price": result.slots_missing_price,
        "rated_capacity": result.rated_capacity,
        "rated_power": result.rated_power,
        "currency": result.currency,
        "price_unit": result.price_unit,
    }


def _fetch_actual_prices(ibex_conn, slots: list[SlotRecord]) -> dict[datetime, float]:
    if not slots:
        return {}
    start_utc = min(slot.slot_start_utc for slot in slots).astimezone(timezone.utc)
    end_utc = max(slot.slot_start_utc for slot in slots).astimezone(timezone.utc) + timedelta(minutes=15)
    with ibex_conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            f"""
            SELECT DISTINCT ON (time_slot)
                   time_slot, price
            FROM {PRICE_TABLE}
            WHERE time_slot >= %s
              AND time_slot < %s
            ORDER BY time_slot, published_at DESC
            """,
            (start_utc, end_utc),
        )
        rows = cur.fetchall()

    prices: dict[datetime, float] = {}
    for row in rows:
        raw_slot = row["time_slot"]
        slot_utc = raw_slot.replace(tzinfo=timezone.utc) if raw_slot.tzinfo is None else raw_slot.astimezone(timezone.utc)
        if row["price"] is not None:
            prices[slot_utc] = float(row["price"])
    return prices
