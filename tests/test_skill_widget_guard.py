import unittest

from lumavest.agent_runtime import RunState, make_research_nodes


class SkillWidgetGuardTests(unittest.TestCase):
    def test_missing_skill_widget_blocks_persist_validation(self):
        state = RunState(values={
            "widgets": [{"type": "PositionTable"}],
            "skill_constraints": [{"id": "risk", "widgets": ["RiskRadar"]}],
        })
        with self.assertRaises(ValueError) as error:
            make_research_nodes(None)["validate_widgets"](state)
        self.assertIn("RiskRadar", str(error.exception))

    def test_declared_skill_widgets_are_accepted(self):
        state = RunState(values={
            "widgets": [{"type": "RiskRadar"}],
            "skill_constraints": [{"id": "risk", "widgets": ["RiskRadar"]}],
        })
        result = make_research_nodes(None)["validate_widgets"](state)
        self.assertEqual(result.state_patch["widget_errors"], [])


if __name__ == "__main__":
    unittest.main()
