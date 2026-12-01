import unittest

from lumavest.agent_runtime import attach_semantic_envelope, build_semantic_envelope


class SemanticEnvelopeTests(unittest.TestCase):
    def test_normalizes_llm_decision_for_downstream_runtime(self):
        decision = attach_semantic_envelope({
            "capability": "analyze", "intent": "STOCK_DEEPDIVE",
            "symbols": ["aapl", "AAPL"], "confidence": 96,
            "reason": "需要研究", "constraints": {"market": "us"},
        })
        envelope = decision["semanticEnvelope"]
        self.assertEqual(envelope["capability"], "analyze")
        self.assertEqual(envelope["symbols"], ["AAPL"])
        self.assertEqual(envelope["confidence"], 0.96)

    def test_accepts_deferred_agent_capability(self):
        envelope = build_semantic_envelope({
            "capability": "agent", "reason": "Planner owns intent", "confidence": 1,
        })
        self.assertEqual(envelope.capability, "agent")

    def test_rejects_unknown_capability(self):
        with self.assertRaises(ValueError):
            build_semantic_envelope({"capability": "execute_code"})

    def test_rejects_invalid_nested_contract(self):
        with self.assertRaises(ValueError):
            build_semantic_envelope({
                "capability": "analyze",
                "semanticEnvelope": {"capability": "query", "confidence": 200},
            })


if __name__ == "__main__":
    unittest.main()
