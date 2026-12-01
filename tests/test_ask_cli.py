"""Smoke tests for ``lumavest ask`` — never touch real LLM credentials."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from typer.testing import CliRunner

from lumavest.cli import app
from lumavest.db import store


def _fake_stream(query: str = "", **_kwargs):
    yield ("run.start", {"runId": "run_ask_test", "query": query})
    yield ("widget.emit", {
        "runId": "run_ask_test",
        "widget": {
            "id": "w1",
            "type": "NoteBlock",
            "agent": "cio",
            "title": "测试结论",
            "data": {"text": "持仓集中度正常"},
            "state": "ready",
        },
    })
    yield ("run.end", {"runId": "run_ask_test", "status": "completed"})


class AskCliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        db_patch = patch(
            "lumavest.paths.db_path",
            return_value=Path(self.tmp.name) / "ask.db",
        )
        db_patch.start()
        self.addCleanup(db_patch.stop)
        store.init_db()
        self.runner = CliRunner()

    def test_ask_streams_and_renders_with_mocked_runtime(self):
        with patch("lumavest.orchestrator.runtime.stream_run", side_effect=_fake_stream):
            result = self.runner.invoke(app, ["ask", "分析我的持仓集中度"])
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("run.start", result.output)
        self.assertIn("完成", result.output)

    def test_ask_json_emits_events_and_widgets(self):
        with patch("lumavest.orchestrator.runtime.stream_run", side_effect=_fake_stream):
            result = self.runner.invoke(app, ["ask", "测试", "--json"])
        self.assertEqual(result.exit_code, 0, result.output)
        payload = json.loads(result.output)
        self.assertEqual(payload["runId"], "run_ask_test")
        self.assertTrue(payload["sessionId"])
        self.assertEqual(payload["events"][0]["event"], "run.start")
        self.assertEqual(payload["widgets"][0]["type"], "NoteBlock")

    def test_ask_rejects_missing_session(self):
        result = self.runner.invoke(app, ["ask", "你好", "--session", "sess_missing"])
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("会话不存在", result.output)


if __name__ == "__main__":
    unittest.main()
