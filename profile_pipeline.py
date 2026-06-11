"""
Day-ahead profile pipeline for battery charge/discharge planning (Client A).
Builds historical price profiles from ibex_dayahead (~730 days, 2024-05-29…)
and fixes daily forecasts at cutoff time (12:00 Sofia local).
Profile IS the forecast — no ML.
"""
from __future__ import annotations

import logging
import os
import statistics
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from psycopg2.extras import Json, RealDictCursor

from config import load_config
from db import create_connection

LOGGER = logging.getLogger("ibex-profile-pipeline")

_PROFILE_TABLE = "dayahead_profiles"
_FORECAST_TABLE = "dayahead_plan_forecasts"
_HOURS = 24


@dataclass(frozen=True)
class ProfileConfig:
    cutoff_timezone: ZoneInfo
    cutoff_hour_local: int
    cheap_hours_n: int
    peak_hours_m: int
    forecast_lookback_days: int
    forecast_min_similar_days: int
    min_days_for_seasonal: int
    outlier_price_max: float
    outlier_price_min: float
    scheduler_interval_seconds: int
    lock_key: int


def load_profile_config() -> ProfileConfig:
    tz_name = os.getenv("PROFILE_CUTOFF_TIMEZONE", "Europe/Sofia")
    try:
        tz = ZoneInfo(tz_name)
    except Exception as exc:
        raise RuntimeError(f"Invalid PROFILE_CUTOFF_TIMEZONE: {tz_name}") from exc
    return ProfileConfig(
        cutoff_timezone=tz,
        cutoff_hour_local=int(os.getenv("PROFILE_CUTOFF_HOUR_LOCAL", "12")),
        cheap_hours_n=int(os.getenv("PROFILE_CHEAP_HOURS_N", "4")),
        peak_hours_m=int(os.getenv("PROFILE_PEAK_HOURS_M", "4")),
        forecast_lookback_days=int(os.getenv("PROFILE_FORECAST_LOOKBACK_DAYS", "56")),
        forecast_min_similar_days=int(os.getenv("PROFILE_FORECAST_MIN_SIMILAR_DAYS", "10")),
        min_days_for_seasonal=int(os.getenv("PROFILE_MIN_DAYS_FOR_SEASONAL", "8")),
        outlier_price_max=float(os.getenv("PROFILE_OUTLIER_PRICE_MAX", "5000.0")),
        outlier_price_min=float(os.getenv("PROFILE_OUTLIER_PRICE_MIN", "-500.0")),
        scheduler_interval_seconds=int(os.getenv("PROFILE_SCHEDULER_INTERVAL_SECONDS", "300")),
        lock_key=int(os.getenv("PROFILE_LOCK_KEY", "9042029")),
    )


def _season(month: int) -> str:
    if month in (3, 4, 5):
        return "spring"
    if month in (6, 7, 8):
        return "summer"
    if month in (9, 10, 11):
        return "autumn"
    return "winter"


def _profile_groups(d: date) -> tuple[str, str]:
    """Return (base_group, seasonal_group) for a delivery date."""
    base = "weekend" if d.weekday() >= 5 else "weekday"
    return base, f"{base}_{_season(d.month)}"


def _spearman(x: list[float], y: list[float]) -> float | None:
    n = len(x)
    if n < 3:
        return None

    def _rank(arr: list[float]) -> list[float]:
        indexed = sorted(range(n), key=lambda i: arr[i])
        ranks = [0.0] * n
        i = 0
        while i < n:
            j = i
            while j < n - 1 and arr[indexed[j]] == arr[indexed[j + 1]]:
                j += 1
            avg = (i + j) / 2.0 + 1.0
            for k in range(i, j + 1):
                ranks[indexed[k]] = avg
            i = j + 1
        return ranks

    rx, ry = _rank(x), _rank(y)
    mean_rx = sum(rx) / n
    mean_ry = sum(ry) / n
    cov = sum((rx[i] - mean_rx) * (ry[i] - mean_ry) for i in range(n))
    var_rx = sum((rx[i] - mean_rx) ** 2 for i in range(n))
    var_ry = sum((ry[i] - mean_ry) ** 2 for i in range(n))
    if var_rx == 0.0 or var_ry == 0.0:
        return None
    return round(max(-1.0, min(1.0, cov / (var_rx ** 0.5 * var_ry ** 0.5))), 4)


