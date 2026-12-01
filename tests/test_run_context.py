import unittest
from lumavest.agent_runtime import prepare_run_context

class RunContextTests(unittest.TestCase):
    def test_context_normalizes_mutable_inputs(self):
        images = ["a.png"]; agents = ["risk"]
        context = prepare_run_context(query="AAPL", images=images, selected_agents=agents)
        images.append("b.png"); agents.append("value")
        self.assertEqual(context.images, ["a.png"])
        self.assertEqual(context.selected_agents, ["risk"])

    def test_resume_run_id_is_preserved(self):
        self.assertEqual(prepare_run_context(resume_run_id="run-1").resume_run_id, "run-1")

if __name__ == "__main__": unittest.main()
