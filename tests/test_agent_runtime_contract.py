import unittest

from lumavest.agent_runtime import Action, PlannerGuard, RunState, Workflow, WorkflowNode, WorkflowRuntime
from lumavest.agent_runtime.protocol import NodeResult


class AgentRuntimeContractTests(unittest.TestCase):
    def test_guard_limits_dynamic_actions(self):
        guard = PlannerGuard(tools={"market.quote"}, workflows={"research"})
        state = RunState()
        self.assertTrue(guard.validate(Action("tool", "market.quote"), state).allowed)
        self.assertFalse(guard.validate(Action("tool", "portfolio.write"), state).allowed)

    def test_workflow_cannot_skip_required_order(self):
        seen = []

        def first(state):
            seen.append("first")
            return NodeResult(next_node="second")

        def second(state):
            seen.append("second")
            return NodeResult()

        workflow = Workflow("ingest", "first", terminal_nodes={"second"})
        workflow.add_node(WorkflowNode("first", first))
        workflow.add_node(WorkflowNode("second", second))
        state = RunState()
        runtime = WorkflowRuntime()
        runtime.start(workflow, state)
        runtime.step(workflow, state)
        self.assertEqual(seen, ["first", "second"])
        self.assertEqual(state.status, "completed")


if __name__ == "__main__":
    unittest.main()
