import unittest
from unittest.mock import Mock, patch

from lumavest.agent_runtime import Action, RegistryToolExecutor, RunState
from lumavest.extensions.mcp.manager import MCPManager
from lumavest.extensions.mcp.client import MCPError
from lumavest.tools import ToolRegistry, ToolSpec


class MCPRecoveryTests(unittest.TestCase):
    def test_restarts_once_for_recoverable_call_failure(self):
        manager = MCPManager(object())
        spec = ToolSpec("mcp:demo.quote", "mcp", "quote", "quote", server_id="demo")
        first = Mock()
        first.call_tool.side_effect = MCPError("pipe_closed", "closed")
        second = Mock()
        second.call_tool.return_value = {"price": 100}
        with patch.object(manager, "_ensure", side_effect=[first, second]), \
             patch.object(manager, "_note_failure") as note, \
             patch.object(manager, "manifest_of", return_value=None):
            result = manager._handler("demo", spec)({}, None)
        self.assertEqual(result["data"], {"price": 100})
        self.assertEqual(first.call_tool.call_count, 1)
        self.assertEqual(second.call_tool.call_count, 1)
        note.assert_called_once()

    def test_non_recoverable_rpc_error_is_not_retried(self):
        manager = MCPManager(object())
        spec = ToolSpec("mcp:demo.quote", "mcp", "quote", "quote", server_id="demo")
        session = Mock()
        session.call_tool.side_effect = MCPError("invalid_params", "bad args")
        with patch.object(manager, "_ensure", return_value=session), \
             patch.object(manager, "_note_failure"):
            with self.assertRaises(MCPError):
                manager._handler("demo", spec)({}, None)
        self.assertEqual(session.call_tool.call_count, 1)


if __name__ == "__main__":
    unittest.main()
