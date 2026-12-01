import unittest

from lumavest.agent_runtime import (build_canonical_workflows, build_research_workflow,
                                    workflow_stage_order)
from lumavest.orchestrator.graph import build_stage_order, graph_contract


class GraphRuntimeTopologyTests(unittest.TestCase):
    def test_graph_adapter_reads_live_research_workflow(self):
        self.assertEqual(build_stage_order(), workflow_stage_order(build_research_workflow()))
        self.assertEqual(build_stage_order()[0], "context_builder")
        self.assertIn("debate_gate", build_stage_order())
        self.assertIn("risk_roundtable", build_stage_order())
        self.assertEqual(build_stage_order()[-1], "persist_and_stream")

    def test_registry_and_graph_share_canonical_workflow_factory(self):
        canonical = build_canonical_workflows()
        self.assertEqual(set(canonical), {"ingest", "research"})
        self.assertEqual(
            workflow_stage_order(canonical["research"]),
            workflow_stage_order(build_research_workflow()),
        )

    def test_graph_contract_is_explicit_and_versioned(self):
        contract = graph_contract()
        self.assertEqual(contract["id"], "lumavest")
        self.assertEqual(contract["version"], "1")
        self.assertEqual(contract["workflows"]["research"]["entry"], "context_builder")
        self.assertEqual(
            contract["workflows"]["research"]["edges"]["debate_gate"],
            ("debate_arena", "risk_roundtable"),
        )


if __name__ == "__main__":
    unittest.main()
