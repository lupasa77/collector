# System Inventory

Scope: repository files and current PostgreSQL database `grid_one_web_db2` inspected on 2026-06-11. Docker runtime state was not available: `docker compose ps` failed because Docker Desktop pipe `//./pipe/dockerDesktopLinuxEngine` was absent [needs verification].

## 1. Repository Structure

```text
.
|-- api.py                       FastAPI application and all HTTP handlers.
|-- collector.py                 polling collector from source IBEX tables into *_history tables.
|-- actuals_common.py            shared actual-price writer helpers.
|-- actuals_writer.py            periodic writer for ibex_actual_prices.
|-- backfill_actuals.py          one-off actual-price backfill entrypoint.
|-- config.py                    base environment loading and DB/collector config.
|-- db.py                        PostgreSQL connection and collector DB helpers.
|-- init.sql                     project-owned table/index DDL.
|-- ml_config.py                 ML environment config dataclass.
|-- ml_pipeline.py               legacy ML pipeline and release-A delegation.
|-- ml_release_a.py              release-A point-in-time ML pipeline.
|-- ml_trainer.py                periodic ML trainer entrypoint.
|-- profile_pipeline.py          day-ahead profile forecast pipeline.
|-- profile_scheduler.py         periodic profile scheduler entrypoint.
|-- plan_pipeline.py             day-ahead plan generation and read helpers.
|-- training_metrics.py          metric helpers used by tests/API.
|-- Dockerfile*                  collector/API/ML/frontend image definitions.
|-- docker-compose.yml           six compose services.
|-- docs/
|   |-- profile_pipeline_discovery.md
|   `-- system_inventory.md
|-- frontend/
|   |-- src/App.jsx              current React UI.
|   |-- src/components/          shared UI components.
|   |-- src/lib/                 dashboard constants/helpers.
|   |-- package.json             frontend scripts/dependencies.
|   |-- vite.config.js           Vite config and API proxy.
|   `-- nginx.conf               frontend production nginx config.
`-- tests/                       pytest/unittest coverage for API, config, ML, actuals, profile.
```

Ignored in this inventory: `node_modules`, `__pycache__`, `.pytest_cache`, generated `frontend/dist`.

## 2. Database Tables

Current DB: PostgreSQL 18.1, database `grid_one_web_db2`, schema `public`.

### Project Tables: Source

| Table | Columns | Written by | Read by | Coverage / count |
|---|---|---|---|---|
| `ibex_dayahead` | `id:int8`, `created_at:timestamp`, `price:int4`, `time_slot:timestamp`, `updated_at:timestamp` | External source; no INSERT/UPDATE in repo [needs verification]. | `collector.py:33`, `profile_pipeline.py:315`, `profile_pipeline.py:563` | `time_slot` 2024-05-29 01:00:00..2026-06-12 23:00:00; 17,851 rows |
| `ibex_dayahead_15` | `id:int8`, `created_at:timestamp`, `price:int4`, `time_slot:timestamp`, `updated_at:timestamp` | External source; no code reference found [needs verification]. | No repo read reference found [needs verification]. | `time_slot` 2026-01-30 00:00:00..2026-06-12 23:45:00; 12,860 rows |
| `ibex_during` | `id:int8`, `average_price:int4`, `created_at:timestamp`, `last_price:int4`, `max_price:int4`, `min_price:int4`, `time_slot:timestamp`, `traded_energy:int4`, `updated_at:timestamp` | External source; no INSERT/UPDATE in repo [needs verification]. | `collector.py:41`, API table spec `api.py:63` | `time_slot` 2024-02-09 00:00:00..2026-06-11 23:00:00; 20,420 rows |
| `ibex_during_15` | `id:int8`, `average_price:int4`, `created_at:timestamp`, `last_price:int4`, `max_price:int4`, `min_price:int4`, `time_slot:timestamp`, `traded_energy:int4`, `updated_at:timestamp` | External source; no INSERT/UPDATE in repo [needs verification]. | `collector.py:49`, API table spec `api.py:68` | `time_slot` 2024-02-09 00:00:00..2026-06-11 23:45:00; 81,968 rows |

### Project Tables: History

| Table | Columns | Written by | Read by | Coverage / count |
|---|---|---|---|---|
| `ibex_dayahead_history` | `id:int8`, `captured_at:timestamptz`, `source_created_at:timestamptz`, `source_updated_at:timestamptz`, `time_slot:timestamptz`, `price:int4`, `row_fingerprint:text` | `collector.py:121`, `db.py:122`; DDL `init.sql:1` | API history/forecast/dataset routes use table specs `api.py:56`; ML spec `ml_release_a.py:128`; plan reads latest at cutoff `plan_pipeline.py:106` | `time_slot` 2026-04-08 15:00:00+00..2026-06-12 23:00:00+00; 1,552 rows |
| `ibex_during_history` | `id:int8`, `captured_at:timestamptz`, `source_created_at:timestamptz`, `source_updated_at:timestamptz`, `time_slot:timestamptz`, `average_price:int4`, `last_price:int4`, `max_price:int4`, `min_price:int4`, `traded_energy:int4`, `row_fingerprint:text` | `collector.py:121`, `db.py:122`; DDL `init.sql:16` | API table spec `api.py:63`; ML spec `ml_release_a.py:135` | `time_slot` 2026-04-08 15:00:00+00..2026-06-11 23:00:00+00; 10,625 rows |
| `ibex_during_15_history` | same as `ibex_during_history` | `collector.py:121`, `db.py:122`; DDL `init.sql:35` | API table spec `api.py:68`; ML spec `ml_release_a.py:142`; actuals source default via `actuals_common.py:49` | `time_slot` 2026-04-08 14:15:00+00..2026-06-11 23:45:00+00; 49,565 rows |

### Project Tables: Actuals

| Table | Columns | Written by | Read by | Coverage / count |
|---|---|---|---|---|
| `ibex_actual_prices` | `time_slot:timestamptz`, `price:float8`, `published_at:timestamptz` | `actuals_common.py:548`, `actuals_common.py:572`; DDL `init.sql:78` | ML actuals query `ml_release_a.py:349`; profile actual curves `profile_pipeline.py:145`; API comparison `api.py:1918` | `time_slot` 2024-02-09 00:00:00+00..2026-06-11 13:00:00+00; 81,925 rows |

### Project Tables: ML

| Table | Columns | Written by | Read by | Coverage / count |
|---|---|---|---|---|
| `ml_training_runs` | `id:int8`, `model_name:text`, `table_name:text`, `target_field:text`, `selected_strategy:text`, `candidate_model_name:text`, `started_at:timestamptz`, `finished_at:timestamptz`, `status:text`, `train_rows:int4`, `test_rows:int4`, `train_slots:int4`, `test_slots:int4`, `window_start:timestamptz`, `window_end:timestamptz`, `evaluation_start:timestamptz`, `evaluation_end:timestamptz`, `metrics_json:jsonb`, `top_correlations_json:jsonb`, `feature_importances_json:jsonb`, `feature_columns_json:jsonb`, `artifact_sha256:text`, `artifact:bytea`, `error_message:text` | `ml_release_a.py:1808`, `ml_release_a.py:1825`; legacy `ml_pipeline.py:1049`, `ml_pipeline.py:1072`; DDL `init.sql:121` | API status/runs `api.py:1270`, `api.py:1286`; plan latest model `plan_pipeline.py:47`; prediction artifact load `ml_release_a.py:2012` | `started_at` 2026-04-28 06:50:09+00..2026-06-11 12:30:09+00; 178 rows |
| `ml_alerts` | `id:int8`, `created_at:timestamptz`, `severity:text`, `alert_type:text`, `model_name:text`, `table_name:text`, `target_field:text`, `artifact_sha256:text`, `artifact_schema_version:int4`, `feature_schema_version:int4`, `message:text`, `details:jsonb`, `status:text`, `resolved_at:timestamptz` | `ml_release_a.py:1965`; DDL `init.sql:156` | API alerts/monitoring `api.py:1336`, `api.py:1353`; release-A alert fetch `ml_release_a.py:3311` | `created_at` 2026-05-21 13:14:29+00..2026-06-04 07:51:53+00; 18 rows |
| `ml_prediction_audit` | `id:int8`, `created_at:timestamptz`, `model_name:text`, `table_name:text`, `target_field:text`, `artifact_sha256:text`, `artifact_schema_version:int4`, `feature_schema_version:int4`, `as_of_utc:timestamptz`, `time_slot:timestamptz`, `delivery_day:date`, `horizon_minutes:int4`, `horizon_bucket:text`, `current_value:float8`, `current_value_field:text`, `seasonal_baseline_prediction:float8`, `blend_baseline_prediction:float8`, `ml_raw_prediction:float8`, `active_prediction:float8`, `selected_baseline_strategy:text`, `selected_strategy:text`, `selected_alpha:float8`, `actual_final_value:float8`, `actual_available_at:timestamptz`, `error_*:float8`, `evaluation_status:text`, `warning_type:text`, `warning_message:text`, `fallback_reason:text` | `ml_release_a.py:2151`; DDL `init.sql:181` | Monitoring `ml_release_a.py:3350`; API monitoring `api.py:1353` | `time_slot` 2026-05-01 00:00:00+00..2026-06-08 23:45:00+00; 4,662 rows |

### Project Tables: Plans / Profile

| Table | Columns | Written by | Read by | Coverage / count |
|---|---|---|---|---|
| `dayahead_profiles` | `profile_group:text`, `hour_utc:int4`, `price_median:float8`, `price_mean:float8`, `sample_days:int4`, `built_at:timestamptz` | `profile_pipeline.py:340`, `profile_pipeline.py:377`; DDL `init.sql:227` | `profile_pipeline.py:408`, `profile_pipeline.py:651`; API profile endpoints `api.py:2205`, `api.py:2268` | `built_at` none; 0 rows |
| `dayahead_plan_forecasts` | `delivery_date:date`, `generated_at_utc:timestamptz`, `cutoff_utc:timestamptz`, `profile_group_used:text`, `sample_days:int4`, `hours_json:jsonb`, `cheap_hours_json:jsonb`, `peak_hours_json:jsonb` | `profile_pipeline.py:435`, `profile_pipeline.py:491`; DDL `init.sql:238` | `profile_pipeline.py:527`; API `/api/profile/forecast` `api.py:2205` | `delivery_date` none; 0 rows |
| `dayahead_plans` | `id:int8`, `cutoff_utc:timestamptz`, `delivery_date:date`, `horizon_days:int2`, `time_slot:timestamptz`, `profile_forecast:float8`, `ml_forecast:float8`, `yesterday_baseline:float8`, `dayahead_at_cutoff:float8`, `created_at:timestamptz` | `plan_pipeline.py:173`, `plan_pipeline.py:218`; profile DDL also ensures table `profile_pipeline.py:282`; DDL `init.sql:250` | `plan_pipeline.py:128`, `plan_pipeline.py:147`; API plan endpoints `api.py:2325`, `api.py:2346` | `time_slot` 2026-06-05 00:00:00+00..2026-06-08 23:00:00+00; 240 rows |

### Project Tables: Service

| Table | Columns | Written by | Read by | Coverage / count |
|---|---|---|---|---|
| `collector_runs` | `id:int8`, `collector_name:text`, `started_at:timestamptz`, `finished_at:timestamptz`, `status:text`, `rows_inserted:int4`, `error_message:text` | `db.py:39`, `db.py:51`; DDL `init.sql:88` | API status/runs `api.py:1054`, `api.py:1111`; dataset gaps `api.py:366` | `started_at` 2026-04-09 14:13:38+00..2026-06-11 13:26:37+00; 80,201 rows |
| `actuals_writer_runs` | `id:int8`, `writer_name:text`, `started_at:timestamptz`, `finished_at:timestamptz`, `status:text`, `rows_inserted:int4`, `rows_updated:int4`, `error_message:text` | `actuals_common.py:363`, `actuals_common.py:389`; DDL `init.sql:104` | No FastAPI route found for this table [needs verification] | `started_at` 2026-05-26 13:56:04+00..2026-06-11 13:27:19+00; 22,875 rows |

### Other Current DB Tables

These tables exist in `public`; no repo read/write references were found by text search [needs verification for external apps].

| Table | Columns (compact) | Count / coverage |
|---|---|---|
| `alarm_history` | id, acknowledged_at, acknowledged_by, alarm_id, alarm_name, clear_value, created_at, description, duration_seconds, event_time, event_type, notes, severity, tag_id, threshold_high, threshold_low, trigger_value, updated_at | 48,247; `created_at` 2025-12-16..2026-06-11 |
| `alarms` | id, acknowledged, acknowledged_by, action, activation_*, active, category, created_at, enabled, escalation_*, group_id, last_*, maintenance_*, name, priority, recipients, severity, tag_id, thresholds, updated_by | 94; `created_at` 2026-01-07..2026-05-06 |
| `archive_servers` | id, created_at, enabled, host, name, password, primary_server, updated_at, username | 4; `created_at` 2023-12-01..2024-07-23 |
| `comm_controllers`, `comm_controllers_archive` | controller ids/status/timestamps | 56 / 29,520; latest archive `created_at` 2026-06-11 |
| `commands`, `common_props`, `countries`, `regions`, `resources`, `roles`, `simple_props` | reference/metadata columns | counts: 29, 1, 2, 21, 14, 5, 0 |
| `device_*`, `devices`, `tags`, `tag_types` | device, token, type, property, tag metadata | counts: `devices` 917, `tags` 16,604, `tag_types` 647 |
| `energy_*`, `ec_contracts`, `owner_energy_company` | energy-company and object metadata | counts: `energy_objects` 159, `energy_companies` 11 |
| `ev_data`, `ev_data_type`, `transactions`, `reservations`, `ocpp_remote_start_requests` | EV/OCPP data | `transactions` 89,700; OCPP/reservations 0 |
| `hmi_logs`, `hubs`, `hubs_status`, `hubs_status_archive` | HMI and hub status | `hubs_status_archive` 2,291,266; latest `created_at` 2026-06-11 |
| `file_reports`, `images_data`, `repl_servers` | file/image/replication metadata | counts: 174, 1, 1 |
| `user_*`, `users`, `password_reset_token`, `new_location_token` | user, role, document, object ownership tables | `users` 569; `user_objects` 558 |

## 3. Processes: docker-compose

| Service | Container | Entrypoint / command | Env read by code | Code path | Frequency |
|---|---|---|---|---|---|
| `ibex-history-collector` | `ibex-history-collector` | `CMD ["python", "collector.py"]` from `Dockerfile:13`; compose build `docker-compose.yml:2` | `DB_*`, `POLL_INTERVAL_SECONDS`, `LOOKBACK_DAYS`, `LOOKAHEAD_DAYS`, `LOG_LEVEL`, `COLLECTOR_NAME`, `SOURCE_TIMEZONE`, `COLLECTOR_LOCK_KEY` in `config.py:91` | `collector.py:273` | Infinite loop sleeps `poll_interval_seconds` at `collector.py:292`; default 60s `config.py:93` |
| `ibex-actuals-writer` | `ibex-actuals-writer` | `["python", "actuals_writer.py"]` at `docker-compose.yml:14` | base `DB_*`; actuals env in `actuals_common.py:108` | `actuals_writer.py:113` | Infinite loop sleeps `writer_interval_seconds` at `actuals_writer.py:124`; default 60s `actuals_common.py:115` |
| `ibex-history-api` | `ibex-history-api` | `uvicorn api:app --host 0.0.0.0 --port 8000` at `Dockerfile.api:13` | `DB_*`, `SOURCE_TIMEZONE`, `LOG_LEVEL`, `API_CORS_ORIGINS`, ML env through `load_ml_config()` | `api.py:915` | HTTP server; healthcheck every 30s in `docker-compose.yml:25` |
| `ibex-history-frontend` | `ibex-history-frontend` | `nginx -g "daemon off;"` at `Dockerfile.frontend:19` | build-time Vite proxy `VITE_API_PROXY_TARGET` in `frontend/vite.config.js:6`; runtime nginx config [needs verification] | `frontend/src/App.jsx:2268` | HTTP server; healthcheck every 30s in `docker-compose.yml:42` |
| `ibex-self-learning-trainer` | `ibex-self-learning-trainer` | `CMD ["python", "ml_trainer.py"]` at `Dockerfile.ml:13` | base `DB_*`; ML env in `ml_config.py:198` | `ml_trainer.py:14` | Infinite loop sleeps `retrain_interval_seconds` at `ml_trainer.py:37`; default 21600s `ml_config.py:205` |
| `ibex-profile-scheduler` | `ibex-profile-scheduler` | `["python", "profile_scheduler.py"]` at `docker-compose.yml:62` | base `DB_*`; profile env in `profile_pipeline.py:44`; `LOG_LEVEL` in `profile_scheduler.py:51` | `profile_scheduler.py:49` | Infinite loop sleeps `scheduler_interval_seconds` at `profile_scheduler.py:59`; default 300s `profile_pipeline.py:60`; skips before local cutoff at `profile_scheduler.py:26` |

## 4. HTTP API Endpoints

All routes are declared on `app = FastAPI(...)` at `api.py:915`.

| Group | Method path | Handler | Params/body | Data source / module | One-line behavior |
|---|---|---|---|---|---|
| health | GET `/api/health` | `healthcheck()` `api.py:925` | none | DB `SELECT 1` `api.py:939`; schema contract `api.py:796` | DB and schema health. |
| meta | GET `/api/meta` | `get_meta()` `api.py:979` | none | `TABLE_SPECS` `api.py:56` | Returns market/table metadata. |
| collector | GET `/api/collector/status` | `get_collector_status()` `api.py:1054` | none | `collector_runs` `api.py:1062` | Latest collector status. |
| collector | GET `/api/collector/runs` | `get_collector_runs()` `api.py:1111` | `limit` query | `collector_runs` `api.py:1116` | Recent collector runs. |
| collector/action | POST `/api/actions/collector/run-once` | `run_collector_once()` `api.py:1488` | none | `collector.run_cycle` import `api.py:1490` | Enqueues one collector cycle. |
| forecast/history | GET `/api/forecasts/current` | `get_current_forecasts()` `api.py:1126` | `table`, `lookback_hours`, `lookahead_hours`, `limit` | selected history table `api.py:1140` | Current/latest rows from history table. |
| history | GET `/api/history/changes` | `get_history_changes()` `api.py:1161` | `table`, lookback/lookahead, `limit` | selected history table `api.py:1178` | Returns historical captured versions/changes. |
| history | GET `/api/history/versions` | `get_versions_per_slot()` `api.py:1202` | `table`, lookback/lookahead | selected history table `api.py:1215` | Counts versions per slot. |
| history | GET `/api/history/slot` | `get_slot_evolution()` `api.py:1234` | `table`, `time_slot` | selected history table `api.py:1249` | Slot evolution over captures. |
| dataset | GET `/api/ml/dataset/preview` | `get_ml_dataset_preview()` `api.py:1004` | `table`, `target_field`, scope params | `preview_training_dataset` `api.py:1027` | ML dataset preview. |
| dataset | GET `/api/dataset/gaps` | `get_dataset_gaps()` `api.py:1563` | `table`, gap threshold, scope | `collector_runs`, history table `api.py:1579` | Collector/history gap report. |
| dataset | GET `/api/dataset/preview` | `get_dataset_preview_with_gaps()` `api.py:1603` | table/target/scope | `_build_dataset_preview_query` `api.py:222`; `preview_training_dataset` | Dataset preview plus gap/coverage metadata. |
| ml | GET `/api/ml/status` | `get_ml_status()` `api.py:1270` | `table`, `target_field` | `get_ml_status_payload` `api.py:1279` | Latest model status. |
| ml | GET `/api/ml/runs` | `get_ml_runs()` `api.py:1286` | `table`, `target_field`, `limit` | `ml_training_runs` `api.py:1320` | Training run list. |
| ml | GET `/api/ml/alerts` | `get_ml_alerts()` `api.py:1336` | `table`, `target_field` | `get_ml_alert_rows` `api.py:1346` | ML alerts. |
| ml | GET `/api/ml/monitoring` | `get_ml_monitoring()` `api.py:1353` | `table`, `target_field` | `get_ml_monitoring_payload` `api.py:1362` | Prediction audit metrics. |
| ml/predict | GET `/api/ml/predictions/current` | `get_current_ml_predictions()` `api.py:1368` | `table`, `target_field`, horizon params | `predict_current_slots` `api.py:1384` | Current ML/baseline predictions. |
| ml/predict | GET `/api/ml/predictions/replay` | `get_historical_ml_predictions()` `api.py:1399` | `table`, `target_field`, `as_of`, horizon params | `predict_historical_slots` `api.py:1418` | Point-in-time replay. |
| ml/predict | GET `/api/ml/predictions/replay-range` | `get_historical_ml_prediction_range()` `api.py:1433` | table/target/date range | `replay_historical_range` `api.py:1457` | Multi-day replay. |
| ml/action | POST `/api/actions/ml/train-once` | `run_ml_train_once()` `api.py:1508` | `MlActionRequest` body `api.py:105` | `run_training_cycle` `api.py:1519` | Enqueues one training cycle. |
| ml/action | POST `/api/actions/ml/predict-current` | `run_prediction_once()` `api.py:1727` | `PredictionActionRequest` body `api.py:112` | `predict_current_slots` `api.py:1737` | Enqueues current prediction run. |
| actions | GET `/api/actions` | `get_action_tasks()` `api.py:1472` | `limit` | in-memory `ACTION_TASKS` `api.py:78` | Lists background tasks since API process start. |
| actions | GET `/api/actions/{task_id}` | `get_action_task()` `api.py:1478` | path `task_id` | in-memory `ACTION_TASKS` | Task detail. |
| comparison | GET `/api/comparison/day` | `get_comparison_day()` `api.py:1858` | `date`, `table`, `target_field` | actuals `api.py:1918`, ML replay, day-ahead history `api.py:2062`, profile forecast | Day comparison chart data. |
| profile | GET `/api/profile/forecast` | `get_profile_forecast_endpoint()` `api.py:2205` | `delivery_date` | `profile_pipeline.get_forecast_for_date` | Day-ahead profile forecast. |
| profile | GET `/api/profile/comparison` | `get_profile_comparison_endpoint()` `api.py:2241` | `delivery_date` | `profile_pipeline.get_comparison` | Profile forecast vs actuals. |
| profile | GET `/api/profile/profiles` | `list_profiles_endpoint()` `api.py:2268` | none | `profile_pipeline.get_profiles_list` | Available profile groups. |
| profile/action | POST `/api/actions/profile/rebuild` | `trigger_profile_rebuild()` `api.py:2286` | none | `profile_pipeline.rebuild_profiles_standalone` | Enqueues profile rebuild. |
| profile/action | POST `/api/actions/profile/forecast-once` | `trigger_profile_forecast_once()` `api.py:2297` | none | `profile_pipeline.run_forecast_standalone` | Enqueues one profile forecast. |
| plan/action | POST `/api/actions/plan/generate` | `trigger_plan_generate()` `api.py:2308` | none | `plan_pipeline.generate_plan` | Generates day-ahead plan synchronously. |
| plan | GET `/api/plan/` | `get_plan_endpoint()` `api.py:2325` | `date` | `plan_pipeline.get_plan_for_date` | Plan for one delivery date. |
| plan | GET `/api/plan/range` | `get_plan_range_endpoint()` `api.py:2346` | `from_date`, `to_date` | `plan_pipeline.get_plan_range` | Plans over date range. |

## 5. Forecast / Prediction Modules

### `ml_release_a.py`

Key functions:

| Function | Line | Inputs | Outputs | Notes |
|---|---:|---|---|---|
| `run_training_cycle_release_a(config)` | `ml_release_a.py:2508` | history table from market spec, actuals table via `_load_data_bundle` | writes `ml_training_runs`; may write `ml_alerts` | Main release-A training path. |
| `preview_training_dataset_release_a(...)` | `ml_release_a.py:2401` | history + actuals | returns preview payload | Used by API dataset preview. |
| `predict_current_slots_release_a(...)` | `ml_release_a.py:3007` | latest artifact from `ml_training_runs`, current history snapshots | returns predictions; writes audit through `_build_prediction_rows` path [needs verification] | Current predictions. |
| `predict_historical_slots_release_a(...)` | `ml_release_a.py:3113` | artifact as of training run/date, history/actuals | returns replay rows | Replay predictions. |
| `replay_historical_range_release_a(...)` | `ml_release_a.py:3218` | date range | returns replay summaries | Multi-day replay. |
| `build_point_in_time_dataset(...)` | `ml_release_a.py:1053` | `DataBundle` history + actuals | returns training dataframe | Builds features only from visible state. |
| `build_feature_row(...)` | `ml_release_a.py:944` | slot history visible at `as_of_utc`, actual lookup | feature row | Calls actual lag/seasonal/revision helpers. |

Actual source: `ibex_actual_prices` through `_build_actuals_query()` `ml_release_a.py:349` using `ML_ACTUALS_TABLE`, `ML_ACTUALS_TARGET_FIELD`, and availability fields from `ml_config.py:217`.

Look-ahead protection:

- Actuals availability policy enforced in `_ensure_actuals_availability_policy()` `ml_release_a.py:384`: production requires an actual availability field or explicit safe-lag fallback.
- Available actuals are filtered by `published_at <= as_of_utc` in `_filter_available_actuals()` `ml_release_a.py:766`.
- Feature construction receives `as_of_utc` in `build_feature_row()` `ml_release_a.py:944`.
- Latest artifacts can be constrained by `trained_at_or_before` in `_load_latest_artifact()` `ml_release_a.py:2012`.

### `ml_pipeline.py`

`run_training_cycle(config)` delegates to release-A when `use_release_a_mode(config)` is true `ml_pipeline.py:1504`. Legacy functions still present:

| Function | Line | Inputs | Outputs |
|---|---:|---|---|
| `build_training_dataset(conn, table_name, target_field)` | `ml_pipeline.py:487` | history table from `TABLE_SPECS` `ml_pipeline.py:183` | dataframe |
| `predict_current_slots(...)` | `ml_pipeline.py:1756` | artifact + history | returns predictions |
| `predict_historical_slots(...)` | `ml_pipeline.py:1914` | artifact + history | returns replay |
| `replay_historical_range(...)` | `ml_pipeline.py:2149` | date range | returns range replay |

Actual source: legacy path uses final values from history tables, while release-A uses `ibex_actual_prices`; active default is release-A because `use_release_a_mode()` exists at `ml_release_a.py:215` and `run_training_cycle()` delegates at `ml_pipeline.py:1504` [needs verification from current env if `ML_RELEASE_A_MODE` controls this].

### `profile_pipeline.py`

| Function | Line | Inputs | Outputs |
|---|---:|---|---|
| `build_profiles(conn, cutoff_utc)` | `profile_pipeline.py:340` | `ibex_dayahead` complete days before cutoff | writes `dayahead_profiles` |
| `generate_forecast(conn, cutoff_utc)` | `profile_pipeline.py:435` | `dayahead_profiles` | writes `dayahead_plan_forecasts` |
| `get_forecast_for_date(conn, delivery_date)` | `profile_pipeline.py:527` | `dayahead_plan_forecasts` | returns forecast or status |
| `get_comparison(conn, delivery_date)` | `profile_pipeline.py:588` | forecast + actuals | returns comparison metrics |
| `get_profiles_list(conn)` | `profile_pipeline.py:651` | `dayahead_profiles` | returns profile summaries |

Actual source: `get_actual_price_curve()` reads `ibex_actual_prices` `profile_pipeline.py:145`; `get_actuals_for_date()` reads `ibex_dayahead` as actual day-ahead curve for profile comparison `profile_pipeline.py:552` [needs verification: name says actuals, SQL reads `ibex_dayahead`].

Look-ahead protection: `build_profiles()` takes a cutoff and `_get_complete_days()` filters completed days before cutoff `profile_pipeline.py:305`; scheduler skips before local cutoff `profile_scheduler.py:26`.

Current DB state: `dayahead_profiles` has 0 rows and `dayahead_plan_forecasts` has 0 rows, so `/api/profile/forecast` can return `no_profile`/`not_found`; UI has explicit `no_profile` rendering at `frontend/src/App.jsx:2112`.

### `plan_pipeline.py`

| Function | Line | Inputs | Outputs |
|---|---:|---|---|
| `generate_plan(conn, cutoff_utc, horizons=[1,2,3])` | `plan_pipeline.py:173` | latest successful ML run, ML curve, day-ahead at cutoff | writes `dayahead_plans` |
| `_latest_success_run_id(conn, cutoff_utc)` | `plan_pipeline.py:47` | `ml_training_runs` | latest run id before cutoff |
| `_ml_curve(...)` | `plan_pipeline.py:67` | `predict_historical_slots` | forecast map |
| `_latest_dayahead_by_slot(...)` | `plan_pipeline.py:106` | `ibex_dayahead_history` | latest day-ahead prices before cutoff |
| `get_plan_for_date(conn, delivery_date)` | `plan_pipeline.py:147` | `dayahead_plans` | one-date plan payload |
| `get_plan_range(conn, from_date, to_date)` | `plan_pipeline.py:161` | `dayahead_plans` | range payload |

Actual source: plan generation does not read `ibex_actual_prices` directly; it uses ML replay output and day-ahead history at cutoff `plan_pipeline.py:67`, `plan_pipeline.py:106`.

Look-ahead protection: latest ML run is constrained to `finished_at <= cutoff_utc` in `_latest_success_run_id()` `plan_pipeline.py:47`; day-ahead snapshots are constrained by `captured_at <= cutoff_utc` in `_latest_dayahead_by_slot()` `plan_pipeline.py:106`.

## 6. Frontend Structure

Current UI is a single React app in `frontend/src/App.jsx`; `App()` starts at `frontend/src/App.jsx:2268`.

| Navigation label | Component | API calls |
|---|---|---|
| Overview | `OverviewTab` `frontend/src/App.jsx:373`; rendered `frontend/src/App.jsx:2393` | global `/api/health`, `/api/collector/status`, `/api/ml/status`, `/api/actions` at `frontend/src/App.jsx:2282` |
| Forecast | `ForecastTab` `frontend/src/App.jsx:496`; rendered `frontend/src/App.jsx:2396` | `/api/forecasts/current` `frontend/src/App.jsx:512` |
| History | `HistoryTab` `frontend/src/App.jsx:586`; rendered `frontend/src/App.jsx:2397` | `/api/history/changes` `frontend/src/App.jsx:603`; `/api/history/slot` `frontend/src/App.jsx:620` |
| Dataset | `DatasetTab` `frontend/src/App.jsx:818`; rendered `frontend/src/App.jsx:2398` | `/api/dataset/gaps`, `/api/dataset/preview` `frontend/src/App.jsx:851`; preview refresh `frontend/src/App.jsx:1066` |
| Training | `TrainingTab` `frontend/src/App.jsx:1046`; rendered `frontend/src/App.jsx:2399` | `/api/ml/runs` `frontend/src/App.jsx:1080`; `/api/actions/{taskId}` `frontend/src/App.jsx:1097`; POST `/api/actions/ml/train-once` `frontend/src/App.jsx:1118` |
| Model | `ModelTab` `frontend/src/App.jsx:1293`; rendered `frontend/src/App.jsx:2400` | `/api/ml/predictions/current` `frontend/src/App.jsx:1310`; POST train `frontend/src/App.jsx:1329`; `/api/ml/predictions/replay` `frontend/src/App.jsx:1349` |
| Comparison | `ForecastComparisonTab` `frontend/src/App.jsx:1640`; rendered `frontend/src/App.jsx:2401` | `/api/comparison/day` `frontend/src/App.jsx:1667` |
| Plan ahead | `PlanAheadTab` `frontend/src/App.jsx:1897`; rendered `frontend/src/App.jsx:2402` | `/api/plan/` `frontend/src/App.jsx:1906`; POST `/api/actions/plan/generate` `frontend/src/App.jsx:1918` |
| Day-ahead | `DayaheadPlanTab` `frontend/src/App.jsx:1966`; rendered `frontend/src/App.jsx:2403` | `/api/profile/forecast` `frontend/src/App.jsx:1987`; `/api/profile/comparison` `frontend/src/App.jsx:2002`; `/api/profile/profiles` `frontend/src/App.jsx:2015`; profile actions `frontend/src/App.jsx:2030`, `frontend/src/App.jsx:2039` |
| System | `SystemTab` `frontend/src/App.jsx:1491`; rendered `frontend/src/App.jsx:2404` | `/api/collector/runs` `frontend/src/App.jsx:1502`; POST collector/predict actions `frontend/src/App.jsx:1518`, `frontend/src/App.jsx:1532` |

Navigation labels are declared at `frontend/src/App.jsx:2320`.

## 7. Configuration

| Variable | Default | Used at |
|---|---|---|
| `DB_HOST` | required | `config.py:98` |
| `DB_PORT` | `5432` | `config.py:99` |
| `DB_NAME` | required | `config.py:100` |
| `DB_USER` | required | `config.py:101` |
| `DB_PASSWORD` | required | `config.py:102` |
| `POLL_INTERVAL_SECONDS` | `60` | collector config `config.py:93`; legacy ML fallback `ml_pipeline.py:1532` |
| `LOOKBACK_DAYS` | `1` | `config.py:104` |
| `LOOKAHEAD_DAYS` | `3` | `config.py:105` |
| `LOG_LEVEL` | `INFO` | `config.py:106`, API task logging `api.py:877`, profile scheduler `profile_scheduler.py:51` |
| `COLLECTOR_NAME` | `ibex_history_collector` | `config.py:107` |
| `SOURCE_TIMEZONE` | `UTC` | `config.py:108`, API serialization `api.py:140` |
| `COLLECTOR_LOCK_KEY` | `9042026` | `config.py:109` |
| `API_CORS_ORIGINS` | `*` | `api.py:918` |
| `API_PORT` | `8015` | compose port mapping `docker-compose.yml:24` |
| `FRONTEND_PORT` | `3015` | compose port mapping `docker-compose.yml:38` |
| `VITE_API_PROXY_TARGET` | `http://127.0.0.1:8015` | `frontend/vite.config.js:6` |
| `ML_MODEL_NAME` | `ibex_release_a_correction_v1` | `ml_config.py:202` |
| `ML_TABLE_NAME` | `ibex_during_15` | `ml_config.py:203` |
| `ML_TARGET_FIELD` | `last_price` | `ml_config.py:204` |
| `ML_RETRAIN_INTERVAL_SECONDS` | `21600` | `ml_config.py:205` |
| `ML_EVALUATION_DAYS` | `3` | `ml_config.py:206` |
| `ML_MIN_TRAIN_ROWS` | `2000` | `ml_config.py:207` |
| `ML_MIN_UNIQUE_SLOTS` | `200` | `ml_config.py:208` |
| `ML_LOCK_KEY` | `9042027` | `ml_config.py:209` |
| `ML_CANDIDATE_MODEL_KEY` | `ridge` | `ml_config.py:210` |
| `ML_DATASET_SCOPE` | `all_history` | `ml_config.py:211` |
| `ML_DATASET_DAYS` | none | `ml_config.py:212` |
| `ML_DATASET_MODE` | `point_in_time` | `ml_config.py:216` |
| `ML_FINAL_VALUE_SOURCE` | `actuals_table` | `ml_config.py:217` |
| `ML_ACTUALS_TABLE` | `ibex_actual_prices` | `ml_config.py:218` |
| `ML_ACTUALS_TIME_SLOT_FIELD` | `time_slot` | `ml_config.py:219` |
| `ML_ACTUALS_TARGET_FIELD` | `price` | `ml_config.py:220` |
| `ML_ACTUALS_AVAILABLE_AT_FIELD` | none | `ml_config.py:221` |
| `ML_ACTUALS_MARKET_FIELD` | none | `ml_config.py:222` |
| `ML_ACTUALS_MARKET_VALUE` | none | `ml_config.py:223` |
| `ML_ACTUALS_SAFE_LAG_MINUTES_DAYAHEAD` | none | `ml_config.py:224` |
| `ML_ACTUALS_SAFE_LAG_MINUTES_INTRADAY` | none | `ml_config.py:225` |
| `ML_ACTUALS_SAFE_LAG_MINUTES_INTRADAY_15` | none | `ml_config.py:226` |
| `ML_REQUIRE_ACTUALS_AVAILABLE_AT_FOR_PRODUCTION` | `True` | `ml_config.py:227` |
| `ML_ALLOW_ACTUALS_SAFE_LAG_FALLBACK` | `False` | `ml_config.py:228` |
| `ML_FORECAST_HORIZONS_MINUTES` | `2880,1440,720,360,180,60,30,15` | `ml_config.py:229` |
| `ML_VALIDATION_MODE` | `walk_forward_nested` | `ml_config.py:234` |
| `ML_SELECTION_BLOCK_UNIT` | `delivery_day` | `ml_config.py:235` |
| `ML_PARALLEL_FOLDS` | `True` | `ml_config.py:236` |
| `ML_PARALLEL_WORKERS` | `auto` | `ml_config.py:237` |
| `ML_NESTED_CV_ENABLED` | `True` | `ml_config.py:238` |
| `ML_MIN_TRAIN_DELIVERY_DAYS` | `14` | `ml_config.py:239` |
| `ML_MIN_VALIDATION_DELIVERY_DAYS` | `7` | `ml_config.py:240` |
| `ML_MIN_HOLDOUT_DELIVERY_DAYS` | `7` | `ml_config.py:241` |
| `ML_MIN_DELIVERY_DAYS_FOR_CORRECTION_ACTIVE` | `21` | `ml_config.py:242` |
| `ML_BASELINE_ROUTER_ENABLED` | `True` | `ml_config.py:243` |
| `ML_MIN_DELIVERY_DAYS_FOR_BASELINE_ROUTER` | `14` | `ml_config.py:244` |
| `ML_MIN_DELIVERY_DAYS_PER_BUCKET_FOR_BASELINE_OVERRIDE` | `14` | `ml_config.py:245` |
| `ML_MIN_RELATIVE_BASELINE_IMPROVEMENT` | `0.03` | `ml_config.py:250` |
| `ML_BASELINE_BLEND_OPTIMIZATION` | `bounded_scalar` | `ml_config.py:251` |
| `ML_MIN_RELATIVE_MAE_IMPROVEMENT` | `0.05` | `ml_config.py:252` |
| `ML_ENABLE_BLOCK_BOOTSTRAP` | `True` | `ml_config.py:253` |
| `ML_BLOCK_BOOTSTRAP_ROUNDS` | `5000` | `ml_config.py:254` |
| `ML_BLOCK_BOOTSTRAP_UNIT` | `delivery_day` | `ml_config.py:255` |
| `ML_MIN_BOOTSTRAP_DELIVERY_DAYS` | `21` | `ml_config.py:256` |
| `ML_BOOTSTRAP_PARALLEL` | `True` | `ml_config.py:257` |
| `ML_BOOTSTRAP_CONFIDENCE_GLOBAL` | `0.95` | `ml_config.py:258` |
| `ML_SHRINKAGE_ALPHAS` | `0.0..1.0 by 0.1` | `ml_config.py:259` |
| `ML_ENABLE_PER_HORIZON_ALPHA` | `False` | `ml_config.py:260` |
| `ML_USE_SEASONAL_AS_FEATURE` | `False` | `ml_config.py:261` |
| `ML_SEASONAL_*`, `ML_ACTUAL_ROLLING_*` | see code defaults | `ml_config.py:262` through `ml_config.py:268` |
| `ML_ACTIVE_MODEL_ALLOW_TREE_MODELS` | `False` | `ml_config.py:269` |
| `ML_EXPERIMENTAL_GPU_MODELS_ENABLED` | `False` | `ml_config.py:270` |
| `ML_FEATURE_SELECTION_METHOD` | `curated_filter_permutation` | `ml_config.py:271` |
| `ML_MAX_FEATURES_ABSOLUTE` | `30` | `ml_config.py:272` |
| `ML_FEATURE_NULL_RATE_MAX` | `0.40` | `ml_config.py:273` |
| `ML_FEATURE_CORRELATION_MAX` | `0.95` | `ml_config.py:274` |
| `ML_PERMUTATION_IMPORTANCE_ENABLED` | `True` | `ml_config.py:275` |
| `ML_PERMUTATION_IMPORTANCE_REPEATS` | `100` | `ml_config.py:276` |
| `ML_PERMUTATION_IMPORTANCE_PARALLEL` | `True` | `ml_config.py:277` |
| `ML_WIN_RATE_EPSILON` | `0.01` | `ml_config.py:278` |
| `ML_REPLAY_PARALLEL` | `True` | `ml_config.py:279` |
| `ML_DRIFT_ALERT_MODE` | `log_only` | `ml_config.py:280` |
| `ML_MIN_EVALUATED_DAYS_FOR_DRIFT_ALERTS` | `60` | `ml_config.py:281` |
| `ACTUALS_SOURCE_TABLE` | `ML_TABLE_NAME` or `ibex_during_15` | `actuals_common.py:108` |
| `ACTUALS_SOURCE_TARGET_FIELD` | `ML_TARGET_FIELD` or market default | `actuals_common.py:110` |
| `ACTUALS_WRITER_NAME` | `ibex_actuals_writer` | `actuals_common.py:114` |
| `ACTUALS_WRITER_INTERVAL_SECONDS` | `60` | `actuals_common.py:115` |
| `ACTUALS_WRITER_LOCK_KEY` | `9042028` | `actuals_common.py:116` |
| `ACTUALS_BACKFILL_PUBLISH_LAG_MINUTES` | market-dependent [needs verification] | `actuals_common.py:123` |
| `PROFILE_CUTOFF_TIMEZONE` | `Europe/Sofia` | `profile_pipeline.py:45` |
| `PROFILE_CUTOFF_HOUR_LOCAL` | `12` | `profile_pipeline.py:52` |
| `PROFILE_CHEAP_HOURS_N` | `4` | `profile_pipeline.py:53` |
| `PROFILE_PEAK_HOURS_M` | `4` | `profile_pipeline.py:54` |
| `PROFILE_FORECAST_LOOKBACK_DAYS` | `56` | `profile_pipeline.py:55` |
| `PROFILE_FORECAST_MIN_SIMILAR_DAYS` | `10` | `profile_pipeline.py:56` |
| `PROFILE_MIN_DAYS_FOR_SEASONAL` | `8` | `profile_pipeline.py:57` |
| `PROFILE_OUTLIER_PRICE_MAX` | `5000.0` | `profile_pipeline.py:58` |
| `PROFILE_OUTLIER_PRICE_MIN` | `-500.0` | `profile_pipeline.py:59` |
| `PROFILE_SCHEDULER_INTERVAL_SECONDS` | `300` | `profile_pipeline.py:60` |
| `PROFILE_LOCK_KEY` | `9042029` | `profile_pipeline.py:61` |

