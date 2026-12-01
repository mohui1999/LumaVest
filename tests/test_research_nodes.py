import unittest

from lumavest.agent_runtime import RuntimeDependencies, RunState, make_research_nodes


class ResearchNodeTests(unittest.TestCase):
    def test_research_nodes_run_analysis_through_dependency_port(self):
        deps = RuntimeDependencies(
            run_analysis=lambda values: {"stance": "HOLD"},
            load_research_context=lambda values: {
                "context_ready": True,
                "market": "us",
                "query": values.get("query", ""),
                "intent": "STOCK_DEEPDIVE",
                "symbols": ["AAPL"],
                "portfolio_rows": [],
                "metrics": {"positions": 0, "rows": [], "top3Pct": 0, "totalPnl": 0, "totalMarketValue": 0},
                "userPreferences": [],
                "fetchedAt": "2026-01-01T00:00:00Z",
                "source": "test",
            },
        )
        nodes = make_research_nodes(deps)
        state = RunState(values={"query": "分析 AAPL", "selected_agents": ["value"]})
        state.patch(nodes["context_builder"](state).state_patch)
        casting = nodes["casting"](state)
        state.patch(casting.state_patch)
        self.assertEqual(state.values["agents_cast"], ["value", "evidence"])
        self.assertTrue(any(event.event == "agent.spawn" for event in casting.events))
        state.patch(nodes["fanout_analysts"](state).state_patch)
        state.patch(nodes["evidence_gate"](state).state_patch)
        state.patch(nodes["debate_gate"](state).state_patch)
        state.patch(nodes["risk_roundtable"](state).state_patch)
        self.assertTrue(state.values["evidence_checked"])
        self.assertFalse(state.values["debate_required"])
        self.assertFalse(state.values["risk_aggregate"]["veto"])
        self.assertEqual(len(state.values["risk_views"]), 3)
        synth = nodes["synthesizer"](state)
        self.assertEqual(synth.state_patch["verdict"]["verdict"], "HOLD")
        self.assertTrue(any(event.event == "run.verdict" for event in synth.events))
        self.assertTrue(any(
            isinstance(w, dict) and w.get("type") == "VerdictCard"
            for w in synth.state_patch["widgets"]
        ))

    def test_evidence_gate_rejects_missing_analysts(self):
        with self.assertRaises(ValueError):
            make_research_nodes(RuntimeDependencies())["evidence_gate"](RunState())

    def test_debate_gate_requires_bull_bear_and_divergence(self):
        nodes = make_research_nodes(RuntimeDependencies())
        state = RunState(values={
            "agents_cast": ["bull", "bear", "risk", "evidence"],
            "analyst_results": {
                "divergenceScore": 40,
                "verdict": {"divergenceScore": 40, "veto": None},
                "reports": [
                    {"agent": "bull", "stance": "ADD", "points": [{"text": "up", "evidence": "pnl"}]},
                    {"agent": "bear", "stance": "TRIM", "points": [{"text": "down", "evidence": "top3"}]},
                ],
            },
        })
        gate = nodes["debate_gate"](state)
        self.assertTrue(gate.state_patch["debate_required"])
        self.assertEqual(gate.next_node, "debate_arena")
        state.patch(gate.state_patch)
        arena = nodes["debate_arena"](state)
        payload = arena.events[0].payload
        self.assertEqual(payload["bull"][0]["text"], "up")
        self.assertEqual(payload["bear"][0]["text"], "down")


if __name__ == "__main__":
    unittest.main()
