"""Soft-delete, conflicts, projector, memory tools, and LSH ANN regressions."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from lumavest.agent_api import router
from lumavest.db import agent_store, store
from lumavest.db.memory_projector import project_runtime_event
from lumavest.tools import ToolContext, default_registry


class _TempDb(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        db_patch = patch(
            "lumavest.paths.db_path",
            return_value=Path(self.tmp.name) / "memory-extras.db",
        )
        db_patch.start()
        self.addCleanup(db_patch.stop)
        store.init_db()
        self.sid = store.create_session("memory-extras")


class SoftDeleteTests(_TempDb):
    def test_forget_archives_and_restore(self):
        key = agent_store.remember("偏好低波动", "user", session_id=self.sid)
        self.assertEqual(agent_store.forget(key)["status"], "archived")
        self.assertEqual(agent_store.recall("低波动", self.sid), [])
        self.assertEqual(agent_store.restore_memory(key)["status"], "active")
        self.assertTrue(any(row["key"] == key for row in agent_store.recall("低波动", self.sid)))

    def test_hard_delete(self):
        key = agent_store.remember("临时偏好", "user")
        self.assertEqual(agent_store.forget(key, hard=True)["status"], "deleted")
        self.assertEqual(agent_store.list_memories(include_archived=True), [])


class ConflictResolutionTests(_TempDb):
    def test_detect_list_and_resolve_keep_first(self):
        left = agent_store.remember("偏好看美元市值口径", "user", key="mem_left")
        right = agent_store.remember("偏好看美元口径市值", "user", key="mem_right")
        # Force a pending conflict row even if similarity banding differs.
        with store.connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO memory_conflicts(memory_key,candidate_key,similarity) "
                "VALUES(?,?,?)",
                (left, right, 0.88),
            )
        rows = agent_store.list_conflicts(scan=False)
        self.assertEqual(len(rows), 1)
        result = agent_store.resolve_conflict(rows[0]["id"], resolution="keep_first")
        self.assertEqual(result["resolution"], "keep_first")
        archived = agent_store.list_memories(status="archived")
        self.assertEqual([row["key"] for row in archived], [right])


class ProjectorTests(_TempDb):
    def test_verdict_widget_projects_once(self):
        payload = {
            "runId": "run_proj_1",
            "widget": {
                "id": "research-verdict",
                "type": "VerdictCard",
                "topicKey": "verdict",
                "data": {"verdict": "HOLD", "summary": "集中度偏高但可继续观察"},
            },
        }
        first = project_runtime_event(
            "widget.emit", payload, session_id=self.sid, run_id="run_proj_1",
        )
        second = project_runtime_event(
            "widget.emit", payload, session_id=self.sid, run_id="run_proj_1",
        )
        self.assertIsNotNone(first)
        self.assertIsNone(second)
        rows = agent_store.list_memories(self.sid)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["category"], "episodic")
        self.assertEqual(rows[0]["type"], "decision")


class MemoryToolTests(_TempDb):
    def test_recall_and_remember_tools(self):
        agent_store.remember("默认用美元口径", "user", session_id=self.sid)
        registry = default_registry(max_permission="write")
        recall_ctx = ToolContext(
            session_id=self.sid, agent="value", max_permission="network",
            allow={"builtin:memory.recall"}, audit=False,
        )
        recalled = registry.invoke_by_id(
            "builtin:memory.recall", {"query": "美元"}, ctx=recall_ctx,
        )
        self.assertTrue(recalled["ok"], recalled)
        self.assertTrue(recalled["data"]["memories"])
        write_ctx = ToolContext(
            session_id=self.sid, agent="cio", max_permission="write",
            allow={"builtin:memory.remember"},
            confirmed={"builtin:memory.remember"}, audit=False,
        )
        written = registry.invoke_by_id(
            "builtin:memory.remember",
            {"value": "避免高杠杆标的", "type": "user_pref", "category": "semantic"},
            ctx=write_ctx,
        )
        self.assertTrue(written["ok"], written)
        self.assertIn("key", written["data"])


class AnnIndexTests(_TempDb):
    def test_remember_indexes_and_reindex(self):
        key = agent_store.remember("关注现金流 continuity", "user", session_id=self.sid)
        buckets = store.query_rows(
            "SELECT * FROM memory_lsh_buckets WHERE memory_key=?", (key,),
        )
        self.assertGreater(len(buckets), 0)
        indexed = agent_store.rebuild_memory_index()
        self.assertGreaterEqual(indexed, 1)
        rows = agent_store.recall("现金流", self.sid)
        self.assertTrue(any(row["key"] == key for row in rows))
        self.assertTrue(rows[0]["recall_reasons"].get("ann"))


class MemoryApiTests(_TempDb):
    def setUp(self):
        super().setUp()
        app = FastAPI()
        app.include_router(router)
        self.client = TestClient(app)

    def test_api_archive_restore_conflict_reindex(self):
        created = self.client.post(
            "/api/agent/memories",
            json={"value": "偏好稳健分红", "type": "user_pref", "category": "semantic"},
        )
        self.assertEqual(created.status_code, 200, created.text)
        key = created.json()["key"]
        archived = self.client.delete(f"/api/agent/memories/{key}")
        self.assertEqual(archived.status_code, 200)
        self.assertEqual(archived.json()["status"], "archived")
        restored = self.client.post(f"/api/agent/memories/{key}/restore")
        self.assertEqual(restored.status_code, 200)
        reindex = self.client.post("/api/agent/memories/reindex")
        self.assertEqual(reindex.status_code, 200)
        self.assertGreaterEqual(reindex.json()["indexed"], 1)


if __name__ == "__main__":
    unittest.main()
