-- 004: 扩展（MCP / Skill）注册表 + 工具调用审计
-- 说明：
--   * extensions.manifest_json 只存「无密钥」的清单快照；密钥一律在 credentials.toml。
--   * tool_audit.args_digest 只存 sha256 摘要，绝不存原始参数（防敏感参数入库）。

CREATE TABLE IF NOT EXISTS extensions (
  id            TEXT PRIMARY KEY,
  kind          TEXT NOT NULL,                 -- mcp | skill
  name          TEXT,
  version       TEXT,
  source        TEXT,                          -- local | git | url | builtin
  origin        TEXT,                          -- 安装来源路径/URL（便于 update）
  enabled       INTEGER NOT NULL DEFAULT 0,
  healthy       INTEGER NOT NULL DEFAULT 0,
  manifest_json TEXT NOT NULL,
  checksum      TEXT,
  error         TEXT,
  installed_at  TEXT NOT NULL DEFAULT (datetime('now')),
  updated_at    TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_extensions_kind ON extensions(kind);

CREATE TABLE IF NOT EXISTS tool_audit (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  ts            TEXT NOT NULL DEFAULT (datetime('now')),
  run_id        TEXT,
  agent         TEXT,
  source        TEXT,                          -- builtin | mcp | skill
  tool_id       TEXT,
  args_digest   TEXT,                          -- ★ 只存 hash
  status        TEXT,                          -- ok | error | timeout | denied
  ms            INTEGER,
  result_source TEXT
);

CREATE INDEX IF NOT EXISTS idx_tool_audit_run ON tool_audit(run_id);
CREATE INDEX IF NOT EXISTS idx_tool_audit_ts ON tool_audit(ts);
