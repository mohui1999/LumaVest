import unittest

from lumavest.agent_runtime import (
    Action, DynamicPlanner, HybridRuntime, NodeResult, PlannerGuard, RunState,
    Workflow, WorkflowNode, AsyncTaskCoordinator, InMemoryAsyncExecutionEnvironment,
    digest,
)
from lumavest.agent_runtime.lifecycle import NodePolicy


class HybridRuntimeTests(unittest.TestCase):
    def test_dynamic_planner_enters_and_completes_fixed_workflow(self):
        planner = DynamicPlanner(
            lambda envelope: {"action": {"kind": "workflow", "name": "research"}},
            PlannerGuard(workflows={"research"}),
        )
        workflow = Workflow("research", "context", terminal_nodes={"finish"})
        workflow.add_node(WorkflowNode("context", lambda state: NodeResult(next_node="finish")))
        workflow.add_node(WorkflowNode("finish", lambda state: NodeResult()))
        state = RunState()
        runtime = HybridRuntime(planner, {"research": workflow}, lambda action, state: NodeResult())
        runtime.run_until_pause(state)
        self.assertEqual(state.status, "completed")
        self.assertEqual(state.completed_nodes, ["context", "finish"])

    def test_dynamic_tool_is_executed_before_finish(self):
        seen = []
        decisions = iter([
            {"action": {"kind": "tool", "name": "market.quote"}},
            {"action": {"kind": "finish", "name": "finish"}},
        ])
        planner = DynamicPlanner(lambda envelope: next(decisions), PlannerGuard(tools={"market.quote"}))
        runtime = HybridRuntime(
            planner, {},
            lambda action, state: (seen.append(action.name) or NodeResult()),
        )
        runtime.run_until_pause(RunState(), tools={"market.quote"})
        self.assertEqual(seen, ["market.quote"])

    def test_stream_yields_before_next_planner_turn(self):
        planner_calls = []
        tool_calls = []
        decisions = iter([
            {"action": {"kind": "tool", "name": "market.quote"}},
            {"action": {"kind": "finish", "name": "finish"}},
        ])

        def decide(envelope):
            planner_calls.append(envelope)
            return next(decisions)

        runtime = HybridRuntime(
            DynamicPlanner(decide, PlannerGuard(tools={"market.quote"})),
            {},
            lambda action, _state: (tool_calls.append(action.name) or NodeResult()),
        )
        state = RunState()
        stream = runtime.run_until_pause_stream(state, tools={"market.quote"})

        first = next(stream)
        self.assertEqual(first.event, "planner.action")
        self.assertEqual(len(planner_calls), 1)
        self.assertEqual(tool_calls, ["market.quote"])

        remaining = list(stream)
        self.assertTrue(remaining)
        self.assertEqual(len(planner_calls), 2)
        self.assertEqual(state.status, "completed")

    def test_runtime_consumes_persisted_steering_before_planning(self):
        seen = {}
        finalized = []

        def decide(envelope):
            seen["input"] = envelope["state"].get("latest_steering_input")
            return {"action": {"kind": "finish", "name": "finish"}}

        planner = DynamicPlanner(decide, PlannerGuard())
        runtime = HybridRuntime(planner, {}, lambda _action, _state: NodeResult())
        state = RunState(values={
            "run_id": "run-steer", "load_pending_inputs": lambda: [{
                "inputId": "input-1", "kind": "user_steering", "claimToken": "claim-1",
                "payload": {"message": "补充港股可比公司"},
            }],
            "finalize_pending_inputs": lambda token, ids, status: finalized.append((token, ids, status)),
        })
        events = runtime.run_until_pause(state)
        self.assertEqual(seen["input"], {"message": "补充港股可比公司"})
        self.assertEqual(events[0].event, "run.steering_applied")
        self.assertEqual(state.status, "completed")
        self.assertEqual(finalized[0][1:], (["input-1"], "applied"))

    def test_runtime_does_not_reinject_claimed_input_after_checkpoint_recovery(self):
        seen = []
        planner = DynamicPlanner(
            lambda envelope: seen.append(envelope["state"].get("steering_inputs"))
            or {"action": {"kind": "finish", "name": "finish"}},
            PlannerGuard(),
        )
        runtime = HybridRuntime(planner, {}, lambda _action, _state: NodeResult())
        state = RunState(values={
            "run_id": "run-recovery", "applied_input_ids": ["input-1"],
            "steering_inputs": [{"message": "补充风险分析"}],
            "load_pending_inputs": lambda: [{
                "inputId": "input-1", "kind": "user_steering", "claimToken": "claim-2",
                "payload": {"message": "补充风险分析"},
            }],
            "finalize_pending_inputs": lambda *_args: None,
        })
        events = runtime.run_until_pause(state)
        self.assertEqual(seen, [[{"message": "补充风险分析"}]])
        self.assertEqual(events[0].event, "run.steering_replayed")

    def test_runtime_async_task_path_updates_state_and_events(self):
        environment = InMemoryAsyncExecutionEnvironment()
        runtime = HybridRuntime(
            DynamicPlanner(lambda _envelope: {"action": {"kind": "finish", "name": "finish"}}, PlannerGuard()),
            {}, lambda _action, _state: NodeResult(),
            async_tasks=AsyncTaskCoordinator(environment),
        )
        state = RunState()
        submitted = runtime.submit_async_task(state, lambda _state: NodeResult(), timeout_sec=1)
        self.assertEqual(submitted[0].event, "execution.submitted")
        for _ in range(20):
            completed = runtime.poll_async_task(state)
            if completed:
                break
        self.assertEqual(completed[0].event, "execution.completed")
        self.assertEqual(state.values["execution_task"]["status"], "completed")

    def test_resume_continues_awaiting_execution_workflow(self):
        environment = InMemoryAsyncExecutionEnvironment()
        workflow = Workflow("research", "node", terminal_nodes={"node"})

        def async_node(_state):
            return NodeResult(state_patch={"async_done": True})

        workflow.add_node(WorkflowNode("node", lambda _state: NodeResult(), async_handler=async_node))
        runtime = HybridRuntime(
            DynamicPlanner(lambda _envelope: {"action": {"kind": "workflow", "name": "research"}},
                           PlannerGuard(workflows={"research"})),
            {"research": workflow}, lambda _action, _state: NodeResult(),
            async_tasks=AsyncTaskCoordinator(environment),
        )
        state = RunState()
        runtime.run_until_pause(state)
        self.assertEqual(state.status, "awaiting_execution")
        for _ in range(20):
            runtime.resume(state)
            if state.status == "completed":
                break
        self.assertEqual(state.status, "completed")
        self.assertTrue(state.values["async_done"])

    def test_approved_action_is_executed_without_replanning(self):
        seen = []
        planner_calls = []
        planner = DynamicPlanner(
            lambda _envelope: (planner_calls.append(1) or {
                "action": {"kind": "finish", "name": "finish"}
            }),
            PlannerGuard(tools={"approved.tool", "other.tool"}),
        )
        runtime = HybridRuntime(
            planner, {}, lambda action, _state: (seen.append(action.name) or NodeResult()),
        )
        state = RunState(values={
            "approved_action": {
                "kind": "tool", "name": "approved.tool", "args": {},
                "actionId": digest({"kind": "tool", "name": "approved.tool", "args": {}}),
            },
            "approved_tools": ["approved.tool"],
        })
        runtime.run_until_pause(state)
        self.assertEqual(seen, ["approved.tool"])
        self.assertEqual(planner_calls, [1])

    def test_async_terminal_event_is_deduplicated_from_checkpoint_event_id(self):
        environment = InMemoryAsyncExecutionEnvironment()
        coordinator = AsyncTaskCoordinator(environment)
        runtime = HybridRuntime(
            DynamicPlanner(lambda _envelope: {"action": {"kind": "finish", "name": "finish"}},
                           PlannerGuard()),
            {}, lambda _action, _state: NodeResult(), async_tasks=coordinator,
        )
        state = RunState()
        runtime.submit_async_task(state, lambda _state: NodeResult(), timeout_sec=1)
        completed = []
        for _ in range(20):
            completed = runtime.poll_async_task(state)
            if completed:
                break
        self.assertEqual(len(completed), 1)
        self.assertIn("event_id", state.values["execution_task"])
        self.assertEqual(runtime.poll_async_task(state), [])
        renewed = coordinator.heartbeat(state.values["execution_task"])
        self.assertEqual(renewed.worker_id, coordinator.worker_id)


if __name__ == "__main__":
    unittest.main()
