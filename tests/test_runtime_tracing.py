import unittest
from lumavest.agent_runtime import (DynamicPlanner, HybridRuntime, PlannerGuard, RunState,
                                    NodeResult, TraceRecorder, RegistryToolExecutor)
from lumavest.tools import ToolRegistry, ToolSpec

class RuntimeTracingTests(unittest.TestCase):
    def test_hybrid_runtime_traces_planner_and_node(self):
        tracer = TraceRecorder()
        planner = DynamicPlanner(lambda e: {"action": {"kind": "workflow", "name": "research"}}, PlannerGuard(workflows={"research"}))
        from lumavest.agent_runtime import Workflow, WorkflowNode
        workflow = Workflow("research", "node", terminal_nodes={"node"})
        workflow.add_node(WorkflowNode("node", lambda state: NodeResult()))
        runtime = HybridRuntime(planner, {"research": workflow}, lambda a, s: NodeResult(), tracer=tracer)
        runtime.run_until_pause(RunState())
        self.assertEqual([s.kind for s in tracer.spans], ["planner", "node", "run"])
        root = tracer.spans[-1]
        self.assertIsNone(root.parent_span_id)
        self.assertEqual(tracer.spans[0].parent_span_id, root.span_id)
        self.assertEqual(tracer.spans[1].parent_span_id, root.span_id)

    def test_dynamic_tool_span_is_child_of_planner(self):
        tracer = TraceRecorder()
        planner = DynamicPlanner(lambda e: {"action": {"kind": "tool", "name": "quote"}}, PlannerGuard(tools={"quote"}))
        registry = ToolRegistry()
        registry.register(ToolSpec("quote", "builtin", "quote", "quote"), lambda _a, _c: {"ok": True})
        runtime = HybridRuntime(planner, {}, RegistryToolExecutor(registry, tracer=tracer), tracer=tracer)
        runtime.run_until_pause(RunState(), tools={"quote"})
        tool_span = next(span for span in tracer.spans if span.kind == "tool")
        first_planner = next(span for span in tracer.spans if span.kind == "planner")
        self.assertEqual(tool_span.parent_span_id, first_planner.span_id)

    def test_approval_request_is_a_persisted_child_span(self):
        tracer = TraceRecorder()
        planner = DynamicPlanner(
            lambda e: {"action": {"kind": "tool", "name": "write"}},
            PlannerGuard(tools={"write"}),
        )
        registry = ToolRegistry()
        registry.register(ToolSpec("write", "builtin", "write", "write", permission="write"),
                          lambda _a, _c: {"ok": True})
        runtime = HybridRuntime(
            planner, {}, RegistryToolExecutor(registry, tracer=tracer), tracer=tracer,
            runtime_metadata={"model": {"version": "m1"}},
        )
        runtime.run_until_pause(RunState(), tools={"write"})
        approval_span = next(span for span in tracer.spans if span.kind == "approval")
        planner_span = next(span for span in tracer.spans if span.kind == "planner")
        self.assertEqual(approval_span.parent_span_id, planner_span.span_id)
        self.assertEqual(approval_span.status, "paused")
        self.assertEqual(approval_span.metadata["model"]["version"], "m1")

    def test_mcp_and_network_policy_spans_are_nested_under_tool(self):
        tracer = TraceRecorder()
        planner = DynamicPlanner(lambda e: {"action": {"kind": "tool", "name": "mcp:feed.quote"}},
                                  PlannerGuard(tools={"mcp:feed.quote"}))
        registry = ToolRegistry()
        registry.register(ToolSpec("mcp:feed.quote", "mcp", "quote", "quote",
                                   server_id="feed", version="v2"),
                          lambda _a, _c: {"ok": True, "data": {"price": 1}})
        runtime = HybridRuntime(planner, {}, RegistryToolExecutor(registry, tracer=tracer), tracer=tracer)
        runtime.run_until_pause(RunState(), tools={"mcp:feed.quote"})
        tool = next(span for span in tracer.spans if span.kind == "tool")
        mcp = next(span for span in tracer.spans if span.kind == "mcp")
        network = next(span for span in tracer.spans if span.kind == "network_policy")
        self.assertEqual(mcp.parent_span_id, tool.span_id)
        self.assertEqual(network.parent_span_id, mcp.span_id)
        self.assertEqual(network.metadata["decision"], "allow")

    def test_trace_context_continues_across_new_worker(self):
        first_tracer = TraceRecorder(trace_id="trace-original")
        first = HybridRuntime(
            DynamicPlanner(lambda e: {"action": {"kind": "finish"}}, PlannerGuard()),
            {}, lambda _a, _s: NodeResult(), tracer=first_tracer,
        )
        first_state = RunState()
        first.run_until_pause(first_state)
        context = dict(first_state.values["trace_context"])

        second_tracer = TraceRecorder(trace_id="worker-default")
        second = HybridRuntime(
            DynamicPlanner(lambda e: {"action": {"kind": "finish"}}, PlannerGuard()),
            {}, lambda _a, _s: NodeResult(), tracer=second_tracer,
        )
        resumed_state = RunState(values={"trace_context": context})
        second.run_until_pause(resumed_state)
        continuation = second_tracer.spans[-1]
        self.assertEqual(continuation.trace_id, "trace-original")
        self.assertEqual(continuation.parent_span_id, context["rootSpanId"])

if __name__ == "__main__": unittest.main()
