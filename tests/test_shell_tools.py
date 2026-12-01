import unittest

from lumavest.tools import ToolContext, default_registry


class ShellToolTests(unittest.TestCase):
    def setUp(self):
        self.registry = default_registry(max_permission="write")

    def _ctx(self, tool_id):
        return ToolContext(max_permission="write", confirmed={tool_id}, allow={tool_id}, audit=False)

    def test_shell_requires_explicit_approval(self):
        visible = {spec.id for spec in self.registry.collect(max_permission="network")}
        self.assertIn("builtin:shell.run", visible)
        result = self.registry.invoke_by_id(
            "builtin:shell.run", {"command": "echo blocked"},
            ctx=ToolContext(max_permission="write", allow={"builtin:shell.run"}, audit=False),
        )
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "need_confirm")

    def test_shell_executes_in_workspace_and_returns_platform(self):
        result = self.registry.invoke_by_id(
            "builtin:shell.run", {"command": "echo lumavest"},
            ctx=self._ctx("builtin:shell.run"),
        )
        self.assertTrue(result["ok"], result)
        self.assertIn("lumavest", result["data"]["output"])
        self.assertIn(result["data"]["platform"], {"posix", "windows"})

    def test_python_analysis_runs_isolated_code(self):
        result = self.registry.invoke_by_id(
            "builtin:analysis.python", {"code": "print(sum([1, 2, 3]))"},
            ctx=self._ctx("builtin:analysis.python"),
        )
        self.assertTrue(result["ok"], result)
        self.assertIn("6", result["data"]["output"])

    def test_execution_cwd_cannot_escape_workspace(self):
        result = self.registry.invoke_by_id(
            "builtin:analysis.python", {"code": "print(1)", "cwd": ".."},
            ctx=self._ctx("builtin:analysis.python"),
        )
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "cwd_rejected")

    def test_python_analysis_timeout_is_structured(self):
        result = self.registry.invoke_by_id(
            "builtin:analysis.python",
            {"code": "import time; time.sleep(2)", "timeoutSec": 1},
            ctx=self._ctx("builtin:analysis.python"),
        )
        self.assertFalse(result["ok"])
        # Write tools surface unknown-outcome on timeout so callers never auto-retry.
        self.assertEqual(result["error"], "tool_execution_unknown")
        self.assertEqual(result["timeoutMode"], "process")
        self.assertFalse(result["safeToRetry"])


if __name__ == "__main__":
    unittest.main()
