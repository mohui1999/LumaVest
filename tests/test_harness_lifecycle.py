import unittest

from lumavest.agent_runtime.harness import (
    ApprovalRecord,
    LifecycleError,
    RunAttempt,
    digest_action,
    transition,
)
from lumavest.app_server import AppServer, Envelope, InMemoryProtocolStore


class HarnessLifecycleContractTests(unittest.TestCase):
    def test_transition_contract_rejects_reopening_terminal_task(self):
        self.assertEqual(transition("task", "accepted", "running"), "running")
        with self.assertRaises(LifecycleError):
            transition("task", "completed", "running")

    def test_action_digest_and_approval_identity_are_stable(self):
        digest = digest_action(tool="portfolio.write", args={"symbol": "AAPL", "qty": 1})
        self.assertEqual(
            digest,
            digest_action(tool="portfolio.write", args={"qty": 1, "symbol": "AAPL"}),
        )
        approval = ApprovalRecord("apr-1", "run-1", "action-1", digest, policy_version="p1")
        self.assertTrue(approval.matches(run_id="run-1", action_id="action-1", args_digest=digest, policy_version="p1"))
        self.assertFalse(approval.matches(run_id="run-1", action_id="action-1", args_digest="sha256:changed"))

    def test_session_clone_does_not_reuse_run_or_pending_approval(self):
        store = InMemoryProtocolStore()
        server = AppServer(store)
        session_id = server.handle(Envelope.make_command("session.open").to_dict())[0]["payload"]["session"]["sessionId"]
        task_id = server.handle(Envelope.make_command(
            "task.submit", {"text": "clone", "runId": "run-source"}, session_id=session_id,
        ).to_dict())[0]["taskId"]
        server.request_runtime_approval(task_id, {
            "approvalId": "apr-source", "actionId": "action-source",
            "argsDigest": "sha256:source", "tool": "portfolio.write",
        })

        response = server.handle(Envelope.make_command(
            "session.clone", session_id=session_id,
        ).to_dict())[0]["payload"]
        cloned_task = response["tasks"][0]
        self.assertNotEqual(response["session"]["sessionId"], session_id)
        self.assertIsNone(cloned_task["runId"])
        self.assertEqual(cloned_task["status"], "cloned")
        self.assertEqual(cloned_task["parentTaskId"], task_id)
        self.assertEqual(store.list_pending_requests(task_id=cloned_task["taskId"]), [])

    def test_task_resume_requires_no_pending_approval(self):
        phases = []

        def stream(_query, **kwargs):
            phases.append("resume" if kwargs.get("resume_run_id") else "initial")
            yield "run.end", {"status": "completed", "runId": kwargs["run_id"]}

        from lumavest.app_server import RuntimeController

        server = AppServer(
            InMemoryProtocolStore(),
            runtime_controller=RuntimeController(stream),
            intent_stage=lambda _payload: {"capability": "research", "route": "test"},
        )
        session_id = server.handle(Envelope.make_command("session.open").to_dict())[0]["payload"]["session"]["sessionId"]
        submit = server.handle(Envelope.make_command(
            "task.submit", {"text": "resume", "runId": "run-resume"}, session_id=session_id,
        ).to_dict())[0]
        task_id = submit["taskId"]
        self.assertEqual(server.store.get_task(task_id).status, "completed")
        response = server.handle(Envelope.make_command(
            "task.resume", {"reason": "retry"}, session_id=session_id, task_id=task_id,
        ).to_dict())[0]
        self.assertEqual(response["payload"]["status"], "rejected")
        self.assertIn("terminal task", response["error"]["message"])
        self.assertEqual(phases, ["initial"])

    def test_approval_response_cannot_change_action_digest(self):
        server = AppServer(InMemoryProtocolStore())
        session_id = server.handle(Envelope.make_command("session.open").to_dict())[0]["payload"]["session"]["sessionId"]
        task_id = server.handle(Envelope.make_command(
            "task.submit", {"text": "approval"}, session_id=session_id,
        ).to_dict())[0]["taskId"]
        request = server.request_runtime_approval(task_id, {
            "approvalId": "apr-1", "actionId": "action-1",
            "argsDigest": "sha256:original", "tool": "portfolio.write",
        })[1]
        response = server.handle(Envelope.make_command(
            "approval.respond", {
                "requestId": request["requestId"], "decision": "approved",
                "argsDigest": "sha256:changed",
            }, session_id=session_id, task_id=task_id,
        ).to_dict())[0]
        self.assertEqual(response["payload"]["status"], "rejected")


if __name__ == "__main__":
    unittest.main()
