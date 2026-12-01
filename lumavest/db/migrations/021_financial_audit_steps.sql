-- 金融操作审计阶梯台账（哈希链；不含密钥/原始参数）
CREATE TABLE IF NOT EXISTS financial_audit_steps (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    step_id       TEXT NOT NULL UNIQUE,
    run_id        TEXT NOT NULL DEFAULT '',
    session_id    TEXT NOT NULL DEFAULT '',
    op_class      TEXT NOT NULL,
    action_id     TEXT NOT NULL DEFAULT '',
    decision_id   TEXT NOT NULL DEFAULT '',
    actor         TEXT NOT NULL DEFAULT '',
    status        TEXT NOT NULL,
    args_digest   TEXT NOT NULL DEFAULT '',
    preview_id    TEXT NOT NULL DEFAULT '',
    revision      TEXT NOT NULL DEFAULT '',
    previous_hash TEXT NOT NULL DEFAULT '',
    record_hash   TEXT NOT NULL,
    reason        TEXT NOT NULL DEFAULT '',
    meta_json     TEXT NOT NULL DEFAULT '{}',
    sealed_at     REAL NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_financial_audit_run ON financial_audit_steps(run_id, id);
CREATE INDEX IF NOT EXISTS idx_financial_audit_session ON financial_audit_steps(session_id, id);