def _compute_shape_metrics(
    actual_vals: list[float],
    pred_vals: list[float],
    top_n: int,
) -> dict[str, Any]:
    n = len(actual_vals)
    if n == 0 or n != len(pred_vals):
        return {"mae": None, "spearman": None, "cheap_hours_hit": None, "peak_hours_hit": None}
    mae = round(sum(abs(a - p) for a, p in zip(actual_vals, pred_vals)) / n, 2)
    eff_n = min(top_n, n)

    def _top_hit(reverse: bool) -> float:
        pred_idx = set(sorted(range(n), key=lambda i: pred_vals[i], reverse=reverse)[:eff_n])
        actual_idx = set(sorted(range(n), key=lambda i: actual_vals[i], reverse=reverse)[:eff_n])
        return round(len(pred_idx & actual_idx) / eff_n, 3)

    return {
        "mae": mae,
        "spearman": _spearman(pred_vals, actual_vals),
        "cheap_hours_hit": _top_hit(False),
        "peak_hours_hit": _top_hit(True),
    }


def get_actual_price_curve(conn, delivery_date: date) -> list[float] | None:
    day_start = datetime(
        delivery_date.year,
        delivery_date.month,
        delivery_date.day,
        tzinfo=timezone.utc,
    )
    day_end = day_start + timedelta(days=1)

    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """
            SELECT time_slot, price, published_at
            FROM ibex_actual_prices
            WHERE time_slot >= %s
              AND time_slot < %s
              AND price IS NOT NULL
            ORDER BY time_slot ASC
            """,
            (day_start, day_end),
        )
        rows = cur.fetchall()

    by_hour: dict[int, float] = {}
    for row in rows:
        ts = row["time_slot"]
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        ts = ts.astimezone(timezone.utc)
        by_hour[ts.hour] = float(row["price"])

    if len(by_hour) != _HOURS:
        return None

    return [by_hour[h] for h in range(_HOURS)]


def build_profile_forecast(
    conn,
    delivery_date: date,
    as_of_cutoff: datetime | None = None,
    as_of: datetime | None = None,
) -> list[float] | None:
    """Return [price_h0..price_h23] for delivery_date using only earlier, cutoff-visible actuals."""
    if as_of is not None:
        if as_of_cutoff is not None:
            raise ValueError("Pass only one of as_of_cutoff or as_of.")
        as_of_cutoff = as_of
    if as_of_cutoff is not None:
        if as_of_cutoff.tzinfo is None:
            as_of_cutoff = as_of_cutoff.replace(tzinfo=timezone.utc)
        as_of_cutoff = as_of_cutoff.astimezone(timezone.utc)
        if as_of_cutoff.date() >= delivery_date:
            raise ValueError(
                f"Leakage detected while building profile forecast: as_of_cutoff={as_of_cutoff.date()} delivery_date={delivery_date}"
            )
    cfg = load_profile_config()
    day_type = "weekend" if delivery_date.weekday() >= 5 else "weekday"
    cutoff_date = delivery_date - timedelta(days=1)
    window_start = cutoff_date - timedelta(days=cfg.forecast_lookback_days)
    cutoff_filter = "AND published_at <= %s" if as_of_cutoff is not None else ""
    query_params: tuple[Any, ...] = (
        (window_start, delivery_date, as_of_cutoff)
        if as_of_cutoff is not None
        else (window_start, delivery_date)
    )

    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            f"""
            SELECT time_slot, price
            FROM ibex_actual_prices
            WHERE price IS NOT NULL
              AND time_slot::date >= %s
              AND time_slot::date < %s
              {cutoff_filter}
            ORDER BY time_slot ASC
            """,
            query_params,
        )
        rows = cur.fetchall()

    by_day: dict[date, dict[int, float]] = {}
    for row in rows:
        ts = row["time_slot"]
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        ts = ts.astimezone(timezone.utc)
        published_at = row.get("published_at")
        if as_of_cutoff is not None and published_at is not None:
            if published_at.tzinfo is None:
                published_at = published_at.replace(tzinfo=timezone.utc)
            if published_at.astimezone(timezone.utc) > as_of_cutoff:
                raise ValueError(
                    f"Leakage detected while building profile forecast: published_at={published_at} as_of_cutoff={as_of_cutoff}"
                )
        row_date = ts.date()
        if row_date >= delivery_date:
            raise ValueError(
                f"Leakage detected while building profile forecast: row_date={row_date} delivery_date={delivery_date}"
            )
        if row_date < window_start or row_date > cutoff_date:
            continue
        if ("weekend" if row_date.weekday() >= 5 else "weekday") != day_type:
            continue
        by_day.setdefault(row_date, {})[ts.hour] = float(row["price"])

    complete_days = [hours for hours in by_day.values() if len(hours) == _HOURS]
    if len(complete_days) < cfg.forecast_min_similar_days:
        return None

    return [
        float(statistics.median([day_prices[h] for day_prices in complete_days]))
        for h in range(_HOURS)
    ]