## 8. Current State

### Active ML Model

Latest successful `ml_training_runs` row:

| id | model_name | table | target | strategy | candidate | started_at | finished_at |
|---:|---|---|---|---|---|---|---|
| 178 | `ibex_release_a_correction_v1` | `ibex_during_15` | `last_price` | `baseline_router` | `ridge_residual_correction_v1` | 2026-06-11 12:30:09+00 | 2026-06-11 12:41:09+00 |

The active selected strategy is `baseline_router`, not `ml_correction`; release-A code records `selected_strategy` in `ml_training_runs` via `_finish_training_run()` `ml_release_a.py:1825`.

### Key Table Counts

| Table | Rows |
|---|---:|
| `ibex_dayahead` | 17,851 |
| `ibex_during` | 20,420 |
| `ibex_during_15` | 81,968 |
| `ibex_dayahead_history` | 1,552 |
| `ibex_during_history` | 10,625 |
| `ibex_during_15_history` | 49,565 |
| `ibex_actual_prices` | 81,925 |
| `collector_runs` | 80,201 |
| `actuals_writer_runs` | 22,875 |
| `ml_training_runs` | 178 |
| `ml_alerts` | 18 |
| `ml_prediction_audit` | 4,662 |
| `dayahead_profiles` | 0 |
| `dayahead_plan_forecasts` | 0 |
| `dayahead_plans` | 240 |

