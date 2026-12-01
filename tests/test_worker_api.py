import unittest
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from lumavest.agent_runtime import ExecutionTask
from lumavest.config import Config, redacted


class WorkerApiTests(unittest.TestCase):
    def test_websocket_requires_bearer_when_worker_token_is_configured(self):
        from lumavest.agent_api import _websocket_authorized

        cfg = Config()
        cfg.worker.api_token = "worker-secret"
        with patch("lumavest.agent_api.config.load", return_value=cfg):
            self.assertFalse(_websocket_authorized(SimpleNamespace(headers={"origin": "http://localhost"})))
            self.assertTrue(_websocket_authorized(SimpleNamespace(headers={
                "origin": "https://remote.example",
                "authorization": "Bearer worker-secret",
            })))

    def test_websocket_defaults_to_local_origin_without_token(self):
        from lumavest.agent_api import _websocket_authorized

        cfg = Config()
        cfg.worker.api_token = None
        with patch("lumavest.agent_api.config.load", return_value=cfg):
            self.assertTrue(_websocket_authorized(SimpleNamespace(headers={
                "origin": "http://localhost:5173",
            })))
            self.assertFalse(_websocket_authorized(SimpleNamespace(headers={
                "origin": "https://remote.example",
            })))
    def test_worker_token_is_redacted_from_diagnostics(self):
        cfg = Config()
        cfg.worker.api_token = "worker-secret"
        self.assertEqual(redacted(cfg)["worker"]["api_token"], "***")

    def test_configured_token_protects_worker_claim_endpoint(self):
        from lumavest.agent_api import router

        cfg = Config()
        cfg.worker.api_token = "worker-secret"

        class Environment:
            def claim(self, task_id, worker_id, lease_sec):
                return ExecutionTask(task_id, "sqlite-async", "running",
                                     lease_id="lease-1", worker_id=worker_id)

        app = FastAPI()
        app.include_router(router)
        with patch("lumavest.agent_api.config.load", return_value=cfg), \
             patch("lumavest.agent_api._worker_environment", return_value=Environment()), \
             TestClient(app) as client:
            forbidden = client.post("/api/agent/execution/tasks/t1/claim", json={"workerId": "w1"})
            allowed = client.post(
                "/api/agent/execution/tasks/t1/claim", json={"workerId": "w1"},
                headers={"Authorization": "Bearer worker-secret"},
            )

        self.assertEqual(forbidden.status_code, 401)
        self.assertEqual(allowed.status_code, 200, allowed.text)
        self.assertEqual(allowed.json()["lease_id"], "lease-1")

    def test_dispatch_requires_matching_claim_and_returns_durable_state(self):
        from lumavest.agent_api import router

        cfg = Config()
        cfg.worker.api_token = "worker-secret"
        spec = {"version": "1", "operation": "workflow.node", "workflow": "research",
                "node": "evidence", "runId": "run-1", "graphVersion": "1"}
        task = ExecutionTask("t1", "sqlite-async", "running", lease_id="lease-1",
                             worker_id="w1", run_id="run-1", task_spec=spec)

        class Environment:
            def poll(self, task_id): return task

        app = FastAPI()
        app.include_router(router)
        checkpoint = {"graph_version": "1", "active_workflow": "research",
                      "current_node": "evidence", "status": "awaiting_execution",
                      "state": {"run_id": "run-1"}}

        class ProtocolStore:
            def task_id_for_run(self, _run_id): return None

        legacy_only_server = SimpleNamespace(store=ProtocolStore(), runtime_store=None)
        with patch("lumavest.agent_api.config.load", return_value=cfg), \
             patch("lumavest.agent_api._worker_environment", return_value=Environment()), \
             patch("lumavest.agent_api._lasp_server", return_value=legacy_only_server), \
             patch("lumavest.agent_api.agent_store.load_checkpoint", return_value=(checkpoint, "awaiting_execution")), \
             TestClient(app) as client:
            response = client.post(
                "/api/agent/execution/tasks/t1/dispatch",
                json={"workerId": "w1", "leaseId": "lease-1"},
                headers={"Authorization": "Bearer worker-secret"},
            )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["task"]["task_spec"], spec)
        self.assertEqual(response.json()["runState"]["values"]["run_id"], "run-1")

    def test_dispatch_prefers_runtime_store_for_lasp_owned_run(self):
        from lumavest.agent_api import router

        cfg = Config()
        cfg.worker.api_token = "worker-secret"
        task = ExecutionTask(
            "exec-1", "sqlite-queued", "running", lease_id="lease-1",
            worker_id="w1", run_id="run-lasp",
            task_spec={"version": "1", "operation": "workflow.node",
                       "workflow": "research", "node": "evidence",
                       "runId": "run-lasp", "graphVersion": "1"},
        )
        checkpoint = {"graph_version": "1", "active_workflow": "research",
                      "current_node": "evidence", "status": "awaiting_execution",
                      "state": {"run_id": "run-lasp"}}

        class Environment:
            def poll(self, _task_id): return task

        class Store:
            def task_id_for_run(self, _run_id): return "lasp-task-1"

        class RuntimeStore:
            def load_checkpoint(self, _run_id): return checkpoint, "awaiting_execution"

        server = SimpleNamespace(store=Store(), runtime_store=RuntimeStore())
        app = FastAPI()
        app.include_router(router)
        with patch("lumavest.agent_api.config.load", return_value=cfg), \
             patch("lumavest.agent_api._worker_environment", return_value=Environment()), \
             patch("lumavest.agent_api._lasp_server", return_value=server), \
             patch("lumavest.agent_api.agent_store.load_checkpoint", side_effect=AssertionError("legacy checkpoint read")), \
             TestClient(app) as client:
            response = client.post(
                "/api/agent/execution/tasks/exec-1/dispatch",
                json={"workerId": "w1", "leaseId": "lease-1"},
                headers={"Authorization": "Bearer worker-secret"},
            )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["runState"]["values"]["run_id"], "run-lasp")

    def test_complete_and_fail_resume_lasp_run_through_idempotent_task_command(self):
        from lumavest.agent_api import router
        from lumavest.app_server import Envelope

        cfg = Config()
        cfg.worker.api_token = "worker-secret"

        for operation, status in (("complete", "completed"), ("fail", "failed")):
            with self.subTest(operation=operation):
                task = ExecutionTask(
                    "exec-1", "sqlite-queued", status, revision=7,
                    lease_id="lease-1", worker_id="w1", run_id="run-lasp",
                )

                class Environment:
                    def complete(self, *_args): return task
                    def fail(self, *_args): return task

                class Store:
                    def task_id_for_run(self, _run_id): return "lasp-task-1"
                    def get_task(self, _task_id):
                        return SimpleNamespace(session_id="session-1", status="awaiting_execution")

                class RuntimeController:
                    def get(self, _task_id): return None

                class Server:
                    store = Store()
                    runtime_controller = RuntimeController()

                    def __init__(self): self.commands = []

                    def handle(self, command, *, auth_context=None):
                        self.commands.append((command, auth_context))
                        return [Envelope.ack(
                            command.command_id, command.command,
                            {"task": {"taskId": "lasp-task-1"}, "runId": "run-lasp"},
                            session_id="session-1", task_id="lasp-task-1",
                        ).to_dict()]

                server = Server()
                app = FastAPI()
                app.include_router(router)
                with patch("lumavest.agent_api.config.load", return_value=cfg), \
                     patch("lumavest.agent_api._worker_environment", return_value=Environment()), \
                     patch("lumavest.agent_api._lasp_server", return_value=server), \
                     patch("lumavest.agent_api.control.resume_async_run") as legacy_resume, \
                     TestClient(app) as client:
                    path = f"/api/agent/execution/tasks/exec-1/{operation}"
                    body = {"workerId": "w1", "leaseId": "lease-1", "result": {"ok": True}}
                    headers = {"Authorization": "Bearer worker-secret"}
                    first = client.post(path, json=body, headers=headers)
                    second = client.post(path, json=body, headers=headers)

                self.assertEqual(first.status_code, 200, first.text)
                self.assertEqual(second.status_code, 200, second.text)
                self.assertTrue(first.json()["resumeStarted"])
                self.assertEqual([item[0].command for item in server.commands], ["task.resume", "task.resume"])
                self.assertEqual(server.commands[0][0].command_id, server.commands[1][0].command_id)
                self.assertEqual(server.commands[0][0].payload["reason"], f"execution_task_{status}")
                self.assertEqual(server.commands[0][1]["principalId"], "worker")
                legacy_resume.assert_not_called()

    def test_unmapped_complete_uses_legacy_resume_when_allowed(self):
        from lumavest.agent_api import router

        cfg = Config()
        cfg.worker.api_token = "worker-secret"
        cfg.runtime.allow_legacy_worker_resume = True
        task = ExecutionTask(
            "exec-legacy", "sqlite-queued", "completed", revision=1,
            lease_id="lease-1", worker_id="w1", run_id="run-legacy",
        )

        class Environment:
            def complete(self, *_args): return task

        class Store:
            def task_id_for_run(self, _run_id): return None

        class Server:
            store = Store()
            runtime_controller = None

        app = FastAPI()
        app.include_router(router)
        with patch("lumavest.agent_api.config.load", return_value=cfg), \
             patch("lumavest.agent_api._worker_environment", return_value=Environment()), \
             patch("lumavest.agent_api._lasp_server", return_value=Server()), \
             patch("lumavest.agent_api.control.resume_async_run", return_value=True) as legacy_resume, \
             TestClient(app) as client:
            response = client.post(
                "/api/agent/execution/tasks/exec-legacy/complete",
                json={"workerId": "w1", "leaseId": "lease-1", "result": {"ok": True}},
                headers={"Authorization": "Bearer worker-secret"},
            )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()["resumeStarted"])
        legacy_resume.assert_called_once_with("run-legacy")

    def test_unmapped_complete_fails_closed_when_legacy_resume_disabled(self):
        from lumavest.agent_api import router

        cfg = Config()
        cfg.worker.api_token = "worker-secret"
        cfg.runtime.allow_legacy_worker_resume = False
        task = ExecutionTask(
            "exec-legacy", "sqlite-queued", "completed", revision=1,
            lease_id="lease-1", worker_id="w1", run_id="run-legacy",
        )

        class Environment:
            def complete(self, *_args): return task

        class Store:
            def task_id_for_run(self, _run_id): return None

        class Server:
            store = Store()
            runtime_controller = None

        app = FastAPI()
        app.include_router(router)
        with patch("lumavest.agent_api.config.load", return_value=cfg), \
             patch("lumavest.agent_api._worker_environment", return_value=Environment()), \
             patch("lumavest.agent_api._lasp_server", return_value=Server()), \
             patch("lumavest.agent_api.control.resume_async_run") as legacy_resume, \
             TestClient(app) as client:
            response = client.post(
                "/api/agent/execution/tasks/exec-legacy/complete",
                json={"workerId": "w1", "leaseId": "lease-1", "result": {"ok": True}},
                headers={"Authorization": "Bearer worker-secret"},
            )

        self.assertEqual(response.status_code, 409)
        self.assertIn("allow_legacy_worker_resume", response.json()["detail"])
        self.assertIn("legacy_drain", response.json()["detail"])
        legacy_resume.assert_not_called()

    def test_claim_next_returns_queued_task_or_no_content(self):
        from lumavest.agent_api import router

        cfg = Config()
        cfg.worker.api_token = "worker-secret"
        queued = ExecutionTask("t1", "sqlite-queued", "running", lease_id="lease-1", worker_id="w1")

        class Environment:
            def __init__(self): self.task = queued
            def claim_next(self, worker_id, lease_sec, *, environment_id):
                self.seen = (worker_id, lease_sec, environment_id)
                task, self.task = self.task, None
                return task

        environment = Environment()
        app = FastAPI()
        app.include_router(router)
        with patch("lumavest.agent_api.config.load", return_value=cfg), \
             patch("lumavest.agent_api._worker_environment", return_value=environment), \
             TestClient(app) as client:
            first = client.post("/api/agent/execution/claim-next", json={"workerId": "w1"},
                                headers={"Authorization": "Bearer worker-secret"})
            second = client.post("/api/agent/execution/claim-next", json={"workerId": "w1"},
                                 headers={"Authorization": "Bearer worker-secret"})

        self.assertEqual(first.json()["task_id"], "t1")
        self.assertEqual(second.status_code, 204)
        self.assertEqual(environment.seen[2], "sqlite-queued")

    def test_cancel_requires_current_lease(self):
        from lumavest.agent_api import router

        cfg = Config()
        cfg.worker.api_token = "worker-secret"
        task = ExecutionTask("t1", "sqlite-queued", "running", lease_id="lease-1", worker_id="w1")

        class Environment:
            def poll(self, task_id): return task
            def cancel(self, task_id):
                task.status = "cancelled"
                return task

        app = FastAPI()
        app.include_router(router)
        with patch("lumavest.agent_api.config.load", return_value=cfg), \
             patch("lumavest.agent_api._worker_environment", return_value=Environment()), \
             TestClient(app) as client:
            stale = client.post("/api/agent/execution/tasks/t1/cancel",
                                json={"workerId": "w1", "leaseId": "stale"},
                                headers={"Authorization": "Bearer worker-secret"})
            current = client.post("/api/agent/execution/tasks/t1/cancel",
                                  json={"workerId": "w1", "leaseId": "lease-1"},
                                  headers={"Authorization": "Bearer worker-secret"})

        self.assertEqual(stale.status_code, 409)
        self.assertEqual(current.status_code, 200)
        self.assertEqual(current.json()["status"], "cancelled")


if __name__ == "__main__":
    unittest.main()