# ─── Schema ───────────────────────────────────────────────────────────────────


def ensure_schema(conn) -> None:
    with conn.cursor() as cur:
        cur.execute("""
            CREATE TABLE IF NOT EXISTS dayahead_profiles (
                profile_group TEXT    NOT NULL,
                hour_utc      INTEGER NOT NULL CHECK (hour_utc BETWEEN 0 AND 23),
                price_median  DOUBLE PRECISION NOT NULL,
                price_mean    DOUBLE PRECISION NOT NULL,
                sample_days   INTEGER NOT NULL,
                built_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                PRIMARY KEY   (profile_group, hour_utc)
            );
        """)
        cur.execute("COMMENT ON TABLE dayahead_profiles IS 'tag: ai';")
        cur.execute("""
            CREATE TABLE IF NOT EXISTS dayahead_plan_forecasts (
                delivery_date      DATE        PRIMARY KEY,
                generated_at_utc   TIMESTAMPTZ NOT NULL,
                cutoff_utc         TIMESTAMPTZ NOT NULL,
                profile_group_used TEXT        NOT NULL,
                sample_days        INTEGER     NOT NULL,
                hours_json         JSONB       NOT NULL,
                cheap_hours_json   JSONB       NOT NULL,
                peak_hours_json    JSONB       NOT NULL
            );
        """)
        cur.execute("COMMENT ON TABLE dayahead_plan_forecasts IS 'tag: ai';")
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


# ─── Profile building ─────────────────────────────────────────────────────────


def _get_complete_days(
    conn,
    outlier_min: float,
    outlier_max: float,
) -> dict[date, list[float]]:
    """
    Returns {delivery_date: [price_h0..price_h23]} for all complete days
    (exactly 24 non-NULL hourly slots) from ibex_dayahead.
    """
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("""
            SELECT time_slot, price
            FROM   ibex_dayahead
            WHERE  price IS NOT NULL
              AND  price BETWEEN %s AND %s
            ORDER  BY time_slot ASC
        """, (outlier_min, outlier_max))
        rows = cur.fetchall()

    by_day: dict[date, dict[int, float]] = {}
    for row in rows:
        ts = row["time_slot"]
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        ts = ts.astimezone(timezone.utc)
        d, h = ts.date(), ts.hour
        by_day.setdefault(d, {})[h] = float(row["price"])

    return {
        d: [hours[h] for h in range(_HOURS)]
        for d, hours in by_day.items()
        if len(hours) == _HOURS
    }


