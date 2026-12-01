import unittest
from unittest.mock import patch
from lumavest.agent_runtime import build_lumavest_runtime, RunState
from lumavest.tools import ToolRegistry

class SkillMetadataTests(unittest.TestCase):
    def test_configured_skills_are_copied_to_runtime_state(self):
        registry = ToolRegistry()
        class Skill: id = "portfolio-entry"; version = "2.1"
        with patch("lumavest.extensions.build_registry", return_value=registry), patch("lumavest.extensions.enabled_skills", return_value=[Skill()]):
            runtime = build_lumavest_runtime(cfg=object(), planner_decide=lambda e: {"action": {"kind": "finish", "name": "finish"}})
        state = RunState()
        runtime.run_until_pause(state)
        self.assertEqual(state.values["skill_ids"], ["portfolio-entry"])
        self.assertEqual(state.values["skill_versions"]["portfolio-entry"], "2.1")

if __name__ == "__main__": unittest.main()
