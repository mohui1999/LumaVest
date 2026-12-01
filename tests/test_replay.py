import unittest
from lumavest.agent_runtime import replay_execution, replay_trace, replay_production, normalize_otlp_spans, RunView

class ReplayTests(unittest.TestCase):
    def test_run_view_is_one_canonical_persisted_projection(self):
        view = RunView.from_persisted(
            "run-1",
            [
                {"event": "planner.action", "data": {"kind": "finish", "name": "finish"}},
                {"event": "run.completed", "data": {"status": "completed"}},
            ],
            {"status": "done", "state": {"phase": "completed"}},
        )
        self.assertEqual(view.to_dict()["run_id"], "run-1")
        self.assertEqual(view.status, "done")
        self.assertEqual(view.phase, "completed")
        self.assertEqual(view.execution_replay["status"], "completed")
        self.assertEqual(view.to_api_dict()["runId"], "run-1")
        self.assertIn("executionReplay", view.to_api_dict())

    def test_run_view_normalizes_durable_events_to_protocol_items(self):
        items = RunView.items_from_events("run-1", [
            {"event": "run.start", "data": {"runId": "run-1"}, "sequence": 1},
        ])
        self.assertEqual(items[0]["runId"], "run-1")
        self.assertEqual(items[0]["sequence"], 1)

    def test_production_replay_returns_trace_tree_and_execution_projection(self):
        replay = replay_production([
            {"event": "run.start", "data": {}},
            {"event": "planner.action", "data": {"kind": "finish", "name": "finish"}},
            {"event": "trace.span", "data": {
                "traceId": "trace-1", "spanId": "root", "kind": "run", "name": "agent.run",
                "durationMs": 2,
            }},
            {"event": "trace.span", "data": {
                "traceId": "trace-1", "spanId": "planner", "parentSpanId": "root",
                "kind": "planner", "name": "decide", "durationMs": 1,
            }},
            {"event": "run.completed", "data": {"status": "completed"}},
        ])
        self.assertTrue(replay.passed, replay.failures)
        self.assertEqual(replay.roots[0].children[0].kind, "planner")
        self.assertEqual(replay.execution.status, "completed")
        self.assertEqual(replay.event_names[-1], "run.completed")

    def test_replay_rebuilds_parent_child_tree(self):
        roots = replay_trace([
            {"event": "trace.span", "data": {"spanId": "p", "kind": "planner", "name": "decide"}},
            {"event": "trace.span", "data": {"spanId": "n", "parentSpanId": "p", "kind": "node", "name": "research"}},
            {"event": "trace.span", "data": {"spanId": "t", "parentSpanId": "n", "kind": "tool", "name": "quote"}},
        ])
        self.assertEqual(roots[0].children[0].children[0].name, "quote")

    def test_execution_replay_validates_without_invoking_tools(self):
        report = replay_execution([
            {"event": "planner.action", "data": {"kind": "tool", "name": "quote"}},
            {"event": "tool.call", "data": {"tool": "quote", "argsDigest": "sha256:x"}},
            {"event": "tool.result", "data": {"ok": True}},
            {"event": "workflow.node.retrying", "data": {"node": "quote", "attempt": 1}},
            {"event": "workflow.node.completed", "data": {"node": "quote", "attempt": 2, "toNode": "next"}},
            {"event": "run.completed", "data": {"status": "completed"}},
        ], checkpoint={"last_action": {"kind": "tool", "name": "quote", "args": {}},
                       "last_action_id": "sha256:bad"})
        self.assertFalse(report.passed)
        self.assertIn("checkpoint last_action_id", report.failures[0])
        self.assertEqual(report.transitions[0]["toNode"], "next")
        self.assertEqual(report.retries[0]["attempt"], 1)

    def test_execution_replay_rejects_unpaired_tool_result(self):
        report = replay_execution([{"event": "tool.result", "data": {"ok": True}}])
        self.assertFalse(report.passed)

    def test_execution_replay_accepts_approval_rejection(self):
        report = replay_execution([
            {"event": "approval.request", "data": {"tool": "portfolio.write"}},
            {"event": "approval.rejected", "data": {"tool": "portfolio.write", "reason": "no"}},
        ])
        self.assertTrue(report.passed, report.failures)

    def test_execution_replay_tracks_async_task_lifecycle(self):
        report = replay_execution([
            {"event": "execution.submitted", "data": {"taskId": "task-1", "environmentId": "worker"}},
            {"event": "execution.completed", "data": {"taskId": "task-1"}},
        ])
        self.assertTrue(report.passed, report.failures)
        self.assertEqual(report.execution_tasks[0]["taskId"], "task-1")

    def test_execution_replay_tracks_lost_task(self):
        report = replay_execution([
            {"event": "execution.lost", "data": {"taskId": "task-2"}},
        ])
        self.assertTrue(report.passed, report.failures)
        self.assertEqual(report.execution_tasks[0]["event"], "execution.lost")

    def test_execution_replay_validates_trace_parent_integrity(self):
        report = replay_execution([
            {"event": "trace.span", "data": {"spanId": "root", "durationMs": 2}},
            {"event": "trace.span", "data": {"spanId": "child", "parentSpanId": "missing", "durationMs": 1}},
        ])
        self.assertFalse(report.passed)
        self.assertTrue(any("missing parent" in failure for failure in report.failures))

    def test_execution_replay_accepts_interrupted_async_node_checkpoint(self):
        report = replay_execution([
            {"event": "workflow.node.started", "data": {"workflow": "research", "node": "evidence", "attempt": 1}},
            {"event": "execution.submitted", "data": {"taskId": "task-1", "node": "evidence", "status": "running"}},
        ], checkpoint={
            "status": "awaiting_execution",
            "execution_task": {"task_id": "task-1", "node": "evidence", "status": "running"},
        })
        self.assertTrue(report.passed, report.failures)
        self.assertEqual(report.interrupted_nodes[0]["node"], "evidence")

    def test_execution_replay_accepts_interrupted_tool_with_recovery_checkpoint(self):
        report = replay_execution([
            {"event": "tool.call", "data": {
                "tool": "portfolio.write", "callId": "call-1",
                "idempotencyKey": "action-1", "argsDigest": "sha256:x",
            }},
        ], checkpoint={
            "status": "awaiting_confirmation",
            "state": {"tool_execution_recovery": {
                "tool": "portfolio.write", "callId": "call-1", "idempotencyKey": "action-1",
            }},
        })
        self.assertTrue(report.passed, report.failures)
        self.assertEqual(report.interrupted_tools[0]["recovery"]["tool"], "portfolio.write")

    def test_execution_replay_cross_checks_spans_and_runtime_events(self):
        report = replay_execution([
            {"event": "run.start", "data": {}},
            {"event": "planner.action", "data": {"kind": "finish", "name": "finish"}},
            {"event": "trace.span", "data": {"spanId": "r", "kind": "run", "name": "agent.run"}},
            {"event": "trace.span", "data": {"spanId": "p", "parentSpanId": "r", "kind": "planner", "name": "decide"}},
        ])
        self.assertTrue(report.passed, report.failures)

        broken = replay_execution([
            {"event": "run.start", "data": {}},
            {"event": "trace.span", "data": {"spanId": "r", "kind": "run", "name": "agent.run"}},
            {"event": "trace.span", "data": {"spanId": "n", "parentSpanId": "r", "kind": "node", "name": "missing"}},
        ])
        self.assertTrue(any("node span has no matching event" in failure for failure in broken.failures))

    def test_production_replay_normalizes_cross_process_snake_case_spans(self):
        replay = replay_production([
            {"event": "run.start", "data": {}},
            {"event": "planner.action", "data": {"kind": "finish", "name": "finish"}},
            {"event": "trace.span", "data": {
                "trace_id": "trace-worker", "span_id": "root", "kind": "run",
                "name": "agent.run", "duration_ms": 4,
            }},
            {"event": "trace.span", "data": {
                "trace_id": "trace-worker", "span_id": "continuation",
                "parent_span_id": "root", "kind": "run",
                "name": "agent.run.continuation", "duration_ms": 2,
            }},
            {"event": "run.completed", "data": {"status": "completed"}},
        ])
        self.assertTrue(replay.passed, replay.failures)
        self.assertEqual(replay.roots[0].children[0].name, "agent.run.continuation")

    def test_production_replay_merges_database_and_collector_spans(self):
        collector = {"resourceSpans": [{
            "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "worker"}}]},
            "scopeSpans": [{"spans": [
                {"traceId": "trace-1", "spanId": "root", "name": "agent.run",
                 "startTimeUnixNano": 1_000_000_000, "endTimeUnixNano": 1_004_000_000},
                {"traceId": "trace-1", "spanId": "planner", "parentSpanId": "root",
                 "name": "decide", "startTimeUnixNano": 1_001_000_000,
                 "endTimeUnixNano": 1_003_000_000,
                 "attributes": [{"key": "model.version", "value": {"stringValue": "m1"}}]},
            ]}],
        }]}
        self.assertEqual(len(normalize_otlp_spans(collector)), 2)
        replay = replay_production([
            {"event": "run.start", "data": {}},
            {"event": "planner.action", "data": {"kind": "finish", "name": "finish"}},
            {"event": "run.completed", "data": {"status": "completed"}},
        ], collector_spans=collector)
        self.assertTrue(replay.passed, replay.failures)
        self.assertEqual(replay.roots[0].children[0].name, "decide")
        self.assertEqual(replay.roots[0].metadata["service.name"], "worker")

    def test_replay_rejects_success_after_denied_policy(self):
        report = replay_execution([
            {"event": "policy.combined", "payload": {
                "decisionId": "pd-denied", "allowed": False,
            }},
            {"event": "tool.call", "payload": {
                "tool": "portfolio.write", "argsDigest": "sha256:args",
            }},
            {"event": "tool.result", "payload": {
                "tool": "portfolio.write", "ok": True,
                "policyDecision": {"decisionId": "pd-denied", "allowed": False},
            }},
        ])
        self.assertIn("denied policy produced a tool.result", report.failures)


if __name__ == "__main__": unittest.main()
