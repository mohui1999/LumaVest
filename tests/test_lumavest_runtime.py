import unittest

from lumavest.agent_runtime import RunState, build_lumavest_runtime
from lumavest.agent_runtime import RuntimeDependencies


class LumaVestRuntimeTests(unittest.TestCase):
    def test_assembly_injects_runtime_dependencies_into_workflow(self):
        runtime = build_lumavest_runtime(
            planner_decide=lambda envelope: {"action": {"kind": "workflow", "name": "ingest"}},
            dependencies=RuntimeDependencies(recognize_preview=lambda *args: {
                "resource": "holdings", "market": "us", "snapshotDate": "2026-09-15",
                "rows": [{"symbol": "AAPL", "quantity": 1, "avgCost": 100,
                           "currency": "USD", "brokerName": "test"}],
            }),
        )
        state = RunState(values={"query": "录入 AAPL", "images": []})
        runtime.run_until_pause(state)
        self.assertEqual(state.status, "awaiting_confirmation")
        self.assertEqual(state.current_node, "approval_required")
        self.assertIn("validated_payload", state.values)


if __name__ == "__main__":
    unittest.main()
