import unittest
from unittest.mock import Mock

from lumavest.agent_runtime import Action, RegistryToolExecutor, RunState


class ToolEventTests(unittest.TestCase):
    def test_executor_emits_standard_call_and_result_events(self):
        registry = Mock()
        registry.get.return_value = type("Spec", (), {"source": "builtin", "version": "1"})()
        registry.invoke_by_id.return_value = {"ok": True, "data": {"price": 100}}
        result = RegistryToolExecutor(registry)(
            Action("tool", "builtin:market.quote", {"symbols": ["AAPL"]}),
            RunState(values={"run_id": "run-1"}),
        )
        self.assertEqual([event.event for event in result.events], ["tool.call", "tool.result"])
        self.assertEqual(result.events[0].payload["tool"], "builtin:market.quote")
        self.assertTrue(result.events[1].payload["ok"])
        self.assertTrue(result.events[0].payload["callId"].startswith("call-"))
        self.assertEqual(result.events[0].payload["callId"], result.events[1].payload["callId"])
        self.assertEqual(result.events[0].payload["actionId"], result.events[1].payload["actionId"])
        self.assertEqual(result.events[1].payload["status"], "ok")
        self.assertEqual(result.events[1].payload["output"], {"price": 100})


if __name__ == "__main__":
    unittest.main()
