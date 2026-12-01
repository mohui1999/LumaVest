"""Local production-acceptance contracts for the App Server boundary.

The tests in this module deliberately stay below the real runtime process
manager.  They simulate the failure boundary with a child process and a
durable SQLite store, which makes lease fencing and command claiming
reproducible in local CI without pretending to validate an external cluster.
"""

from __future__ import annotations

import json
import multiprocessing
import os
import time
import unittest
from collections.abc import Mapping
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

from lumavest.agent_runtime import (
    TrajectoryCase,
    evaluate_trajectory,
    replay_production,
)
from lumavest.agent_runtime.execution import (
    QueuedSqliteAsyncExecutionEnvironment,
    SqliteAsyncExecutionEnvironment,
)
from lumavest.agent_runtime.protocol import RunState
from lumavest.app_server import (
    AuthorizationContext,
    Envelope,
    InMemoryProtocolStore,
    ProtocolError,
    SqliteProtocolStore,
    TenantAuthorizationPolicy,
    build_identity_provider,
)
from lumavest.db import store as db_store
from lumavest.observability_smoke import build_parser, run_smoke

OIDC_ACCEPTANCE_ENV = {
    "issuer": "LUMAVEST_OIDC_ACCEPTANCE_ISSUER",
    "audience": "LUMAVEST_OIDC_ACCEPTANCE_AUDIENCE",
    "jwks_url": "LUMAVEST_OIDC_ACCEPTANCE_JWKS_URL",
    "bearer_token": "LUMAVEST_OIDC_ACCEPTANCE_BEARER_TOKEN",
    "expected_principal": "LUMAVEST_OIDC_ACCEPTANCE_EXPECTED_PRINCIPAL_ID",
    "expected_tenant": "LUMAVEST_OIDC_ACCEPTANCE_EXPECTED_TENANT_ID",
    "principal_grants": "LUMAVEST_OIDC_ACCEPTANCE_AUTHORIZATION_PRINCIPALS_JSON",
}


def _oidc_acceptance_enabled(environ: Mapping[str, str]) -> bool:
    return environ.get("LUMAVEST_RUN_OIDC_ACCEPTANCE") == "1"


def _load_oidc_acceptance_inputs(environ: Mapping[str, str]) -> dict[str, Any]:
    """Read opt-in OIDC settings without ever including the bearer value in errors.

    Required variables: issuer, audience, JWKS URL, bearer token, expected
    subject, expected tenant, and a JSON object of principal grants. The grants
    JSON is non-secret deployment configuration, for example
    {"subject-id":{"tenants":["tenant-id"],"scopes":["task:read"]}}.
    """

    missing = [name for name in OIDC_ACCEPTANCE_ENV.values() if not environ.get(name, "").strip()]
    if missing:
        raise ValueError(
            "OIDC acceptance is enabled but required environment variables are missing: "
            + ", ".join(missing)
        )

    grants_name = OIDC_ACCEPTANCE_ENV["principal_grants"]
    try:
        principal_grants = json.loads(environ[grants_name])
    except (TypeError, json.JSONDecodeError) as exc:
        raise ValueError(f"{grants_name} must contain a JSON object") from exc
    if not isinstance(principal_grants, dict) or not all(
        isinstance(grant, dict) for grant in principal_grants.values()
    ):
        raise ValueError(f"{grants_name} must contain a JSON object of principal grants")

    settings = SimpleNamespace(
        authorization_identity_mode="oidc",
        oidc_issuer=environ[OIDC_ACCEPTANCE_ENV["issuer"]].strip(),
        oidc_audience=environ[OIDC_ACCEPTANCE_ENV["audience"]].strip(),
        oidc_jwks_url=environ[OIDC_ACCEPTANCE_ENV["jwks_url"]].strip(),
        oidc_algorithms=["RS256"],
    )
    return {
        "settings": settings,
        "bearer_token": environ[OIDC_ACCEPTANCE_ENV["bearer_token"]].strip(),
        "expected_principal_id": environ[OIDC_ACCEPTANCE_ENV["expected_principal"]].strip(),
        "expected_tenant_id": environ[OIDC_ACCEPTANCE_ENV["expected_tenant"]].strip(),
        "principal_grants": principal_grants,
    }


