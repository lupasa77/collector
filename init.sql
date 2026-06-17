CREATE TABLE IF NOT EXISTS ibex_dayahead_history (
    id BIGSERIAL PRIMARY KEY,
    captured_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    source_created_at TIMESTAMPTZ NULL,
    source_updated_at TIMESTAMPTZ NULL,
    time_slot TIMESTAMPTZ NOT NULL,
    price INTEGER NULL,
    row_fingerprint TEXT NULL
);
ALTER TABLE ibex_dayahead_history
    ALTER COLUMN captured_at SET DEFAULT NOW();
ALTER TABLE ibex_dayahead_history
    ADD COLUMN IF NOT EXISTS row_fingerprint TEXT NULL;
COMMENT ON TABLE ibex_dayahead_history IS 'tag: ai';

CREATE TABLE IF NOT EXISTS ibex_during_history (
    id BIGSERIAL PRIMARY KEY,
    captured_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    source_created_at TIMESTAMPTZ NULL,
    source_updated_at TIMESTAMPTZ NULL,
    time_slot TIMESTAMPTZ NOT NULL,
    average_price INTEGER NULL,
    last_price INTEGER NULL,
    max_price INTEGER NULL,
    min_price INTEGER NULL,
    traded_energy INTEGER NULL,
    row_fingerprint TEXT NULL
);
ALTER TABLE ibex_during_history
    ALTER COLUMN captured_at SET DEFAULT NOW();
ALTER TABLE ibex_during_history
    ADD COLUMN IF NOT EXISTS row_fingerprint TEXT NULL;
COMMENT ON TABLE ibex_during_history IS 'tag: ai';

CREATE TABLE IF NOT EXISTS ibex_during_15_history (
    id BIGSERIAL PRIMARY KEY,
    captured_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    source_created_at TIMESTAMPTZ NULL,
    source_updated_at TIMESTAMPTZ NULL,
    time_slot TIMESTAMPTZ NOT NULL,
    average_price INTEGER NULL,
    last_price INTEGER NULL,
    max_price INTEGER NULL,
    min_price INTEGER NULL,
    traded_energy INTEGER NULL,
    row_fingerprint TEXT NULL
);
ALTER TABLE ibex_during_15_history
    ALTER COLUMN captured_at SET DEFAULT NOW();
ALTER TABLE ibex_during_15_history
    ADD COLUMN IF NOT EXISTS row_fingerprint TEXT NULL;
COMMENT ON TABLE ibex_during_15_history IS 'tag: ai';

CREATE INDEX IF NOT EXISTS idx_ibex_dayahead_history_time_slot
    ON ibex_dayahead_history (time_slot);
CREATE INDEX IF NOT EXISTS idx_ibex_dayahead_history_captured_at
    ON ibex_dayahead_history (captured_at);
CREATE INDEX IF NOT EXISTS idx_ibex_dayahead_history_slot_captured
    ON ibex_dayahead_history (time_slot, captured_at DESC, id DESC);
DROP INDEX IF EXISTS uq_ibex_dayahead_history_slot_fingerprint;

CREATE INDEX IF NOT EXISTS idx_ibex_during_history_time_slot
    ON ibex_during_history (time_slot);
CREATE INDEX IF NOT EXISTS idx_ibex_during_history_captured_at
    ON ibex_during_history (captured_at);
CREATE INDEX IF NOT EXISTS idx_ibex_during_history_slot_captured
    ON ibex_during_history (time_slot, captured_at DESC, id DESC);
DROP INDEX IF EXISTS uq_ibex_during_history_slot_fingerprint;

CREATE INDEX IF NOT EXISTS idx_ibex_during_15_history_time_slot
    ON ibex_during_15_history (time_slot);
CREATE INDEX IF NOT EXISTS idx_ibex_during_15_history_captured_at
    ON ibex_during_15_history (captured_at);
CREATE INDEX IF NOT EXISTS idx_ibex_during_15_history_slot_captured
    ON ibex_during_15_history (time_slot, captured_at DESC, id DESC);
DROP INDEX IF EXISTS uq_ibex_during_15_history_slot_fingerprint;

