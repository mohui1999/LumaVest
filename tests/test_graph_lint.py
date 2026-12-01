import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from lumavest.agent_runtime import lint_canonical_graph
from lumavest.agent_runtime import lint_agent_architecture


class GraphLintTests(unittest.TestCase):
    def test_architecture_lint_rejects_non_root_runtime_construction(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "lumavest" / "feature.py"
            target.parent.mkdir(parents=True)
            target.write_text(
                "from lumavest.tools import ToolRegistry\nregistry = ToolRegistry()\n",
                encoding="utf-8",
            )
            violations = lint_agent_architecture(root)
            self.assertTrue(any("ToolRegistry" in item for item in violations))

    def test_architecture_lint_rejects_direct_legacy_view_projection(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "lumavest" / "feature.py"
            target.parent.mkdir(parents=True)
            target.write_text(
                "from lumavest.agent_runtime import replay_execution\n"
                "result = {'executionReplay': replay_execution([])}\n",
                encoding="utf-8",
            )
            violations = lint_agent_architecture(root)
            self.assertTrue(any("RunView" in item for item in violations))

    def test_architecture_lint_accepts_current_composition_roots(self):
        root = Path(__file__).resolve().parents[1]
        self.assertEqual(lint_agent_architecture(root), [])

    def test_production_code_has_no_graph_bypass(self):
        root = Path(__file__).resolve().parents[1]
        self.assertEqual(lint_canonical_graph(root), [])


if __name__ == "__main__":
    unittest.main()
