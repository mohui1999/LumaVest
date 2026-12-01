import unittest
from unittest.mock import MagicMock

from lumavest.agent_runtime.risk_service import run_risk_roundtable
from lumavest.agent_runtime.synthesize_service import sanitize_actions, synthesize_final


def _metrics(*, concentrated: bool = True) -> dict:
    weight = 55.0 if concentrated else 10.0
    return {
        "totalMarketValue": 1000,
        "totalPnl": -20,
        "positions": 1,
        "top1Pct": weight,
        "top3Pct": weight,
        "winners": 0,
        "losers": 1,
        "rows": [{
            "symbol": "AAPL", "name": "Apple", "qty": 1,
            "avgCost": 100, "currentPrice": 80, "marketValue": 1000,
            "pnl": -20, "pnlPct": -20, "weightPct": weight,
        }],
    }


class RiskSynthesizeTests(unittest.TestCase):
    def test_rules_roundtable_flags_concentration(self):
        views, aggregate = run_risk_roundtable(
            state_values={
                "analyst_results": {
                    "reports": [{"agent": "risk", "stance": "TRIM", "summary": "太集中"}],
                    "verdict": {"summary": "基线 TRIM", "verdict": "TRIM"},
                },
                "metrics": _metrics(concentrated=True),
            },
            metrics=_metrics(concentrated=True),
        )
        self.assertEqual(len(views), 3)
        self.assertEqual(aggregate["source"], "rules")
        self.assertGreaterEqual(aggregate["reduceCount"] + int(aggregate["veto"]), 1)

    def test_llm_roundtable_partial_fallback(self):
        gw = MagicMock()
        gw.budget_ok.return_value = True

        def _chat(messages, deep=False):
            content = messages[0]["content"]
            if "激进派" in content:
                return {"role": "aggressive", "stance": "APPROVE", "reason": "冲", "maxPositionPct": 30, "conditions": []}
            raise RuntimeError("down")

        gw.chat_json.side_effect = _chat
        views, aggregate = run_risk_roundtable(
            gateway=gw,
            state_values={"analyst_results": {"verdict": {"summary": "plan"}, "reports": []}},
            metrics=_metrics(concentrated=False),
        )
        self.assertEqual(aggregate["source"], "partial")
        self.assertEqual(views[0]["source"], "llm")
        self.assertEqual(views[1]["source"], "rules")

    def test_sanitize_actions_drops_unknown_symbol_and_fake_price(self):
        actions = sanitize_actions(
            [
                {"action": "TRIM", "symbol": "AAPL", "price": 80, "qty": 1, "reason": "ok"},
                {"action": "BUY", "symbol": "FAKE", "price": 1, "reason": "nope"},
                {"action": "ADD", "symbol": "AAPL", "price": 999999, "reason": "invented"},
            ],
            _metrics(),
        )
        self.assertEqual(len(actions), 2)
        self.assertEqual(actions[0]["price"], 80)
        self.assertIsNone(actions[1]["price"])

    def test_synthesize_final_rules_path_emits_verdict_card(self):
        final, widgets, source = synthesize_final(state_values={
            "query": "诊断持仓",
            "metrics": _metrics(),
            "divergence_score": 40,
            "risk_aggregate": {"veto": True, "reason": "单一过大", "stance": "VETO"},
            "analyst_results": {
                "metrics": _metrics(),
                "reports": [
                    {"agent": "bull", "stance": "ADD", "confidence": 50, "summary": "多", "points": [], "source": "rules"},
                    {"agent": "bear", "stance": "TRIM", "confidence": 60, "summary": "空", "points": [], "source": "rules"},
                ],
                "verdict": {"verdict": "HOLD", "summary": "观察", "confidence": 50, "divergenceScore": 40, "tally": {}, "actions": []},
            },
            "evidence_items": [{"label": "市值", "source": "sqlite:holdings"}],
        })
        self.assertEqual(source, "rules")
        self.assertEqual(final["veto"], "单一过大")
        self.assertIn(final["verdict"], {"TRIM", "HOLD", "SELL", "WAIT"})
        self.assertTrue(any(w.get("type") == "VerdictCard" for w in widgets))
        self.assertTrue(any(w.get("type") == "EvidenceList" for w in widgets))


if __name__ == "__main__":
    unittest.main()
