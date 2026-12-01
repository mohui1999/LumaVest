import unittest
from lumavest.agent_runtime import *

class LifecycleScenarioTests(unittest.TestCase):
    def test_tool_failure_retries_then_finishes(self):
        calls = []
        actions = iter([{"kind":"tool","name":"market.quote"},{"kind":"tool","name":"market.quote"},{"kind":"finish","name":"finish"}])
        planner = DynamicPlanner(lambda e: {"action": next(actions)}, PlannerGuard(tools={"market.quote"}))
        runtime = HybridRuntime(planner, {}, lambda a, s: (calls.append(1) or NodeResult({"ok": len(calls) > 1}, status="tool_error" if len(calls) == 1 else "completed")))
        runtime.run_until_pause(RunState(), tools={"market.quote"})
        self.assertEqual(len(calls), 2)

    def test_ask_user_pauses_runtime(self):
        planner = DynamicPlanner(lambda e: {"action":{"kind":"ask_user","name":"ask_user","args":{"question":"确认？"}}}, PlannerGuard())
        state = RunState(); HybridRuntime(planner, {}, lambda a,s: NodeResult()).run_until_pause(state)
        self.assertEqual(state.status, "awaiting_user")

    def test_graph_version_mismatch_is_rejected(self):
        envelope = CheckpointEnvelope(run_id="r", graph_version="1")
        with self.assertRaises(ValueError): validate_graph_version(envelope, "2")

if __name__ == "__main__": unittest.main()
