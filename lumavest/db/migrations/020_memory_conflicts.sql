-- Forward migration for databases created while the historical 014 migration
-- number was shared by two independent scripts.
CREATE TABLE IF NOT EXISTS memory_conflicts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    memory_key TEXT NOT NULL REFERENCES memories(key) ON DELETE CASCADE,
    candidate_key TEXT NOT NULL REFERENCES memories(key) ON DELETE CASCADE,
    similarity REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    resolved_at TEXT,
    resolution TEXT,
    UNIQUE(memory_key, candidate_key)
);
CREATE INDEX IF NOT EXISTS idx_memory_conflicts_status ON memory_conflicts(status, created_at DESC);
