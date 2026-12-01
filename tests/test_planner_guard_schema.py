import unittest

from lumavest.agent_runtime import Action, PlannerGuard, RunState


class PlannerGuardSchemaTests(unittest.TestCase):
    def setUp(self):
        self.guard = PlannerGuard(
            tools={"market.quote"},
            tool_schemas={"market.quote": {
                "type": "object", "required": ["symbols"],
                "properties": {"symbols": {"type": "array"}},
            }},
        )

    def test_missing_required_tool_arg_is_rejected(self):
        result = self.guard.validate(Action("tool", "market.quote"), RunState())
        self.assertFalse(result.allowed)
        self.assertIn("missing", result.reason)

    def test_invalid_tool_arg_type_is_rejected(self):
        result = self.guard.validate(Action("tool", "market.quote", {"symbols": "AAPL"}), RunState())
        self.assertFalse(result.allowed)
        self.assertIn("type", result.reason)

    def test_valid_tool_args_are_allowed(self):
        result = self.guard.validate(Action("tool", "market.quote", {"symbols": ["AAPL"]}), RunState())
        self.assertTrue(result.allowed)


if __name__ == "__main__":
    unittest.main()
