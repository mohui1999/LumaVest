-- 012: local semantic vectors for memory retrieval
ALTER TABLE memories ADD COLUMN embedding_json TEXT;
ALTER TABLE memories ADD COLUMN embedding_model TEXT;
CREATE INDEX IF NOT EXISTS idx_memories_embedding ON memories(embedding_model, status);
