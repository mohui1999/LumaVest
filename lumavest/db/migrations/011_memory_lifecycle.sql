-- 011: structured memory lifecycle (working/episodic/semantic memory metadata)
ALTER TABLE memories ADD COLUMN category TEXT NOT NULL DEFAULT 'semantic';
ALTER TABLE memories ADD COLUMN importance REAL NOT NULL DEFAULT 0.5;
ALTER TABLE memories ADD COLUMN confidence REAL NOT NULL DEFAULT 1.0;
ALTER TABLE memories ADD COLUMN status TEXT NOT NULL DEFAULT 'active';
ALTER TABLE memories ADD COLUMN updated_at TEXT NOT NULL DEFAULT (datetime('now'));
ALTER TABLE memories ADD COLUMN last_accessed_at TEXT;
ALTER TABLE memories ADD COLUMN access_count INTEGER NOT NULL DEFAULT 0;
ALTER TABLE memories ADD COLUMN source_ref TEXT;
ALTER TABLE memories ADD COLUMN supersedes_key TEXT;
CREATE INDEX IF NOT EXISTS idx_memories_recall ON memories(status, scope, category, importance DESC, last_accessed_at DESC);
