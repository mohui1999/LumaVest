CREATE TABLE IF NOT EXISTS agent_run_inputs (
 run_id TEXT NOT NULL,
 input_id TEXT NOT NULL,
 kind TEXT NOT NULL,
 payload_json TEXT NOT NULL,
 status TEXT NOT NULL DEFAULT 'pending',
 created_at TEXT NOT NULL DEFAULT (datetime('now')),
 applied_at TEXT,
 PRIMARY KEY (run_id, input_id)
);
