"""Financial operational audit ladder — finance-specific security gates."""

from __future__ import annotations

import unittest

from lumavest.agent_runtime import (
    Action,
    ApprovalPolicy,
    FinancialAuditGate,
    FinancialAuditGateError,
    FinancialOpClass,
    PolicyDecisionEngine,
    RunState,
)
from lumavest.policy import PolicyDecision
from lumavest.tools import ToolSpec


class FinancialAuditGateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.gate = FinancialAuditGate()

    def test_trade_is_permanently_denied(self):
        decision = self.gate.evaluate_tool(
            tool_id="builtin:broker.trade", permission="trade", state={},
        )
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.policy, "financial")

    def test_mutate_without_ladder_denied_for_tools(self):
        decision = self.gate.evaluate_tool(
            tool_id="builtin:ingest.holdings", permission="write", state={},
            action={"kind": "tool", "name": "builtin:ingest.holdings"},
        )
        self.assertFalse(decision.allowed)
        self.assertIn("missing sealed", decision.reason)

    def test_mutate_workflow_node_denied_without_seals(self):
        decision = self.gate.evaluate_node(
            workflow="ingest", node="commit", state={},
        )
        self.assertFalse(decision.allowed)
        self.assertIn("missing sealed", decision.reason)

    def test_separation_of_duties_blocks_agent_confirm(self):
        state: dict = {"run_id": "run-1"}
        with self.assertRaises(FinancialAuditGateError):
            self.gate.seal(
                state, op_class=FinancialOpClass.CONFIRM, actor="agent:cio",
                preview_id="p1", revision="1",
            )

    def test_ladder_seal_and_mutate_ready(self):
        state: dict = {
            "run_id": "run-1",
            "preview_id": "p1",
            "preview_revision": "3",
            "validated_payload": {"resource": "trades", "rows": [{"symbol": "AAPL"}]},
        }
        self.gate.seal(
            state, op_class=FinancialOpClass.DISCLOSE, actor="agent:ingest",
            preview_id="p1", revision="3",
        )
        self.gate.seal(
            state, op_class=FinancialOpClass.CONFIRM, actor="user",
            preview_id="p1", revision="3",
        )
        ready = self.gate.mutate_readiness(state)
        self.assertTrue(ready.allowed)
        decision = self.gate.authorize_mutate_side_effect(state)
        self.assertTrue(decision.allowed)

    def test_stale_revision_is_rejected(self):
        state: dict = {"run_id": "run-1", "preview_id": "p1", "preview_revision": "2"}
        self.gate.seal(
            state, op_class=FinancialOpClass.DISCLOSE, actor="agent:ingest",
            preview_id="p1", revision="1",
        )
        self.gate.seal(
            state, op_class=FinancialOpClass.CONFIRM, actor="user",
            preview_id="p1", revision="1",
        )
        state["preview_revision"] = "2"
        ready = self.gate.mutate_readiness(state)
        self.assertFalse(ready.allowed)
        self.assertIn("stale", ready.reason)

    def test_rejected_digest_is_quarantined(self):
        state: dict = {
            "run_id": "run-1",
            "financial_args_digest": "sha256:abc",
            "preview_id": "p1",
            "preview_revision": "1",
        }
        self.gate.reject(state, actor="user", args_digest="sha256:abc")
        self.gate.seal(
            state, op_class=FinancialOpClass.DISCLOSE, actor="agent:ingest",
            preview_id="p1", revision="1",
        )
        self.gate.seal(
            state, op_class=FinancialOpClass.CONFIRM, actor="user",
            preview_id="p1", revision="1",
        )
        ready = self.gate.mutate_readiness(state)
        self.assertFalse(ready.allowed)
        self.assertIn("quarantined", ready.reason)

    def test_fabricated_accounting_on_trades_blocked(self):
        state: dict = {
            "run_id": "run-1",
            "preview_id": "p1",
            "preview_revision": "1",
            "validated_payload": {
                "resource": "trades",
                "rows": [{"symbol": "AAPL", "pnl": 12.3}],
            },
        }
        self.gate.seal(
            state, op_class=FinancialOpClass.DISCLOSE, actor="agent:ingest",
            preview_id="p1", revision="1",
        )
        self.gate.seal(
            state, op_class=FinancialOpClass.CONFIRM, actor="user",
            preview_id="p1", revision="1",
        )
        ready = self.gate.mutate_readiness(state)
        self.assertFalse(ready.allowed)
        self.assertIn("fabricated", ready.reason)

    def test_confirm_is_one_shot(self):
        state: dict = {"run_id": "run-1", "preview_id": "p1", "preview_revision": "1"}
        self.gate.seal(
            state, op_class=FinancialOpClass.DISCLOSE, actor="agent:ingest",
            preview_id="p1", revision="1",
        )
        self.gate.seal(
            state, op_class=FinancialOpClass.CONFIRM, actor="user",
            preview_id="p1", revision="1",
        )
        self.gate.consume_confirm(state)
        with self.assertRaises(FinancialAuditGateError):
            self.gate.consume_confirm(state)

    def test_audit_chain_hashes_link(self):
        state: dict = {"run_id": "run-1"}
        a = self.gate.seal(
            state, op_class=FinancialOpClass.DISCLOSE, actor="agent:ingest",
            preview_id="p1", revision="1",
        )
        b = self.gate.seal(
            state, op_class=FinancialOpClass.CONFIRM, actor="user",
            preview_id="p1", revision="1",
        )
        self.assertEqual(b.previous_hash, a.record_hash)
        self.assertEqual(state["financial_audit_head"], b.record_hash)

    def test_policy_engine_includes_financial_contributor(self):
        engine = PolicyDecisionEngine(ApprovalPolicy(max_permission="write"))
        spec = ToolSpec(
            "builtin:ingest.holdings", "builtin", "ingest", "ingest holdings",
            permission="write", requires_confirm=True,
        )
        decision = engine.evaluate_tool(
            Action("tool", spec.id, {"previewId": "p1"}), spec, RunState(),
        )
        policies = [item["policy"] for item in decision.to_dict()["contributors"]]
        self.assertIn("financial", policies)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.policy, "composite")

    def test_policy_engine_blocks_commit_node_without_ladder(self):
        engine = PolicyDecisionEngine(ApprovalPolicy(max_permission="write"))
        decision = engine.evaluate_node("ingest", "commit", RunState())
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.policy, "composite")


if __name__ == "__main__":
    unittest.main()
