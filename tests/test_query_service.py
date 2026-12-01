import unittest
from unittest.mock import Mock

from lumavest.agent_runtime import execute_query


class QueryServiceTests(unittest.TestCase):
    def test_query_uses_registry_and_returns_standard_event(self):
        registry = Mock()
        registry.invoke_by_id.side_effect = [
            {"ok": True, "data": [{"symbol": "AAPL", "price": 100}]}
        ]
        result = execute_query(registry, query="查 AAPL", symbols=["aapl"], run_id="run-1")
        registry.invoke_by_id.assert_called_once_with(
            "builtin:market.quote", {"symbols": ["AAPL"]}, ctx=unittest.mock.ANY)
        self.assertEqual(result.events[0].event, "query.result")
        self.assertIn("quotes", result.state_patch["query_results"])


if __name__ == "__main__":
    unittest.main()
