import tempfile
import unittest
import json
from pathlib import Path

from lumavest.db import store as db_store
from lumavest.config import AppServerConfig, Config, validate_runtime_config
from lumavest.app_server import (
    AppServer,
    AuthorizationDenied,
    Envelope,
    InMemoryProtocolStore,
    SqliteProtocolStore,
    SLOConfig,
    SLORecorder,
    TenantAlertRouter,
    TenantAuthorizationPolicy,
    encode_audit_cursor,
    tenant_key,
)


class AppServerGovernanceTests(unittest.TestCase):
    def test_enforced_authorization_requires_explicit_grants(self):
        with self.assertRaisesRegex(ValueError, "authorization_principals"):
            validate_runtime_config(
                Config(app_server=AppServerConfig(authorization_mode="enforce"))
            )

    def test_slo_recorder_produces_deidentified_tenant_alerts(self):
        recorder = SLORecorder(
            SLOConfig(
                window_size=10,
                latency_target_ms=50,
                availability_target=0.9,
                tenant_alert_routes={"tenant-a": "oncall-a"},
            ),
            alert_router=TenantAlertRouter({"tenant-a": "oncall-a"}),
        )
        recorder.observe(tenant_id="tenant-a", operation="task.submit", latency_ms=80, success=False)
        snapshot = recorder.snapshot()

        tenant = snapshot["tenants"][tenant_key("tenant-a")]
        self.assertEqual(tenant["route"], "oncall-a")
        self.assertEqual(tenant["sloViolation"], 1)
        self.assertEqual(tenant["violations"], ["availability", "latency"])
        self.assertNotIn("tenant-a", snapshot["tenants"])

    def test_app_server_records_command_outcome_and_slo_metrics(self):
        server = AppServer(InMemoryProtocolStore())
        opened = server.handle(
            Envelope.make_command(
                "session.open", {"title": "governance", "workspaceId": "tenant-a"}
            ).to_dict()
        )
        session_id = opened[0]["payload"]["session"]["sessionId"]
        server.handle(
            Envelope.make_command("task.get", {}, session_id=session_id, task_id="missing").to_dict()
        )

        audit = server.authorization_audit(tenant_id="tenant-a")
        self.assertEqual(len(audit), 2)
        self.assertEqual(audit[0]["decision"], "allowed")
        self.assertEqual(audit[0]["reason"], "task does not exist")
        self.assertEqual(audit[1]["decision"], "allowed")
        self.assertEqual(server.metrics()["store"]["authorizationAuditRecords"], 3)
        self.assertIn("tenant-a", audit[0]["tenantId"])

        prometheus = server.prometheus_metrics()
        self.assertIn("lumavest_slo_tenant_violation", prometheus)
        self.assertNotIn("tenant-a", prometheus)

    def test_sqlite_authorization_audit_survives_store_reopen(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "lasp.sqlite"
            db_store.init_db(path)
            server = AppServer(SqliteProtocolStore(path))
            server.handle(
                Envelope.make_command(
                    "session.open", {"workspaceId": "tenant-sqlite"}
                ).to_dict()
            )
            reopened = SqliteProtocolStore(path)
            records = reopened.list_authorization_audit(tenant_id="tenant-sqlite")

        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["decision"], "allowed")

    def test_enforced_policy_allows_granted_tenant_and_scope(self):
        server = AppServer(
            InMemoryProtocolStore(),
            authorization_policy=TenantAuthorizationPolicy(
                mode="enforce",
                principal_grants={
                    "analyst": {
                        "tenants": ["tenant-a"],
                        "scopes": ["session:write"],
                    },
                },
            ),
        )
        response = server.handle(
            Envelope.make_command(
                "session.open",
                {"workspaceId": "tenant-a"},
            ),
            auth_context={
                "principalId": "analyst",
                "authenticated": True,
            },
        )
        self.assertEqual(response[0]["payload"]["status"], "accepted")
        self.assertEqual(
            server.store.list_authorization_audit()[0]["decision"],
            "allowed",
        )

    def test_enforced_policy_denies_other_tenant_before_dispatch(self):
        server = AppServer(
            InMemoryProtocolStore(),
            authorization_policy=TenantAuthorizationPolicy(
                mode="enforce",
                principal_grants={
                    "analyst": {
                        "tenants": ["tenant-a"],
                        "scopes": ["session:write"],
                    },
                },
            ),
        )
        response = server.handle(
            Envelope.make_command(
                "session.open",
                {"workspaceId": "tenant-b"},
            ),
            auth_context={
                "principalId": "analyst",
                "authenticated": True,
            },
        )
        self.assertEqual(response[0]["error"]["code"], "authorization_denied")
        self.assertEqual(server.store.sessions, {})
        self.assertEqual(
            server.store.list_authorization_audit()[0]["reason"],
            "tenant_not_granted",
        )

    def test_live_subscription_is_reauthorized_after_grant_revocation(self):
        policy = TenantAuthorizationPolicy(
            mode="enforce",
            principal_grants={
                "analyst": {
                    "tenants": ["tenant-a"],
                    "scopes": ["session:write", "task:write", "task:read"],
                },
            },
        )
        server = AppServer(InMemoryProtocolStore(), authorization_policy=policy)
        auth = {"principalId": "analyst", "authenticated": True}
        session = server.handle(
            Envelope.make_command(
                "session.open", {"workspaceId": "tenant-a"}
            ),
            auth_context=auth,
        )[0]["payload"]["session"]
        task = server.handle(
            Envelope.make_command(
                "task.submit", {"text": "subscription"},
                session_id=session["sessionId"],
            ),
            auth_context=auth,
        )[0]["payload"]["task"]
        self.assertTrue(server.authorize_subscription(
            session_id=session["sessionId"], task_id=task["taskId"], auth_context=auth,
        ))
        policy.principal_grants.clear()
        self.assertFalse(server.authorize_subscription(
            session_id=session["sessionId"], task_id=task["taskId"], auth_context=auth,
        ))

    def test_authorization_runs_before_command_result_cache(self):
        server = AppServer(
            InMemoryProtocolStore(),
            authorization_policy=TenantAuthorizationPolicy(
                mode="enforce",
                principal_grants={
                    "analyst": {
                        "tenants": ["tenant-a"],
                        "scopes": ["session:write"],
                    },
                },
            ),
        )
        command = Envelope.make_command(
            "session.open",
            {"workspaceId": "tenant-a"},
            command_id="reused-command",
        )
        allowed = server.handle(
            command,
            auth_context={"principalId": "analyst", "authenticated": True},
        )
        self.assertEqual(allowed[0]["payload"]["status"], "accepted")
        denied = server.handle(
            command,
            auth_context={"principalId": "other", "authenticated": True},
        )
        self.assertEqual(denied[0]["error"]["code"], "authorization_denied")

    def test_audit_query_requires_scope_and_is_tenant_scoped(self):
        server = AppServer(
            InMemoryProtocolStore(),
            authorization_policy=TenantAuthorizationPolicy(
                mode="enforce",
                principal_grants={
                    "analyst": {
                        "tenants": ["tenant-a"],
                        "scopes": ["session:write"],
                    },
                    "operator": {
                        "tenants": ["tenant-a"],
                        "roles": ["operator"],
                    },
                },
            ),
        )
        for principal, tenant in (("analyst", "tenant-a"),):
            server.handle(
                Envelope.make_command("session.open", {"workspaceId": tenant}),
                auth_context={"principalId": principal, "authenticated": True},
            )

        records = server.authorization_audit(
            tenant_id="tenant-a",
            auth_context={"principalId": "operator", "authenticated": True},
        )
        self.assertTrue(records)
        self.assertTrue(all(item["tenantId"] == "tenant-a" for item in records))
        self.assertEqual(records[0]["action"], "session.open")

        with self.assertRaises(AuthorizationDenied):
            server.authorization_audit(
                tenant_id="tenant-b",
                auth_context={"principalId": "operator", "authenticated": True},
            )
        self.assertEqual(
            server.store.authorization_audit[-1]["action"],
            "audit.query",
        )
        self.assertEqual(server.store.authorization_audit[-1]["decision"], "denied")

    def test_authorization_audit_has_chain_integrity_and_cursor_paging(self):
        store = InMemoryProtocolStore()
        store.append_authorization_audit({
            "auditId": "audit-1", "occurredAt": "2026-01-01T00:00:00Z",
            "tenantId": "tenant-a", "principalId": "p", "action": "one",
            "decision": "allowed", "reason": "ok",
        })
        store.append_authorization_audit({
            "auditId": "audit-2", "occurredAt": "2026-01-01T00:00:01Z",
            "tenantId": "tenant-a", "principalId": "p", "action": "two",
            "decision": "allowed", "reason": "ok",
        })
        page = store.list_authorization_audit(tenant_id="tenant-a", limit=1)
        self.assertEqual(page[0]["auditId"], "audit-2")
        self.assertTrue(page[0]["recordHash"])
        cursor = encode_audit_cursor(
            page[0]["occurredAt"], page[0]["auditId"],
        )
        next_page = store.list_authorization_audit(
            tenant_id="tenant-a", limit=1, cursor=cursor,
        )
        self.assertEqual(next_page[0]["auditId"], "audit-1")
        self.assertTrue(store.verify_authorization_audit_integrity()["ok"])
        store.authorization_audit[0]["reason"] = "tampered"
        self.assertFalse(store.verify_authorization_audit_integrity()["ok"])

    def test_sqlite_audit_archive_is_fsynced_and_purges_old_records(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "lasp.sqlite"
            archive = Path(directory) / "audit" / "authorization.jsonl"
            db_store.init_db(path)
            store = SqliteProtocolStore(path)
            store.append_authorization_audit({
                "auditId": "old-audit", "occurredAt": "2020-01-01T00:00:00Z",
                "tenantId": "tenant-a", "principalId": "p", "action": "old",
                "decision": "allowed", "reason": "ok",
            })
            store.append_authorization_audit({
                "auditId": "new-audit", "occurredAt": "2099-01-01T00:00:00Z",
                "tenantId": "tenant-a", "principalId": "p", "action": "new",
                "decision": "allowed", "reason": "ok",
            })
            result = store.archive_authorization_audit(
                retention_days=1,
                archive_path=archive,
            )
            records = store.list_authorization_audit(tenant_id="tenant-a")
            archived = [json.loads(line) for line in archive.read_text(encoding="utf-8").splitlines()]
            integrity = store.verify_authorization_audit_integrity(archive_path=archive)
            archived[0]["reason"] = "tampered"
            archive.write_text(
                json.dumps(archived[0], ensure_ascii=False, sort_keys=True) + "\n",
                encoding="utf-8",
            )
            tampered_integrity = store.verify_authorization_audit_integrity(archive_path=archive)
        self.assertEqual(result["archived"], 1)
        self.assertEqual([record["auditId"] for record in records], ["new-audit"])
        self.assertEqual(archived[0]["auditId"], "old-audit")
        self.assertTrue(archived[0]["recordHash"])
        self.assertTrue(integrity["ok"])
        self.assertEqual(integrity["archiveRecords"], 1)
        self.assertEqual(integrity["activeRecords"], 1)

        self.assertFalse(tampered_integrity["ok"])

    def test_sqlite_audit_archive_does_not_purge_when_external_sink_fails(self):
        class FailingSink:
            def append(self, _records):
                raise RuntimeError("worm gateway unavailable")

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "lasp.sqlite"
            db_store.init_db(path)
            store = SqliteProtocolStore(path)
            store.append_authorization_audit({
                "auditId": "old-audit", "occurredAt": "2020-01-01T00:00:00Z",
                "tenantId": "tenant-a", "principalId": "p", "action": "old",
                "decision": "allowed", "reason": "ok",
            })
            with self.assertRaises(RuntimeError):
                store.archive_authorization_audit(
                    retention_days=1,
                    archive_path="",
                    archive_sink=FailingSink(),
                )
            records = store.list_authorization_audit(tenant_id="tenant-a")

        self.assertEqual([record["auditId"] for record in records], ["old-audit"])

    def test_operator_status_is_read_only_but_integrity_requires_admin(self):
        server = AppServer(
            InMemoryProtocolStore(),
            authorization_policy=TenantAuthorizationPolicy(
                mode="enforce",
                principal_grants={
                    "operator": {"tenants": ["tenant-a"], "roles": ["operator"]},
                    "admin": {"tenants": ["*"], "roles": ["admin"]},
                },
            ),
        )
        status = server.governance_status(
            auth_context={"principalId": "operator", "tenantId": "tenant-a", "authenticated": True},
        )
        self.assertIn("health", status)
        with self.assertRaises(AuthorizationDenied):
            server.audit_integrity(
                auth_context={"principalId": "operator", "tenantId": "tenant-a", "authenticated": True},
            )
        integrity = server.audit_integrity(
            auth_context={"principalId": "admin", "tenantId": "global", "authenticated": True},
        )
        self.assertTrue(integrity["ok"])


if __name__ == "__main__":
    unittest.main()
