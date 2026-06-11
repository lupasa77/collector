# Day-Ahead Profile Pipeline — Discovery Report

_Generated as part of Part 0 before writing any implementation code._

---

## Q1 — What table holds final day-ahead prices?

**Answer: `ibex_dayahead_history`** (NOT `ibex_actual_prices`).

`ibex_actual_prices` is populated by `actuals_writer.py` from `ACTUALS_SOURCE_TABLE=ibex_during_15`.  
It stores **intraday 15-min prices**, not day-ahead prices.

Day-ahead prices live in `ibex_dayahead_history`:
- Schema: `time_slot TIMESTAMPTZ`, `price INTEGER`, `captured_at TIMESTAMPTZ`
- To get the final (most recently captured) price per slot:
  ```sql
  SELECT DISTINCT ON (time_slot) time_slot, price
  FROM ibex_dayahead_history
  WHERE time_slot >= $1 AND time_slot < $2 AND price IS NOT NULL
  ORDER BY time_slot ASC, captured_at DESC, id DESC
  ```

---

## Q2 — What granularity?

**Answer: 24 hourly slots per delivery day (granularity_minutes = 60).**

Confirmed via `actuals_common.py`:
```python
MARKET_SPECS["ibex_dayahead"] = {"granularity_minutes": 60, ...}
```

Each delivery day has UTC slots: 00:00, 01:00, ..., 23:00.  
A complete day = exactly 24 non-NULL price entries.

---

## Q3 — How much history is available?

**Estimated: ~50 complete days as of 2026-05-27** (collector started ~2026-04-08).

The collector has been running since the initial commit. Some days near the start may be
incomplete (collector gaps). The pipeline filters them by requiring exactly 24 hours per day.

With 50 days we can form: `weekday` (~36 days), `weekend` (~14 days).  
Seasonal splits (≥ 8 days threshold): `weekday_spring`, `weekend_spring` both plausible.

---

## Q4 — Cutoff time and timezone

**Answer: 12:00 `Europe/Sofia` (UTC+2 in winter, UTC+3 in EEST summer).**

Client A must declare plans by 12:00 Sofia local time. The pipeline:
1. Runs a periodic scheduler container
2. At each cycle, checks if local hour ≥ 12
3. If yes: rebuilds profiles from history, generates tomorrow's forecast
4. Forecast is immutable after creation (`ON CONFLICT (delivery_date) DO NOTHING`)

---

## Q5 — Integration patterns

| Concern | Pattern used in this repo |
|---|---|
| Periodic background tasks | `while True` loop + `time.sleep(interval)` in a dedicated Docker container |
| Advisory locks | `try_acquire_advisory_lock(conn, lock_key)` from `db.py` |
| Database connections (API) | `ThreadedConnectionPool` (psycopg2), 2–10 connections |
| Database connections (scheduler) | `create_connection(load_config())` — one per cycle |
| API framework | FastAPI + `BackgroundTasks` for async action triggers |
| Background action tracking | `_enqueue_action()` + in-memory `ACTION_TASKS` dict |
| Datetime storage | All UTC in PostgreSQL; ZoneInfo("Europe/Sofia") for local cutoff logic |

**Lock key assigned: 9042029** (9042026=collector, 9042027=ML, 9042028=actuals_writer).

---

## Key isolation decisions

- New files only: `profile_pipeline.py`, `profile_scheduler.py`
- New tables only: `dayahead_profiles`, `dayahead_plan_forecasts`
- `ml_release_a.py` and all ML pipeline files are **not touched**
- `ibex_actual_prices` is **not used** for day-ahead ground truth
- No numpy/scipy — `statistics.median` / `statistics.mean` from stdlib
- Pure-Python Spearman correlation (same implementation as `api.py`)
