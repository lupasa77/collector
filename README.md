# IBEX Forecast History Platform

This project runs three Docker services:

- `ibex-history-collector`: background collector that writes changes from `ibex_*` into `*_history`.
- `ibex-history-api`: FastAPI service used by UI and analytics tools.
- `ibex-history-frontend`: React app for monitoring forecasts and their change history.

## Mandatory Contract

- `collector` is the mandatory MVP component.
- `api` and `frontend` are secondary components.
- If timeline or complexity conflicts happen, collector must remain fully operational even without API/UI.

- Absolute read-only policy for source tables:
- `ibex_dayahead`
- `ibex_during`
- `ibex_during_15`
- Forbidden on source tables: `ALTER`, `UPDATE`, `DELETE`, `TRIGGER`, `COMMENT ON`, index creation.
- Allowed writes only to project-owned tables: history tables and `collector_runs`.

## Database Placement

The database is external and stays where your source data already is.
This stack does not run PostgreSQL in Docker and does not move source data anywhere.

- Source tables and history tables are in the same existing DB.
- Collector reads source tables and writes history tables in that same DB.
- API reads from that same DB.
- You control connection by `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`.
- All project-created tables are tagged with `ai` via table comments.
- Collector mode is strictly: READ from source tables, WRITE only to history tables.

## Dedup And Change Semantics

- `row_fingerprint` is built from:
- `time_slot`
- table business fields (`price` or `average_price/last_price/max_price/min_price/traded_energy`)
- `source_created_at`
- `source_updated_at`
- Datetime values are normalized to UTC before fingerprint generation.

- Change decision is based on comparison with the latest saved row for the same `time_slot`.
- Compared fields are business fields plus `source_created_at` and `source_updated_at`.
- If no difference vs latest row, no new history row is inserted.
- If difference exists vs latest row, a new history row is inserted.
- If value returns to an older value, it is still inserted as a new row if it differs from the current latest row.
- If only `source_updated_at` changes, it is treated as a change and a new row is inserted.
- Before insert, collector reads latest history state and checks whether the same state is already the latest for that slot.

## Timezone Contract

- DB sessions are opened with `timezone=UTC`.
- Incoming `time_slot`, `created_at`, `updated_at` from source are normalized to UTC in collector.
- Source naive timestamps are interpreted using `SOURCE_TIMEZONE`.
- History tables store UTC-normalized values.
- API serializes datetime fields in ISO format with UTC offset.
- UI shows API-provided timestamps; browser locale may affect formatting style but not stored timezone semantics.

## Operational Safety

- Source tables are read-only.
- Writes happen only to history tables and `collector_runs`.
- PostgreSQL advisory lock (`COLLECTOR_LOCK_KEY`) allows only one active writer cycle at a time.
- Insert behavior is idempotent at cycle level via latest-state comparison before writing.
- Collector is failure-tolerant: cycle exceptions are logged, run status is marked failed, next cycle still runs.

## What Happens And Why

Forecasts in source tables are "living values": they are updated over time.
Without this platform, every new update overwrites the previous one, so the story of changes is lost.

This platform keeps that story.

- It regularly looks at current forecasts.
- It saves a new historical record only when something actually changed.
- It builds a timeline of how each `time_slot` forecast evolved from one market update to the next.

The result is a "forecast memory" layer on top of operational tables.

Why this matters:

- You can see not only the latest number, but how confident/unstable it was over time.
- You can understand which hours were repeatedly recalculated.
- You can analyze forecast drift before delivery and use it for strategy tuning.
- You can build better ML features from change dynamics, not from static snapshots.
- You can audit behavior after unusual trading results.

## What You Can Understand From The UI

The interface is designed to answer business questions quickly:

- Is the collector alive and writing history now?
- What do current forecasts look like in the selected window?
- Which values changed, and what exactly was changed (`old -> new`)?
- How did one specific hour evolve as new market information arrived?
- Which hours attract the most revisions (versions density)?
- Were there failed runs or data collection gaps?

In short: the UI turns raw forecast updates into a clear narrative of market expectation changes.

## Project Layout

- `collector.py`: collector polling and insert logic
- `db.py`: DB operations for collector
- `config.py`: collector env config and logging
- `api.py`: FastAPI endpoints for frontend
- `init.sql`: history tables, indexes, and `collector_runs`
- `frontend/`: React (Vite) app
- `Dockerfile`: collector image
- `Dockerfile.api`: API image
- `Dockerfile.frontend`: frontend image
- `docker-compose.yml`: full stack orchestration

## Quick Start

1. Create `.env`:

```bash
cp .env.example .env
```

2. Apply schema:

```bash
psql "host=$DB_HOST port=$DB_PORT dbname=$DB_NAME user=$DB_USER password=$DB_PASSWORD" -f init.sql
```

3. Start all services:

```bash
docker compose up -d --build
```

4. Open frontend:

- `http://localhost:${FRONTEND_PORT}` (default: `http://localhost:3015`)
- `http://172.31.168.2:${FRONTEND_PORT}` (default: `http://172.31.168.2:3015`)

5. Check API:

- `http://localhost:${API_PORT}/api/health` (default: `http://localhost:8015/api/health`)
- `http://localhost:${API_PORT}/docs` (default: `http://localhost:8015/docs`)
- `http://172.31.168.2:${API_PORT}/api/health` (default: `http://172.31.168.2:8015/api/health`)
- `http://172.31.168.2:${API_PORT}/docs` (default: `http://172.31.168.2:8015/docs`)

## Environment Variables

Required:

- `DB_HOST`
- `DB_PORT`
- `DB_NAME`
- `DB_USER`
- `DB_PASSWORD`

Collector options:

- `POLL_INTERVAL_SECONDS` (default `60`)
- `LOOKBACK_DAYS` (default `1`)
- `LOOKAHEAD_DAYS` (default `3`)
- `LOG_LEVEL` (default `INFO`)
- `COLLECTOR_NAME` (default `ibex_history_collector`)
- `SOURCE_TIMEZONE` (default `UTC`)
- `COLLECTOR_LOCK_KEY` (default `9042026`, shared across instances to prevent write races)

API options:

- `API_CORS_ORIGINS` (default `*`)
- `API_PORT` host port for API publish (default `8015`)
- `FRONTEND_PORT` host port for UI publish (default `3015`)

## Running Multiple Collector Instances

You can run multiple collector instances in parallel without data corruption.

- All instances should use the same `COLLECTOR_LOCK_KEY`.
- Only one instance gets DB advisory lock and performs write cycle.
- Other instances skip that cycle and try again on the next interval.
- Change detection is still checked against latest history row before each insert.

This gives active-passive behavior and prevents parallel active writers from interfering.

## Main API Endpoints

- `GET /api/collector/status`
- `GET /api/collector/runs?limit=200`
- `GET /api/forecasts/current?table=ibex_dayahead&lookback_hours=24&lookahead_hours=72`
- `GET /api/history/changes?table=ibex_dayahead&lookback_hours=24&lookahead_hours=72&limit=5000`
- `GET /api/history/versions?table=ibex_dayahead&captured_lookback_days=7`
- `GET /api/history/slot?table=ibex_dayahead&time_slot=2026-04-09T12:00:00Z`

## Logs

Collector:

```bash
docker compose logs -f ibex-history-collector
```

API:

```bash
docker compose logs -f ibex-history-api
```

Frontend:

```bash
docker compose logs -f ibex-history-frontend
```
