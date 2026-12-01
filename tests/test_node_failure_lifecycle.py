import unittest

from lumavest.agent_runtime import RunState, Workflow, WorkflowNode, WorkflowRuntime


class NodeFailureLifecycleTests(unittest.TestCase):
    def test_node_failure_is_checkpointable_state(self):
        workflow = Workflow("research", "validate", terminal_nodes={"validate"})
        workflow.add_node(WorkflowNode("validate", lambda _state: (_ for _ in ()).throw(ValueError("missing widget"))))
        state = RunState()
        events = WorkflowRuntime().start(workflow, state)
        self.assertEqual(state.status, "failed")
        self.assertEqual(state.current_node, "validate")
        self.assertEqual([event.event for event in events], [
            "workflow.node.started", "workflow.node.failed",
        ])
        self.assertEqual(state.values["node_error"]["message"], "missing widget")


if __name__ == "__main__":
    unittest.main()
