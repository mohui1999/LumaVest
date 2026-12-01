import unittest

from lumavest.agent_runtime import Action, RunState, build_default_registry


class RuntimeRegistryTests(unittest.TestCase):
    def test_dynamic_layer_sees_workflow_names_only(self):
        registry = build_default_registry(tools={"market.quote"})
        actions = registry.guard
        self.assertEqual(set(registry.workflows), {"ingest", "research"})
        self.assertTrue(actions.validate(Action("workflow", "research"), RunState()).allowed)
        self.assertFalse(actions.validate(Action("workflow", "delete_portfolio"), RunState()).allowed)

    def test_protected_workflows_are_registered(self):
        registry = build_default_registry()
        self.assertTrue({"ingest", "research"} <= registry.guard.protected_workflows)
        self.assertIn("approval_required", registry.workflows["ingest"].nodes)
        self.assertIn("evidence_gate", registry.workflows["research"].nodes)


if __name__ == "__main__":
    unittest.main()
