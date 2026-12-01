import unittest
from unittest.mock import MagicMock, patch

from lumavest.agent_runtime.llm_persona import fanout_llm_reports, gateway_usable, run_llm_persona
from lumavest.agent_runtime.research_service import analyze_research


def _metrics() -> dict:
    return {
        "totalMarketValue": 1000,
        "totalPnl": 50,
        "positions": 1,
        "top1Pct": 100.0,
        "top3Pct": 100.0,
        "winners": 1,
        "losers": 0,
        "rows": [{
            "symbol": "AAPL", "name": "Apple", "brokerName": "", "qty": 1,
            "avgCost": 100, "currentPrice": 150, "marketValue": 1000,
            "pnl": 50, "pnlPct": 50, "weightPct": 100.0,
        }],
    }


class LlmPersonaTests(unittest.TestCase):
    def test_gateway_usable_requires_budget(self):
        gw = MagicMock()
        gw.chat_json = MagicMock(return_value={})
        gw.budget_ok = MagicMock(return_value=False)
        self.assertFalse(gateway_usable(gw))
        gw.budget_ok.return_value = True
        self.assertTrue(gateway_usable(gw))

    def test_run_llm_persona_returns_normalized_report(self):
        gw = MagicMock()
        gw.budget_ok.return_value = True
        gw.chat_json.return_value = {
            "stance": "ADD",
            "confidence": 70,
            "summary": "看好",
            "points": [{"text": "浮盈", "evidence": "totalPnl=50"}],
            "risks": ["回撤"],
        }
        report = run_llm_persona(
            gw, "value",
            query="分析组合",
            metrics=_metrics(),
            market="us",
            lang="zh-CN",
        )
        self.assertIsNotNone(report)
        assert report is not None
        self.assertEqual(report["source"], "llm")
        self.assertEqual(report["stance"], "ADD")
        self.assertEqual(report["agent"], "value")

    def test_evidence_never_calls_llm(self):
        gw = MagicMock()
        gw.budget_ok.return_value = True
        self.assertIsNone(run_llm_persona(
            gw, "evidence",
            query="x", metrics=_metrics(), market="us", lang="zh-CN",
        ))
        gw.chat_json.assert_not_called()

    def test_fanout_partial_on_mixed_success(self):
        gw = MagicMock()
        gw.budget_ok.return_value = True

        def _chat(messages, deep=False):
            content = messages[0]["content"]
            if "价值守夜人" in content or "value" in content.lower():
                return {
                    "stance": "HOLD", "confidence": 60, "summary": "ok",
                    "points": [{"text": "a", "evidence": "e"}], "risks": [],
                }
            raise RuntimeError("boom")

        gw.chat_json.side_effect = _chat
        reports, flag = fanout_llm_reports(
            gw,
            ["value", "risk", "evidence"],
            _metrics(),
            query="分析",
            intent="POSITION_REVIEW",
            market="us",
            max_workers=2,
        )
        self.assertEqual(len(reports), 3)
        by_agent = {r["agent"]: r for r in reports}
        self.assertEqual(by_agent["value"]["source"], "llm")
        self.assertEqual(by_agent["risk"]["source"], "rules")
        self.assertEqual(by_agent["evidence"]["source"], "rules")
        self.assertEqual(flag, "partial")

    def test_fanout_all_rules_when_over_budget(self):
        gw = MagicMock()
        gw.budget_ok.return_value = False
        reports, flag = fanout_llm_reports(
            gw, ["bull", "bear", "evidence"], _metrics(), query="x", market="us",
        )
        self.assertFalse(flag)
        self.assertTrue(all(r["source"] == "rules" for r in reports))
        gw.chat_json.assert_not_called()

    def test_analyze_research_uses_gateway_from_values(self):
        gw = MagicMock()
        gw.budget_ok.return_value = True
        gw.chat_json.return_value = {
            "stance": "TRIM",
            "confidence": 66,
            "summary": "降仓",
            "points": [{"text": "集中", "evidence": "top3Pct=100"}],
            "risks": ["回撤"],
        }
        with patch(
            "lumavest.agent_runtime.research_context.store.latest_holdings",
            return_value=[{
                "symbol": "AAPL", "short_name": "Apple", "broker_name": "",
                "quantity": 1, "avg_cost": 100, "current_price": 150,
                "market_value": 1000, "pnl": 50, "pnl_pct": 50,
            }],
        ):
            result = analyze_research({
                "query": "诊断今日持仓",
                "market": "us",
                "selected_agents": ["risk", "evidence"],
                "gateway": gw,
            })
        self.assertIn(result["llm"], (True, "partial"))
        risk = next(r for r in result["reports"] if r["agent"] == "risk")
        self.assertEqual(risk["source"], "llm")
        self.assertEqual(risk["stance"], "TRIM")


if __name__ == "__main__":
    unittest.main()
