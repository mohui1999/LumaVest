import unittest

from lumavest.agent_runtime import (
    INGEST_REQUIRED_NODES,
    RESEARCH_REQUIRED_NODES,
    build_ingest_workflow,
    build_research_workflow,
)


class ProtectedWorkflowTests(unittest.TestCase):
    def test_ingest_has_confirmation_before_commit(self):
        workflow = build_ingest_workflow()
        self.assertTrue(INGEST_REQUIRED_NODES <= set(workflow.nodes))
        self.assertEqual(workflow.nodes["approval_required"].next_nodes, ("commit",))
        self.assertEqual(workflow.entry_node, "recognize_image")

    def test_research_has_evidence_and_validation_gates(self):
        workflow = build_research_workflow()
        self.assertTrue(RESEARCH_REQUIRED_NODES <= set(workflow.nodes))
        self.assertEqual(workflow.nodes["debate_gate"].next_nodes, ("debate_arena", "risk_roundtable"))
        self.assertEqual(workflow.nodes["debate_arena"].next_nodes, ("risk_roundtable",))
        self.assertIn("persist_and_stream", workflow.terminal_nodes)


if __name__ == "__main__":
    unittest.main()
