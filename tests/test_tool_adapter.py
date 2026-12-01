import unittest
from lumavest.agent_runtime import Action, RegistryToolExecutor, RunState, TraceRecorder
from lumavest.tools import ToolRegistry, ToolSpec

class ToolAdapterTests(unittest.TestCase):
    def test_executor_uses_registry_permission_and_result_contract(self):
        registry = ToolRegistry()
        registry.register(ToolSpec("test.read", "builtin", "test", "test"), lambda args, ctx: {"value": 1})
        result = RegistryToolExecutor(registry)(Action("tool", "test.read"), RunState(values={"run_id": "r1"}))
        self.assertEqual(result.state_patch["last_tool_result"]["ok"], True)

    def test_executor_records_tool_span(self):
        registry = ToolRegistry()
        registry.register(ToolSpec("market.quote", "mcp", "quote", "quote", server_id="feed"), lambda args, ctx: {"price": 1})
        tracer = TraceRecorder()
        RegistryToolExecutor(registry, tracer=tracer)(Action("tool", "market.quote"), RunState())
        self.assertEqual(tracer.spans[0].kind, "tool")
        self.assertEqual(tracer.spans[0].metadata["serverId"], "feed")

    def test_shadow_denies_write_tool(self):
        registry = ToolRegistry()
        registry.register(ToolSpec("portfolio.write", "builtin", "write", "write", permission="write"), lambda a, c: {"written": True})
        result = RegistryToolExecutor(registry)(Action("tool", "portfolio.write"), RunState(values={"dry_run": True}))
        self.assertEqual(result.state_patch["last_tool_result"]["error"], "dry_run_denied")

    def test_permission_denial_is_a_tool_error_not_success(self):
        registry = ToolRegistry()
        registry.register(ToolSpec("network.read", "builtin", "read", "read", permission="network"),
                         lambda a, c: {"value": 1})
        result = RegistryToolExecutor(registry, max_permission="read")(
            Action("tool", "network.read"), RunState()
        )
        self.assertEqual(result.status, "tool_error")
        self.assertFalse(result.state_patch["last_tool_result"]["ok"])

    def test_approval_request_is_bound_to_action_and_args(self):
        registry = ToolRegistry()
        registry.register(ToolSpec("portfolio.write", "builtin", "write", "write", permission="write"),
                         lambda a, c: {"written": True})
        result = RegistryToolExecutor(registry, max_permission="write")(
            Action("tool", "portfolio.write", {"value": 1}), RunState()
        )
        request = result.state_patch["approval_request"]
        self.assertEqual(request["tool"], "portfolio.write")
        self.assertTrue(request["actionId"].startswith("sha256:"))
        self.assertTrue(request["argsDigest"].startswith("sha256:"))
        self.assertEqual(request["permissionContext"]["requested"], "write")
        self.assertEqual(request["permissionContext"]["effectiveCeiling"], "write")
        self.assertTrue(request["permissionContext"]["approvalRequired"])
        self.assertEqual(request["policyDecision"]["policy"], "approval")
        self.assertTrue(request["policyDecision"]["requires_approval"])
        self.assertGreater(request["expiresAt"], request["requestedAt"])

    def test_permission_denial_includes_replayable_policy_decision(self):
        registry = ToolRegistry(max_permission="read")
        registry.register(
            ToolSpec("network.read", "builtin", "network", "network", permission="network"),
            lambda _args, _ctx: {"ok": True},
        )
        result = RegistryToolExecutor(registry, max_permission="read")(
            Action("tool", "network.read"), RunState(),
        )
        payload = result.events[-1].payload
        self.assertEqual(payload["error"]["error"], "permission_denied")
        self.assertFalse(payload["policyDecision"]["allowed"])
        self.assertEqual(payload["policyDecision"]["policy"], "approval")

    def test_successful_tool_call_is_replayed_from_durable_state(self):
        calls = []

        def quote(_args, _ctx):
            calls.append(1)
            return {"price": 123}

        registry = ToolRegistry()
        registry.register(ToolSpec("test.quote", "builtin", "quote", "quote"), quote)
        executor = RegistryToolExecutor(registry)
        state = RunState(values={"run_id": "run-1", "allowed_tools": {"test.quote"}})
        action = Action("tool", "test.quote", {"symbol": "AAPL"})
        first = executor(action, state)
        state.patch(first.state_patch)
        second = executor(action, state)
        self.assertEqual(calls, [1])
        self.assertTrue(second.events[-1].payload["replayed"])
        self.assertEqual(second.state_patch["last_tool_result"]["data"]["price"], 123)

    def test_persisted_tool_claim_replays_success_without_invoking_tool(self):
        calls = []

        def quote(_args, _ctx):
            calls.append(1)
            return {"price": 123}

        registry = ToolRegistry()
        registry.register(ToolSpec("test.quote", "builtin", "quote", "quote"), quote)
        records = {}

        def claim(_run_id, key, call_id, tool, permission):
            if key in records:
                return {"status": "succeeded", "result": records[key]}
            records[key] = {"ok": True, "data": {"price": 123}}
            return {"status": "claimed", "claimToken": "token-1"}

        def complete(_run_id, key, _token, result):
            records[key] = result
            return 1

        executor = RegistryToolExecutor(registry)
        state = RunState(values={
            "run_id": "run-1", "allowed_tools": {"test.quote"},
            "claim_tool_execution": claim, "complete_tool_execution": complete,
        })
        action = Action("tool", "test.quote", {"symbol": "AAPL"})
        executor(action, state)
        replay = executor(action, state)
        self.assertEqual(calls, [1])
        self.assertTrue(replay.events[-1].payload["replayed"])

if __name__ == "__main__": unittest.main()
