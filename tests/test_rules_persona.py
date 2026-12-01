import unittest

from lumavest.agent_runtime.rules_persona import (
    fanout_rules_reports,
    persona_report,
    synthesize_rules_verdict,
)
from lumavest.agent_runtime.research_contracts import divergence_from_reports


def _metrics(*, concentrated: bool = False, pnl: float = 100.0) -> dict:
    top_weight = 40.0 if concentrated else 10.0
    rows = [
        {
            "symbol": "AAPL",
            "name": "Apple",
            "brokerName": "",
            "qty": 10,
            "avgCost": 100,
            "currentPrice": 120,
            "marketValue": 1200 if not concentrated else 4000,
            "pnl": pnl,
            "pnlPct": 20,
            "weightPct": top_weight,
        },
        {
            "symbol": "MSFT",
            "name": "Microsoft",
            "brokerName": "",
            "qty": 5,
            "avgCost": 200,
            "currentPrice": 210,
            "marketValue": 1050,
            "pnl": 50,
            "pnlPct": 5,
            "weightPct": 10.5 if concentrated else 8.0,
        },
        {
            "symbol": "GOOG",
            "name": "Google",
            "brokerName": "",
            "qty": 3,
            "avgCost": 100,
            "currentPrice": 90,
            "marketValue": 270,
            "pnl": -30,
            "pnlPct": -10,
            "weightPct": 8.0 if concentrated else 5.0,
        },
    ]
    if concentrated:
        rows[0]["weightPct"] = 55.0
        rows[1]["weightPct"] = 20.0
        rows[2]["weightPct"] = 10.0
        top3 = 85.0
        total_mv = 5320.0
    else:
        top3 = 23.0
        total_mv = 2520.0
    return {
        "totalMarketValue": total_mv,
        "totalPnl": pnl + 20,
        "positions": 3,
        "top1Pct": rows[0]["weightPct"],
        "top3Pct": top3,
        "winners": 2,
        "losers": 1,
        "rows": rows,
    }


class RulesPersonaTests(unittest.TestCase):
    def test_personas_are_differentiated(self):
        metrics = _metrics(concentrated=True, pnl=-50)
        bull = persona_report("bull", metrics)
        bear = persona_report("bear", metrics)
        risk = persona_report("risk", metrics)
        self.assertNotEqual(bull["stance"], bear["stance"])
        self.assertEqual(risk["stance"], "TRIM")
        self.assertEqual(bull["source"], "rules")
        self.assertTrue(bull["points"][0]["evidence"])

    def test_fanout_and_divergence_can_open_debate(self):
        metrics = _metrics(concentrated=True, pnl=-80)
        reports = fanout_rules_reports(
            ["technic", "macro", "risk", "bull", "bear", "evidence"],
            metrics,
            query="诊断今日持仓",
            intent="POSITION_REVIEW",
        )
        self.assertEqual(len(reports), 6)
        score = divergence_from_reports(reports)
        self.assertGreaterEqual(score, 25)
        verdict = synthesize_rules_verdict(reports, metrics)
        self.assertGreaterEqual(float(verdict["divergenceScore"]), 25)
        self.assertIn(verdict["verdict"], {"HOLD", "TRIM", "SELL", "WAIT", "ADD", "BUY"})


if __name__ == "__main__":
    unittest.main()