def build_profiles(conn, cutoff_utc: datetime) -> dict[str, Any]:
    """
    Build / refresh historical price profiles from ibex_dayahead.
    Rebuilds all groups atomically: DELETE + INSERT per group in one transaction.
    """
    cfg = load_profile_config()
    complete_days = _get_complete_days(conn, cfg.outlier_price_min, cfg.outlier_price_max)

    if not complete_days:
        LOGGER.warning("No complete days in ibex_dayahead")
        return {"status": "no_data", "complete_days": 0, "profiles_built": 0}

    # Collect per-group day arrays
    groups: dict[str, list[list[float]]] = {}
    for d, prices in complete_days.items():
        base_group, seasonal_group = _profile_groups(d)
        groups.setdefault(base_group, []).append(prices)
        groups.setdefault(seasonal_group, []).append(prices)

    # Only publish seasonal groups with enough data
    published: dict[str, list[list[float]]] = {
        name: days
        for name, days in groups.items()
        if "_" not in name or len(days) >= cfg.min_days_for_seasonal
    }

    built_at = datetime.now(timezone.utc)
    profiles_built = 0

    with conn.cursor() as cur:
        for group_name in published:
            cur.execute("DELETE FROM dayahead_profiles WHERE profile_group = %s", (group_name,))

        for group_name, day_prices in published.items():
            sample_days = len(day_prices)
            for h in range(_HOURS):
                hour_prices = [dp[h] for dp in day_prices]
                cur.execute("""
                    INSERT INTO dayahead_profiles
                        (profile_group, hour_utc, price_median, price_mean, sample_days, built_at)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    ON CONFLICT (profile_group, hour_utc) DO UPDATE
                        SET price_median = EXCLUDED.price_median,
                            price_mean   = EXCLUDED.price_mean,
                            sample_days  = EXCLUDED.sample_days,
                            built_at     = EXCLUDED.built_at
                """, (
                    group_name, h,
                    statistics.median(hour_prices),
                    statistics.mean(hour_prices),
                    sample_days, built_at,
                ))
            profiles_built += 1
            LOGGER.info("Profile %s built from %d days", group_name, sample_days)

    conn.commit()
    return {
        "status": "ok",
        "complete_days": len(complete_days),
        "profiles_built": profiles_built,
        "groups": list(published.keys()),
        "built_at": built_at.isoformat(),
    }


# ─── Forecast generation ──────────────────────────────────────────────────────


def _pick_profile_group(conn, delivery_date: date) -> tuple[str, str]:
    """
    Select best available profile group for delivery_date.
    Prefers seasonal group; falls back to base group.
    Returns (group_name, reason) where reason is 'seasonal', 'base', or 'missing'.
    """
    base_group, seasonal_group = _profile_groups(delivery_date)
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            "SELECT COUNT(*) AS cnt FROM dayahead_profiles WHERE profile_group = %s",
            (seasonal_group,),
        )
        row = cur.fetchone()
        if row and int(row["cnt"]) == _HOURS:
            return seasonal_group, "seasonal"

        cur.execute(
            "SELECT COUNT(*) AS cnt FROM dayahead_profiles WHERE profile_group = %s",
            (base_group,),
        )
        row = cur.fetchone()
        if row and int(row["cnt"]) == _HOURS:
            return base_group, "base"

    return base_group, "missing"


