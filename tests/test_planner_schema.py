import unittest

from lumavest.agent_runtime import plan_from_intent
from lumavest.orchestrator.route import _ROUTE_PROMPT


class PlannerSchemaTests(unittest.TestCase):
    def test_intent_route_prompt_lists_capabilities_and_index_rule(self):
        self.assertIn("analyze|query|ingest|clarify|chat", _ROUTE_PROMPT)
        self.assertIn("000001.SS", _ROUTE_PROMPT)
        self.assertIn("399001.SZ", _ROUTE_PROMPT)

    def test_intent_plan_binds_quote_without_planner_llm(self):
        plan = plan_from_intent(
            {"capability": "query", "symbols": ["AAPL"]},
            query="查 AAPL",
        )
        self.assertEqual(plan["action"]["name"], "builtin:market.quote")
        self.assertEqual(plan["action"]["args"]["symbols"], ["AAPL"])


if __name__ == "__main__":
    unittest.main()
