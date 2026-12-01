import unittest
from unittest.mock import patch

from lumavest.agent_runtime import analyze_research
from lumavest.agent_runtime.research_service import resolve_cast_agents


class ResearchServiceTests(unittest.TestCase):
    def test_default_research_service_returns_rule_verdict(self):
        with patch(
            "lumavest.agent_runtime.research_context.store.latest_holdings",
            return_value=[],
        ):
            result = analyze_research({"query": "分析组合", "market": "us"})
        self.assertIn("verdict", result)
        self.assertFalse(result["llm"])
        self.assertEqual(result["market"], "us")
        self.assertGreaterEqual(len(result["reports"]), 2)
        self.assertTrue(any(report["agent"] == "evidence" for report in result["reports"]))

    def test_resolve_cast_keeps_evidence(self):
        agents = resolve_cast_agents({"selected_agents": ["value", "risk"]})
        self.assertEqual(agents, ["value", "risk", "evidence"])


if __name__ == "__main__":
    unittest.main()
