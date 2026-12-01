import unittest
from lumavest.agent_runtime import (
    DynamicPlanner, HybridRuntime, PlannerGuard, RunState, NodeResult,
    Workflow, WorkflowNode, TrajectoryCase, run_trajectory_case,
)

def workflow_runtime(name, nodes, actions):
    planner = DynamicPlanner(lambda e: {"action": next(actions)}, PlannerGuard(workflows={name}, tools={"market.quote"}))
    workflow = Workflow(name, nodes[0], terminal_nodes={nodes[-1]})
    for index, node in enumerate(nodes):
        next_node = nodes[index + 1] if index + 1 < len(nodes) else None
        workflow.add_node(WorkflowNode(node, lambda state, node=node, next_node=next_node: NodeResult(
            status="awaiting_confirmation" if node == "approval_required" and not state.values.get("confirmed") else "completed",
            next_node=next_node,
        )))
    return HybridRuntime(planner, {name: workflow}, lambda action, state: NodeResult({"quoted": True}))

class TrajectoryScenarioTests(unittest.TestCase):
    def test_ingest_stops_at_approval(self):
        runtime = workflow_runtime("ingest", ["preview", "approval_required", "commit"], iter([
            {"kind": "workflow", "name": "ingest"},
        ]))
        report = run_trajectory_case(TrajectoryCase("ingest", must_visit=("approval_required",), must_not_visit=("commit",), expected_status="awaiting_confirmation"), runtime, RunState())
        self.assertTrue(report.passed)

    def test_dynamic_quote_then_finish(self):
        actions = iter([{ "kind": "tool", "name": "market.quote" }, {"kind": "finish", "name": "finish"}])
        planner = DynamicPlanner(lambda e: {"action": next(actions)}, PlannerGuard(tools={"market.quote"}))
        runtime = HybridRuntime(planner, {}, lambda action, state: NodeResult({"quoted": True}))
        report = run_trajectory_case(TrajectoryCase("quote", max_tool_calls=1, expected_status="completed"), runtime, RunState(), tools={"market.quote"})
        self.assertTrue(report.passed)

if __name__ == "__main__": unittest.main()
