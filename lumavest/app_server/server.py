"""Transport-neutral LumaVest App Server command dispatcher."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
import hashlib
import logging
from threading import RLock
from time import monotonic, time
from typing import Any, Callable

from .broker import EventBroker, InMemoryEventBroker
from .api_spec import SERVER_CAPABILITIES, SUPPORTED_CLIENT_CAPABILITIES
from .governance import AuthorizationAuditRecord, SLORecorder, encode_audit_cursor
from .authorization import (
    AuthorizationContext,
    AuthorizationDenied,
    AuthorizationPolicy,
    TenantAuthorizationPolicy,
)
from .identity import BearerIdentityProvider, IdentityError
from .protocol import LASP_VERSION, Envelope, ProtocolError, new_id
from .runtime_controller import RuntimeController, RuntimeLeaseBusy
from .runtime_store import ProtocolRuntimeStore
from .session_coordinator import SessionCoordinator
from .store import InMemoryProtocolStore, PendingRequest
from .metrics import render_prometheus
from .audit_archive import AuditArchiveSink


TERMINAL_TASK_STATUSES = frozenset({"completed", "failed", "cancelled", "timeout", "expired"})
ApprovalResolver = Callable[[PendingRequest, str, str | None], None]
PrincipalResolver = Callable[[Envelope], str]
IntentStage = Callable[[dict[str, Any]], dict[str, Any]]
AuthContextLike = AuthorizationContext | dict[str, Any] | None
logger = logging.getLogger(__name__)
class AppServer:
    """Bidirectional control plane with an optional runtime bridge.

    The runtime bridge is opt-in so a host can first migrate transport and
    identity semantics without accidentally creating database runs. Hosts that
    enable runtime execution must also provide a server-owned intent stage.
    Runtime-generated events are folded into this server's ordered task
    journal.
    """

    def __init__(
        self,
        store: InMemoryProtocolStore | None = None,
        *,
        protocol_version: str = LASP_VERSION,
        runtime_controller: RuntimeController | None = None,
        session_coordinator: SessionCoordinator | None = None,
        event_broker: EventBroker | None = None,
        approval_resolver: ApprovalResolver | None = None,
        metrics_exporter: Any | None = None,
        slo_recorder: SLORecorder | None = None,
        principal_resolver: PrincipalResolver | None = None,
        authorization_policy: AuthorizationPolicy | None = None,
        default_auth_context: AuthContextLike = None,
        identity_provider: BearerIdentityProvider | None = None,
        intent_stage: IntentStage | None = None,
        require_intent_stage: bool | None = None,
    ) -> None:
        self.store = store or InMemoryProtocolStore()
        self.protocol_version = protocol_version
        self.runtime_controller = runtime_controller
        if runtime_controller is not None and require_intent_stage is False:
            raise ValueError("runtime-enabled AppServer cannot disable its IntentStage")
        self.require_intent_stage = (
            runtime_controller is not None or require_intent_stage is True
        )
        if self.require_intent_stage and intent_stage is None:
            raise ValueError("runtime-enabled AppServer requires a server-owned IntentStage")
        if session_coordinator is None:
            self.event_broker = event_broker or InMemoryEventBroker()
            self.session_coordinator = SessionCoordinator(
                self.store, broker=self.event_broker,
            )
        else:
            self.session_coordinator = session_coordinator
            self.event_broker = event_broker or getattr(
                session_coordinator, "broker", InMemoryEventBroker(),
            )
        self.approval_resolver = approval_resolver
        self.metrics_exporter = metrics_exporter
        self.slo_recorder = slo_recorder or SLORecorder()
        self.principal_resolver = principal_resolver
        self.authorization_policy = authorization_policy or TenantAuthorizationPolicy()
        self.default_auth_context = AuthorizationContext.from_value(default_auth_context)
        self.identity_provider = identity_provider
        # The native App Server may require a host-provided semantic intent
        # stage before a task becomes durable.  Keeping this as a callable
        # preserves transport neutrality while making the boundary explicit:
        # clients can preview intent, but only this server decides what is
        # persisted and executed.
        self.intent_stage = intent_stage
        self._command_lock = RLock()
        self.runtime_store = ProtocolRuntimeStore(
            self.store,
            publish=self._publish_event,
        )
        self.runtime_store.drain_pending()
        bind_runtime_store = getattr(self.runtime_controller, "bind_runtime_store", None)
        if callable(bind_runtime_store):
            bind_runtime_store(self.runtime_store)
        bind_lease_hooks = getattr(self.runtime_controller, "bind_lease_hooks", None)
        if callable(bind_lease_hooks):
            bind_lease_hooks(
                claim=getattr(self.store, "claim_run_lease", None),
                renew=getattr(self.store, "renew_run_lease", None),
                release=getattr(self.store, "release_run_lease", None),
            )

    def _append_event(self, *args: Any, **kwargs: Any) -> Envelope:
        """Persist and publish one event through the canonical fanout boundary."""

        return self.runtime_store.append_runtime_event(*args, **kwargs)

    def _append_event_with_projection(self, *args: Any, **kwargs: Any) -> Envelope:
        """Persist an event and its widget projection atomically."""

        return self.runtime_store.append_runtime_event_with_projection(*args, **kwargs)

    def _publish_event(self, event: Envelope) -> bool:
        try:
            self.event_broker.publish(event, scope_id=self._event_scope_id(event))
            return True
        except Exception as exc:  # broker is an acceleration path; Store is the source of truth
            logger.warning(
                "LASP event broker publish failed; durable event remains available: %s",
                exc,
            )
            return False

    def health(self) -> dict[str, Any]:
        broker_health = getattr(self.event_broker, "health", None)
        details = broker_health() if callable(broker_health) else {
            "backend": type(self.event_broker).__name__,
            "ok": True,
        }
        return {
            "ok": bool(details.get("ok", True)),
            "protocolVersion": self.protocol_version,
            "eventBroker": details,
            "store": self.store.health(),
            "slo": self.slo_recorder.health(),
            "authorization": self._authorization_health(),
        }

    def metrics(self) -> dict[str, Any]:
        broker_metrics = getattr(self.event_broker, "metrics", None)
        if callable(broker_metrics):
            broker = broker_metrics()
        else:
            broker = {"backend": type(self.event_broker).__name__}
        snapshot = {
            "eventBroker": broker,
            "store": self.store.health(),
            "slo": self.slo_recorder.snapshot(),
            "authorization": self._authorization_health(),
        }
        exporter = self.metrics_exporter
        if exporter is not None:
            try:
                exporter.export(snapshot)
            except Exception as exc:  # observability must not fail control plane
                logger.warning("LASP metrics export failed: %s", exc)
        return snapshot

    def flush_metrics(self) -> None:
        exporter = self.metrics_exporter
        if exporter is None:
            return
        try:
            flush = getattr(exporter, "flush", None)
            if callable(flush):
                flush()
        except Exception as exc:  # observability must remain fail-open
                logger.warning("LASP metrics flush failed: %s", exc)

    def close_metrics(self) -> None:
        exporter = self.metrics_exporter
        if exporter is None:
            return
        try:
            close = getattr(exporter, "close", None)
            if callable(close):
                close()
            else:
                self.flush_metrics()
        except Exception as exc:  # observability must remain fail-open
            logger.warning("LASP metrics close failed: %s", exc)

    def prometheus_metrics(self) -> str:
        return render_prometheus(self.metrics())

    def _authorization_health(self) -> dict[str, Any]:
        return {
            "mode": str(getattr(self.authorization_policy, "mode", "custom")),
            "principalCount": int(
                len(getattr(self.authorization_policy, "principal_grants", {}))
            ),
            "identityProvider": (
                type(self.identity_provider).__name__
                if self.identity_provider is not None else "local"
            ),
        }

    def resolve_bearer(self, token: str) -> AuthorizationContext:
        """Resolve a bearer through the configured trusted identity provider."""
        provider = self.identity_provider
        if provider is None:
            raise IdentityError("bearer identity provider is not configured")
        return provider.resolve_bearer(token)

    def _event_scope_id(self, event: Envelope) -> str:
        if event.session_id:
            session = self.store.get_session(event.session_id)
            workspace_id = str(getattr(session, "workspace_id", "") or "")
            if workspace_id:
                return workspace_id
            return event.session_id
        return "global"

    def handle(
        self,
        message: Envelope | dict[str, Any],
        *,
        auth_context: AuthContextLike = None,
    ) -> list[dict[str, Any]]:
        started = monotonic()
        context = self._command_context(message, auth_context=auth_context)
        response: list[dict[str, Any]] | None = None
        succeeded = False
        reason = "command_failed"
        try:
            response = self._handle(message, context)
            succeeded, reason = self._response_outcome(response)
            return response
        except Exception as exc:
            reason = f"{type(exc).__name__}: {str(exc)[:160]}"
            raise
        finally:
            self._record_command_observation(
                context,
                latency_ms=(monotonic() - started) * 1000.0,
                succeeded=succeeded,
                reason=reason,
            )

    def _handle(
        self,
        message: Envelope | dict[str, Any],
        context: dict[str, Any],
    ) -> list[dict[str, Any]]:
        message_id = message.message_id if isinstance(message, Envelope) else None
        try:
            with self._command_lock:
                envelope = message if isinstance(message, Envelope) else Envelope.from_dict(message)
                if envelope.protocol_version != self.protocol_version:
                    messages = [
                        self._error(
                            envelope,
                            "protocol_version_unsupported",
                            f"unsupported protocol version: {envelope.protocol_version}",
                        )
                    ]
                    return [item.to_dict() for item in self._annotate_response_count(messages)]
                try:
                    self._authorize(envelope, context)
                except AuthorizationDenied as exc:
                    messages = [
                        self._error_from_ids(
                            message_id=envelope.message_id,
                            command_id=envelope.command_id,
                            command=envelope.command,
                            code="authorization_denied",
                            message=exc.decision.reason,
                        )
                    ]
                    return [item.to_dict() for item in self._annotate_response_count(messages)]

                command_id = envelope.command_id or ""
                claim_owner = new_id("claim")
                claim_command = getattr(self.store, "claim_command", None)
                claim_owned = False
                if callable(claim_command):
                    claim_state, cached = claim_command(command_id, claim_owner)
                    if claim_state == "completed" and cached is not None:
                        return [item.to_dict() for item in self._annotate_response_count(cached)]
                    if claim_state == "in_progress":
                        messages = [
                            self._error_from_ids(
                                message_id=envelope.message_id,
                                command_id=command_id,
                                command=envelope.command,
                                code="command_in_progress",
                                message="command is already being processed; retry with the same commandId",
                            )
                        ]
                        return [item.to_dict() for item in self._annotate_response_count(messages)]
                    claim_owned = claim_state == "claimed"
                else:
                    cached = self.store.get_command_result(command_id)
                    if cached is not None:
                        return [item.to_dict() for item in self._annotate_response_count(cached)]
                try:
                    messages = self._annotate_response_count(self._dispatch(envelope))
                    complete_command = getattr(self.store, "complete_command", None)
                    if claim_owned and callable(complete_command):
                        complete_command(command_id, claim_owner, messages)
                    else:
                        self.store.save_command_result(command_id, messages)
                    return [item.to_dict() for item in messages]
                except Exception:
                    release_command = getattr(self.store, "release_command", None)
                    if claim_owned and callable(release_command):
                        release_command(command_id, claim_owner)
                    raise
        except ProtocolError as exc:
            messages = [
                self._error_from_ids(
                    message_id=message_id,
                    command_id=message.get("commandId") if isinstance(message, dict) else None,
                    command=message.get("command") if isinstance(message, dict) else None,
                    code="invalid_request",
                    message=str(exc),
                )
            ]
            return [item.to_dict() for item in self._annotate_response_count(messages)]

    def _command_context(
        self,
        message: Envelope | dict[str, Any],
        *,
        auth_context: AuthContextLike = None,
    ) -> dict[str, Any]:
        try:
            envelope = message if isinstance(message, Envelope) else Envelope.from_dict(message)
        except ProtocolError:
            raw = message if isinstance(message, dict) else {}
            payload = raw.get("payload") if isinstance(raw.get("payload"), dict) else {}
            resolved_auth = AuthorizationContext.from_value(
                auth_context if auth_context is not None else self.default_auth_context
            )
            return {
                "envelope": None,
                "command": str(raw.get("command") or "invalid"),
                "command_id": raw.get("commandId"),
                "session_id": raw.get("sessionId") or payload.get("sessionId"),
                "task_id": raw.get("taskId") or payload.get("taskId"),
                "tenant_id": str(payload.get("workspaceId") or "global"),
                "principal_id": resolved_auth.principal_id,
                "auth_context": resolved_auth,
                "authorization": None,
            }
        tenant_id = str(envelope.payload.get("workspaceId") or "")
        session_id = envelope.session_id or envelope.payload.get("sessionId")
        task_id = envelope.task_id or envelope.payload.get("taskId")
        if task_id:
            task = self.store.get_task(str(task_id))
            if task is not None:
                session_id = task.session_id
        if session_id:
            session = self.store.get_session(str(session_id))
            if session is not None and getattr(session, "workspace_id", ""):
                tenant_id = str(session.workspace_id)
        resolved_auth = AuthorizationContext.from_value(
            auth_context if auth_context is not None else self.default_auth_context
        )
        principal_id = resolved_auth.principal_id
        if self.principal_resolver is not None:
            try:
                principal_id = str(self.principal_resolver(envelope) or "anonymous")
            except Exception:  # principal resolution must not break the command path
                principal_id = "anonymous"
        requested_tenant_id = str(envelope.payload.get("workspaceId") or "").strip() or None
        return {
            "envelope": envelope,
            "command": str(envelope.command or "invalid"),
            "command_id": envelope.command_id,
            "session_id": str(session_id) if session_id else None,
            "task_id": str(task_id) if task_id else None,
            "tenant_id": tenant_id or resolved_auth.tenant_id or str(session_id or "global"),
            "principal_id": principal_id,
            "requested_tenant_id": requested_tenant_id,
            "auth_context": AuthorizationContext(
                principal_id=principal_id,
                tenant_id=resolved_auth.tenant_id,
                authenticated=resolved_auth.authenticated,
                roles=resolved_auth.roles,
                scopes=resolved_auth.scopes,
            ),
            "authorization": None,
        }

    def _authorize(self, envelope: Envelope, context: dict[str, Any]) -> None:
        auth = context.get("auth_context")
        if not isinstance(auth, AuthorizationContext):
            auth = AuthorizationContext()
        decision = self.authorization_policy.authorize(
            command=str(envelope.command or ""),
            tenant_id=str(context.get("tenant_id") or "global"),
            requested_tenant_id=context.get("requested_tenant_id"),
            context=auth,
        )
        context["authorization"] = decision.to_dict()
        if not decision.allowed:
            raise AuthorizationDenied(decision)

    def authorize_subscription(
        self,
        *,
        session_id: str,
        task_id: str,
        auth_context: AuthContextLike = None,
    ) -> bool:
        """Re-check a live event subscription before every fanout poll.

        A subscription can outlive a grant revocation, so authorization at
        subscribe time alone is insufficient for a long-lived WebSocket.
        This method intentionally does not append an audit record on every
        poll; command authorization and the durable event journal remain the
        auditable boundaries.
        """
        task = self.store.get_task(task_id)
        if task is None or task.session_id != session_id:
            return False
        session = self.store.get_session(session_id)
        tenant_id = str(getattr(session, "workspace_id", "") or session_id or "global")
        context = AuthorizationContext.from_value(
            auth_context if auth_context is not None else self.default_auth_context
        )
        decision = self.authorization_policy.authorize(
            command="task.events.subscribe",
            tenant_id=tenant_id,
            requested_tenant_id=tenant_id,
            context=context,
        )
        return bool(decision.allowed)

    @staticmethod
    def _response_outcome(response: list[dict[str, Any]]) -> tuple[bool, str]:
        if not response or not isinstance(response[0], dict):
            return False, "empty_response"
        first = response[0]
        if first.get("messageType") != "ack":
            return False, "missing_ack"
        if first.get("error") or (first.get("payload") or {}).get("status") == "rejected":
            error = first.get("error") or {}
            return False, str(error.get("message") or error.get("code") or "command_rejected")
        return True, "command_completed"

    def _record_command_observation(
        self,
        context: dict[str, Any],
        *,
        latency_ms: float,
        succeeded: bool,
        reason: str,
    ) -> None:
        tenant_id = str(context.get("tenant_id") or "global")
        command = str(context.get("command") or "invalid")
        try:
            self.slo_recorder.observe(
                tenant_id=tenant_id,
                operation=command,
                latency_ms=latency_ms,
                success=succeeded,
            )
        except Exception as exc:  # observability must remain fail-open
            logger.warning("LASP SLO observation failed: %s", exc)
        policy_decision = context.get("authorization") or {}
        policy_allowed = policy_decision.get("allowed")
        audit_decision = (
            "allowed"
            if policy_allowed is not False
            else "denied"
        )
        audit_reason = (
            str(policy_decision.get("reason") or reason)
            if policy_allowed is False
            else reason
        )
        self._append_authorization_audit(
            tenant_id=tenant_id,
            principal_id=str(context.get("principal_id") or "anonymous"),
            action=command,
            decision=audit_decision,
            reason=audit_reason,
            session_id=context.get("session_id"),
            task_id=context.get("task_id"),
            command_id=context.get("command_id"),
        )

    def _append_authorization_audit(
        self,
        *,
        tenant_id: str,
        principal_id: str,
        action: str,
        decision: str,
        reason: str,
        session_id: str | None = None,
        task_id: str | None = None,
        command_id: str | None = None,
    ) -> None:
        record = AuthorizationAuditRecord(
            audit_id=new_id("audit"),
            occurred_at=datetime.now(UTC).isoformat(timespec="milliseconds"),
            tenant_id=tenant_id,
            principal_id=principal_id,
            action=action,
            decision=decision,
            reason=reason,
            session_id=session_id,
            task_id=task_id,
            command_id=command_id,
        )
        append = getattr(self.store, "append_authorization_audit", None)
        if callable(append):
            try:
                append(record.to_dict())
            except Exception as exc:  # audit failure must not change command semantics
                logger.warning("LASP authorization audit failed: %s", exc)

    def authorization_audit(
        self,
        *,
        tenant_id: str | None = None,
        limit: int = 100,
        auth_context: AuthContextLike = None,
        cursor: str | None = None,
    ) -> list[dict[str, Any]]:
        return self.authorization_audit_page(
            tenant_id=tenant_id,
            limit=limit,
            auth_context=auth_context,
            cursor=cursor,
        )["records"]

    def authorization_audit_page(
        self,
        *,
        tenant_id: str | None = None,
        limit: int = 100,
        auth_context: AuthContextLike = None,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
            raise ProtocolError("authorization audit limit must be positive")
        context = AuthorizationContext.from_value(
            auth_context if auth_context is not None else self.default_auth_context
        )
        query_tenant_id = tenant_id
        if query_tenant_id is None and context.tenant_id not in {"", "global", "*"}:
            query_tenant_id = context.tenant_id
        resolved_tenant = str(tenant_id or context.tenant_id or "global")
        decision = self.authorization_policy.authorize(
            command="audit.query",
            tenant_id=resolved_tenant,
            requested_tenant_id=tenant_id,
            context=context,
        )
        if not decision.allowed:
            self._append_authorization_audit(
                tenant_id=resolved_tenant,
                principal_id=context.principal_id,
                action="audit.query",
                decision="denied",
                reason=decision.reason,
            )
            raise AuthorizationDenied(decision)
        reader = getattr(self.store, "list_authorization_audit", None)
        if not callable(reader):
            records: list[dict[str, Any]] = []
        else:
            records = reader(tenant_id=query_tenant_id, limit=limit, cursor=cursor)
        next_cursor = None
        if len(records) >= limit and records:
            last = records[-1]
            next_cursor = encode_audit_cursor(
                str(last.get("occurredAt") or ""),
                str(last.get("auditId") or ""),
                int(last["auditSequence"]) if last.get("auditSequence") is not None else None,
            )
        self._append_authorization_audit(
            tenant_id=resolved_tenant,
            principal_id=context.principal_id,
            action="audit.query",
            decision="allowed",
            reason=decision.reason,
        )
        return {
            "records": records,
            "count": len(records),
            "nextCursor": next_cursor,
            "tenantId": query_tenant_id,
        }

    def governance_status(
        self,
        *,
        archive_path: str | None = None,
        auth_context: AuthContextLike = None,
    ) -> dict[str, Any]:
        """Return a protected, non-sensitive operator control-plane status."""
        context = AuthorizationContext.from_value(
            auth_context if auth_context is not None else self.default_auth_context
        )
        decision = self.authorization_policy.authorize(
            command="audit.status",
            tenant_id=str(context.tenant_id or "global"),
            requested_tenant_id=None,
            context=context,
        )
        if not decision.allowed:
            self._append_authorization_audit(
                tenant_id=str(context.tenant_id or "global"),
                principal_id=context.principal_id,
                action="audit.status",
                decision="denied",
                reason=decision.reason,
            )
            raise AuthorizationDenied(decision)
        integrity = getattr(self.store, "verify_authorization_audit_integrity", None)
        audit_integrity = integrity(archive_path=archive_path) if callable(integrity) else {
            "ok": True,
            "records": 0,
            "reason": "store_integrity_not_supported",
        }
        status = {
            "health": self.health(),
            "auditIntegrity": audit_integrity,
        }
        self._append_authorization_audit(
            tenant_id=str(context.tenant_id or "global"),
            principal_id=context.principal_id,
            action="audit.status",
            decision="allowed",
            reason=decision.reason,
        )
        return status

    def audit_integrity(
        self,
        *,
        archive_path: str | None = None,
        auth_context: AuthContextLike = None,
    ) -> dict[str, Any]:
        """Return the audit-chain verification result to an admin principal."""
        context = AuthorizationContext.from_value(
            auth_context if auth_context is not None else self.default_auth_context
        )
        decision = self.authorization_policy.authorize(
            command="audit.integrity",
            tenant_id=str(context.tenant_id or "global"),
            requested_tenant_id=None,
            context=context,
        )
        if not decision.allowed:
            self._append_authorization_audit(
                tenant_id=str(context.tenant_id or "global"),
                principal_id=context.principal_id,
                action="audit.integrity",
                decision="denied",
                reason=decision.reason,
            )
            raise AuthorizationDenied(decision)
        verifier = getattr(self.store, "verify_authorization_audit_integrity", None)
        result = verifier(archive_path=archive_path) if callable(verifier) else {
            "ok": True,
            "records": 0,
            "reason": "store_integrity_not_supported",
        }
        self._append_authorization_audit(
            tenant_id=str(context.tenant_id or "global"),
            principal_id=context.principal_id,
            action="audit.integrity",
            decision="allowed",
            reason=decision.reason,
        )
        return result

    def maintain_authorization_audit(
        self,
        *,
        retention_days: int,
        archive_path: str,
        archive_sink: AuditArchiveSink | None = None,
        auth_context: AuthContextLike = None,
    ) -> dict[str, Any]:
        """Run configured audit archival only for an admin-authorized caller."""
        context = AuthorizationContext.from_value(
            auth_context if auth_context is not None else self.default_auth_context
        )
        decision = self.authorization_policy.authorize(
            command="audit.maintain",
            tenant_id=str(context.tenant_id or "global"),
            requested_tenant_id=None,
            context=context,
        )
        if not decision.allowed:
            self._append_authorization_audit(
                tenant_id=str(context.tenant_id or "global"),
                principal_id=context.principal_id,
                action="audit.maintain",
                decision="denied",
                reason=decision.reason,
            )
            raise AuthorizationDenied(decision)
        archive = getattr(self.store, "archive_authorization_audit", None)
        if not callable(archive):
            raise ProtocolError("authorization audit archive is not supported by this store")
        result = archive(
            retention_days=retention_days,
            archive_path=archive_path,
            archive_sink=archive_sink,
        )
        self._append_authorization_audit(
            tenant_id=str(context.tenant_id or "global"),
            principal_id=context.principal_id,
            action="audit.maintain",
            decision="allowed",
            reason=decision.reason,
        )
        return result

    @staticmethod
    def _annotate_response_count(messages: list[Envelope]) -> list[Envelope]:
        """Make JSONL response batches self-framing for native clients."""

        if not messages or messages[0].message_type != "ack":
            return messages
        ack = messages[0]
        if ack.payload.get("responseCount") == len(messages):
            return messages
        return [
            replace(ack, payload={**ack.payload, "responseCount": len(messages)}),
            *messages[1:],
        ]

    def request_approval(
        self,
        *,
        session_id: str,
        task_id: str,
        action_id: str,
        permission: str,
        reason: str,
        expires_at: str | None = None,
        payload: dict[str, Any] | None = None,
        request_id: str | None = None,
        source_sequence: int | None = None,
    ) -> list[dict[str, Any]]:
        task = self.store.get_task(task_id)
        if task is None or task.session_id != session_id:
            raise ProtocolError("task does not belong to session")
        request_id = request_id or new_id("req")
        request = PendingRequest(
            request_id=request_id,
            request_type="approval",
            session_id=session_id,
            task_id=task_id,
            payload={
                "approvalId": request_id,
                "actionId": action_id,
                "permission": permission,
                "reason": reason,
                "expiresAt": expires_at,
                **(payload or {}),
            },
            expires_at=expires_at,
        )
        self.store.save_pending_request(request)
        if task.run_id and self.store.get_run_attempt(task.run_id):
            self.store.update_run_attempt(task.run_id, status="awaiting_approval")
        event = self._append_event(
            task_id,
            "approval.requested",
            {"requestId": request.request_id, **request.payload},
            source_sequence=source_sequence,
        )
        server_request = Envelope.server_request(
            "approval",
            request.payload,
            request_id=request.request_id,
            session_id=session_id,
            task_id=task_id,
            correlation_id=task_id,
            causation_id=event.message_id,
        )
        return [event.to_dict(), server_request.to_dict()]

    def request_runtime_approval(
        self,
        task_id: str,
        payload: dict[str, Any],
    ) -> list[dict[str, Any]]:
        """Convert a runtime ``approval.request`` into a LASP server request."""

        task = self.store.get_task(task_id)
        if task is None:
            raise ProtocolError("task does not exist")
        approval_id = str(payload.get("approvalId") or "").strip()
        request_id = approval_id or new_id("req")
        existing = self.store.get_pending_request(request_id)
        if existing is not None:
            event = self._append_event(
                task_id,
                "approval.requested",
                {"requestId": request_id, **existing.payload},
                correlation_id=task_id,
                source_sequence=(payload.get("sequence") if isinstance(payload.get("sequence"), int)
                                 and not isinstance(payload.get("sequence"), bool)
                                 and payload.get("sequence") > 0 else None),
            )
            return [
                event.to_dict(),
                Envelope.server_request(
                    existing.request_type,
                    existing.payload,
                    request_id=request_id,
                    session_id=task.session_id,
                    task_id=task_id,
                    correlation_id=task_id,
                    causation_id=event.message_id,
                ).to_dict(),
            ]
        return self.request_approval(
            session_id=task.session_id,
            task_id=task_id,
            action_id=str(payload.get("actionId") or request_id),
            permission=str(payload.get("permission") or "write"),
            reason=str(payload.get("reason") or "需要用户审批"),
            expires_at=payload.get("expiresAt"),
            payload=dict(payload),
            request_id=request_id,
            source_sequence=(payload.get("sequence") if isinstance(payload.get("sequence"), int)
                             and not isinstance(payload.get("sequence"), bool)
                             and payload.get("sequence") > 0 else None),
        )

    def record_runtime_event(
        self,
        task_id: str,
        event_type: str,
        payload: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """Append an event emitted by an externally managed runtime worker."""

        if event_type == "approval.request":
            return self.request_runtime_approval(task_id, dict(payload or {}))
        event_payload = dict(payload or {})
        source_sequence = event_payload.get("sequence")
        if not isinstance(source_sequence, int) or isinstance(source_sequence, bool) or source_sequence < 1:
            source_sequence = None
        self._runtime_event(task_id, event_type, event_payload, source_sequence=source_sequence)
        events = self.store.replay_events(task_id)
        return [events[-1].to_dict()]

    def record_replayed_event(
        self,
        task_id: str,
        event_type: str,
        payload: dict[str, Any] | None = None,
        *,
        source_sequence: int | None = None,
    ) -> dict[str, Any]:
        """Backfill one durable runtime event idempotently into LASP."""

        event = self._append_event(
            task_id, event_type, dict(payload or {}),
            correlation_id=task_id, source_sequence=source_sequence,
        )
        return event.to_dict()

    def _dispatch(self, envelope: Envelope) -> list[Envelope]:
        command = envelope.command
        if command == "initialize":
            return self._initialize(envelope)
        if command == "session.open":
            return self._session_open(envelope)
        if command == "session.resume":
            return self._session_resume(envelope)
        if command == "session.close":
            return self._session_close(envelope)
        if command == "session.archive":
            return self._session_archive(envelope)
        if command == "session.clone":
            return self._session_clone(envelope)
        if command == "task.submit":
            return self._task_submit(envelope)
        if command == "task.resume":
            return self._task_resume(envelope)
        if command == "task.get":
            return self._task_get(envelope)
        if command == "task.interrupt":
            return self._task_interrupt(envelope)
        if command == "task.steer":
            return self._task_steer(envelope)
        if command == "task.events.replay":
            return self._task_events_replay(envelope)
        if command == "task.events.subscribe":
            return self._task_events_subscribe(envelope)
        if command == "approval.respond":
            return self._approval_respond(envelope)
        raise ProtocolError(f"unknown command: {command}")

    def _initialize(self, envelope: Envelope) -> list[Envelope]:
        client_capabilities = envelope.payload.get("capabilities", {})
        if not isinstance(client_capabilities, dict):
            raise ProtocolError("capabilities must be an object")
        requested = {str(name) for name, enabled in client_capabilities.items() if enabled}
        accepted = sorted(requested & SUPPORTED_CLIENT_CAPABILITIES)
        rejected = sorted(requested - SUPPORTED_CLIENT_CAPABILITIES)
        return [
            Envelope.ack(
                envelope.command_id or "",
                envelope.command or "",
                {
                    "server": {
                        "id": "lumavest-app-server",
                        "version": "0.1.0",
                    },
                    "protocolVersion": self.protocol_version,
                    "capabilities": SERVER_CAPABILITIES,
                    "clientCapabilitiesAccepted": accepted,
                    "clientCapabilitiesRejected": rejected,
                },
                status="ready",
            )
        ]

    def _session_open(self, envelope: Envelope) -> list[Envelope]:
        payload = envelope.payload
        requested_id = payload.get("sessionId") or envelope.session_id
        if requested_id:
            session = self.store.get_session(str(requested_id))
            if session is None:
                session = self.store.create_session(
                    session_id=str(requested_id),
                    title=str(payload.get("title") or ""),
                    workspace_id=str(payload.get("workspaceId") or ""),
                    metadata=payload.get("metadata"),
                )
        else:
            session = self.store.create_session(
                title=str(payload.get("title") or ""),
                workspace_id=str(payload.get("workspaceId") or ""),
                metadata=payload.get("metadata"),
            )
        return [
            Envelope.ack(
                envelope.command_id or "",
                envelope.command or "",
                {"session": session.to_dict()},
                session_id=session.session_id,
            )
        ]

    def _session_resume(self, envelope: Envelope) -> list[Envelope]:
        session_id = self._session_id(envelope)
        session = self.store.resume_session(session_id)
        tasks = [task.to_dict() for task in self.store.list_tasks(session_id)]
        return [
            Envelope.ack(
                envelope.command_id or "",
                envelope.command or "",
                {"session": session.to_dict(), "tasks": tasks},
                session_id=session_id,
            )
        ]

    def _session_archive(self, envelope: Envelope) -> list[Envelope]:
        session_id = self._session_id(envelope)
        session = self.store.archive_session(session_id)
        return [
            Envelope.ack(
                envelope.command_id or "",
                envelope.command or "",
                {"session": session.to_dict()},
                status="completed",
                session_id=session_id,
            )
        ]

    def _session_clone(self, envelope: Envelope) -> list[Envelope]:
        source_session_id = self._session_id(envelope)
        payload = envelope.payload
        metadata = payload.get("metadata")
        if metadata is not None and not isinstance(metadata, dict):
            raise ProtocolError("metadata must be an object")
        session, tasks = self.store.clone_session(
            source_session_id,
            new_session_id=(str(payload["newSessionId"]) if payload.get("newSessionId") else None),
            title=str(payload.get("title") or ""),
            metadata=metadata,
        )
        return [
            Envelope.ack(
                envelope.command_id or "",
                envelope.command or "",
                {
                    "sourceSessionId": source_session_id,
                    "session": session.to_dict(),
                    "tasks": [task.to_dict() for task in tasks],
                },
                session_id=session.session_id,
            )
        ]

    def _session_close(self, envelope: Envelope) -> list[Envelope]:
        session_id = self._session_id(envelope)
        session = self.store.close_session(session_id)
        return [
            Envelope.ack(
                envelope.command_id or "",
                envelope.command or "",
                {"session": session.to_dict()},
                status="completed",
                session_id=session_id,
            )
        ]

    def _task_submit(self, envelope: Envelope) -> list[Envelope]:
        session_id = self._session_id(envelope)
        session = self.store.get_session(session_id)
        if session is None or session.status != "active":
            raise ProtocolError("session is not active")
        if "legacyRoute" in envelope.payload:
            raise ProtocolError("legacy stream submission is unsupported; use LASP task.submit")
        requested_task_id = str(envelope.payload.get("taskId") or "").strip()
        task_id = requested_task_id or self._stable_command_task_id(envelope.command_id)
        existing_task = self.store.get_task(task_id)
        if existing_task is None:
            envelope = self._apply_intent_stage(envelope, session_id)
        else:
            # A retry must use the decision that was persisted with the task;
            # never re-run an LLM or trust a client-supplied replacement.
            envelope = self._reuse_persisted_intent(envelope, existing_task)
            if self.require_intent_stage:
                stored_input = getattr(existing_task, "input_payload", {}) or {}
                if (stored_input.get("intentStage") != "server"
                        or not isinstance(stored_input.get("intentDecision"), dict)
                        or not str(stored_input["intentDecision"].get("capability") or "").strip()):
                    raise ProtocolError("persisted task is missing its server-owned intent decision")
        if existing_task is not None:
            if existing_task.session_id != session_id:
                raise ProtocolError("task identity belongs to another session")
            if existing_task.input_payload != envelope.payload:
                raise ProtocolError("commandId was reused with a different task payload")
            task = existing_task
            accepted_event = next(
                (event for event in self.store.replay_events(task.task_id)
                 if event.event_type == "task.accepted"),
                None,
            )
            event = accepted_event or self._append_event(
                task.task_id,
                "task.accepted",
                {"task": task.to_dict()},
                correlation_id=task.task_id,
                causation_id=envelope.message_id,
            )
            intent_event = next(
                (item for item in self.store.replay_events(task.task_id)
                 if item.event_type == "intent.completed"),
                None,
            )
            messages = [
                Envelope.ack(
                    envelope.command_id or "",
                    envelope.command or "",
                    {"task": task.to_dict()},
                    session_id=session_id,
                    task_id=task.task_id,
                    correlation_id=task.task_id,
                ),
                event,
            ]
            if intent_event is not None:
                messages.append(intent_event)
            local_handle = self.runtime_controller.get(task.task_id) if self.runtime_controller else None
            if task.run_id or (local_handle is not None and not local_handle.done):
                return messages
            if task.status not in {"accepted", "running"}:
                return messages
        else:
            task = self.store.create_task(
                session_id,
                envelope.payload,
                task_id=task_id,
            )
            event = self._append_event(
                task.task_id,
                "task.accepted",
                {"task": task.to_dict()},
                correlation_id=task.task_id,
                causation_id=envelope.message_id,
            )
            intent_event = self._append_event(
                task.task_id,
                "intent.completed",
                {
                    "taskId": task.task_id,
                    "sessionId": session_id,
                    "source": "server",
                    "intentDecision": envelope.payload.get("intentDecision"),
                },
                correlation_id=task.task_id,
                causation_id=event.message_id,
            ) if envelope.payload.get("intentStage") == "server" else None
            messages = [
                Envelope.ack(
                    envelope.command_id or "",
                    envelope.command or "",
                    {"task": task.to_dict()},
                    session_id=session_id,
                    task_id=task.task_id,
                    correlation_id=task.task_id,
                ),
                event,
            ]
            if intent_event is not None:
                messages.append(intent_event)
        if task.run_id:
            self.store.register_run_attempt(
                task.task_id, task.run_id, status="starting",
                policy_version=str(envelope.payload.get("policyVersion") or ""),
            )
        if self.runtime_controller is not None:
            try:
                runtime_kwargs = envelope.payload.get("runtimeKwargs")
                prepare_run = getattr(self.runtime_controller, "prepare_run", None)
                if callable(prepare_run):
                    runtime_kwargs = prepare_run(task, runtime_kwargs)
                    prepared_run_id = str((runtime_kwargs or {}).get("run_id") or "").strip()
                    if prepared_run_id and not task.run_id:
                        self.store.assign_task_run(task.task_id, prepared_run_id)
                        self.store.register_run_attempt(
                            task.task_id, prepared_run_id,
                            status="starting",
                            policy_version=str(envelope.payload.get("policyVersion") or ""),
                        )
                        task = self.store.get_task(task.task_id) or task
                self.store.update_task_status(task.task_id, "running")
                if task.run_id and self.store.get_run_attempt(task.run_id):
                    self.store.update_run_attempt(
                        task.run_id, status="running", reason="submit",
                    )
                handle = self.runtime_controller.start(
                    task,
                    runtime_kwargs=runtime_kwargs,
                    event_sink=lambda event_type, payload: self._runtime_event_sink(
                        task.task_id, event_type, payload,
                    ),
                )
                if task.run_id != handle.run_id:
                    self.store.assign_task_run(task.task_id, handle.run_id)
                if self.store.get_run_attempt(handle.run_id) is None:
                    self.store.register_run_attempt(
                        task.task_id, handle.run_id,
                        status=self._handle_run_status(handle),
                        policy_version=str(envelope.payload.get("policyVersion") or ""),
                    )
                else:
                    self.store.update_run_attempt(
                        handle.run_id,
                        status=self._handle_run_status(handle),
                        reason="submit",
                    )
                # A run_factory-created run cannot be claimed before the
                # controller starts because its durable attempt does not yet
                # exist.  Claim it immediately after registration so a
                # second App Server cannot reconcile the same run.
                claim_run_lease = getattr(self.store, "claim_run_lease", None)
                if callable(claim_run_lease) and not handle.done:
                    controller_worker_id = getattr(self.runtime_controller, "worker_id", "")
                    controller_lease_sec = getattr(self.runtime_controller, "lease_sec", 60.0)
                    if not claim_run_lease(handle.run_id, controller_worker_id, controller_lease_sec):
                        self.runtime_controller.cancel(task.task_id)
                        raise RuntimeLeaseBusy(f"runtime lease is held for {handle.run_id}")
                task = self.store.get_task(task.task_id) or task
                messages[0] = Envelope.ack(
                    envelope.command_id or "",
                    envelope.command or "",
                    {"task": task.to_dict()},
                    session_id=session_id,
                    task_id=task.task_id,
                    correlation_id=task.task_id,
                )
            except RuntimeLeaseBusy as exc:
                self.store.update_task_status(task.task_id, "active_elsewhere")
                self._runtime_event(
                    task.task_id,
                    "runtime.lease_conflict",
                    {"taskId": task.task_id, "runId": task.run_id, "message": str(exc)},
                )
                task = self.store.get_task(task.task_id) or task
                messages[0] = Envelope.ack(
                    envelope.command_id or "",
                    envelope.command or "",
                    {"task": task.to_dict()},
                    session_id=session_id,
                    task_id=task.task_id,
                    correlation_id=task.task_id,
                )
            except Exception as exc:  # noqa: BLE001 - surface startup failure as a task event
                self.store.update_task_status(task.task_id, "failed")
                failed_task = self.store.get_task(task.task_id) or task
                if failed_task.run_id and self.store.get_run_attempt(failed_task.run_id):
                    self.store.update_run_attempt(
                        failed_task.run_id, status="failed", reason=str(exc),
                    )
                self._runtime_event(
                    task.task_id,
                    "run.error",
                    {"taskId": task.task_id, "errorType": type(exc).__name__, "message": str(exc)},
                )
        return messages

    def _apply_intent_stage(self, envelope: Envelope, session_id: str) -> Envelope:
        """Run the server-owned intent stage before creating a new task."""

        stage = self.intent_stage
        if stage is None:
            if self.require_intent_stage:
                raise ProtocolError("server-owned intent stage is required")
            return envelope
        stage_input = dict(envelope.payload)
        stage_input.setdefault("sessionId", session_id)
        try:
            decision = stage(stage_input)
        except ProtocolError:
            raise
        except Exception as exc:  # noqa: BLE001 - fail closed at protocol boundary
            raise ProtocolError(f"server intent stage failed: {exc}") from exc
        if not isinstance(decision, dict) or not str(decision.get("capability") or "").strip():
            raise ProtocolError("server intent stage returned an invalid decision")
        payload = dict(envelope.payload)
        # IntentStage may embed planDecision alongside the capability envelope.
        plan = decision.pop("planDecision", None) if isinstance(decision, dict) else None
        if plan is None and isinstance(decision, dict):
            plan = (decision.get("semanticEnvelope") or {}).get("planDecision")
        payload["intentDecision"] = decision
        if isinstance(plan, dict) and isinstance(plan.get("action"), dict):
            payload["planDecision"] = plan
        payload["intentStage"] = "server"
        return replace(envelope, payload=payload)

    @staticmethod
    def _reuse_persisted_intent(envelope: Envelope, task: Any) -> Envelope:
        """Pin a retry to the task's durable server decision."""

        stored = getattr(task, "input_payload", {}) or {}
        if "intentDecision" not in stored:
            return envelope
        payload = dict(envelope.payload)
        payload["intentDecision"] = stored["intentDecision"]
        if "intentStage" in stored:
            payload["intentStage"] = stored["intentStage"]
        if isinstance(stored.get("planDecision"), dict):
            payload["planDecision"] = stored["planDecision"]
        return replace(envelope, payload=payload)

    @staticmethod
    def _stable_command_task_id(command_id: str | None) -> str:
        """Derive a deterministic task identity for command replay.

        ``task.submit`` may crash after its Task row is committed but before
        the command result is committed.  A stable identity lets a later
        command-claim owner recover that row instead of creating a second
        runtime invocation.
        """
        if not command_id:
            return new_id("task")
        digest = hashlib.sha256(command_id.encode("utf-8")).hexdigest()[:32]
        return f"task-cmd-{digest}"

    def _task_resume(self, envelope: Envelope) -> list[Envelope]:
        task_id = self._task_id(envelope)
        task = self.store.get_task(task_id)
        if task is None:
            raise ProtocolError("task does not exist")
        self._assert_task_session(envelope, task.session_id)
        if task.status in TERMINAL_TASK_STATUSES or task.status in {"timeout", "expired"}:
            raise ProtocolError("terminal task cannot be resumed")
        if not task.run_id:
            raise ProtocolError("task has no durable run to resume")
        pending = self.store.list_pending_requests(task_id=task_id)
        if pending:
            raise ProtocolError("task has an unresolved approval request")
        if self.runtime_controller is None:
            raise ProtocolError("runtime controller is not configured")
        self.store.update_task_status(task_id, "running")
        if self.store.get_run_attempt(task.run_id):
            self.store.update_run_attempt(task.run_id, status="running", reason="resume")
        try:
            handle = self.runtime_controller.resume(
                task,
                event_sink=lambda event_type, payload: self._runtime_event_sink(task_id, event_type, payload),
            )
        except RuntimeLeaseBusy as exc:
            raise ProtocolError(f"runtime is active in another worker: {exc}") from exc
        except Exception as exc:  # noqa: BLE001 - runtime boundary must preserve recoverability
            self.store.update_task_status(task_id, "resume_blocked")
            if task.run_id and self.store.get_run_attempt(task.run_id):
                self.store.update_run_attempt(
                    task.run_id, status="resume_blocked", reason=str(exc),
                )
            raise ProtocolError(f"task resume failed: {exc}") from exc
        if handle.done:
            final_status = handle.status if handle.status in TERMINAL_TASK_STATUSES else "failed"
            self.store.update_task_status(task_id, final_status)
        if task.pending_request_id:
            pending_request = self.store.get_pending_request(task.pending_request_id)
            if pending_request is not None and pending_request.status == "resuming":
                complete_resolution = getattr(self.store, "complete_pending_request", None)
                if callable(complete_resolution):
                    complete_resolution(pending_request.request_id)
        task = self.store.get_task(task_id) or task
        if self.store.get_run_attempt(handle.run_id) is None:
            self.store.register_run_attempt(
                task_id, handle.run_id,
                status=self._handle_run_status(handle), reason="resume",
            )
        else:
            self.store.update_run_attempt(
                handle.run_id,
                status=self._handle_run_status(handle), reason="resume",
            )
        event = self._append_event(
            task_id, "task.resumed",
            {"task": task.to_dict(), "runId": handle.run_id, "reason": envelope.payload.get("reason", "manual")},
            causation_id=envelope.message_id,
        )
        return [
            Envelope.ack(
                envelope.command_id or "", envelope.command or "",
                {"task": task.to_dict(), "runId": handle.run_id},
                session_id=task.session_id, task_id=task_id,
            ),
            event,
        ]

    def reconcile_runtime_tasks(self, *, resume_orphans: bool = False) -> list[dict[str, Any]]:
        """Reconcile non-terminal protocol tasks with the local runtime controller.

        This is intentionally an explicit recovery boundary. A host should
        call it after it has established worker ownership/lease; blindly
        resuming every ``running`` task from an arbitrary second process could
        duplicate an external side effect. Pending approvals remain waiting,
        while an already-approved ``resuming`` request can be continued
        without asking the user to approve twice.
        """
        controller = self.runtime_controller
        if controller is None:
            return []
        list_tasks = getattr(self.store, "list_nonterminal_tasks", None)
        if not callable(list_tasks):
            return []
        outcomes: list[dict[str, Any]] = []
        for task in list_tasks():
            handle = controller.get(task.task_id)
            if handle is not None and not handle.done:
                outcomes.append({"taskId": task.task_id, "status": "active", "runId": handle.run_id})
                continue
            pending = (
                self.store.get_pending_request(task.pending_request_id)
                if task.pending_request_id else None
            )
            if pending is not None and pending.status == "pending":
                outcomes.append({
                    "taskId": task.task_id, "status": "awaiting_approval",
                    "requestId": pending.request_id,
                })
                continue
            if not resume_orphans:
                outcomes.append({
                    "taskId": task.task_id, "status": "resume_required",
                    "runId": task.run_id or None,
                })
                continue
            if not task.run_id:
                outcomes.append({"taskId": task.task_id, "status": "orphaned_no_run"})
                continue
            try:
                self.store.update_task_status(task.task_id, "running")
                handle = controller.resume(
                    task,
                    event_sink=lambda event_type, payload, task_id=task.task_id: self._runtime_event_sink(
                        task_id, event_type, payload,
                    ),
                )
                if pending is not None and pending.status == "resuming":
                    complete_resolution = getattr(self.store, "complete_pending_request", None)
                    if callable(complete_resolution):
                        complete_resolution(pending.request_id)
                attempt = self.store.get_run_attempt(handle.run_id)
                if attempt is not None:
                    self.store.update_run_attempt(
                        handle.run_id,
                        status=self._handle_run_status(handle),
                        reason="process_reconcile",
                    )
                self._append_event(
                    task.task_id,
                    "task.resumed",
                    {
                        "task": (self.store.get_task(task.task_id) or task).to_dict(),
                        "runId": handle.run_id,
                        "reason": "process_reconcile",
                    },
                    correlation_id=task.task_id,
                )
                outcomes.append({
                    "taskId": task.task_id, "status": "resumed", "runId": handle.run_id,
                })
            except RuntimeLeaseBusy as exc:
                outcomes.append({
                    "taskId": task.task_id, "status": "active_elsewhere",
                    "runId": task.run_id, "error": str(exc)[:500],
                })
            except Exception as exc:  # noqa: BLE001 - keep recovery state durable
                self.store.update_task_status(task.task_id, "resume_blocked")
                if task.run_id and self.store.get_run_attempt(task.run_id):
                    self.store.update_run_attempt(
                        task.run_id, status="resume_blocked", reason=str(exc),
                    )
                self._append_event(
                    task.task_id,
                    "runtime.reconcile_failed",
                    {"runId": task.run_id, "errorType": type(exc).__name__, "message": str(exc)[:500]},
                    correlation_id=task.task_id,
                )
                outcomes.append({
                    "taskId": task.task_id, "status": "resume_blocked",
                    "runId": task.run_id, "error": str(exc)[:500],
                })
        return outcomes

    def _task_get(self, envelope: Envelope) -> list[Envelope]:
        task_id = self._task_id(envelope)
        task = self.store.get_task(task_id)
        if task is None:
            raise ProtocolError("task does not exist")
        self._assert_task_session(envelope, task.session_id)
        return [
            Envelope.ack(
                envelope.command_id or "",
                envelope.command or "",
                {"task": task.to_dict()},
                session_id=task.session_id,
                task_id=task_id,
            )
        ]

    def _task_interrupt(self, envelope: Envelope) -> list[Envelope]:
        task_id = self._task_id(envelope)
        task = self.store.get_task(task_id)
        if task is None:
            raise ProtocolError("task does not exist")
        self._assert_task_session(envelope, task.session_id)
        if self.runtime_controller is not None:
            self.runtime_controller.cancel(task_id)
        if task.status not in TERMINAL_TASK_STATUSES:
            task = self.store.update_task_status(task_id, "cancelled")
            if task.run_id and self.store.get_run_attempt(task.run_id):
                self.store.update_run_attempt(
                    task.run_id, status="cancelled", reason="task_interrupt",
                )
            event = self._append_event(
                task_id,
                "task.status_changed",
                {"status": task.status, "reason": envelope.payload.get("reason", "interrupted")},
                causation_id=envelope.message_id,
            )
        else:
            event = None
        messages = [
            Envelope.ack(
                envelope.command_id or "",
                envelope.command or "",
                {"task": task.to_dict()},
                status="completed",
                session_id=task.session_id,
                task_id=task_id,
            )
        ]
        if event is not None:
            messages.append(event)
        return messages

    def _task_steer(self, envelope: Envelope) -> list[Envelope]:
        task_id = self._task_id(envelope)
        task = self.store.get_task(task_id)
        if task is None:
            raise ProtocolError("task does not exist")
        self._assert_task_session(envelope, task.session_id)
        if self.runtime_controller is not None:
            message = envelope.payload.get("message") or envelope.payload.get("instruction")
            if not isinstance(message, str) or not message.strip():
                raise ProtocolError("steer message is required")
            try:
                self.runtime_controller.steer(
                    task_id,
                    message,
                    input_id=envelope.payload.get("inputId"),
                )
            except ValueError as exc:
                raise ProtocolError(str(exc)) from exc
        event = self._append_event(
            task_id,
            "task.steered",
            {"input": envelope.payload},
            causation_id=envelope.message_id,
        )
        return [
            Envelope.ack(
                envelope.command_id or "",
                envelope.command or "",
                {"taskId": task_id},
                session_id=task.session_id,
                task_id=task_id,
            ),
            event,
        ]

    def _runtime_event(
        self,
        task_id: str,
        event_type: str,
        payload: dict[str, Any],
        *,
        source_sequence: int | None = None,
    ) -> None:
        """Persist one runtime event and project terminal runtime state."""

        if event_type == "run.end":
            status = str(payload.get("status") or "completed")
            status = "cancelled" if status in {"cancelled", "canceled"} else status
            status = status if status in (
                TERMINAL_TASK_STATUSES
                | {"running", "awaiting_execution", "awaiting_confirmation", "awaiting_user", "resume_blocked"}
            ) else "completed"
            self.store.update_task_status(task_id, status)
            task = self.store.get_task(task_id)
            if task and task.status == status and task.run_id and self.store.get_run_attempt(task.run_id):
                self.store.update_run_attempt(task.run_id, status=status)
        elif event_type == "run.error":
            self.store.update_task_status(task_id, "failed")
            task = self.store.get_task(task_id)
            if task and task.status == "failed" and task.run_id and self.store.get_run_attempt(task.run_id):
                self.store.update_run_attempt(task.run_id, status="failed", reason=str(payload.get("message") or ""))
        elif event_type in {"run.cancelled", "task.cancelled"}:
            self.store.update_task_status(task_id, "cancelled")
            task = self.store.get_task(task_id)
            if task and task.status == "cancelled" and task.run_id and self.store.get_run_attempt(task.run_id):
                self.store.update_run_attempt(task.run_id, status="cancelled")
        elif event_type == "run.interrupted":
            # Lease loss is deliberately recoverable: the stale worker must
            # stop, while a later reconciler may resume the durable run.
            self.store.update_task_status(task_id, "interrupted")
            task = self.store.get_task(task_id)
            if task and task.status == "interrupted" and task.run_id and self.store.get_run_attempt(task.run_id):
                self.store.update_run_attempt(
                    task.run_id, status="interrupted",
                    reason=str(payload.get("reason") or "runtime_interrupted"),
                )
        task = self.store.get_task(task_id)
        if task and task.run_id:
            attempt = self.store.get_run_attempt(task.run_id)
            if attempt is not None:
                payload = {**payload, "runId": task.run_id, "attempt": attempt["attempt"]}
        append = (
            self._append_event_with_projection
            if event_type in {"widget.emit", "widget.patch"}
            else self._append_event
        )
        append(
            task_id, event_type, payload,
            correlation_id=task_id, source_sequence=source_sequence,
        )
        # Explicit memory projection is fail-open and never invents portfolio numbers.
        if event_type in {"widget.emit", "run.verdict"}:
            try:
                from lumavest.db.memory_projector import project_runtime_event

                project_runtime_event(
                    event_type,
                    payload,
                    session_id=getattr(task, "session_id", None) if task else None,
                    task_id=task_id,
                    run_id=getattr(task, "run_id", None) if task else payload.get("runId"),
                )
            except Exception:  # noqa: BLE001 - event path must remain available
                logger.warning("LASP memory projection skipped for %s", event_type, exc_info=True)

    def _runtime_event_sink(
        self,
        task_id: str,
        event_type: str,
        payload: dict[str, Any],
    ) -> None:
        if event_type == "approval.request":
            self.request_runtime_approval(task_id, dict(payload))
            return
        source_sequence = payload.get("sequence")
        if (
            not isinstance(source_sequence, int)
            or isinstance(source_sequence, bool)
            or source_sequence < 1
        ):
            source_sequence = None
        self._runtime_event(
            task_id, event_type, payload, source_sequence=source_sequence,
        )

    @staticmethod
    def _handle_run_status(handle: Any) -> str:
        """Keep durable run status aligned when a runtime pauses asynchronously."""

        status = str(getattr(handle, "status", "") or "")
        if status in TERMINAL_TASK_STATUSES or status in {
            "running", "awaiting_execution", "awaiting_confirmation", "awaiting_user", "resume_blocked",
        }:
            return status
        return "running"

    def _task_events_replay(self, envelope: Envelope) -> list[Envelope]:
        task_id = self._task_id(envelope)
        task = self.store.get_task(task_id)
        if task is None:
            raise ProtocolError("task does not exist")
        self._assert_task_session(envelope, task.session_id)
        after_sequence = envelope.payload.get("afterSequence", 0)
        first_sequence, last_sequence = self.store.event_bounds(task_id)
        cursor_gap = (
            first_sequence is not None
            and isinstance(after_sequence, int)
            and not isinstance(after_sequence, bool)
            and after_sequence < first_sequence - 1
        )
        events = self.store.replay_events(task_id, after_sequence)
        messages: list[Envelope] = [
            Envelope.ack(
                envelope.command_id or "",
                envelope.command or "",
                {
                    "taskId": task_id,
                    "afterSequence": after_sequence,
                    "nextSequence": task.event_cursor,
                    "count": len(events),
                    "resyncRequired": cursor_gap,
                    "earliestSequence": first_sequence,
                    "latestSequence": last_sequence,
                },
                session_id=task.session_id,
                task_id=task_id,
            )
        ]
        if cursor_gap:
            messages.append(
                Envelope.event(
                    "connection.resync_required",
                    {
                        "taskId": task_id,
                        "afterSequence": after_sequence,
                        "earliestSequence": first_sequence,
                        "latestSequence": last_sequence,
                        "reason": "event_cursor_gap",
                    },
                    session_id=task.session_id,
                    task_id=task_id,
                )
            )
        else:
            messages.extend(events)
        return messages

    def _task_events_subscribe(self, envelope: Envelope) -> list[Envelope]:
        """Acknowledge a durable event subscription and return its catch-up."""

        messages = self._task_events_replay(envelope)
        messages[0] = Envelope.ack(
            envelope.command_id or "",
            envelope.command or "",
            {
                **messages[0].payload,
                "follow": True,
            },
            session_id=messages[0].session_id,
            task_id=messages[0].task_id,
            correlation_id=messages[0].correlation_id,
        )
        return messages

    def _approval_respond(self, envelope: Envelope) -> list[Envelope]:
        request_id = str(envelope.payload.get("requestId") or "")
        decision = str(envelope.payload.get("decision") or "")
        request = self.store.get_pending_request(request_id)
        if request is None:
            raise ProtocolError("approval request does not exist")
        self._assert_task_session(envelope, request.session_id)
        expires_at = request.payload.get("expiresAt") or request.expires_at
        try:
            if expires_at is not None and float(expires_at) <= time():
                raise ProtocolError("approval request has expired")
        except (TypeError, ValueError):
            # ISO timestamps and opaque provider timestamps are retained for
            # audit; only numeric runtime TTLs are locally enforceable here.
            pass
        for request_key, response_key in (
            ("approvalId", "approvalId"), ("actionId", "actionId"),
            ("argsDigest", "argsDigest"), ("decisionId", "decisionId"),
        ):
            expected = request.payload.get(request_key)
            supplied = envelope.payload.get(response_key)
            if expected and supplied and str(expected) != str(supplied):
                raise ProtocolError(f"approval {response_key} does not match the pending action")
        recovery_kind = request.payload.get("kind")
        is_execution_recovery = recovery_kind in {
            "tool_execution_unknown", "node_execution_unknown",
        }
        allowed_decisions = (
            {"mark_succeeded", "allow_retry"}
            if is_execution_recovery else {"approved", "rejected"}
        )
        if decision not in allowed_decisions:
            if is_execution_recovery:
                raise ProtocolError("execution recovery decision must be mark_succeeded or allow_retry")
            raise ProtocolError("approval decision must be approved or rejected")
        if request.status != "pending":
            return [
                Envelope.ack(
                    envelope.command_id or "",
                    envelope.command or "",
                    {"request": request.to_dict()},
                    status="completed",
                    session_id=request.session_id,
                    task_id=request.task_id,
                )
            ]
        is_native_runtime = (
            self.approval_resolver is not None
            and not envelope.payload.get("legacyRunId")
        )
        if is_native_runtime:
            begin_resolution = getattr(self.store, "begin_pending_request_resolution", None)
            if not callable(begin_resolution):
                raise ProtocolError("approval store does not support resumable resolution")
            was_resuming = request.status == "resuming"
            request = begin_resolution(
                request_id,
                {
                    "decision": decision,
                    "reason": envelope.payload.get("reason"),
                    "result": envelope.payload.get("result"),
                },
            )
            if was_resuming:
                # Another command is already starting the same resume. The
                # durable state, rather than a second worker, is authoritative.
                existing_response = request.response or {}
                if existing_response.get("decision") != decision:
                    raise ProtocolError("approval request is already being resumed")
                return [
                    Envelope.ack(
                        envelope.command_id or "",
                        envelope.command or "",
                        {"request": request.to_dict()},
                        status="accepted",
                        session_id=request.session_id,
                        task_id=request.task_id,
                    )
                ]
            try:
                self.approval_resolver(
                    request,
                    decision,
                    envelope.payload.get("reason"),
                )
            except Exception as exc:  # noqa: BLE001 - resolver boundary must roll back state
                fail_resolution = getattr(self.store, "fail_pending_request_resume", None)
                if callable(fail_resolution):
                    fail_resolution(request_id, str(exc))
                raise ProtocolError(f"approval resolution failed: {exc}") from exc
        else:
            request = self.store.resolve_pending_request(
                request_id,
                {"decision": decision, "reason": envelope.payload.get("reason")},
            )
        task = self.store.get_task(request.task_id)
        if task is None:
            raise ProtocolError("approval task does not exist")
        if task.run_id and self.store.get_run_attempt(task.run_id):
            if is_execution_recovery:
                self.store.update_run_attempt(
                    task.run_id,
                    status="running" if decision in {"mark_succeeded", "allow_retry"} else "failed",
                    side_effect_state="succeeded" if decision == "mark_succeeded" else "none",
                )
            elif decision == "approved":
                self.store.update_run_attempt(task.run_id, status="running")
        if (
            is_native_runtime
            and decision in {"approved", "mark_succeeded", "allow_retry"}
            and self.runtime_controller is not None
        ):
            try:
                self.runtime_controller.resume(task, event_sink=lambda event_type, payload: self._runtime_event_sink(
                    task.task_id, event_type, payload,
                ))
            except RuntimeLeaseBusy as exc:
                raise ProtocolError(f"runtime is active in another worker: {exc}") from exc
            except Exception as exc:  # noqa: BLE001 - runtime boundary must remain recoverable
                self.store.update_task_status(task.task_id, "resume_blocked")
                if task.run_id and self.store.get_run_attempt(task.run_id):
                    self.store.update_run_attempt(
                        task.run_id, status="resume_blocked", reason=str(exc),
                    )
                # Keep the request in `resuming`: a later task.resume can
                # retry the worker without asking the user to approve twice.
                raise ProtocolError(f"approval resume failed: {exc}") from exc
        elif is_native_runtime and decision == "rejected":
            self.store.update_task_status(task.task_id, "failed")
            self._runtime_event(
                task.task_id,
                "run.error",
                {
                    "runId": task.run_id,
                    "status": "failed",
                    "phase": "failed",
                    "message": envelope.payload.get("reason") or "审批被拒绝",
                    "reason": "approval_rejected",
                },
            )
        if is_native_runtime:
            complete_resolution = getattr(self.store, "complete_pending_request", None)
            if not callable(complete_resolution):
                raise ProtocolError("approval store does not support completion")
            request = complete_resolution(request_id)
        event = self._append_event(
            request.task_id,
            "approval.resolved",
            {
                "requestId": request_id,
                "approvalId": request.payload.get("approvalId"),
                "actionId": request.payload.get("actionId"),
                "argsDigest": request.payload.get("argsDigest"),
                "decision": decision,
                "response": request.response,
                "status": request.status,
            },
            causation_id=envelope.message_id,
        )
        return [
            Envelope.ack(
                envelope.command_id or "",
                envelope.command or "",
                {"request": request.to_dict()},
                session_id=request.session_id,
                task_id=request.task_id,
            ),
            event,
        ]

    @staticmethod
    def _session_id(envelope: Envelope) -> str:
        session_id = envelope.session_id or envelope.payload.get("sessionId")
        if not isinstance(session_id, str) or not session_id.strip():
            raise ProtocolError("sessionId is required")
        return session_id

    @staticmethod
    def _task_id(envelope: Envelope) -> str:
        task_id = envelope.task_id or envelope.payload.get("taskId")
        if not isinstance(task_id, str) or not task_id.strip():
            raise ProtocolError("taskId is required")
        return task_id

    def _assert_task_session(self, envelope: Envelope, session_id: str) -> None:
        supplied = envelope.session_id or envelope.payload.get("sessionId")
        if supplied is not None and supplied != session_id:
            raise ProtocolError("task does not belong to session")

    @staticmethod
    def _error(
        envelope: Envelope,
        code: str,
        message: str,
    ) -> Envelope:
        return AppServer._error_from_ids(
            message_id=envelope.message_id,
            command_id=envelope.command_id,
            command=envelope.command,
            code=code,
            message=message,
        )

    @staticmethod
    def _error_from_ids(
        *,
        message_id: str | None,
        command_id: str | None,
        command: str | None,
        code: str,
        message: str,
    ) -> Envelope:
        return Envelope(
            message_type="ack",
            message_id=message_id or new_id("msg"),
            command_id=command_id or new_id("cmd"),
            command=command,
            payload={"status": "rejected"},
            error={"code": code, "message": message},
        )
