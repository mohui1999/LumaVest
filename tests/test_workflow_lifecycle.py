import unittest
from lumavest.agent_runtime import (NodeExecutor, NodePolicy, NodeResult, RunState,
                                    Workflow, WorkflowNode, WorkflowRuntime,
                                    AsyncTaskCoordinator, InMemoryAsyncExecutionEnvironment)


class LostOnceAsyncEnvironment(InMemoryAsyncExecutionEnvironment):
    def __init__(self):
        super().__init__()
        self._lose_next = True

    def poll(self, task_id):
        with self._lock:
            item = self._tasks.get(task_id)
        if self._lose_next and item is not None and item[0].status == "running":
            self._lose_next = False
            task = item[0]
            item[1].cancel()
            task.status = "lost"
            task.error = "worker lease expired before task completion"
            task.revision += 1
            return task
        return super().poll(task_id)

def async_node(_state):
    return NodeResult(state_patch={"async_done": True})

def slow_async_node(_state):
    import time
    time.sleep(0.1)
    return NodeResult()

def failing_async_node(_state):
    raise ValueError("temporary")

class WorkflowLifecycleTests(unittest.TestCase):
    def test_workflow_records_node_attempt(self):
        calls = []
        def handler(state):
            calls.append(1)
            return NodeResult(status="tool_error" if len(calls) == 1 else "completed")
        workflow = Workflow("research", "node", terminal_nodes={"node"})
        workflow.add_node(WorkflowNode("node", handler))
        state = RunState()
        runtime = WorkflowRuntime(policies={"node": NodePolicy(max_attempts=2)}, executor=NodeExecutor())
        runtime.start(workflow, state)
        self.assertEqual(state.values["node_attempt"], 2)
        self.assertEqual(len(calls), 2)

    def test_cancel_before_transition_does_not_advance_cursor(self):
        cancelled = False
        class Executor(NodeExecutor):
            def execute(self, handler, state, policy, *, attempt_offset=0, **kwargs):
                nonlocal cancelled
                result, attempt = super().execute(
                    handler, state, policy, attempt_offset=attempt_offset, **kwargs,
                )
                cancelled = True
                self.cancel_requested = lambda: cancelled
                return result, attempt
        workflow = Workflow("research", "node", terminal_nodes={"done"})
        workflow.add_node(WorkflowNode("node", lambda _state: NodeResult(next_node="done")))
        workflow.add_node(WorkflowNode("done", lambda _state: NodeResult()))
        state = RunState()
        events = WorkflowRuntime(executor=Executor()).start(workflow, state)
        self.assertEqual(state.status, "cancelled")
        self.assertEqual(state.current_node, "node")
        self.assertEqual(events[-1].event, "workflow.node.cancelled")

    def test_async_workflow_node_submits_then_resumes_existing_task(self):
        workflow = Workflow("research", "node", terminal_nodes={"node"})
        workflow.add_node(WorkflowNode("node", lambda _state: NodeResult(), async_handler=async_node))
        state = RunState()
        runtime = WorkflowRuntime(
            async_tasks=AsyncTaskCoordinator(InMemoryAsyncExecutionEnvironment()),
        )
        first = runtime.start(workflow, state)
        self.assertEqual(state.status, "awaiting_execution")
        self.assertEqual(first[-1].event, "execution.submitted")
        for _ in range(20):
            resumed = runtime.resume(workflow, state)
            if state.status == "completed":
                break
        self.assertEqual(state.status, "completed")
        self.assertTrue(state.values["async_done"])
        self.assertEqual(resumed[-1].event, "workflow.node.completed")

    def test_async_workflow_persists_non_executable_worker_task_spec(self):
        workflow = Workflow("research", "node", terminal_nodes={"node"})
        workflow.add_node(WorkflowNode("node", lambda _state: NodeResult(), async_handler=async_node))
        state = RunState(values={"run_id": "run-1", "graph_version": "9"})
        runtime = WorkflowRuntime(async_tasks=AsyncTaskCoordinator(InMemoryAsyncExecutionEnvironment()))
        runtime.start(workflow, state)
        self.assertEqual(state.values["execution_task"]["task_spec"], {
            "version": "1", "operation": "workflow.node", "workflow": "research",
            "node": "node", "runId": "run-1", "graphVersion": "9",
        })

    def test_async_workflow_trace_records_span_continuation(self):
        workflow = Workflow("research", "node", terminal_nodes={"node"})
        workflow.add_node(WorkflowNode("node", lambda _state: NodeResult(), async_handler=async_node))
        state = RunState()
        from lumavest.agent_runtime import TraceRecorder
        tracer = TraceRecorder()
        runtime = WorkflowRuntime(
            async_tasks=AsyncTaskCoordinator(InMemoryAsyncExecutionEnvironment()), tracer=tracer
        )
        runtime.start(workflow, state)
        first_span = tracer.spans[-1]
        self.assertTrue(first_span.metadata["executionTaskId"])
        self.assertEqual(first_span.metadata["executionAttempt"], 1)
        self.assertIsNone(state.values.get("current_span_id"))
        for _ in range(20):
            runtime.resume(workflow, state)
            if state.status == "completed":
                break
        self.assertGreaterEqual(len(tracer.spans), 2)
        self.assertEqual(tracer.spans[-1].metadata["resumesSpanId"], first_span.span_id)

    def test_async_workflow_timeout_emits_execution_and_node_events(self):
        workflow = Workflow("research", "node", terminal_nodes={"node"})
        workflow.add_node(WorkflowNode("node", lambda _state: NodeResult(), async_handler=slow_async_node))
        state = RunState()
        runtime = WorkflowRuntime(
            async_tasks=AsyncTaskCoordinator(InMemoryAsyncExecutionEnvironment()),
            policies={"node": NodePolicy(timeout_sec=0.01)},
        )
        runtime.start(workflow, state)
        import time
        time.sleep(0.02)
        events = runtime.resume(workflow, state)
        self.assertEqual(state.status, "failed")
        self.assertEqual(events[1].event, "execution.timed_out")
        self.assertEqual(events[2].event, "workflow.node.retry_exhausted")
        self.assertEqual(events[3].event, "workflow.node.timed_out")

    def test_async_workflow_retry_resubmits_only_when_policy_allows(self):
        workflow = Workflow("research", "node", terminal_nodes={"node"})
        workflow.add_node(WorkflowNode("node", lambda _state: NodeResult(), async_handler=failing_async_node))
        state = RunState()
        runtime = WorkflowRuntime(
            async_tasks=AsyncTaskCoordinator(InMemoryAsyncExecutionEnvironment()),
            policies={"node": NodePolicy(max_attempts=2, retryable_errors=("ValueError",))},
        )
        runtime.start(workflow, state)
        import time
        time.sleep(0.02)
        events = runtime.resume(workflow, state)
        self.assertEqual(state.status, "awaiting_execution")
        self.assertEqual(events[1].event, "execution.failed")
        self.assertEqual(events[2].event, "workflow.node.retrying")
        self.assertEqual(events[3].event, "execution.submitted")
        self.assertEqual(state.values["execution_task"]["attempt"], 2)

    def test_async_workflow_retry_exhaustion_is_explicit(self):
        workflow = Workflow("research", "node", terminal_nodes={"node"})
        workflow.add_node(WorkflowNode("node", lambda _state: NodeResult(), async_handler=failing_async_node))
        state = RunState()
        runtime = WorkflowRuntime(
            async_tasks=AsyncTaskCoordinator(InMemoryAsyncExecutionEnvironment()),
            policies={"node": NodePolicy(max_attempts=1, retryable_errors=("ValueError",))},
        )
        runtime.start(workflow, state)
        import time
        time.sleep(0.02)
        events = runtime.resume(workflow, state)
        self.assertEqual(state.status, "failed")
        self.assertEqual(events[2].event, "workflow.node.retry_exhausted")
        self.assertEqual(state.values["node_attempt"], 1)

    def test_async_workflow_retry_exhaustion_keeps_final_attempt(self):
        workflow = Workflow("research", "node", terminal_nodes={"node"})
        workflow.add_node(WorkflowNode("node", lambda _state: NodeResult(), async_handler=failing_async_node))
        state = RunState()
        runtime = WorkflowRuntime(
            async_tasks=AsyncTaskCoordinator(InMemoryAsyncExecutionEnvironment()),
            policies={"node": NodePolicy(max_attempts=2, retryable_errors=("ValueError",))},
        )
        runtime.start(workflow, state)
        import time
        time.sleep(0.02)
        runtime.resume(workflow, state)
        self.assertEqual(state.status, "awaiting_execution")
        time.sleep(0.02)
        events = runtime.resume(workflow, state)
        self.assertEqual(state.status, "failed")
        self.assertEqual(state.values["node_attempt"], 2)
        self.assertEqual(events[2].event, "workflow.node.retry_exhausted")

    def test_lost_async_task_retries_only_for_idempotent_node(self):
        workflow = Workflow("research", "node", terminal_nodes={"node"})
        workflow.add_node(WorkflowNode("node", lambda _state: NodeResult(), async_handler=async_node))
        state = RunState()
        runtime = WorkflowRuntime(
            async_tasks=AsyncTaskCoordinator(LostOnceAsyncEnvironment()),
            policies={"node": NodePolicy(max_attempts=2, idempotent=True)},
        )
        runtime.start(workflow, state)
        events = runtime.resume(workflow, state)
        self.assertEqual(state.status, "awaiting_execution")
        self.assertEqual([event.event for event in events], [
            "workflow.node.started", "execution.lost", "workflow.node.retrying",
            "execution.submitted",
        ])
        self.assertEqual(events[2].payload["reason"], "worker_lease_lost")
        import time
        for _ in range(3):
            if state.status == "completed":
                break
            time.sleep(0.01)
            runtime.resume(workflow, state)
        self.assertEqual(state.status, "completed")

    def test_lost_async_task_blocks_non_idempotent_node(self):
        workflow = Workflow("research", "node", terminal_nodes={"node"})
        workflow.add_node(WorkflowNode("node", lambda _state: NodeResult(), async_handler=async_node))
        state = RunState()
        runtime = WorkflowRuntime(
            async_tasks=AsyncTaskCoordinator(LostOnceAsyncEnvironment()),
            policies={"node": NodePolicy(max_attempts=2, idempotent=False)},
        )
        runtime.start(workflow, state)
        events = runtime.resume(workflow, state)
        self.assertEqual(state.status, "resume_blocked")
        self.assertEqual(state.values["execution_recovery"]["decision"], "blocked")
        self.assertIn("workflow.node.recovery_blocked", [event.event for event in events])
        self.assertEqual(state.values["node_error"]["type"], "ExecutionRecoveryRequired")

    def test_manual_node_recovery_mark_succeeded_resumes_without_rerun(self):
        workflow = Workflow("research", "node", terminal_nodes={"node"})
        workflow.add_node(WorkflowNode("node", lambda _state: NodeResult(), async_handler=async_node))
        state = RunState()
        from lumavest.agent_runtime import TraceRecorder
        tracer = TraceRecorder()
        runtime = WorkflowRuntime(
            async_tasks=AsyncTaskCoordinator(LostOnceAsyncEnvironment()),
            policies={"node": NodePolicy(max_attempts=2, idempotent=False)},
            tracer=tracer,
        )
        runtime.start(workflow, state)
        runtime.resume(workflow, state)
        task_id = state.values["execution_task"]["task_id"]
        state.values["execution_recovery_resolution"] = {
            "decision": "mark_succeeded", "taskId": task_id, "node": "node",
            "result": {"statePatch": {"manually_confirmed": True}},
        }
        events = runtime.resume(workflow, state)
        self.assertEqual(state.status, "completed")
        self.assertTrue(state.values["manually_confirmed"])
        self.assertIn("execution.recovered", [event.event for event in events])
        self.assertEqual(tracer.spans[-1].metadata["recoveryDecision"], "mark_succeeded")

    def test_manual_node_recovery_allow_retry_submits_successor(self):
        workflow = Workflow("research", "node", terminal_nodes={"node"})
        workflow.add_node(WorkflowNode("node", lambda _state: NodeResult(), async_handler=async_node))
        state = RunState()
        runtime = WorkflowRuntime(
            async_tasks=AsyncTaskCoordinator(LostOnceAsyncEnvironment()),
            policies={"node": NodePolicy(max_attempts=2, idempotent=False)},
        )
        runtime.start(workflow, state)
        runtime.resume(workflow, state)
        task_id = state.values["execution_task"]["task_id"]
        state.values["execution_recovery_resolution"] = {
            "decision": "allow_retry", "taskId": task_id, "node": "node", "result": {},
        }
        events = runtime.resume(workflow, state)
        self.assertEqual(state.status, "awaiting_execution")
        self.assertEqual(events[-1].event, "execution.submitted")
        self.assertIn("execution.recovery_applied", [event.event for event in events])
        self.assertEqual(state.values["execution_task"]["attempt"], 2)

if __name__ == "__main__": unittest.main()