CREATE TABLE IF NOT EXISTS ibex_actual_prices (
    time_slot TIMESTAMPTZ PRIMARY KEY,
    price DOUBLE PRECISION NOT NULL,
    published_at TIMESTAMPTZ NOT NULL
);
COMMENT ON TABLE ibex_actual_prices IS 'tag: ai';

CREATE INDEX IF NOT EXISTS idx_ibex_actual_prices_published_at
    ON ibex_actual_prices (published_at);

CREATE TABLE IF NOT EXISTS collector_runs (
    id BIGSERIAL PRIMARY KEY,
    collector_name TEXT NOT NULL,
    started_at TIMESTAMPTZ NOT NULL,
    finished_at TIMESTAMPTZ NULL,
    status TEXT NOT NULL,
    rows_inserted INTEGER NOT NULL DEFAULT 0,
    error_message TEXT NULL
);
COMMENT ON TABLE collector_runs IS 'tag: ai';

CREATE INDEX IF NOT EXISTS idx_collector_runs_started_at
    ON collector_runs (started_at DESC);
CREATE INDEX IF NOT EXISTS idx_collector_runs_status
    ON collector_runs (status);

CREATE TABLE IF NOT EXISTS actuals_writer_runs (
    id BIGSERIAL PRIMARY KEY,
    writer_name TEXT NOT NULL,
    started_at TIMESTAMPTZ NOT NULL,
    finished_at TIMESTAMPTZ NULL,
    status TEXT NOT NULL,
    rows_inserted INTEGER NOT NULL DEFAULT 0,
    rows_updated INTEGER NOT NULL DEFAULT 0,
    error_message TEXT NULL
);
COMMENT ON TABLE actuals_writer_runs IS 'tag: ai';

CREATE INDEX IF NOT EXISTS idx_actuals_writer_runs_started_at
    ON actuals_writer_runs (started_at DESC);
CREATE INDEX IF NOT EXISTS idx_actuals_writer_runs_status
    ON actuals_writer_runs (status, started_at DESC);

CREATE TABLE IF NOT EXISTS ml_training_runs (
    id BIGSERIAL PRIMARY KEY,
    model_name TEXT NOT NULL,
    table_name TEXT NOT NULL,
    target_field TEXT NOT NULL,
    selected_strategy TEXT NULL,
    candidate_model_name TEXT NULL,
    started_at TIMESTAMPTZ NOT NULL,
    finished_at TIMESTAMPTZ NULL,
    status TEXT NOT NULL,
    train_rows INTEGER NOT NULL DEFAULT 0,
    test_rows INTEGER NOT NULL DEFAULT 0,
    train_slots INTEGER NOT NULL DEFAULT 0,
    test_slots INTEGER NOT NULL DEFAULT 0,
    window_start TIMESTAMPTZ NULL,
    window_end TIMESTAMPTZ NULL,
    evaluation_start TIMESTAMPTZ NULL,
    evaluation_end TIMESTAMPTZ NULL,
    metrics_json JSONB NULL,
    top_correlations_json JSONB NULL,
    feature_importances_json JSONB NULL,
    feature_columns_json JSONB NULL,
    artifact_sha256 TEXT NULL,
    artifact BYTEA NULL,
    error_message TEXT NULL
);
COMMENT ON TABLE ml_training_runs IS 'tag: ai';

CREATE INDEX IF NOT EXISTS idx_ml_training_runs_started_at
    ON ml_training_runs (started_at DESC);
CREATE INDEX IF NOT EXISTS idx_ml_training_runs_status
    ON ml_training_runs (status);
CREATE INDEX IF NOT EXISTS idx_ml_training_runs_table_target
    ON ml_training_runs (table_name, target_field, started_at DESC);

CREATE TABLE IF NOT EXISTS ml_alerts (
    id BIGSERIAL PRIMARY KEY,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    severity TEXT NOT NULL,
    alert_type TEXT NOT NULL,
    model_name TEXT NULL,
    table_name TEXT NULL,
    target_field TEXT NULL,
    artifact_sha256 TEXT NULL,
    artifact_schema_version INTEGER NULL,
    feature_schema_version INTEGER NULL,
    message TEXT NOT NULL,
    details JSONB NULL,
    status TEXT NOT NULL DEFAULT 'open',
    resolved_at TIMESTAMPTZ NULL
);
COMMENT ON TABLE ml_alerts IS 'tag: ai';