### Last Periodic Runs

| Process | Tracking table | Last row |
|---|---|---|
| collector | `collector_runs` | id 80201, `success`, started 2026-06-11 13:26:37+00, finished 2026-06-11 13:26:37+00, rows_inserted 0 |
| actuals writer | `actuals_writer_runs` | id 22875, `success`, started 2026-06-11 13:27:19+00, finished 2026-06-11 13:27:20+00, rows_inserted 0, rows_updated 0 |
| ML trainer | `ml_training_runs` | id 178, `success`, started 2026-06-11 12:30:09+00, finished 2026-06-11 12:41:09+00 |
| profile scheduler | none found | No run table exists for profile scheduler; `dayahead_profiles` and `dayahead_plan_forecasts` have 0 rows [needs verification]. |
| plan generator | `dayahead_plans` | latest `time_slot` 2026-06-08 23:00:00+00; no separate run table exists [needs verification]. |

### Errors In Last 24 Hours

Query across `collector_runs`, `actuals_writer_runs`, and `ml_training_runs` found no rows with non-null `error_message` in the last 24 hours. Docker/container logs were not available because Docker Desktop was not reachable [needs verification].

## 9. What The System Does Not Do

- No repo endpoint for `actuals_writer_runs`; only DB writer helpers were found (`actuals_common.py:363`, `actuals_common.py:389`).
- No persistent DB table for API background action tasks; API stores them in process memory at `api.py:78`.
- No profile run tracking table; profile scheduler logs cycles but writes only profile/forecast tables (`profile_scheduler.py:21`, `profile_pipeline.py:340`, `profile_pipeline.py:435`).
- No `dayahead_profiles` or `dayahead_plan_forecasts` data currently exists; current UI handles `no_profile` in `frontend/src/App.jsx:2112`.
- No compose service for `backfill_actuals.py`; it exists as a standalone script file.
- No code writes source tables `ibex_dayahead`, `ibex_during`, `ibex_during_15`; collector reads them and writes history.
- No HTTP endpoint to delete ML artifacts or alerts was found; API exposes read/status and train/predict actions only.
- No Docker runtime verification completed; compose definitions exist, but current Docker daemon was unavailable.

---

Created: 2026-06-11  
Repository commit: `e829c42e338b81947d25ef7e665ca7a020bae54c`  
Database version: PostgreSQL 18.1 (Ubuntu 18.1-1.pgdg24.04+2), database `grid_one_web_db2`
