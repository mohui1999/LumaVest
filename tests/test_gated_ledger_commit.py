"""Unified gated ledger commit — REST and in-process share one mutate path."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from lumavest.agent_runtime import FinancialOpClass, default_financial_audit_gate, gated_ledger_commit
from lumavest.db import store
from lumavest.tools import ToolError


class GatedLedgerCommitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = patch("lumavest.paths.db_path", return_value=Path(self.tmp.name) / "test.db")
        patcher.start()
        self.addCleanup(patcher.stop)
        store.init_db()
        self.sid = store.create_session("gated")
        self.rid = store.create_run("gated", "", {})
        payload = {
            "resource": "trades", "market": "us",
            "rows": [{"symbol": "MSFT", "tradeDate": "2026-09-15", "action": "BUY",
                       "quantity": 3, "price": 50, "currency": "USD", "brokerName": "Demo"}],
        }
        with store.connect() as conn:
            conn.execute(
                "INSERT INTO agent_previews(id,run_id,session_id,payload_json) VALUES(?,?,?,?)",
                ("preview_gated", self.rid, self.sid, json.dumps(payload)),
            )

    def test_gated_commit_writes_and_seals_mutate(self):
        with patch("lumavest.agent_runtime.ingest_commit._write_back_checkpoints"):
            result = gated_ledger_commit(
                preview_id="preview_gated",
                revision=1,
                actor="user",
                run_id=self.rid,
                session_id=self.sid,
                runtime_store=None,
            )
        self.assertTrue(result["ok"])
        self.assertEqual(result["financialAudit"]["confirm"]["status"], "sealed")
        self.assertEqual(result["financialAudit"]["mutate"]["opClass"], "mutate")
        trades = store.query_rows("SELECT symbol FROM trades")
        self.assertEqual(len(trades), 1)
        steps = store.financial_audit_steps_for_run(self.rid)
        classes = {row["op_class"] for row in steps}
        self.assertIn("disclose", classes)
        self.assertIn("confirm", classes)
        self.assertIn("mutate", classes)

    def test_agent_actor_cannot_confirm(self):
        with self.assertRaises(Exception):
            gated_ledger_commit(
                preview_id="preview_gated",
                revision=1,
                actor="agent:cio",
                run_id=self.rid,
                session_id=self.sid,
            )


if __name__ == "__main__":
    unittest.main()
