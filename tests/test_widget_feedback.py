"""Widget disagree feedback → run steering or session memory."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from lumavest.agent_api import router
from lumavest.config import Config
from lumavest.db import agent_store, store


class WidgetFeedbackTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        db_patch = patch(
            "lumavest.paths.db_path",
            return_value=Path(self.tmp.name) / "feedback.db",
        )
        db_patch.start()
        self.addCleanup(db_patch.stop)
        self.cfg = Config()
        store.init_db()
        self.sid = store.create_session("feedback")
        self.rid = store.create_run("分析 AAPL", session_id=self.sid)
        agent_store.checkpoint(self.rid, {"state": {"query": "分析 AAPL"}}, "running")
        app = FastAPI()
        app.include_router(router)
        self.client = TestClient(app)

    def _post(self, payload):
        with patch("lumavest.agent_api.config.load", return_value=self.cfg), \
             patch("lumavest.agent_api._lasp_task_id_for_run", return_value=None):
            return self.client.post("/api/agent/widget-feedback", json=payload)

    def test_active_run_queues_widget_feedback(self):
        response = self._post({
            "runId": self.rid,
            "sessionId": self.sid,
            "widgetId": "verdict-1",
            "widgetType": "VerdictCard",
            "topicKey": "final",
            "title": "建议持有",
            "stance": "disagree",
        })
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["status"], "queued")
        self.assertEqual(body["kind"], "widget_feedback")
        queued = agent_store.consume_run_inputs(self.rid)
        self.assertEqual(len(queued), 1)
        self.assertEqual(queued[0]["kind"], "widget_feedback")
        self.assertEqual(queued[0]["payload"]["widgetId"], "verdict-1")
        self.assertIn("反对", queued[0]["payload"]["message"])

    def test_completed_run_remembers_for_next_turn(self):
        agent_store.checkpoint(self.rid, {"state": {"query": "分析 AAPL"}}, "completed")
        response = self._post({
            "runId": self.rid,
            "sessionId": self.sid,
            "widgetId": "gauge-1",
            "widgetType": "ConsensusGauge",
            "title": "共识偏多",
        })
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["status"], "remembered")
        self.assertEqual(body["destination"], "session_memory")
        recalled = agent_store.recall("共识", session_id=self.sid)
        self.assertTrue(any("反对" in row["value"] for row in recalled))
        self.assertEqual(agent_store.consume_run_inputs(self.rid), [])

    def test_requires_widget_identity(self):
        response = self._post({"sessionId": self.sid, "stance": "disagree"})
        self.assertEqual(response.status_code, 422)


if __name__ == "__main__":
    unittest.main()
