import unittest

from lumavest.agent_runtime import RuntimeDependencies, build_lumavest_runtime


class RuntimeDependenciesTests(unittest.TestCase):
    def test_canonical_dependency_port_is_accepted_by_runtime_builder(self):
        deps = RuntimeDependencies(
            recognize_preview=lambda *args: {"id": "preview-1"},
            commit_preview=lambda *args: {"ok": True},
            run_analysis=lambda values: {"verdict": "HOLD"},
        )
        runtime = build_lumavest_runtime(
            planner_decide=lambda envelope: {"action": {"kind": "finish", "name": "finish"}},
            dependencies=deps,
        )
        self.assertEqual(runtime.graph_id, "lumavest")


if __name__ == "__main__":
    unittest.main()
