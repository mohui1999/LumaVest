import unittest
from lumavest.agent_runtime import AgentEvent, PersistenceHooks, RunState

class RuntimePersistenceTests(unittest.TestCase):
    def test_hooks_receive_checkpoint_and_events(self):
        checkpoints, events = [], []
        hooks = PersistenceHooks(checkpoints.append, lambda state, event: events.append(event.event))
        state = RunState()
        hooks.checkpoint(state); hooks.event(state, AgentEvent("planner.action"))
        self.assertEqual(checkpoints, [state]); self.assertEqual(events, ["planner.action"])

if __name__ == "__main__": unittest.main()
