import unittest

from lumavest.agent_runtime import NodeExecutor, NodePolicy, RunState, Workflow, WorkflowNode, WorkflowRuntime


class NodeFailureAttemptTests(unittest.TestCase):
    def test_failed_node_records_last_retry_attempt(self):
        calls = []

        def handler(_state):
            calls.append(1)
            raise ValueError("transient")

        workflow = Workflow("research", "node", terminal_nodes={"node"})
        workflow.add_node(WorkflowNode("node", handler))
        executor = NodeExecutor()
        runtime = WorkflowRuntime(executor=executor, policies={
            "node": NodePolicy(max_attempts=3, retryable_errors=("ValueError",)),
        })
        state = RunState()
        events = runtime.start(workflow, state)
        self.assertEqual(len(calls), 3)
        self.assertEqual(state.values["node_attempt"], 3)
        retry_events = [event for event in events if event.event == "workflow.node.retrying"]
        self.assertEqual(len(retry_events), 2)
        self.assertEqual(retry_events[-1].payload["nextAttempt"], 3)
        self.assertEqual(retry_events[-1].payload["reason"], "ValueError")


if __name__ == "__main__":
    unittest.main()