CREATE INDEX IF NOT EXISTS idx_ml_alerts_created_at
    ON ml_alerts (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_ml_alerts_status
    ON ml_alerts (status, severity, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_ml_alerts_table_target
    ON ml_alerts (table_name, target_field, created_at DESC);

CREATE TABLE IF NOT EXISTS ml_prediction_audit (
    id BIGSERIAL PRIMARY KEY,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    model_name TEXT NOT NULL,
    table_name TEXT NOT NULL,
    target_field TEXT NOT NULL,
    artifact_sha256 TEXT NULL,
    artifact_schema_version INTEGER NULL,
    feature_schema_version INTEGER NULL,
    as_of_utc TIMESTAMPTZ NOT NULL,
    time_slot TIMESTAMPTZ NOT NULL,
    delivery_day DATE NULL,
    horizon_minutes INTEGER NULL,
    horizon_bucket TEXT NULL,
    current_value DOUBLE PRECISION NULL,
    current_value_field TEXT NULL,
    seasonal_baseline_prediction DOUBLE PRECISION NULL,
    blend_baseline_prediction DOUBLE PRECISION NULL,
    ml_raw_prediction DOUBLE PRECISION NULL,
    active_prediction DOUBLE PRECISION NULL,
    selected_baseline_strategy TEXT NULL,
    selected_strategy TEXT NULL,
    selected_alpha DOUBLE PRECISION NULL,
    actual_final_value DOUBLE PRECISION NULL,
    actual_available_at TIMESTAMPTZ NULL,
    error_current DOUBLE PRECISION NULL,
    error_seasonal DOUBLE PRECISION NULL,
    error_blend DOUBLE PRECISION NULL,
    error_ml_raw DOUBLE PRECISION NULL,
    error_active DOUBLE PRECISION NULL,
    evaluation_status TEXT NOT NULL DEFAULT 'pending',
    warning_type TEXT NULL,
    warning_message TEXT NULL,
    fallback_reason TEXT NULL
);
COMMENT ON TABLE ml_prediction_audit IS 'tag: ai';

CREATE INDEX IF NOT EXISTS idx_ml_prediction_audit_created_at
    ON ml_prediction_audit (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_ml_prediction_audit_time_slot
    ON ml_prediction_audit (time_slot, as_of_utc DESC);
CREATE INDEX IF NOT EXISTS idx_ml_prediction_audit_table_target
    ON ml_prediction_audit (table_name, target_field, created_at DESC);

-- ── Day-ahead profile pipeline (Client A: battery charge/discharge planning) ──

CREATE TABLE IF NOT EXISTS dayahead_profiles (
    profile_group TEXT    NOT NULL,
    hour_utc      INTEGER NOT NULL CHECK (hour_utc BETWEEN 0 AND 23),
    price_median  DOUBLE PRECISION NOT NULL,
    price_mean    DOUBLE PRECISION NOT NULL,
    sample_days   INTEGER NOT NULL,
    built_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY   (profile_group, hour_utc)
);
COMMENT ON TABLE dayahead_profiles IS 'tag: ai';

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
COMMENT ON TABLE dayahead_plan_forecasts IS 'tag: ai';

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
COMMENT ON TABLE dayahead_plans IS 'tag: ai';
CREATE INDEX IF NOT EXISTS idx_dayahead_plans_delivery_date
    ON dayahead_plans (delivery_date);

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
COMMENT ON TABLE profitability_runs IS 'tag: ai';

CREATE INDEX IF NOT EXISTS idx_profitability_runs_created_at
    ON profitability_runs (created_at DESC);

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
COMMENT ON TABLE profitability_results IS 'tag: ai';

CREATE INDEX IF NOT EXISTS idx_profitability_results_run_strategy
    ON profitability_results (run_id, strategy);