def _run_oidc_acceptance(
    inputs: Mapping[str, Any],
    *,
    identity_provider_factory=build_identity_provider,
) -> dict[str, Any]:
    """Validate a signed OIDC identity, then enforce the configured tenant grant."""

    identity_provider = identity_provider_factory(inputs["settings"])
    if identity_provider is None:
        raise AssertionError("OIDC identity provider was not configured")
    context = identity_provider.resolve_bearer(inputs["bearer_token"])
    if context.principal_id != inputs["expected_principal_id"]:
        raise AssertionError("verified OIDC subject did not match the expected principal")
    if context.tenant_id != inputs["expected_tenant_id"]:
        raise AssertionError("verified OIDC tenant did not match the expected tenant")

    policy = TenantAuthorizationPolicy(
        mode="enforce",
        principal_grants=inputs["principal_grants"],
    )
    decision = policy.authorize(
        command="task.get",
        tenant_id=context.tenant_id,
        requested_tenant_id=None,
        context=context,
    )
    if not decision.allowed:
        raise AssertionError(f"verified OIDC principal is not authorized: {decision.reason}")
    return {
        "issuer": inputs["settings"].oidc_issuer,
        "audience": inputs["settings"].oidc_audience,
        "principalId": context.principal_id,
        "tenantId": context.tenant_id,
        "authorization": decision.reason,
    }


def _claim_execution_task_and_hold(db_path: str, task_id: str, ready) -> None:
    environment = SqliteAsyncExecutionEnvironment(db_path, lease_sec=0.15)
    task = environment.claim(task_id, "worker-old", lease_sec=0.15)
    ready.send({"taskId": task.task_id, "leaseId": task.lease_id})
    while True:
        time.sleep(1)


def _claim_command_and_exit(db_path: str, command_id: str, ready) -> None:
    store = SqliteProtocolStore(Path(db_path), command_claim_timeout_sec=0.15)
    state, _ = store.claim_command(command_id, "dispatcher-crashed")
    ready.send(state)
    ready.close()
    os._exit(0)  # noqa: S606 - this is the intentional crash-window simulation


class DurableTakeoverAcceptanceTests(unittest.TestCase):
    def test_supervisor_kill_restart_allows_lease_takeover_and_fences_old_result(self):
        with TemporaryDirectory() as directory:
            db_path = str(Path(directory) / "execution.sqlite")
            queue_environment = QueuedSqliteAsyncExecutionEnvironment(db_path, lease_sec=0.15)
            original = queue_environment.submit(
                lambda _state: None,
                RunState(values={"run_id": "run-takeover"}),
                timeout_sec=30,
                task_spec={
                    "operation": "workflow.node", "workflow": "research", "node": "research",
                    "runId": "run-takeover", "graphVersion": "1",
                },
            )
            parent, child = multiprocessing.Pipe(duplex=False)
            worker = multiprocessing.Process(
                target=_claim_execution_task_and_hold,
                args=(db_path, original.task_id, child),
            )
            worker.start()
            child.close()
            old_claim = parent.recv()
            worker.terminate()
            worker.join(timeout=3)
            self.assertFalse(worker.is_alive())

            time.sleep(0.2)
            restarted = SqliteAsyncExecutionEnvironment(db_path, lease_sec=1)
            takeover = restarted.claim(original.task_id, "worker-new", lease_sec=1)
            self.assertEqual(takeover.task_id, old_claim["taskId"])
            self.assertEqual(takeover.worker_id, "worker-new")
            self.assertNotEqual(takeover.lease_id, old_claim["leaseId"])

            with self.assertRaisesRegex(RuntimeError, "lease"):
                restarted.complete(
                    original.task_id, "worker-old", old_claim["leaseId"], {"stale": True}
                )
            completed = restarted.complete(
                original.task_id, "worker-new", takeover.lease_id, {"ok": True}
            )
            self.assertEqual(completed.status, "completed")
            self.assertEqual(restarted.poll(original.task_id).result, {"ok": True})

    def test_run_lease_takeover_rejects_late_renew_and_release(self):
        with TemporaryDirectory() as directory:
            db_path = Path(directory) / "lasp.sqlite"
            db_store.init_db(db_path)
            store = SqliteProtocolStore(db_path)
            session = store.create_session(title="takeover")
            task = store.create_task(session.session_id, {"text": "takeover", "runId": "run-1"})
            store.assign_task_run(task.task_id, "run-1")
            store.register_run_attempt(task.task_id, "run-1", status="running")
            self.assertTrue(store.claim_run_lease("run-1", "worker-old", lease_sec=0.05))
            time.sleep(0.08)
            self.assertTrue(store.claim_run_lease("run-1", "worker-new", lease_sec=1))
            self.assertFalse(store.renew_run_lease("run-1", "worker-old", lease_sec=1))
            self.assertFalse(store.release_run_lease("run-1", "worker-old"))
            self.assertTrue(store.renew_run_lease("run-1", "worker-new", lease_sec=1))

    def test_command_claim_crash_window_is_reclaimed_and_old_owner_cannot_complete(self):
        with TemporaryDirectory() as directory:
            db_path = str(Path(directory) / "lasp.sqlite")
            db_store.init_db(Path(db_path))
            command_id = "command-crash-window"
            parent, child = multiprocessing.Pipe(duplex=False)
            dispatcher = multiprocessing.Process(
                target=_claim_command_and_exit,
                args=(db_path, command_id, child),
            )
            dispatcher.start()
            child.close()
            self.assertEqual(parent.recv(), "claimed")
            dispatcher.join(timeout=3)
            self.assertFalse(dispatcher.is_alive())

            time.sleep(0.2)
            restarted = SqliteProtocolStore(Path(db_path), command_claim_timeout_sec=0.15)
            self.assertEqual(restarted.claim_command(command_id, "dispatcher-new")[0], "claimed")
            with self.assertRaises(ProtocolError):
                restarted.complete_command(command_id, "dispatcher-crashed", [])
            restarted.complete_command(command_id, "dispatcher-new", [])
            state, messages = restarted.claim_command(command_id, "observer")
            self.assertEqual(state, "completed")
            self.assertEqual(messages, [])


