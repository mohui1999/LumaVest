"""Regression for explicit memory ranking, prompt injection, and session transcript."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from lumavest.db import agent_store, store
from lumavest.orchestrator.context import (
    append_session_assistant_message,
    ensure_session_user_message,
    format_memory_preferences,
    memory_prompt_block,
)
from lumavest.orchestrator.prompts import analyst_prompt


class _TempDbMixin:
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        db_patch = patch(
            "lumavest.paths.db_path",
            return_value=Path(self.tmp.name) / "memory.db",
        )
        db_patch.start()
        self.addCleanup(db_patch.stop)
        store.init_db()


class MemoryEmbeddingConsistencyTests(_TempDbMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.sid = store.create_session("memory-arch")

    def test_cosine_rejects_mismatched_dims(self):
        self.assertEqual(agent_store._cosine([1.0, 0.0], [1.0]), 0.0)
        self.assertGreater(agent_store._cosine([1.0, 0.0], [1.0, 0.0]), 0.9)

    def test_cross_model_falls_back_to_hash_space(self):
        query_vec, query_model = agent_store._vector("偏好美元口径"), agent_store._VECTOR_MODEL
        remote = [0.1] * 8
        score = agent_store._semantic_similarity(
            "偏好美元口径", query_vec, query_model,
            "偏好美元口径", remote, "remote:text-embedding-3-small",
        )
        # Same text in hash space should rank high even when stored vector is remote.
        self.assertGreater(score, 0.9)

    def test_same_model_uses_stored_vector(self):
        text = "只看风险集中度"
        vector = agent_store._vector(text)
        score = agent_store._semantic_similarity(
            text, vector, agent_store._VECTOR_MODEL,
            text, vector, agent_store._VECTOR_MODEL,
        )
        self.assertGreater(score, 0.99)

    def test_recall_uses_embedding_helper(self):
        agent_store.remember("偏好看美元市值", "user", session_id=self.sid)
        with patch.object(agent_store, "_embedding", wraps=agent_store._embedding) as embed:
            rows = agent_store.recall("美元市值", self.sid)
        embed.assert_called()
        self.assertTrue(any("美元" in row["value"] for row in rows))
        self.assertIn("query_model", rows[0]["recall_reasons"])


class MemoryPromptInjectionTests(unittest.TestCase):
    def test_preference_block_frames_safety(self):
        block = memory_prompt_block([
            {"type": "user_pref", "category": "semantic", "value": "默认用美元口径"},
        ])
        self.assertIn("默认用美元口径", block)
        self.assertIn("不是持仓/行情事实", block)

    def test_analyst_prompt_includes_memories(self):
        prompt = analyst_prompt(
            "risk", "分析组合风险", {"rows": []}, "us", "zh",
            memories=[{"type": "feedback", "category": "working", "value": "不要忽略集中度"}],
        )
        self.assertIn("不要忽略集中度", prompt)
        self.assertIn("不得当作持仓/行情事实", prompt)

    def test_format_memory_preferences_limits(self):
        prefs = format_memory_preferences(
            [{"value": f"pref-{i}", "type": "user_pref", "category": "semantic"} for i in range(10)],
            limit=3,
        )
        self.assertEqual(len(prefs), 3)


class SessionTranscriptTests(_TempDbMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.sid = store.create_session("transcript")

    def test_user_message_deduped(self):
        self.assertTrue(ensure_session_user_message(self.sid, "分析 AAPL"))
        self.assertFalse(ensure_session_user_message(self.sid, "分析 AAPL"))
        self.assertEqual(store.message_count(self.sid), 1)

    def test_assistant_summary_appended(self):
        from lumavest.orchestrator.context import _msg_text

        ensure_session_user_message(self.sid, "分析组合")
        self.assertTrue(append_session_assistant_message(self.sid, "HOLD：集中度偏高但可观察"))
        rows = store.recent_messages(self.sid, limit=5)
        self.assertEqual(rows[-1]["role"], "assistant")
        self.assertIn("集中度", _msg_text(dict(rows[-1])))


class HybridResumeMemoryTests(unittest.TestCase):
    def test_resume_refreshes_session_context_and_memories(self):
        from lumavest.agent_runtime import RunState
        from lumavest.orchestrator.hybrid_entry import stream_hybrid_run

        registry_obj = type("Registry", (), {"tool_registry": None, "skills": [], "workflows": {}})()
        saved = RunState(values={
            "query": "旧问题", "session_id": "sess-resume", "images": [],
            "selected_agents": [], "session_context": {"messages": [], "token_est": 0},
            "recalled_memories": [],
        })
        saved.status = "awaiting_confirmation"
        adapter = MagicMock()
        adapter.load.return_value = ({}, saved)
        adapter.run_id = "run-resume"
        fixed_plan = {"action": {"kind": "workflow", "name": "research"}, "reason": "resume"}

        with patch("lumavest.orchestrator.hybrid_entry.build_configured_registry", return_value=registry_obj), \
             patch("lumavest.orchestrator.hybrid_entry.build_lumavest_runtime") as build, \
             patch("lumavest.orchestrator.hybrid_entry.AgentStoreAdapter", return_value=adapter), \
             patch("lumavest.orchestrator.hybrid_entry.assemble_session_context", return_value={
                 "messages": [{"role": "user", "content": "刷新后的上下文"}],
                 "digest": None, "token_est": 12, "truncated": False,
             }) as assemble, \
             patch("lumavest.orchestrator.hybrid_entry.agent_store.recall", return_value=[
                 {"value": "偏好美元", "type": "user_pref", "category": "semantic"},
             ]) as recall, \
             patch("lumavest.orchestrator.hybrid_entry.ensure_session_user_message"), \
             patch("lumavest.orchestrator.hybrid_entry.append_session_assistant_message"):
            runtime = build.return_value
            runtime.resume_stream.return_value = []
            list(stream_hybrid_run(
                "新问题",
                session_id="sess-resume",
                resume_run_id="run-resume",
                persist=True,
                planner_decide=fixed_plan,
            ))
            assemble.assert_called()
            recall.assert_called()
            state = runtime.resume_stream.call_args.args[0]
            self.assertEqual(state.values["session_context"]["token_est"], 12)
            self.assertEqual(state.values["recalled_memories"][0]["value"], "偏好美元")
            self.assertEqual(state.values["user_preferences"][0]["value"], "偏好美元")


if __name__ == "__main__":
    unittest.main()
