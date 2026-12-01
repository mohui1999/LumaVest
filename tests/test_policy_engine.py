import tempfile
import unittest
from pathlib import Path

from lumavest.agent_runtime import Action, ApprovalPolicy, PolicyDecisionEngine, RunState
from lumavest.tools import ToolSpec
from lumavest.tools.process_policy import ProcessExecutionPolicy


class PolicyDecisionEngineTests(unittest.TestCase):
    def test_shell_network_boundary_is_part_of_composite_decision(self):
        with tempfile.TemporaryDirectory() as root:
            engine = PolicyDecisionEngine(
                ApprovalPolicy(max_permission="write"),
                execution_policy=ProcessExecutionPolicy(
                    Path(root), sandbox_mode="policy", network_mode="deny",
                ),
            )
            spec = ToolSpec(
                "builtin:shell.run", "builtin", "shell", "shell",
                permission="write", requires_confirm=True,
            )
            decision = engine.evaluate_tool(Action("tool", spec.id, {"command": "echo ok"}), spec,
                                            RunState(values={"last_action_id": "a1"}))
            self.assertFalse(decision.allowed)
            self.assertEqual(decision.policy, "composite")
            self.assertEqual(
                [item["policy"] for item in decision.to_dict()["contributors"]],
                ["financial", "approval", "execution"],
            )

    def test_read_only_tool_does_not_require_process_boundary(self):
        with tempfile.TemporaryDirectory() as root:
            engine = PolicyDecisionEngine(
                ApprovalPolicy(max_permission="network"),
                execution_policy=ProcessExecutionPolicy(Path(root), network_mode="deny"),
            )
            spec = ToolSpec("builtin:portfolio.holdings", "builtin", "holdings", "holdings")
            decision = engine.evaluate_tool(Action("tool", spec.id), spec, RunState())
            self.assertTrue(decision.allowed)
            self.assertEqual(
                [item["policy"] for item in decision.to_dict()["contributors"]],
                ["financial", "approval"],
            )


if __name__ == "__main__":
    unittest.main()
