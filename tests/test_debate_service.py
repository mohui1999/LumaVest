import unittest
from unittest.mock import MagicMock

from lumavest.agent_runtime.debate_service import run_debate
from lumavest.agent_runtime import RuntimeDependencies, RunState, make_research_nodes


class DebateServiceTests(unittest.TestCase):
    def test_rules_fallback_single_round(self):
        rounds, events, score, source = run_debate(
            gateway=None,
            query="诊断持仓",
            reports=[
                {
                    "agent": "bull", "stance": "ADD", "summary": "浮盈支撑",
                    "points": [{"text": "浮盈", "evidence": "totalPnl=50"}],
                },
                {
                    "agent": "bear", "stance": "TRIM", "summary": "太集中",
                    "points": [{"text": "集中度", "evidence": "top3Pct=100"}],
                },
            ],
            baseline_divergence=40,
            max_rounds=3,
        )
        self.assertEqual(source, "rules")
        self.assertEqual(len(rounds), 1)
        self.assertEqual(len(events), 1)
        self.assertEqual(rounds[0]["bull"][0]["text"], "浮盈")
        self.assertEqual(rounds[0]["bear"][0]["text"], "集中度")
        self.assertEqual(score, 40)

    def test_llm_rounds_with_early_stop(self):
        gw = MagicMock()
        gw.budget_ok.return_value = True
        calls = {"n": 0}

        def _chat(messages, deep=False):
            calls["n"] += 1
            content = messages[0]["content"]
            if "研究主管" in content or "评判这场辩论" in content:
                return {
                    "stance": "HOLD",
                    "confidence": 55,
                    "divergenceScore": 20,
                    "tally": {"bull": 1, "bear": 1, "neutral": 0},
                    "settled": ["都承认集中度"],
                    "open": [],
                    "rationale": "分歧已收敛",
                }
            side = "BUY" if "正方" in content or "看多" in content else "SELL"
            return {
                "points": [{"text": f"论点{calls['n']}", "evidence": "totalPnl=50"}],
                "rebuttals": ["反驳对方"],
                "stance": side,
            }

        gw.chat_json.side_effect = _chat
        rounds, events, score, source = run_debate(
            gateway=gw,
            query="诊断持仓",
            reports=[
                {"agent": "bull", "stance": "ADD", "points": [], "summary": "多"},
                {"agent": "bear", "stance": "TRIM", "points": [], "summary": "空"},
            ],
            baseline_divergence=60,
            max_rounds=3,
        )
        self.assertEqual(source, "llm")
        self.assertEqual(len(rounds), 1)  # early stop at divergence 20
        self.assertEqual(score, 20)
        self.assertEqual(events[0]["hostNote"], "分歧已收敛")
        self.assertTrue(events[0]["bull"])
        self.assertTrue(events[0]["bear"])

    def test_debate_arena_node_emits_round_events(self):
        nodes = make_research_nodes(RuntimeDependencies())
        state = RunState(values={
            "query": "诊断",
            "divergence_score": 40,
            "analyst_results": {
                "reports": [
                    {"agent": "bull", "stance": "ADD", "points": [{"text": "up", "evidence": "e1"}]},
                    {"agent": "bear", "stance": "TRIM", "points": [{"text": "down", "evidence": "e2"}]},
                ],
                "verdict": {"divergenceScore": 40},
            },
        })
        result = nodes["debate_arena"](state)
        self.assertEqual(result.next_node, "risk_roundtable")
        self.assertEqual(result.events[0].event, "debate.round")
        self.assertEqual(result.state_patch["debate_rounds"][0]["bull"][0]["text"], "up")


if __name__ == "__main__":
    unittest.main()
