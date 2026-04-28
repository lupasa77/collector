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
