import unittest

from lumavest.agent_runtime.protocol import (
    AgentEvent, Approval, CommandAck, Item, ProtocolError, Run, Turn, event_to_item,
)


class AgentProtocolTests(unittest.TestCase):
    def test_wire_envelopes_are_stable(self):
        item = event_to_item(AgentEvent("tool.result", {"itemType": "tool", "status": "completed"}),
                             run_id="run-1", turn_id="turn-1", sequence=4)
        turn = Turn("turn-1", session_id="session-1", query="分析 AAPL",
                    run_id="run-1", items=(item,))
        run = Run("run-1", turn_id=turn.id, current_node="research")
        approval = Approval("approval-1", "run-1", "action-1", tool="builtin:shell.run")
        self.assertEqual(item.to_dict()["sequence"], 4)
        self.assertEqual(item.to_dict()["schemaVersion"], "lumavest.item/1")
        self.assertEqual(item.to_dict()["payload"]["eventSchemaVersion"], "lumavest.event/1")
        self.assertEqual(turn.to_dict()["items"][0]["itemType"], "tool")
        self.assertEqual(run.to_dict()["graphVersion"], "1")
        self.assertEqual(approval.to_dict()["status"], "requested")
        ack = CommandAck("cmd-1", "run-1", "steer", True)
        self.assertEqual(ack.to_dict()["accepted"], True)

    def test_required_identity_is_validated(self):
        with self.assertRaises(ProtocolError):
            Run("")
        with self.assertRaises(ProtocolError):
            Approval("a", "run", "")
        with self.assertRaises(ProtocolError):
            Item("i", "event", sequence=-1)
        with self.assertRaises(ProtocolError):
            CommandAck("", "run", "cancel", False)


if __name__ == "__main__":
    unittest.main()
