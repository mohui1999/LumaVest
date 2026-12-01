"""Tool timeout fencing: cooperative vs process, unknown-outcome for writes."""

from __future__ import annotations

import time
import unittest

from lumavest.agent_runtime import Action, RegistryToolExecutor, RunState
from lumavest.tools import ToolContext, ToolRegistry, ToolSpec, resolved_timeout_mode


class ToolTimeoutTests(unittest.TestCase):
    def test_mcp_tools_advertise_process_timeout_mode(self):
        spec = ToolSpec("mcp:feed.quote", "mcp", "quote", "quote", timeout_mode="process")
        self.assertEqual(resolved_timeout_mode(spec), "process")
        self.assertEqual(resolved_timeout_mode(
            ToolSpec("builtin:local.sql", "builtin", "sql", "sql")
        ), "cooperative")

    def test_cooperative_read_timeout_is_clean_failure(self):
        registry = ToolRegistry()

        def hang(_args, _ctx):
            time.sleep(2)
            return {"ok": True}

        registry.register(
            ToolSpec("test.slow", "builtin", "slow", "slow", timeout_sec=1,
                     timeout_mode="cooperative"),
            hang,
        )
        started = time.monotonic()
        result = registry.invoke_by_id(
            "test.slow", {}, ctx=ToolContext(audit=False, allow={"test.slow"}),
        )
        self.assertLess(time.monotonic() - started, 1.5)
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "timeout")
        self.assertEqual(result["timeoutMode"], "cooperative")
        self.assertTrue(result["safeToRetry"])

    def test_cooperative_write_timeout_is_unknown_outcome(self):
        registry = ToolRegistry()

        def hang(_args, _ctx):
            time.sleep(2)
            return {"written": True}

        registry.register(
            ToolSpec(
                "test.write", "builtin", "write", "write", permission="write",
                requires_confirm=True, timeout_sec=1, timeout_mode="cooperative",
            ),
            hang,
        )
        started = time.monotonic()
        result = registry.invoke_by_id(
            "test.write", {},
            ctx=ToolContext(
                max_permission="write", confirmed={"test.write"},
                allow={"test.write"}, audit=False,
            ),
        )
        self.assertLess(time.monotonic() - started, 1.5)
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "tool_execution_unknown")
        self.assertEqual(result["outcome"], "unknown")
        self.assertFalse(result["safeToRetry"])
        self.assertEqual(result["timeoutMode"], "cooperative")

    def test_adapter_preserves_unknown_outcome_without_auto_retry(self):
        registry = ToolRegistry()

        def hang(_args, _ctx):
            time.sleep(2)
            return {"written": True}

        registry.register(
            ToolSpec(
                "portfolio.write", "builtin", "write", "write", permission="write",
                requires_confirm=True, timeout_sec=1, timeout_mode="cooperative",
            ),
            hang,
        )
        calls = []

        def claim(_run_id, key, call_id, tool, permission):
            calls.append(("claim", key))
            return {"status": "claimed", "claimToken": "tok"}

        def complete(*_args):
            calls.append(("complete",))
            return 1

        result = RegistryToolExecutor(registry, max_permission="write")(
            Action("tool", "portfolio.write", {"value": 1}),
            RunState(values={
                "run_id": "run-1",
                "approved_tools": ["portfolio.write"],
                "allowed_tools": {"portfolio.write"},
                "claim_tool_execution": claim,
                "complete_tool_execution": complete,
            }),
        )
        self.assertEqual(result.status, "awaiting_confirmation")
        self.assertEqual(result.state_patch["last_tool_result"]["error"], "tool_execution_unknown")
        self.assertEqual(calls, [("claim", result.state_patch["tool_execution_recovery"]["idempotencyKey"])])
        approval = [event for event in result.events if event.event == "approval.request"][-1]
        self.assertEqual(approval.payload["kind"], "tool_execution_unknown")
        self.assertFalse(approval.payload["safeToRetry"])


if __name__ == "__main__":
    unittest.main()
