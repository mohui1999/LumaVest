CREATE TABLE IF NOT EXISTS agent_resume_locks (
 run_id TEXT PRIMARY KEY,
 owner_id TEXT NOT NULL,
 lease_expires_at REAL NOT NULL,
 updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
