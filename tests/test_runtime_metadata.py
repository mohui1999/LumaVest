import unittest
from lumavest.agent_runtime import DynamicPlanner, HybridRuntime, PlannerGuard, RunState, NodeResult
from lumavest.agent_runtime import canonical_runtime_metadata

class RuntimeMetadataTests(unittest.TestCase):
    def test_execution_environment_capabilities_are_canonical_metadata(self):
        metadata = canonical_runtime_metadata({
            "executionEnvironment": {
                "id": "isolated-process", "version": "v1", "capabilities": ["hard-timeout"]
            }
        })
        self.assertEqual(metadata["executionEnvironment"]["id"], "isolated-process")
        self.assertEqual(metadata["executionEnvironment"]["capabilities"], ["hard-timeout"])

    def test_planner_action_and_graph_metadata_are_persisted_in_state(self):
        runtime = HybridRuntime(
            DynamicPlanner(lambda e: {"action": {"kind": "finish", "name": "finish", "args": {}}}, PlannerGuard()),
            {}, lambda a, s: NodeResult(), graph_version="7",
        )
        state = RunState()
        runtime.run_until_pause(state)
        self.assertEqual(state.values["graph_version"], "7")
        self.assertEqual(state.values["last_action"]["name"], "finish")

if __name__ == "__main__": unittest.main()