def generate_forecast(conn, cutoff_utc: datetime) -> dict[str, Any]:
    """
    Generate tomorrow's forecast and persist it. Idempotent: ON CONFLICT DO NOTHING.
    Delivery day = tomorrow in cutoff_timezone relative to cutoff_utc.
    """
    cfg = load_profile_config()
    delivery_date = cutoff_utc.astimezone(cfg.cutoff_timezone).date() + timedelta(days=1)

    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            "SELECT 1 FROM dayahead_plan_forecasts WHERE delivery_date = %s",
            (delivery_date,),
        )
        if cur.fetchone():
            LOGGER.info("Forecast for %s already exists, skipping", delivery_date)
            return {"status": "already_exists", "delivery_date": str(delivery_date)}

    profile_group, reason = _pick_profile_group(conn, delivery_date)
    rebuild_result: dict[str, Any] | None = None
    if reason == "missing":
        LOGGER.info(
            "Profiles missing for delivery_date=%s group=%s, rebuilding before forecast generation",
            delivery_date,
            profile_group,
        )
        rebuild_result = build_profiles(conn, cutoff_utc=cutoff_utc)
        profile_group, reason = _pick_profile_group(conn, delivery_date)
    if reason == "missing":
        LOGGER.warning("No profile for delivery_date=%s group=%s", delivery_date, profile_group)
        return {
            "status": "no_profile",
            "delivery_date": str(delivery_date),
            "message": "Profiles are not available yet. Rebuild profiles after ibex_dayahead has enough complete days.",
            "rebuild_attempted": rebuild_result is not None,
            "rebuild_result": rebuild_result,
        }

    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("""
            SELECT hour_utc, price_median, sample_days
            FROM   dayahead_profiles
            WHERE  profile_group = %s
            ORDER  BY hour_utc
        """, (profile_group,))
        profile_rows = cur.fetchall()

    if len(profile_rows) != _HOURS:
        return {"status": "incomplete_profile", "delivery_date": str(delivery_date)}

    prices = [float(r["price_median"]) for r in profile_rows]
    sample_days = int(profile_rows[0]["sample_days"])
    hours_json = [{"hour_utc": h, "price": prices[h]} for h in range(_HOURS)]
    cheap_hours = sorted(sorted(range(_HOURS), key=lambda h: prices[h])[: cfg.cheap_hours_n])
    peak_hours = sorted(sorted(range(_HOURS), key=lambda h: prices[h], reverse=True)[: cfg.peak_hours_m])

    with conn.cursor() as cur:
        cur.execute("""
            INSERT INTO dayahead_plan_forecasts
                (delivery_date, generated_at_utc, cutoff_utc, profile_group_used,
                 sample_days, hours_json, cheap_hours_json, peak_hours_json)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (delivery_date) DO NOTHING
        """, (
            delivery_date,
            datetime.now(timezone.utc),
            cutoff_utc,
            profile_group,
            sample_days,
            Json(hours_json),
            Json(cheap_hours),
            Json(peak_hours),
        ))
    conn.commit()

    LOGGER.info(
        "Forecast saved: delivery_date=%s group=%s reason=%s",
        delivery_date, profile_group, reason,
    )
    return {
        "status": "ok",
        "delivery_date": str(delivery_date),
        "profile_group_used": profile_group,
        "profile_selection_reason": reason,
        "sample_days": sample_days,
        "rebuild_attempted": rebuild_result is not None,
        "rebuild_result": rebuild_result,
    }


# ─── Read helpers (used by API) ───────────────────────────────────────────────


def get_forecast_for_date(conn, delivery_date: date) -> dict[str, Any] | None:
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("""
            SELECT delivery_date, generated_at_utc, cutoff_utc, profile_group_used,
                   sample_days, hours_json, cheap_hours_json, peak_hours_json
            FROM   dayahead_plan_forecasts
            WHERE  delivery_date = %s
        """, (delivery_date,))
        row = cur.fetchone()

    if not row:
        return None

    return {
        "delivery_date": str(row["delivery_date"]),
        "generated_at_utc": row["generated_at_utc"].isoformat(),
        "cutoff_utc": row["cutoff_utc"].isoformat(),
        "profile_group_used": row["profile_group_used"],
        "sample_days": row["sample_days"],
        "hours": row["hours_json"],
        "cheap_hours": row["cheap_hours_json"],
        "peak_hours": row["peak_hours_json"],
    }


def get_actuals_for_date(conn, delivery_date: date) -> list[float] | None:
    """
    Returns [price_h0..price_h23] from ibex_dayahead for a closed day,
    or None if fewer than 24 non-NULL slots are available.
    """
    day_start = datetime(
        delivery_date.year, delivery_date.month, delivery_date.day, tzinfo=timezone.utc
    )
    day_end = day_start + timedelta(days=1)

    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("""
            SELECT time_slot, price
            FROM   ibex_dayahead
            WHERE  time_slot >= %s AND time_slot < %s
              AND  price IS NOT NULL
            ORDER  BY time_slot ASC
        """, (day_start, day_end))
        rows = cur.fetchall()

    if not rows:
        return None

    by_hour: dict[int, float] = {}
    for row in rows:
        ts = row["time_slot"]
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        by_hour[ts.astimezone(timezone.utc).hour] = float(row["price"])

    if len(by_hour) < _HOURS:
        return None

    return [by_hour[h] for h in range(_HOURS)]


