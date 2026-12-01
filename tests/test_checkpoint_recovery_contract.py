import unittest

from lumavest.agent_runtime import (Action, AgentEvent, DynamicPlanner, HybridRuntime, PlannerGuard,
                                    RunState, NodeResult, Workflow, WorkflowNode,
                                    AsyncTaskCoordinator, InMemoryAsyncExecutionEnvironment,
                                    PersistenceHooks)
from lumavest.agent_runtime.agent_store_adapter import AgentStoreAdapter


class FakeStore:
    def __init__(self):
        self.events = []

    def checkpoint(self, *args):
        self.saved = args

    def load_checkpoint(self, _run_id):
        return self.saved[1], self.saved[2]

    def event(self, run_id, name, payload):
        self.events.append((name, payload))
        return len(self.events)


class CheckpointRecoveryContractTests(unittest.TestCase):
    def test_async_node_resumes_persisted_task_after_checkpoint_reload(self):
        store = FakeStore()
        adapter = AgentStoreAdapter("run-async", graph_version="v3", store_module=store)
        environment = InMemoryAsyncExecutionEnvironment()
        coordinator = AsyncTaskCoordinator(environment)
        calls = []

        def async_node(_state):
            calls.append(1)
            return NodeResult(state_patch={"async_done": True})

        workflow = Workflow("research", "node", terminal_nodes={"node"})
        workflow.add_node(WorkflowNode("node", lambda _state: NodeResult(), async_handler=async_node))
        runtime = HybridRuntime(
            DynamicPlanner(lambda _envelope: {"action": {"kind": "workflow", "name": "research"}},
                           PlannerGuard(workflows={"research"})),
            {"research": workflow}, lambda _action, _state: NodeResult(),
            checkpoint=adapter.checkpoint,
            persistence=PersistenceHooks(save_event=adapter.event),
            async_tasks=coordinator,
            graph_version="v3",
        )
        state = RunState(values={"run_id": "run-async"})
        runtime.run_until_pause(state)
        self.assertEqual(state.status, "awaiting_execution")
        first_task_id = state.values["execution_task"]["task_id"]

        _, restored = adapter.load()
        runtime.resume(restored)
        self.assertEqual(restored.status, "completed")
        self.assertTrue(restored.values["async_done"])
        self.assertEqual(calls, [1])
        self.assertEqual(restored.values.get("execution_task"), None)
        submitted = [event for event in store.events if event[0] == "execution.submitted"]
        self.assertEqual(len(submitted), 1)
        self.assertEqual(first_task_id, submitted[0][1]["task_id"])

    def test_checkpoint_contains_action_and_transition_metadata(self):
        store = FakeStore()
        adapter = AgentStoreAdapter("r1", graph_version="v2", store_module=store)
        state = RunState(values={
            "last_action": {"kind": "tool", "name": "quote", "args": {"symbol": "AAPL"}},
            "last_action_id": "a1", "last_action_status": "completed",
            "last_transition": {"fromNode": "a", "toNode": "b", "attempt": 2},
        }, active_workflow="research", current_node="b")
        state.values["node_attempt"] = 2
        adapter.checkpoint(state)
        envelope, restored = adapter.load()
        self.assertEqual(envelope.graph_version, "v2")
        self.assertEqual(envelope.last_action_id, "a1")
        self.assertEqual(envelope.last_transition["toNode"], "b")
        self.assertEqual(restored.values["recovery_action_id"], "a1")

    def test_checkpoint_persists_policy_decision(self):
        store = FakeStore()
        adapter = AgentStoreAdapter("policy-run", graph_version="v2", store_module=store)
        state = RunState(values={
            "policy_decision": {
                "decisionId": "pd_1", "allowed": True,
                "policyVersion": "policy-v2", "action": {"actionId": "a1"},
            },
        })
        adapter.checkpoint(state)
        envelope, restored = adapter.load()
        self.assertEqual(envelope.policy_decision["decisionId"], "pd_1")
        self.assertEqual(restored.values["policy_decision"]["policyVersion"], "policy-v2")

    def test_completed_tool_is_not_executed_twice_after_recovery(self):
        calls = []
        planner = DynamicPlanner(
            lambda _envelope: {"action": {"kind": "tool", "name": "quote", "args": {"symbol": "AAPL"}}},
            PlannerGuard(tools={"quote"}),
        )
        state = RunState(values={
            "recovery_action_id": "sha256:placeholder",
            "last_action": {"kind": "tool", "name": "quote", "args": {"symbol": "AAPL"}},
            "last_action_status": "completed",
            "last_tool_result": {"ok": True},
        })
        from lumavest.agent_runtime.trace import digest
        state.values["recovery_action_id"] = digest({"kind": "tool", "name": "quote", "args": {"symbol": "AAPL"}})
        runtime = HybridRuntime(planner, {}, lambda _action, _state: calls.append(1))
        runtime.run_once(state)
        self.assertEqual(calls, [])
        self.assertEqual(state.values["last_action_status"], "completed")


if __name__ == "__main__":
    unittest.main()
