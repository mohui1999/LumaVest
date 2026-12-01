-- 006: 会话与消息（多轮对话上下文管理）
--
-- 目的：让 Agent 支持多轮会话，并能为「窗口压缩 + 长期记忆 + 按会话记 token」提供数据底座。
--   * sessions：一次连续对话（用户开口到会话结束）。
--   * messages：会话内消息，content_json 存文本或 [{type:text|image_url}]。
--   * llm_usage.session_id：把 token/成本归到具体会话，便于按会话看消耗（可空，兼容历史行）。
--
-- 红线：messages.content_json 里的图片只存本地附件路径引用，不存 base64 原文。

CREATE TABLE IF NOT EXISTS sessions (
  id          TEXT PRIMARY KEY,
  created_at  TEXT NOT NULL DEFAULT (datetime('now')),
  updated_at  TEXT NOT NULL DEFAULT (datetime('now')),
  title       TEXT,
  status      TEXT NOT NULL DEFAULT 'active',   -- active | closed
  meta_json   TEXT
);

CREATE INDEX IF NOT EXISTS idx_sessions_time ON sessions(updated_at DESC);

CREATE TABLE IF NOT EXISTS messages (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id   TEXT NOT NULL,
  role         TEXT NOT NULL,                    -- user | assistant | system | tool
  content_json TEXT NOT NULL,                    -- 文本 或 [{type:text|image_url}]
  image_ref    TEXT,                             -- 附件路径（有图时）
  token_est    INTEGER NOT NULL DEFAULT 0,
  created_at   TEXT NOT NULL DEFAULT (datetime('now')),
  FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id, id);
CREATE INDEX IF NOT EXISTS idx_messages_time ON messages(created_at DESC);

ALTER TABLE llm_usage ADD COLUMN session_id TEXT;
CREATE INDEX IF NOT EXISTS idx_llm_usage_session ON llm_usage(session_id);