def get_comparison(conn, delivery_date: date) -> dict[str, Any]:
    """
    Compare profile forecast vs actual day-ahead prices for a closed delivery day.
    Naive baseline = previous day's actual day-ahead prices.
    """
    cfg = load_profile_config()
    forecast = get_forecast_for_date(conn, delivery_date)
    actuals = get_actuals_for_date(conn, delivery_date)

    if actuals is None:
        return {
            "status": "no_actuals",
            "delivery_date": str(delivery_date),
            "message": "Actual day-ahead prices not yet available for this date.",
        }

    result: dict[str, Any] = {
        "status": "ok",
        "delivery_date": str(delivery_date),
        "actuals": [{"hour_utc": h, "price": actuals[h]} for h in range(_HOURS)],
    }

    if forecast:
        forecast_vals = [
            item["price"]
            for item in sorted(forecast["hours"], key=lambda x: x["hour_utc"])
        ]
        result["forecast"] = forecast
        result["forecast_metrics"] = _compute_shape_metrics(actuals, forecast_vals, cfg.cheap_hours_n)
    else:
        result["forecast"] = None
        result["forecast_metrics"] = None

    prev_date = delivery_date - timedelta(days=1)
    prev_actuals = get_actuals_for_date(conn, prev_date)
    if prev_actuals is not None:
        result["naive_baseline_date"] = str(prev_date)
        result["naive_baseline"] = [{"hour_utc": h, "price": prev_actuals[h]} for h in range(_HOURS)]
        result["naive_baseline_metrics"] = _compute_shape_metrics(actuals, prev_actuals, cfg.cheap_hours_n)
    else:
        result["naive_baseline_date"] = str(prev_date)
        result["naive_baseline"] = None
        result["naive_baseline_metrics"] = None

    fc_corr = (result["forecast_metrics"] or {}).get("spearman")
    bl_corr = (result["naive_baseline_metrics"] or {}).get("spearman")
    if fc_corr is not None and bl_corr is not None:
        if fc_corr >= bl_corr:
            result["summary_text"] = (
                f"Профиль точнее наивного базиса: {fc_corr:.3f} vs {bl_corr:.3f} (Spearman)."
            )
        else:
            result["summary_text"] = (
                f"Наивный базис точнее профиля: {bl_corr:.3f} vs {fc_corr:.3f} (Spearman)."
            )
    elif fc_corr is not None:
        result["summary_text"] = f"Spearman профиля: {fc_corr:.3f} (базис недоступен)."
    else:
        result["summary_text"] = "Метрики недоступны."

    return result


def get_profiles_list(conn) -> list[dict[str, Any]]:
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("""
            SELECT   profile_group,
                     COUNT(*) AS hour_count,
                     AVG(price_median) AS avg_price,
                     MIN(sample_days)  AS sample_days,
                     MAX(built_at)     AS built_at
            FROM     dayahead_profiles
            GROUP BY profile_group
            ORDER BY profile_group
        """)
        rows = cur.fetchall()

    return [
        {
            "profile_group": r["profile_group"],
            "hour_count": int(r["hour_count"]),
            "avg_price": round(float(r["avg_price"]), 2) if r["avg_price"] is not None else None,
            "sample_days": int(r["sample_days"]) if r["sample_days"] is not None else 0,
            "built_at": r["built_at"].isoformat(),
            "is_complete": int(r["hour_count"]) == _HOURS,
        }
        for r in rows
    ]


# ─── Standalone runners (used by API background tasks) ───────────────────────


def rebuild_profiles_standalone() -> dict[str, Any]:
    conn = create_connection(load_config())
    try:
        ensure_schema(conn)
        return build_profiles(conn, cutoff_utc=datetime.now(timezone.utc))
    finally:
        conn.close()


def run_forecast_standalone() -> dict[str, Any]:
    conn = create_connection(load_config())
    try:
        ensure_schema(conn)
        return generate_forecast(conn, cutoff_utc=datetime.now(timezone.utc))
    finally:
        conn.close()
