-- 013: explicit workspace/project/task/agent provenance for memory isolation
ALTER TABLE memories ADD COLUMN workspace_id TEXT;
ALTER TABLE memories ADD COLUMN project_id TEXT;
ALTER TABLE memories ADD COLUMN task_id TEXT;
ALTER TABLE memories ADD COLUMN agent_id TEXT;
CREATE INDEX IF NOT EXISTS idx_memories_project_scope ON memories(project_id, task_id, agent_id, status);
