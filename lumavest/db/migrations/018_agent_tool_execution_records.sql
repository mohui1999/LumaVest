CREATE TABLE IF NOT EXISTS agent_tool_execution_records (
 run_id TEXT NOT NULL,
 idempotency_key TEXT NOT NULL,
 call_id TEXT NOT NULL,
 tool TEXT NOT NULL,
 permission TEXT NOT NULL,
 claim_token TEXT NOT NULL,
 status TEXT NOT NULL,
 result_json TEXT,
 created_at TEXT NOT NULL DEFAULT (datetime('now')),
 completed_at TEXT,
 PRIMARY KEY (run_id, idempotency_key)
);
