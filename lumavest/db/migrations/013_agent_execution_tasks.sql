CREATE TABLE IF NOT EXISTS agent_execution_tasks (
 task_id TEXT PRIMARY KEY,
 environment_id TEXT NOT NULL,
 status TEXT NOT NULL,
 result_json TEXT,
 error TEXT,
 timeout_at REAL,
 attempt INTEGER NOT NULL DEFAULT 1,
 revision INTEGER NOT NULL DEFAULT 1,
 lease_id TEXT,
 worker_id TEXT,
 heartbeat_at REAL,
 lease_expires_at REAL,
 run_id TEXT,
 updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
