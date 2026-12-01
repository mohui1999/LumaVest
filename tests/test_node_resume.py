import unittest

from lumavest.agent_runtime import NodeResult, RunState, Workflow, WorkflowNode, WorkflowRuntime


class NodeResumeTests(unittest.TestCase):
    def test_resume_starts_at_failed_node(self):
        calls = []
        second_calls = []

        def second(_state):
            calls.append("second")
            second_calls.append(1)
            if len(second_calls) == 1:
                raise ValueError("temporary")
            return NodeResult({"ok": True})

        workflow = Workflow("research", "first", terminal_nodes={"second"})
        workflow.add_node(WorkflowNode("first", lambda _state: calls.append("first") or NodeResult(), ("second",)))
        workflow.add_node(WorkflowNode("second", second))
        runtime = WorkflowRuntime()
        state = RunState()
        runtime.start(workflow, state)
        self.assertEqual(state.current_node, "second")
        runtime.step(workflow, state)
        self.assertEqual(state.status, "failed")
        runtime.resume(workflow, state)
        self.assertEqual(state.status, "completed")
        self.assertEqual(calls, ["first", "second", "second"])


if __name__ == "__main__":
    unittest.main()
