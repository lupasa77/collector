from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from psycopg2.extras import RealDictCursor

from ml_config import load_ml_config
from ml_pipeline import predict_historical_slots
from profile_pipeline import build_profile_forecast, get_actual_price_curve

_HOURS = 24


def ensure_schema(conn) -> None:
    with conn.cursor() as cur:
        cur.execute("""
            CREATE TABLE IF NOT EXISTS dayahead_plans (
                id                 BIGSERIAL PRIMARY KEY,
                cutoff_utc         TIMESTAMPTZ NOT NULL,
                delivery_date      DATE NOT NULL,
                horizon_days       SMALLINT NOT NULL,
                time_slot          TIMESTAMPTZ NOT NULL,
                profile_forecast   DOUBLE PRECISION,
                ml_forecast        DOUBLE PRECISION,
                yesterday_baseline DOUBLE PRECISION,
                dayahead_at_cutoff DOUBLE PRECISION,
                created_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
                UNIQUE (cutoff_utc, time_slot)
            );
        """)
        cur.execute("COMMENT ON TABLE dayahead_plans IS 'tag: ai';")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_dayahead_plans_delivery_date ON dayahead_plans (delivery_date);")
    conn.commit()


def _utc_day_start(d: date) -> datetime:
    return datetime.combine(d, time.min, tzinfo=timezone.utc)


def _to_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _latest_success_run_id(conn, cutoff_utc: datetime) -> int | None:
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """
            SELECT id
            FROM ml_training_runs
            WHERE table_name = 'ibex_dayahead'
              AND target_field = 'price'
              AND status = 'success'
              AND artifact IS NOT NULL
              AND finished_at <= %s
            ORDER BY finished_at DESC, id DESC
            LIMIT 1
            """,
            (cutoff_utc,),
        )
        row = cur.fetchone()
    return int(row["id"]) if row else None


def _ml_curve(cutoff_utc: datetime, latest_run_id: int | None, max_delivery_date: date) -> dict[datetime, float | None]:
    if latest_run_id is None:
        return {}
    lookahead_hours = int((_utc_day_start(max_delivery_date + timedelta(days=1)) - cutoff_utc).total_seconds() // 3600) + 1
    try:
        payload = predict_historical_slots(
            config=load_ml_config(),
            as_of=cutoff_utc,
            table_name="ibex_dayahead",
            target_field="price",
            lookback_hours=0,
            lookahead_hours=max(1, lookahead_hours),
            training_run_id=latest_run_id,
        )
    except Exception:
        return {}
    if not payload.get("artifact_available", False):
        return {}

    result: dict[datetime, float | None] = {}
    for row in payload.get("rows", []):
        raw_slot = row.get("time_slot")
        if isinstance(raw_slot, str):
            try:
                slot = datetime.fromisoformat(raw_slot.replace("Z", "+00:00"))
            except ValueError:
                continue
        elif isinstance(raw_slot, datetime):
            slot = raw_slot
        else:
            continue
        slot = _to_utc(slot)
        value = row.get("selected_predicted_final_value")
        if value is None:
            value = row.get("active_prediction")
        result[slot] = float(value) if value is not None else None
    return result


def _latest_dayahead_by_slot(conn, slots: list[datetime], cutoff_utc: datetime) -> dict[datetime, float]:
    if not slots:
        return {}
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """
            SELECT DISTINCT ON (time_slot) time_slot, price
            FROM ibex_dayahead_history
            WHERE captured_at <= %s
              AND time_slot = ANY(%s)
              AND price IS NOT NULL
            ORDER BY time_slot ASC, captured_at DESC, id DESC
            """,
            (cutoff_utc, slots),
        )
        rows = cur.fetchall()
    result: dict[datetime, float] = {}
    for row in rows:
        result[_to_utc(row["time_slot"])] = float(row["price"])
    return result