class DynamicTrajectoryAcceptanceTests(unittest.TestCase):
    def test_replay_and_eval_cover_complete_dynamic_production_trajectory(self):
        events = [
            {"event": "run.start", "data": {"runId": "run-dynamic"}},
            {"event": "planner.action", "data": {
                "kind": "tool", "name": "market.quote", "args": {"symbols": ["AAPL"]},
            }},
            {"event": "workflow.node.started", "data": {"node": "quote", "attempt": 1}},
            {"event": "tool.call", "data": {
                "tool": "market.quote", "callId": "call-1", "argsDigest": "sha256:args",
            }},
            {"event": "tool.result", "data": {
                "tool": "market.quote", "callId": "call-1", "ok": True, "status": "completed",
            }},
            {"event": "workflow.node.completed", "data": {
                "node": "quote", "toNode": "finish", "transitionId": "quote:finish",
            }},
            {"event": "planner.action", "data": {"kind": "finish", "name": "finish"}},
            {"event": "trace.span", "data": {
                "traceId": "trace-dynamic", "spanId": "root", "kind": "run",
                "name": "agent.run", "durationMs": 8,
            }},
            {"event": "trace.span", "data": {
                "traceId": "trace-dynamic", "spanId": "planner", "parentSpanId": "root",
                "kind": "planner", "name": "decide", "durationMs": 2,
            }},
            {"event": "trace.span", "data": {
                "traceId": "trace-dynamic", "spanId": "node", "parentSpanId": "root",
                "kind": "node", "name": "quote", "durationMs": 3,
            }},
            {"event": "trace.span", "data": {
                "traceId": "trace-dynamic", "spanId": "tool", "parentSpanId": "node",
                "kind": "tool", "name": "market.quote", "durationMs": 1,
            }},
            {"event": "run.completed", "data": {"status": "completed"}},
        ]
        checkpoint = {
            "graph_version": "1",
            "status": "completed",
            "last_transition": {"transitionId": "quote:finish"},
        }
        replay = replay_production(events, checkpoint=checkpoint)
        self.assertTrue(replay.passed, replay.failures)
        self.assertEqual([action["name"] for action in replay.execution.actions], ["market.quote", "finish"])
        self.assertEqual(replay.execution.transitions[0]["transitionId"], "quote:finish")
        self.assertEqual(replay.roots[0].children[0].kind, "planner")

        report = evaluate_trajectory(
            TrajectoryCase(
                "complete-dynamic",
                must_visit=("quote",),
                expected_status="completed",
                planner_actions=(
                    {"kind": "tool", "name": "market.quote", "args": {"symbols": ["AAPL"]}},
                    {"kind": "finish", "name": "finish"},
                ),
                expected_tool_calls=({"tool": "market.quote", "argsDigest": "sha256:args"},),
                expected_tool_results=({"tool": "market.quote", "ok": True},),
                expected_trace_kinds=("run", "planner", "node", "tool"),
                expected_event_sequence=("planner.action", "tool.call", "tool.result", "run.completed"),
                required_checkpoint_fields=("last_transition",),
            ),
            events,
            status="completed",
            trace=[item["data"] for item in events if item["event"] == "trace.span"],
            checkpoint=checkpoint,
            execution_replay=replay.execution,
        )
        self.assertTrue(report.passed, report.failures)
        self.assertEqual(len(replay.execution.tool_calls), 1)
        self.assertEqual(report.tool_calls, 2)  # call event + canonical tool span


