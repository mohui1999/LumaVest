import unittest
from lumavest.agent_runtime import (TrajectoryCase, evaluate_trajectory, evaluate_production_run,
                                    load_trajectory_cases, run_trajectory_case, run_eval_suite,
                                    run_eval_file, ScriptedPlanner, DynamicPlanner, HybridRuntime,
                                    PlannerGuard, RunState, NodeResult, AgentEvent, PersistenceHooks,
                                    Workflow, WorkflowNode, digest)
from lumavest.agent_runtime.agent_store_adapter import AgentStoreAdapter
from pathlib import Path

class EvalTests(unittest.TestCase):
    def test_eval_suite_reports_pass_rate(self):
        case = TrajectoryCase("finish", expected_status="completed")
        def factory(_case):
            planner = DynamicPlanner(lambda e: {"action": {"kind": "finish", "name": "finish"}}, PlannerGuard())
            return HybridRuntime(planner, {}, lambda a, s: NodeResult()), RunState()
        summary = run_eval_suite([case, case], factory)
        self.assertEqual((summary.total, summary.passed, summary.failed), (2, 2, 0))
        self.assertEqual(summary.pass_rate, 1.0)

    def test_eval_file_supplies_scripted_planner(self):
        path = Path(__file__).parent / "evals" / "agent_cases.json"
        seen = []
        def factory(case, planner):
            seen.append((case.name, planner({})["action"]))
            return HybridRuntime(DynamicPlanner(lambda e: {"action": {"kind": "finish", "name": "finish"}}, PlannerGuard()), {}, lambda a, s: NodeResult()), RunState()
        summary = run_eval_file(path, factory)
        self.assertEqual(summary.total, 8)
        self.assertTrue(any(name == "dynamic_research_evidence" and action["name"] == "research" for name, action in seen))
        self.assertTrue(any(name == "research_persona_pipeline" and action["name"] == "research" for name, action in seen))
    def test_runner_executes_runtime_and_evaluates_result(self):
        planner = DynamicPlanner(lambda e: {"action": {"kind": "finish", "name": "finish"}}, PlannerGuard())
        runtime = HybridRuntime(planner, {}, lambda a, s: NodeResult())
        report = run_trajectory_case(TrajectoryCase("finish", expected_status="completed"), runtime, RunState())
        self.assertTrue(report.passed)
    def test_loads_persisted_trajectory_cases(self):
        cases = load_trajectory_cases(Path(__file__).parent / "evals" / "agent_cases.json")
        self.assertIn("dynamic_research_evidence", {case.name for case in cases})
        self.assertTrue(next(case for case in cases if case.name == "dynamic_research_evidence").planner_actions)

    def test_scripted_planner_replays_actions(self):
        planner = ScriptedPlanner([{"kind": "finish", "name": "finish"}])
        self.assertEqual(planner({})["action"]["kind"], "finish")
    def test_evaluate_dynamic_research_trajectory(self):
        report = evaluate_trajectory(
            TrajectoryCase("research", must_visit=("evidence_gate", "validate_widgets"), must_not_visit=("commit",), max_tool_calls=2, expected_status="completed"),
            [{"event": "trace.span", "data": {"kind": "node", "node": "evidence_gate"}}, {"event": "trace.span", "data": {"kind": "node", "node": "validate_widgets"}}],
            status="completed",
        )
        self.assertTrue(report.passed)

    def test_evaluate_research_persona_pipeline_trajectory(self):
        nodes = (
            "casting", "fanout_analysts", "evidence_gate",
            "risk_roundtable", "synthesizer", "validate_widgets",
        )
        report = evaluate_trajectory(
            TrajectoryCase(
                "research_persona_pipeline",
                must_visit=nodes,
                must_not_visit=("commit",),
                expected_status="completed",
                planner_actions=({"kind": "workflow", "name": "research"},),
            ),
            [
                {"event": "planner.action", "data": {"kind": "workflow", "name": "research"}},
                *[{"event": "trace.span", "data": {"kind": "node", "node": node}} for node in nodes],
                {"event": "risk.verdict", "data": {"veto": False, "source": "rules"}},
                {"event": "run.verdict", "data": {"verdict": "HOLD", "source": "rules"}},
                {"event": "widget.emit", "data": {"widget": {"type": "VerdictCard"}}},
            ],
            status="completed",
        )
        self.assertTrue(report.passed)

    def test_eval_scores_planner_arguments_and_rejects_low_quality(self):
        report = evaluate_trajectory(
            TrajectoryCase(
                "planner-quality",
                planner_actions=({"kind": "tool", "name": "quote", "args": {"symbol": "AAPL"}},),
                min_planner_score=1.0,
            ),
            [{"event": "planner.action", "data": {
                "kind": "tool", "name": "quote", "args": {"symbol": "MSFT"},
            }}],
            status="running",
        )
        self.assertFalse(report.passed)
        self.assertEqual(report.planner_score, 0.0)
        self.assertIn("planner score", " ".join(report.failures))

    def test_eval_reports_workflow_bypass(self):
        report = evaluate_trajectory(TrajectoryCase("ingest", must_visit=("approval_required",), must_not_visit=("commit",)), [], status="completed")
        self.assertFalse(report.passed)
        self.assertIn("missing required node: approval_required", report.failures)

    def test_eval_consumes_production_trace_and_action_contract(self):
        report = evaluate_trajectory(
            TrajectoryCase("trace", planner_actions=({"kind": "tool", "name": "market.quote"},)),
            [
                {"event": "planner.action", "data": {"kind": "tool", "name": "market.quote"}},
                {"event": "tool.call", "data": {"tool": "market.quote", "argsDigest": "sha256:x"}},
                {"event": "tool.result", "data": {"ok": True}},
            ],
            status="completed",
            trace=[
                {"trace_id": "t", "span_id": "root", "parent_span_id": None, "duration_ms": 3},
                {"trace_id": "t", "span_id": "planner", "parent_span_id": "root", "duration_ms": 1},
            ],
            checkpoint={"graph_version": "1"},
        )
        self.assertTrue(report.passed, report.failures)

    def test_eval_consumes_execution_replay_contract(self):
        report = evaluate_trajectory(
            TrajectoryCase("replay", planner_actions=({"kind": "tool", "name": "market.quote"},)),
            [
                {"event": "run.start", "data": {}},
                {"event": "planner.action", "data": {"kind": "tool", "name": "market.quote"}},
                {"event": "tool.call", "data": {"tool": "market.quote", "argsDigest": "sha256:x"}},
                {"event": "tool.result", "data": {"tool": "market.quote", "ok": True}},
                {"event": "run.completed", "data": {"status": "completed"}},
            ],
            status="completed",
            checkpoint={"graph_version": "1"},
        )
        self.assertTrue(report.passed, report.failures)

    def test_eval_consumes_persisted_production_run(self):
        class Store:
            @staticmethod
            def replay(_run_id):
                return [
                    {"event": "run.start", "data": {}},
                    {"event": "planner.action", "data": {"kind": "finish", "name": "finish"}},
                    {"event": "run.completed", "data": {"status": "done"}},
                    {"event": "trace.span", "data": {
                        "traceId": "trace", "spanId": "root", "parentSpanId": "",
                        "kind": "run", "name": "agent.run", "durationMs": 1,
                    }},
                ]

            @staticmethod
            def load_checkpoint(_run_id):
                return {"graph_version": "1", "last_transition": {"transitionId": "t1"}}, "done"

        report = evaluate_production_run(
            TrajectoryCase("production", planner_actions=({"kind": "finish", "name": "finish"},),
                           expected_status="completed", expected_trace_kinds=("run",)),
            "run-1", store_module=Store,
        )
        self.assertTrue(report.passed, report.failures)

    def test_eval_validates_retry_timeout_cancel_and_resume_sequence(self):
        events = [
            {"event": "run.start", "data": {}},
            {"event": "workflow.node.started", "data": {"node": "quote"}},
            {"event": "execution.timed_out", "data": {"status": "timed_out"}},
            {"event": "workflow.node.retrying", "data": {"node": "quote"}},
            {"event": "execution.submitted", "data": {"status": "running"}},
            {"event": "execution.cancelled", "data": {"status": "cancelled"}},
            {"event": "run.cancelled", "data": {"status": "cancelled"}},
        ]
        report = evaluate_trajectory(
            TrajectoryCase(
                "lifecycle", expected_status="cancelled",
                expected_event_sequence=("execution.timed_out", "workflow.node.retrying",
                                         "execution.cancelled", "run.cancelled"),
                expected_execution_statuses=("timed_out", "running", "cancelled"),
                expected_retry_nodes=("quote",),
            ), events, status="cancelled",
        )
        self.assertTrue(report.passed, report.failures)

    def test_eval_validates_approval_recovery_and_checkpoint_state(self):
        events = [
            {"event": "run.start", "data": {}},
            {"event": "approval.request", "data": {
                "approvalId": "approval:r:a1", "actionId": "a1", "tool": "portfolio.write",
            }},
            {"event": "approval.granted", "data": {
                "approvalId": "approval:r:a1", "actionId": "a1", "tool": "portfolio.write",
            }},
            {"event": "action.resumed", "data": {"actionId": "a1", "tool": "portfolio.write"}},
            {"event": "tool.call", "data": {"tool": "portfolio.write", "argsDigest": "sha256:x"}},
            {"event": "tool.result", "data": {"tool": "portfolio.write", "ok": True}},
            {"event": "run.completed", "data": {"status": "completed"}},
        ]
        report = evaluate_trajectory(
            TrajectoryCase(
                "approval-recovery", expected_status="completed",
                expected_approval_events=("requested", "approved"),
                expected_approval={"approvalId": "approval:r:a1", "actionId": "a1"},
                require_resume_event=True,
                expected_event_sequence=("approval.request", "approval.granted", "action.resumed",
                                         "tool.call", "tool.result"),
            ), events, status="completed",
            checkpoint={"graph_version": "1", "status": "completed"},
        )
        self.assertTrue(report.passed, report.failures)

    def test_eval_validates_node_recovery_decisions(self):
        report = evaluate_trajectory(
            TrajectoryCase(
                "node-recovery", expected_status="completed",
                expected_recovery_decisions=("allow_retry",),
            ),
            [
                {"event": "node.execution_resolved", "data": {
                    "node": "persist", "taskId": "lost-1", "decision": "allow_retry",
                }},
                {"event": "execution.recovery_applied", "data": {
                    "node": "persist", "taskId": "lost-1", "decision": "allow_retry",
                }},
            ],
            status="completed",
        )
        self.assertTrue(report.passed, report.failures)

    def test_production_checkpoint_resume_evaluates_one_complete_trajectory(self):
        class Store:
            checkpoints = {}
            events = []

            @classmethod
            def checkpoint(cls, run_id, payload, status):
                cls.checkpoints[run_id] = (payload, status)

            @classmethod
            def event(cls, run_id, name, payload):
                cls.events.append({"runId": run_id, "event": name, "data": payload})
                return len(cls.events)

            @classmethod
            def replay(cls, run_id):
                return [item for item in cls.events if item["runId"] == run_id]

            @classmethod
            def load_checkpoint(cls, run_id):
                return cls.checkpoints[run_id]

        run_id = "production-resume"
        adapter = AgentStoreAdapter(run_id, graph_version="v2", store_module=Store)
        decisions = iter([
            {"action": {"kind": "tool", "name": "portfolio.write", "args": {"symbol": "AAPL"}}},
            {"action": {"kind": "finish", "name": "finish"}},
        ])
        tool_calls = []

        def execute_tool(action, _state):
            tool_calls.append(action.name)
            action_id = digest({"kind": action.kind, "name": action.name, "args": action.args})
            return NodeResult(events=[
                AgentEvent("tool.call", {"tool": action.name, "actionId": action_id, "argsDigest": "sha256:x"}),
                AgentEvent("tool.result", {"tool": action.name, "actionId": action_id, "ok": True}),
            ])

        planner = DynamicPlanner(lambda _envelope: next(decisions), PlannerGuard(tools={"portfolio.write"}))
        runtime = HybridRuntime(
            planner, {}, execute_tool,
            checkpoint=adapter.checkpoint,
            persistence=PersistenceHooks(save_event=adapter.event),
            graph_version="v2",
        )
        state = RunState(values={"run_id": run_id})

        def request_approval(_action, _state):
            return NodeResult(status="awaiting_confirmation", events=[AgentEvent("approval.request", {
                "approvalId": "approval:production-resume:a1",
                "actionId": digest({"kind": "tool", "name": "portfolio.write", "args": {"symbol": "AAPL"}}),
                "tool": "portfolio.write",
            })])

        runtime.execute_tool = request_approval
        runtime.run_until_pause(state)
        self.assertEqual(state.status, "awaiting_confirmation")
        _, restored = adapter.load()
        restored.values["approved_action"] = {
            "kind": "tool", "name": "portfolio.write", "args": {"symbol": "AAPL"},
            "actionId": digest({"kind": "tool", "name": "portfolio.write", "args": {"symbol": "AAPL"}}),
        }
        restored.values["approval_request"] = {
            "approvalId": "approval:production-resume:a1",
            "actionId": restored.values["approved_action"]["actionId"],
            "tool": "portfolio.write",
        }
        adapter.event(restored, AgentEvent("approval.granted", {
            "approvalId": "approval:production-resume:a1",
            "actionId": restored.values["approved_action"]["actionId"],
            "tool": "portfolio.write",
        }))
        runtime.execute_tool = execute_tool
        runtime.resume(restored)

        report = evaluate_production_run(
            TrajectoryCase(
                "production-resume", expected_status="completed",
                planner_actions=(
                    {"kind": "tool", "name": "portfolio.write", "args": {"symbol": "AAPL"}},
                    {"kind": "tool", "name": "portfolio.write", "args": {"symbol": "AAPL"}},
                    {"kind": "finish", "name": "finish", "args": {}},
                ),
                expected_approval_events=("requested", "approved"),
                expected_approval={"approvalId": "approval:production-resume:a1"},
                require_resume_event=True,
                expected_event_sequence=("approval.request", "approval.granted", "action.resumed", "tool.call",
                                         "tool.result", "run.completed"),
                expected_checkpoint_status="done",
            ),
            run_id,
            store_module=Store,
        )
        self.assertTrue(report.passed, report.failures)
        self.assertEqual(tool_calls, ["portfolio.write"])

    def test_eval_validates_complete_action_approval_and_checkpoint_contract(self):
        events = [
            {"event": "run.start", "data": {}},
            {"event": "planner.action", "data": {"kind": "tool", "name": "quote"}},
            {"event": "tool.call", "data": {"tool": "quote", "argsDigest": "sha256:args"}},
            {"event": "tool.result", "data": {"tool": "quote", "ok": True}},
            {"event": "workflow.node.completed", "data": {
                "node": "persist", "transitionId": "transition-1",
            }},
            {"event": "run.completed", "data": {"status": "completed"}},
        ]
        report = evaluate_trajectory(
            TrajectoryCase(
                "complete", planner_actions=({"kind": "tool", "name": "quote"},),
                expected_tool_calls=({"tool": "quote", "argsDigest": "sha256:args"},),
                expected_tool_results=({"tool": "quote", "ok": True},),
                expected_trace_kinds=("run", "planner"),
                required_checkpoint_fields=("last_transition",),
                expected_status="completed",
            ), events, status="completed",
            trace=[
                {"trace_id": "t", "span_id": "root", "parent_span_id": None, "kind": "run", "duration_ms": 2},
                {"trace_id": "t", "span_id": "planner", "parent_span_id": "root", "kind": "planner", "duration_ms": 1},
            ],
            checkpoint={"graph_version": "1", "last_transition": {"transitionId": "transition-1"}},
        )
        self.assertTrue(report.passed, report.failures)

if __name__ == "__main__": unittest.main()