def _plan_rows_for_date(conn, delivery_date: date) -> list[dict[str, Any]]:
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """
            SELECT cutoff_utc, delivery_date, horizon_days, time_slot,
                   profile_forecast, ml_forecast, yesterday_baseline, dayahead_at_cutoff
            FROM dayahead_plans
            WHERE delivery_date = %s
            ORDER BY cutoff_utc DESC, time_slot ASC
            """,
            (delivery_date,),
        )
        rows = cur.fetchall()
    if not rows:
        return []
    latest_cutoff = rows[0]["cutoff_utc"]
    return [dict(row) for row in rows if row["cutoff_utc"] == latest_cutoff]


def get_plan_for_date(conn, delivery_date: date) -> dict[str, Any]:
    ensure_schema(conn)
    rows = _plan_rows_for_date(conn, delivery_date)
    if not rows:
        return {"status": "no_plan", "delivery_date": str(delivery_date), "message": "No plan generated yet. Click Generate."}
    return {
        "status": "ok",
        "delivery_date": str(delivery_date),
        "cutoff_utc": rows[0]["cutoff_utc"],
        "horizon_days": int(rows[0]["horizon_days"]),
        "rows": rows,
    }


def get_plan_range(conn, from_date: date, to_date: date) -> dict[str, Any]:
    ensure_schema(conn)
    current = from_date
    plans: list[dict[str, Any]] = []
    while current <= to_date:
        plan = get_plan_for_date(conn, current)
        if plan.get("status") == "ok":
            plans.append(plan)
        current += timedelta(days=1)
    return {"status": "ok", "from": str(from_date), "to": str(to_date), "plans": plans}


def generate_plan(conn, cutoff_utc: datetime, horizons: list[int] = [1, 2, 3]) -> dict[str, Any]:
    cutoff_utc = _to_utc(cutoff_utc)
    horizons = sorted({int(h) for h in horizons if int(h) in (1, 2, 3)})
    if not horizons:
        horizons = [1, 2, 3]
    ensure_schema(conn)

    delivery_dates = [cutoff_utc.date() + timedelta(days=h) for h in horizons]
    existing_complete: set[date] = set()
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """
            SELECT delivery_date, COUNT(*) AS cnt
            FROM dayahead_plans
            WHERE delivery_date = ANY(%s)
            GROUP BY delivery_date
            """,
            (delivery_dates,),
        )
        for row in cur.fetchall():
            if int(row["cnt"]) >= _HOURS:
                existing_complete.add(row["delivery_date"])

    all_slots = [
        _utc_day_start(d) + timedelta(hours=hour)
        for d in delivery_dates
        for hour in range(_HOURS)
        if d not in existing_complete
    ]
    dayahead_by_slot = _latest_dayahead_by_slot(conn, all_slots, cutoff_utc)
    latest_run_id = _latest_success_run_id(conn, cutoff_utc)
    ml_by_slot = _ml_curve(cutoff_utc, latest_run_id, max(delivery_dates)) if all_slots else {}
    yesterday_curve = get_actual_price_curve(conn, cutoff_utc.date() - timedelta(days=1))

    rows_inserted = 0
    touched_dates: list[str] = []
    with conn.cursor() as cur:
        for horizon, delivery_date in zip(horizons, delivery_dates):
            touched_dates.append(str(delivery_date))
            if delivery_date in existing_complete:
                continue
            profile_curve = build_profile_forecast(conn, delivery_date, as_of_cutoff=cutoff_utc)
            day_start = _utc_day_start(delivery_date)
            for hour in range(_HOURS):
                slot = day_start + timedelta(hours=hour)
                cur.execute(
                    """
                    INSERT INTO dayahead_plans
                        (cutoff_utc, delivery_date, horizon_days, time_slot,
                         profile_forecast, ml_forecast, yesterday_baseline, dayahead_at_cutoff)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (cutoff_utc, time_slot) DO NOTHING
                    """,
                    (
                        cutoff_utc,
                        delivery_date,
                        horizon,
                        slot,
                        profile_curve[hour] if profile_curve else None,
                        ml_by_slot.get(slot),
                        yesterday_curve[hour] if yesterday_curve else None,
                        dayahead_by_slot.get(slot),
                    ),
                )
                rows_inserted += cur.rowcount
    conn.commit()
    return {"rows_inserted": rows_inserted, "dates": touched_dates, "cutoff_utc": cutoff_utc}
