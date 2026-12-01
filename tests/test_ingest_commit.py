import json
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

from lumavest.agent_runtime import commit_preview
from lumavest.db import store
from lumavest.tools import ToolContext, ToolError


class IngestCommitTests(unittest.TestCase):
    def test_commit_requires_preview_identity(self):
        with self.assertRaises(ToolError):
            commit_preview({})

    def test_commit_rejects_wrong_run_before_writing(self):
        saved = {"id": "p1", "run_id": "run-1", "revision": 0,
                 "status": "pending", "payload": {}}
        context = type("Context", (), {"run_id": "run-2"})()
        with patch("lumavest.agent_runtime.ingest_commit.store.atomic", return_value=nullcontext(object())), \
             patch("lumavest.agent_runtime.ingest_commit.agent_store.preview", return_value=saved):
            with self.assertRaises(ToolError) as error:
                commit_preview(
                    {"previewId": "p1", "revision": 0, "financial_gate_passed": True},
                    context,
                )
        self.assertEqual(error.exception.code, "wrong_run")


class IngestCommitHappyPathTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = patch("lumavest.paths.db_path", return_value=Path(self.tmp.name) / "test.db")
        patcher.start()
        self.addCleanup(patcher.stop)
        store.init_db()
        self.sid = store.create_session("test")
        self.rid = store.create_run("test", "", {})

    def _insert_preview(self, preview_id: str, payload: dict) -> None:
        with store.connect() as conn:
            conn.execute(
                "INSERT INTO agent_previews(id,run_id,session_id,payload_json) VALUES(?,?,?,?)",
                (preview_id, self.rid, self.sid, json.dumps(payload)),
            )

    def test_commit_trades_happy_path(self):
        payload = {
            "resource": "trades", "market": "us",
            "rows": [{"symbol": "AAPL", "tradeDate": "2026-09-15", "action": "BUY",
                       "quantity": 2, "price": 100, "amount": 200, "currency": "USD",
                       "brokerName": "Demo"}],
        }
        self._insert_preview("preview_trades", payload)
        result = commit_preview(
            {"previewId": "preview_trades", "revision": 1, "financial_gate_passed": True},
            ToolContext(run_id=self.rid),
        )
        self.assertTrue(result["ok"])
        self.assertEqual(result["resource"], "trades")
        self.assertEqual(result["rows"], 1)
        trades = store.query_rows("SELECT symbol, quantity, price, amount FROM trades")
        self.assertEqual(len(trades), 1)
        self.assertEqual(trades[0]["symbol"], "AAPL")
        logs = store.query_rows(
            "SELECT resource, rows, ok FROM ingest_log WHERE resource='trades'"
        )
        self.assertEqual(logs[-1]["rows"], 1)
        self.assertTrue(logs[-1]["ok"])

    def test_commit_dividends_happy_path(self):
        payload = {
            "resource": "dividends", "market": "us",
            "rows": [{"symbol": "AAPL", "date": "2026-09-15", "amount": 1.25,
                       "currency": "USD"}],
        }
        self._insert_preview("preview_divs", payload)
        result = commit_preview(
            {"previewId": "preview_divs", "revision": 1, "financial_gate_passed": True},
            ToolContext(run_id=self.rid),
        )
        self.assertTrue(result["ok"])
        self.assertEqual(result["resource"], "dividends")
        self.assertEqual(result["rows"], 1)
        dividends = store.query_rows("SELECT symbol, amount, market FROM dividends")
        self.assertEqual(len(dividends), 1)
        self.assertEqual(dividends[0]["market"], "us")
        self.assertEqual(dividends[0]["amount"], 1.25)

    def test_commit_denied_without_financial_gate(self):
        payload = {
            "resource": "trades", "market": "us",
            "rows": [{"symbol": "AAPL", "tradeDate": "2026-09-15", "action": "BUY",
                       "quantity": 1, "price": 10, "currency": "USD", "brokerName": "Demo"}],
        }
        self._insert_preview("preview_ungated", payload)
        with self.assertRaises(ToolError) as error:
            commit_preview(
                {"previewId": "preview_ungated", "revision": 1},
                ToolContext(run_id=self.rid),
            )
        self.assertEqual(error.exception.code, "financial_audit_denied")


if __name__ == "__main__":
    unittest.main()