class CanonicalStreamContractAcceptanceTests(unittest.TestCase):
    ROOT = Path(__file__).resolve().parents[1]

    def test_schema_generated_types_and_browser_client_share_canonical_wire_contract(self):
        schema = json.loads((self.ROOT / "schemas/lasp/v1/envelope.schema.json").read_text())
        generated = (self.ROOT / "web/src/agent/laspTypes.generated.d.ts").read_text()
        client = (self.ROOT / "web/src/agent/laspClient.js").read_text()
        stream = (self.ROOT / "web/src/agent/hook/useAgentStream.js").read_text()
        run_view = (self.ROOT / "web/src/agent/hook/runView.js").read_text()

        self.assertEqual(schema["properties"]["protocolVersion"]["const"], "lasp/1")
        for message_type in schema["properties"]["messageType"]["enum"]:
            self.assertIn(f"'{message_type}'", generated)
            self.assertIn(f"'{message_type}'", client)
        self.assertIn("messageType", generated)
        self.assertIn("eventType", generated)
        self.assertIn("sequence", generated)
        self.assertIn("parseMessage", client)
        self.assertIn("_advanceCursor", client)
        self.assertIn("applyRunEvent", stream)
        self.assertIn("applyRunEvents", stream)
        self.assertIn("messageType === 'server_request'", stream)
        self.assertIn("createRunView", run_view)

    def test_protocol_envelopes_round_trip_for_all_canonical_message_kinds(self):
        store = InMemoryProtocolStore()
        server_messages = server_messages_for_contract(store)
        self.assertEqual(
            [message["messageType"] for message in server_messages],
            ["ack", "event"],
        )
        for message in server_messages:
            self.assertEqual(message["protocolVersion"], "lasp/1")
            self.assertIsInstance(message["payload"], dict)


def server_messages_for_contract(store: InMemoryProtocolStore) -> list[dict]:
    from lumavest.app_server import AppServer

    server = AppServer(store)
    session_id = server.handle(Envelope.make_command("session.open").to_dict())[0]["payload"]["session"]["sessionId"]
    return server.handle(Envelope.make_command(
        "task.submit", {"text": "contract"}, session_id=session_id,
    ).to_dict())


class ExternalClusterAcceptanceTests(unittest.TestCase):
    @unittest.skipUnless(
        os.getenv("LUMAVEST_RUN_EXTERNAL_ACCEPTANCE") == "1",
        "requires explicitly enabled Prometheus/Alertmanager/WORM acceptance endpoints",
    )
    def test_real_external_observability_endpoints(self):
        parser = build_parser()
        args = parser.parse_args([
            "--remote-write-endpoint", os.environ["LUMAVEST_REMOTE_WRITE_ENDPOINT"],
            "--alertmanager-endpoint", os.environ["LUMAVEST_ALERTMANAGER_ENDPOINT"],
            "--worm-endpoint", os.environ["LUMAVEST_WORM_ENDPOINT"],
            "--confirm-external-write",
        ])
        status, payload = run_smoke(args)
        self.assertEqual(status, 0, payload)

    @unittest.skipUnless(
        _oidc_acceptance_enabled(os.environ),
        "set LUMAVEST_RUN_OIDC_ACCEPTANCE=1 to run the real OIDC acceptance check",
    )
    def test_real_oidc_acceptance_verifies_identity_and_authorized_principal(self):
        try:
            inputs = _load_oidc_acceptance_inputs(os.environ)
        except ValueError as exc:
            self.fail(str(exc))

        try:
            result = _run_oidc_acceptance(inputs)
        except Exception as exc:  # noqa: BLE001 - external identity boundary; never print bearer data
            self.fail(
                "OIDC acceptance failed while validating the configured issuer/JWKS/token "
                f"or principal grant ({type(exc).__name__}); bearer token value redacted"
            )
        self.assertEqual(result["principalId"], inputs["expected_principal_id"])
        self.assertEqual(result["tenantId"], inputs["expected_tenant_id"])
        self.assertEqual(result["authorization"], "policy_allowed")


