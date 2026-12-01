-- 022: LSH ANN buckets for memory recall + idempotent LASP→memory projections
CREATE TABLE IF NOT EXISTS memory_lsh_buckets (
    memory_key TEXT NOT NULL,
    embedding_model TEXT NOT NULL,
    band INTEGER NOT NULL,
    bucket TEXT NOT NULL,
    PRIMARY KEY (memory_key, embedding_model, band),
    FOREIGN KEY (memory_key) REFERENCES memories(key) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_memory_lsh_lookup
    ON memory_lsh_buckets(embedding_model, band, bucket);

CREATE TABLE IF NOT EXISTS memory_projections (
    projection_key TEXT PRIMARY KEY,
    memory_key TEXT NOT NULL,
    event_type TEXT NOT NULL,
    run_id TEXT,
    task_id TEXT,
    session_id TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (memory_key) REFERENCES memories(key) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_memory_projections_run
    ON memory_projections(run_id, event_type);
