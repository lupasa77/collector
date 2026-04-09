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