class OidcAcceptanceConfigurationTests(unittest.TestCase):
    @staticmethod
    def valid_environment() -> dict[str, str]:
        return {
            "LUMAVEST_OIDC_ACCEPTANCE_ISSUER": "https://issuer.example",
            "LUMAVEST_OIDC_ACCEPTANCE_AUDIENCE": "lumavest-acceptance",
            "LUMAVEST_OIDC_ACCEPTANCE_JWKS_URL": "https://issuer.example/.well-known/jwks.json",
            "LUMAVEST_OIDC_ACCEPTANCE_BEARER_TOKEN": "mock-token-do-not-print",
            "LUMAVEST_OIDC_ACCEPTANCE_EXPECTED_PRINCIPAL_ID": "acceptance-subject",
            "LUMAVEST_OIDC_ACCEPTANCE_EXPECTED_TENANT_ID": "acceptance-tenant",
            "LUMAVEST_OIDC_ACCEPTANCE_AUTHORIZATION_PRINCIPALS_JSON": json.dumps({
                "acceptance-subject": {
                    "tenants": ["acceptance-tenant"],
                    "scopes": ["task:read"],
                },
            }),
        }

    def test_oidc_acceptance_switch_requires_exact_one(self):
        self.assertFalse(_oidc_acceptance_enabled({}))
        self.assertFalse(_oidc_acceptance_enabled({"LUMAVEST_RUN_OIDC_ACCEPTANCE": "true"}))
        self.assertTrue(_oidc_acceptance_enabled({"LUMAVEST_RUN_OIDC_ACCEPTANCE": "1"}))

    def test_enabled_acceptance_reports_all_missing_variables_without_token_value(self):
        environment = {
            "LUMAVEST_OIDC_ACCEPTANCE_BEARER_TOKEN": "mock-token-do-not-print",
        }
        with self.assertRaisesRegex(ValueError, "OIDC acceptance.*missing") as raised:
            _load_oidc_acceptance_inputs(environment)

        for name in OIDC_ACCEPTANCE_ENV.values():
            if name != OIDC_ACCEPTANCE_ENV["bearer_token"]:
                self.assertIn(name, str(raised.exception))
        self.assertNotIn(environment[OIDC_ACCEPTANCE_ENV["bearer_token"]], str(raised.exception))

    def test_mocked_identity_provider_checks_expected_subject_tenant_and_grant_without_network(self):
        inputs = _load_oidc_acceptance_inputs(self.valid_environment())
        context = AuthorizationContext(
            principal_id="acceptance-subject",
            tenant_id="acceptance-tenant",
            authenticated=True,
        )
        provider = Mock()
        provider.resolve_bearer.return_value = context
        factory = Mock(return_value=provider)

        result = _run_oidc_acceptance(inputs, identity_provider_factory=factory)

        factory.assert_called_once_with(inputs["settings"])
        provider.resolve_bearer.assert_called_once_with("mock-token-do-not-print")
        self.assertEqual(result["issuer"], "https://issuer.example")
        self.assertEqual(result["audience"], "lumavest-acceptance")
        self.assertEqual(result["authorization"], "policy_allowed")

    def test_mocked_identity_provider_rejects_principal_without_tenant_grant(self):
        environment = self.valid_environment()
        environment[OIDC_ACCEPTANCE_ENV["principal_grants"]] = "{}"
        inputs = _load_oidc_acceptance_inputs(environment)
        provider = Mock()
        provider.resolve_bearer.return_value = AuthorizationContext(
            principal_id="acceptance-subject",
            tenant_id="acceptance-tenant",
            authenticated=True,
        )

        with self.assertRaisesRegex(AssertionError, "not authorized"):
            _run_oidc_acceptance(inputs, identity_provider_factory=Mock(return_value=provider))


if __name__ == "__main__":
    unittest.main()
