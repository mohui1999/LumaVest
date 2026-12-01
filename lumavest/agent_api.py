"""Local Agent API: uploads, runs, confirmation, replay and memories."""
import json
import asyncio
import logging
import secrets
import time
import uuid
from typing import Any
from fastapi import APIRouter, HTTPException, Request, Depends, WebSocket, Query
from urllib.parse import urlparse
from fastapi.responses import FileResponse, Response
from lumavest import attachments, config, paths
from lumavest.db import store, agent_store
from lumavest.orchestrator import control
from lumavest.llm import LLMGateway
from lumavest.agent_runtime import commit_preview as commit_runtime_preview
from lumavest.agent_runtime import edit_preview as edit_runtime_preview
from lumavest.agent_runtime import build_metrics_exporter
from lumavest.agent_runtime.registry import build_configured_registry
from lumavest.agent_runtime import SqliteAsyncExecutionEnvironment
from lumavest.agent_runtime import to_persisted_status
from lumavest.agent_runtime import attach_semantic_envelope, build_semantic_envelope
from lumavest.agent_runtime import Approval, CommandAck
from lumavest.agent_runtime import RunView
from lumavest.agent_runtime.replay import ReplaySpan, replay_production
from lumavest.agent_runtime.metadata import canonical_runtime_metadata
from lumavest.tools import args_digest
from lumavest.llm import LLMGateway
from lumavest.app_server import (
    AppServer, Envelope, LegacyCommandAdapter, SqliteProtocolStore,
    RuntimeController, WebSocketConnection, build_event_broker,
    build_slo_recorder,
    AuthorizationDenied, ProtocolError,
    TenantAuthorizationPolicy,
    IdentityError, build_identity_provider,
    sync_run_events_to_lasp,
    build_audit_archive_sink,
)
from lumavest.app_server.session_projection import (
    close_projected_session,
    create_projected_session,
    project_session_list,
    rename_projected_session,
    session_exists,
)


_LASP_PROTOCOL_SERVER = None
_LASP_PROTOCOL_RECOVERY_DONE = False
logger = logging.getLogger(__name__)


def _validate_pending_policy_binding(state: dict[str, Any], pending: dict[str, Any],
                                     last_action: dict[str, Any], action_id: str) -> dict[str, Any]:
    """Validate a stored decision before converting approval into execution."""
    decision = pending.get("policyDecision") or state.get("policy_decision")
    if not decision:
        # Legacy checkpoints predate the unified contract and remain readable;
        # their existing action/args validation still applies.
        return {}
    if not isinstance(decision, dict) or decision.get("allowed") is not True:
        raise ValueError("待审批 action 没有允许执行的策略决策")
    decision_action = decision.get("action") or {}
    stored_action_id = str(decision_action.get("actionId") or "").strip()
    if stored_action_id and stored_action_id != action_id:
        raise ValueError("策略决策与待审批 action 不一致")
    actual_args_digest = args_digest(last_action.get("args") or {})
    for expected in (pending.get("argsDigest"), decision_action.get("argsDigest")):
        if expected and str(expected) != actual_args_digest:
            raise ValueError("策略决策与待审批参数不一致")
    if not str(decision.get("decisionId") or decision.get("decision_id") or "").strip():
        raise ValueError("策略决策缺少 decisionId，拒绝恢复")
    return decision


def _create_lasp_runtime_run(query: str, session_id: str) -> str:
    """Return a native LASP run identity without writing legacy ``agent_runs``."""

    del query, session_id
    return f"run-{uuid.uuid4().hex}"


def _load_recovery_checkpoint(checkpoint_store: Any, run_id: str) -> tuple[dict, dict, str]:
    """Normalize RuntimeStore and legacy AgentStore checkpoint shapes."""

    load_checkpoint = getattr(checkpoint_store, "load_checkpoint", None)
    if not callable(load_checkpoint):
        raise ValueError("运行恢复存储不可用")
    try:
        payload, status = load_checkpoint(run_id)
    except ValueError as error:
        raise ValueError(str(error)) from error
    if not isinstance(payload, dict):
        raise ValueError("运行 checkpoint 格式无效")
    if isinstance(payload.get("state"), dict):
        return payload, payload["state"], str(status)
    return payload, payload, str(status)


def _save_recovery_checkpoint(
    checkpoint_store: Any,
    run_id: str,
    payload: dict,
    status: str,
) -> None:
    save_checkpoint = getattr(checkpoint_store, "save_checkpoint", None)
    if callable(save_checkpoint):
        save_checkpoint(run_id, payload, status)
        return
    checkpoint = getattr(checkpoint_store, "checkpoint", None)
    if callable(checkpoint):
        checkpoint(run_id, payload, status)
        return
    raise ValueError("运行恢复存储不可用")


def _resolve_tool_execution_checkpoint(
    run_id: str,
    decision: str,
    result: dict | None = None,
    *,
    checkpoint_store: Any = None,
    event_writer: Any = None,
) -> dict:
    """Resolve a claimed tool whose external outcome is unknown.

    This is the single state transition used by both the legacy REST endpoint
    and the native LASP approval server request.  Keeping the checkpoint and
    execution-record updates together prevents the two control planes from
    drifting apart during recovery.
    """

    if decision not in {"mark_succeeded", "allow_retry"}:
        raise ValueError("无效的工具恢复决策")
    checkpoint_store = checkpoint_store or agent_store
    resolve_tool_execution = getattr(checkpoint_store, "resolve_tool_execution", None)
    if not callable(resolve_tool_execution):
        raise ValueError("运行恢复存储不可用")
    envelope, state, status = _load_recovery_checkpoint(checkpoint_store, run_id)
    recovery = state.get("tool_execution_recovery") if isinstance(state, dict) else None
    if status != "awaiting_confirmation" or not isinstance(recovery, dict):
        raise ValueError("运行当前没有待恢复的工具调用")
    if decision == "mark_succeeded":
        resolved_result = result if isinstance(result, dict) else {
            "ok": True, "data": None, "manuallyConfirmed": True,
        }
        if resolve_tool_execution(
            run_id, recovery["idempotencyKey"], decision, resolved_result,
        ) != 1:
            raise ValueError("工具恢复状态已被其他请求处理")
        state["last_tool_result"] = resolved_result
        state["last_action_status"] = "completed"
        state["tool_execution_resolution"] = {
            "decision": decision, "actionId": recovery["actionId"],
        }
    else:
        if resolve_tool_execution(
            run_id, recovery["idempotencyKey"], decision,
        ) != 1:
            raise ValueError("工具恢复状态已被其他请求处理")
        state["tool_execution_resolution"] = {
            "decision": decision, "actionId": recovery["actionId"],
        }
    state.pop("tool_execution_recovery", None)
    state["approved_action"] = state.get("last_action")
    if isinstance(state["approved_action"], dict):
        state["approved_action"]["actionId"] = recovery["actionId"]
    _save_recovery_checkpoint(
        checkpoint_store, run_id, envelope, "awaiting_confirmation",
    )
    event_payload = {
        "runId": run_id, "tool": recovery["tool"],
        "actionId": recovery["actionId"], "decision": decision,
    }
    if event_writer is not None:
        event_writer("tool.execution_resolved", event_payload)
    else:
        agent_store.event(run_id, "tool.execution_resolved", event_payload)
    return recovery


def _resolve_node_execution_checkpoint(
    run_id: str,
    decision: str,
    result: dict | None = None,
    *,
    checkpoint_store: Any = None,
    event_writer: Any = None,
) -> dict:
    """Resolve a non-idempotent workflow node whose worker outcome is unknown."""

    if decision not in {"mark_succeeded", "allow_retry"}:
        raise ValueError("无效的节点恢复决策")
    checkpoint_store = checkpoint_store or agent_store
    envelope, state, status = _load_recovery_checkpoint(checkpoint_store, run_id)
    recovery = state.get("execution_recovery") if isinstance(state, dict) else None
    if status != "resume_blocked" or not isinstance(recovery, dict):
        raise ValueError("运行当前没有待恢复的节点执行")
    task_id = str(recovery.get("taskId") or "").strip()
    node = str((state.get("current_node") if isinstance(state, dict) else "") or "").strip()
    if not task_id or not node:
        raise ValueError("节点恢复信息不完整")
    manual_result = result if isinstance(result, dict) else {}
    if decision == "mark_succeeded" and not isinstance(manual_result, dict):
        raise ValueError("节点恢复结果必须是对象")
    state["execution_recovery_resolution"] = {
        "decision": decision, "taskId": task_id, "node": node,
        "result": manual_result if decision == "mark_succeeded" else {},
    }
    state.pop("execution_recovery", None)
    _save_recovery_checkpoint(
        checkpoint_store, run_id, envelope, "resume_blocked",
    )
    event_payload = {
        "runId": run_id, "node": node, "taskId": task_id,
        "decision": decision,
    }
    if event_writer is not None:
        event_writer("node.execution_resolved", event_payload)
    else:
        agent_store.event(run_id, "node.execution_resolved", event_payload)
    return {"node": node, "taskId": task_id, "decision": decision}


def _resolve_native_lasp_approval(request, decision: str, reason: str | None) -> None:
    """Reconcile a native LASP approval with the runtime checkpoint."""

    server = _lasp_server()
    task = server.store.get_task(request.task_id)
    run_id = str(task.run_id if task is not None else "")
    if not run_id:
        raise ValueError("approval task has no durable run")
    runtime_store = server.runtime_store
    event_writer = lambda event_type, payload: server._runtime_event(  # noqa: SLF001
        request.task_id, event_type, payload,
    )
    if request.payload.get("kind") == "tool_execution_unknown":
        if decision not in {"mark_succeeded", "allow_retry"}:
            raise ValueError("工具恢复请求只接受 mark_succeeded 或 allow_retry")
        _resolve_tool_execution_checkpoint(
            run_id,
            decision,
            (request.response or {}).get("result") if isinstance(request.response, dict)
            else request.payload.get("result"),
            checkpoint_store=runtime_store,
            event_writer=event_writer,
        )
        return
    if request.payload.get("kind") == "node_execution_unknown":
        if decision not in {"mark_succeeded", "allow_retry"}:
            raise ValueError("节点恢复请求只接受 mark_succeeded 或 allow_retry")
        _resolve_node_execution_checkpoint(
            run_id,
            decision,
            (request.response or {}).get("result") if isinstance(request.response, dict)
            else request.payload.get("result"),
            checkpoint_store=runtime_store,
            event_writer=event_writer,
        )
        return
    try:
        envelope, status = runtime_store.load_checkpoint(run_id)
    except ValueError as error:
        raise ValueError(str(error)) from error
    if status != "awaiting_confirmation" or not isinstance(envelope.get("state"), dict):
        raise ValueError("runtime is not waiting for approval")
    state = envelope["state"]
    pending = state.get("approval_request") or state.get("pending_approval") or {}
    tool_id = str(pending.get("tool") or request.payload.get("tool") or "").strip()
    action_id = str(pending.get("actionId") or request.payload.get("actionId") or "").strip()
    last_action = state.get("last_action") or {}
    try:
        policy_decision = _validate_pending_policy_binding(
            state, pending, last_action, action_id,
        )
    except ValueError as error:
        raise ValueError(str(error)) from None
    if not tool_id:
        raise ValueError("approval request has no tool")
    approval_id = str(
        pending.get("approvalId") or request.request_id or f"approval:{run_id}:{action_id or tool_id}"
    )
    approval_claim = runtime_store.claim_approval(
        run_id, approval_id, action_id or f"tool:{tool_id}", tool_id,
    )
    if approval_claim.get("status") != "claimed":
        raise ValueError("approval request was already processed")
    if decision == "approved":
        approved = set(state.get("approved_tools") or [])
        approved.add(tool_id)
        state["approved_tools"] = sorted(approved)
        last_action = state.get("last_action") or {}
        if action_id:
            state["approved_action"] = {
                "kind": last_action.get("kind", "tool"),
                "name": last_action.get("name", tool_id),
                "args": last_action.get("args") or {},
                "reason": last_action.get("reason") or "",
                "actionId": action_id,
            }
        state.pop("approval_request", None)
        state.pop("pending_approval", None)
        if runtime_store.complete_approval(
            run_id, approval_id, approval_claim["claimToken"], "approved",
        ) != 1:
            raise ValueError("approval state could not be committed")
        runtime_store.save_checkpoint(run_id, envelope, "awaiting_confirmation")
        event_writer("approval.granted", {
            "runId": run_id, "tool": tool_id, "actionId": action_id,
            "decisionId": policy_decision.get("decisionId", ""),
            "policyVersion": policy_decision.get("policyVersion", ""),
        })
        return
    state.pop("approval_request", None)
    state.pop("pending_approval", None)
    state["approval_rejection"] = {"tool": tool_id, "reason": reason or "user rejected approval"}
    if runtime_store.complete_approval(
        run_id, approval_id, approval_claim["claimToken"], "rejected", reason,
    ) != 1:
        raise ValueError("approval state could not be committed")
    runtime_store.save_checkpoint(run_id, envelope, "failed")
    event_writer("approval.rejected", {
        "runId": run_id, "tool": tool_id, "reason": reason or "user rejected approval",
    })


def _protocol_store():
    """Return the LASP Protocol Store, or None if the App Server is unavailable."""
    try:
        return _lasp_server().store
    except Exception:  # noqa: BLE001 - REST session projection must degrade safely
        logger.warning("LASP Protocol Store unavailable for session projection", exc_info=True)
        return None


def _runtime_store():
    """Return the LASP RuntimeStore projection, or None when unavailable."""
    try:
        return getattr(_lasp_server(), "runtime_store", None)
    except Exception:  # noqa: BLE001 - listing can proceed without checkpoint enrichment
        return None


def _lasp_server() -> AppServer:
    """Return the process-local facade over the durable LASP protocol store."""
    global _LASP_PROTOCOL_SERVER, _LASP_PROTOCOL_RECOVERY_DONE
    if _LASP_PROTOCOL_SERVER is None:
        runtime_cfg = config.load()
        _LASP_PROTOCOL_SERVER = AppServer(
            SqliteProtocolStore(),
            runtime_controller=RuntimeController(run_factory=_create_lasp_runtime_run),
            intent_stage=_native_lasp_intent_stage,
            require_intent_stage=True,
            event_broker=build_event_broker(runtime_cfg.app_server),
            metrics_exporter=build_metrics_exporter(runtime_cfg),
            slo_recorder=build_slo_recorder(runtime_cfg.app_server),
            approval_resolver=_resolve_native_lasp_approval,
            authorization_policy=TenantAuthorizationPolicy(
                mode=runtime_cfg.app_server.authorization_mode,
                principal_grants=runtime_cfg.app_server.authorization_principals,
            ),
            identity_provider=build_identity_provider(runtime_cfg.app_server),
            default_auth_context={
                "principalId": "local-api",
                "authenticated": True,
                "scopes": ["*"],
            },
        )
        retention_days = runtime_cfg.app_server.authorization_audit_retention_days
        archive_path = runtime_cfg.app_server.authorization_audit_archive_path
        archive = getattr(_LASP_PROTOCOL_SERVER.store, "archive_authorization_audit", None)
        if retention_days > 0 and callable(archive):
            archive(
                retention_days=retention_days,
                archive_path=archive_path or "",
                archive_sink=build_audit_archive_sink(runtime_cfg.app_server),
            )
    ensure_schema = getattr(_LASP_PROTOCOL_SERVER.store, 'ensure_schema', None)
    if callable(ensure_schema):
        ensure_schema()
    if not _LASP_PROTOCOL_RECOVERY_DONE:
        # Reconcile only after the durable schema is ready.  The lease-bound
        # RuntimeController makes this safe when another process is still
        # executing a run; pending approvals remain pending and interrupted
        # runs can be resumed without asking for approval again.
        reconcile = getattr(_LASP_PROTOCOL_SERVER, "reconcile_runtime_tasks", None)
        if callable(reconcile):
            try:
                outcomes = reconcile(resume_orphans=True)
                logger.info("LASP runtime startup reconciliation completed: %s", outcomes)
                _LASP_PROTOCOL_RECOVERY_DONE = not any(
                    outcome.get("status") == "resume_blocked"
                    for outcome in outcomes
                    if isinstance(outcome, dict)
                )
            except Exception:
                logger.exception("LASP runtime startup reconciliation failed")
                # Recovery is durable and retriable; one unavailable worker
                # must not make the entire API unavailable.  Keep the flag
                # false so the next control-plane access retries it.
    return _LASP_PROTOCOL_SERVER


def _native_lasp_intent_stage(payload: dict[str, Any]) -> dict[str, Any]:
    """Classify the user turn with the Intent LLM and bind a fixed plan.

    Client-supplied intentDecision is overwritten so forged routes cannot
    freeze execution. Planner ReAct is retired — HybridRuntime only executes
    the planDecision derived here.
    """

    from lumavest.orchestrator.route import route_capability
    from lumavest.agent_runtime.intent_plan import plan_from_intent
    from lumavest.orchestrator.context import assemble_session_context

    query = str(
        payload.get("query")
        or payload.get("text")
        or payload.get("prompt")
        or ""
    ).strip()
    images = payload.get("images") or []
    if isinstance(images, str):
        images = [images]
    has_image = bool(
        payload.get("hasImage")
        or payload.get("imageRef")
        or images
    )
    if not query and not has_image:
        raise ProtocolError("请输入需求或上传图片")

    cfg = config.load(reload=True)
    session_id = str(payload.get("sessionId") or "").strip() or None
    history = []
    if session_id:
        try:
            history = list((assemble_session_context(session_id, cfg).get("messages") or []))
        except Exception:  # noqa: BLE001 - intent must still classify without history
            history = []

    def _llm_ready() -> bool:
        if cfg.llm.api_key or any(p.api_key for p in cfg.llm.providers):
            return True
        bases = [cfg.llm.base_url, *(p.base_url for p in cfg.llm.providers)]
        return any(
            base and any(host in str(base).lower() for host in ("127.0.0.1", "localhost", "[::1]"))
            for base in bases
        )

    if not _llm_ready():
        raise ProtocolError("尚未配置 LLM，无法进行意图识别")
    gateway = LLMGateway(
        cfg,
        session_id=session_id,
        provider_id=payload.get("providerId"),
        model=payload.get("model"),
    )
    try:
        decision = route_capability(
            query,
            gw=gateway,
            has_image=has_image,
            prefer_llm=True,
            history=history,
        )
    except RuntimeError as error:
        raise ProtocolError(str(error) or "LLM 意图识别失败") from error

    decision = {**decision, "source": "intent_llm"}
    try:
        envelope = attach_semantic_envelope(decision)
    except ValueError as error:
        raise ProtocolError(f"意图信封无效：{error}") from error
    envelope["planDecision"] = plan_from_intent(
        envelope, query=query, has_image=has_image,
    )
    return envelope


def _lasp_task_id_for_run(run_id: str) -> str | None:
    server = _lasp_server()
    resolver = getattr(server.store, 'task_id_for_run', None)
    return resolver(run_id) if callable(resolver) else None


def _legacy_lasp_adapter() -> LegacyCommandAdapter:
    return LegacyCommandAdapter(_lasp_task_id_for_run)


def _require_lasp_ack(messages: list[dict]) -> dict:
    if not messages or messages[0].get('messageType') != 'ack':
        raise HTTPException(502, 'App Server 未返回 command ack')
    ack = messages[0]
    if ack.get('error'):
        error = ack['error']
        raise HTTPException(409, str(error.get('message') or 'App Server command rejected'))
    return ack


def _sync_lasp_replay(run_id: str) -> str | None:
    try:
        return sync_run_events_to_lasp(run_id, server=_lasp_server())
    except Exception:  # noqa: BLE001 - replay must remain available during migration
        return None


def _runtime_widgets(run_id: str) -> list[dict[str, Any]]:
    """Read new-run widgets from RuntimeStore before legacy AgentStore."""
    try:
        runtime_store = getattr(_lasp_server(), "runtime_store", None)
        list_widgets = getattr(runtime_store, "list_widgets", None)
        if callable(list_widgets):
            widgets = list_widgets(run_id)
            if isinstance(widgets, list):
                return [dict(widget) for widget in widgets if isinstance(widget, dict)]
    except Exception:  # noqa: BLE001 - legacy replay remains readable during migration
        return []
    return []


def _protocol_replay(task_id: str) -> list[dict]:
    server = _lasp_server()
    task = server.store.get_task(task_id)
    if task is None:
        return []
    messages = server.handle(
        Envelope.make_command(
            'task.events.replay', {'afterSequence': 0},
            session_id=task.session_id, task_id=task_id,
        )
    )
    return [item for item in messages[1:] if item.get('messageType') == 'event']


def _runtime_replay_projection(run_id: str) -> dict[str, Any] | None:
    """Build the canonical replay input from the LASP RuntimeStore.

    Legacy AgentStore rows are still readable by the migration bridge, but a
    run that has a LASP task must render its RunView from the protocol journal
    and RuntimeStore checkpoint.  This prevents the UI projection from
    silently falling back to a second execution history.
    """
    try:
        server = _lasp_server()
        resolver = getattr(server.store, "task_id_for_run", None)
        task_id = resolver(run_id) if callable(resolver) else None
        if not task_id:
            return None
        replay = getattr(server.store, "replay_events", None)
        if not callable(replay):
            return None
        envelopes = replay(task_id)
        events = [
            {
                "event": event.event_type,
                "data": dict(event.payload or {}),
                "sequence": event.sequence,
                "messageId": event.message_id,
            }
            for event in envelopes
        ]
        checkpoint = None
        checkpoint_status = ""
        runtime_store = getattr(server, "runtime_store", None)
        load_checkpoint = getattr(runtime_store, "load_checkpoint", None)
        if callable(load_checkpoint):
            try:
                checkpoint, checkpoint_status = load_checkpoint(run_id)
            except ValueError:
                checkpoint = None
        return {
            "taskId": task_id,
            "events": events,
            "checkpoint": checkpoint,
            "checkpointStatus": checkpoint_status,
        }
    except Exception:  # noqa: BLE001 - legacy replay remains a safe fallback
        logger.exception("failed to build RuntimeStore replay projection for %s", run_id)
        return None

def _is_local_origin(origin: str | None) -> bool:
    if not origin:
        return True
    parsed = urlparse(origin)
    return parsed.scheme in ('http', 'https') and parsed.hostname in ('localhost', '127.0.0.1', '::1')


def _configured_worker_token() -> str:
    worker = getattr(config.load(reload=True), "worker", None)
    token = getattr(worker, "api_token", None)
    return token.get_secret_value() if hasattr(token, "get_secret_value") else str(token or "")


def local_origin(request:Request):
    if not _is_local_origin(request.headers.get('origin')):
        raise HTTPException(403,'仅允许本地应用访问 Agent 数据')


def _require_worker_authorization(request: Request) -> None:
    """Require a configured bearer token for remote durable-worker control."""
    expected = _configured_worker_token()
    if not expected:
        return  # Local-only deployments retain their existing loopback workflow.
    header = request.headers.get("Authorization", "")
    supplied = header.removeprefix("Bearer ").strip() if header.startswith("Bearer ") else ""
    if not supplied or not secrets.compare_digest(supplied, expected):
        raise HTTPException(401, "worker authentication failed")


def _require_lasp_authorization(request: Request) -> None:
    """Activate the transport auth gate when tenant policy is enforced."""
    app_server = getattr(config.load(reload=True), "app_server", None)
    if getattr(app_server, "authorization_mode", "disabled") != "enforce":
        return
    if getattr(app_server, "authorization_identity_mode", "local") == "oidc":
        token = _bearer_from_headers(request.headers)
        if not token:
            raise HTTPException(401, "OIDC bearer authentication required")
        try:
            _lasp_server().resolve_bearer(token)
        except IdentityError as error:
            raise HTTPException(401, str(error)) from None
    else:
        _require_worker_authorization(request)


def _bearer_from_headers(headers: Any) -> str:
    header = headers.get("Authorization", "") if headers is not None else ""
    return header.removeprefix("Bearer ").strip() if header.startswith("Bearer ") else ""


def _http_auth_context(request: Request) -> dict[str, object]:
    """Map the already-checked HTTP boundary to an App Server principal."""
    cfg = getattr(config.load(reload=True), "app_server", None)
    supplied = _bearer_from_headers(request.headers)
    if (
        getattr(cfg, "authorization_identity_mode", "local") == "oidc"
        and supplied
    ):
        try:
            return _lasp_server().resolve_bearer(supplied).to_dict()
        except IdentityError:
            return {
                "principalId": "anonymous",
                "authenticated": False,
            }
    expected = _configured_worker_token()
    if expected and supplied and secrets.compare_digest(supplied, expected):
        return {
            "principalId": "worker",
            "authenticated": True,
            "scopes": ["*"],
        }
    return {
        "principalId": "local-api",
        "authenticated": _is_local_origin(request.headers.get("origin")),
        "scopes": ["*"],
    }


def _websocket_authorized(websocket: WebSocket) -> bool:
    """Allow local clients by default, or bearer-authenticated clients.

    Once a worker token is configured, the token is required even for a local
    browser origin.  The token is accepted only from the Authorization header;
    query-string credentials are intentionally unsupported.
    """

    cfg = getattr(config.load(reload=True), "app_server", None)
    if getattr(cfg, "authorization_identity_mode", "local") == "oidc":
        token = _bearer_from_headers(websocket.headers)
        if not token:
            return False
        try:
            _lasp_server().resolve_bearer(token)
            return True
        except IdentityError:
            return False
    expected = _configured_worker_token()
    if not expected:
        return _is_local_origin(websocket.headers.get('origin'))
    header = websocket.headers.get("authorization", "")
    supplied = header.removeprefix("Bearer ").strip() if header.startswith("Bearer ") else ""
    return bool(supplied) and secrets.compare_digest(supplied, expected)


def _websocket_auth_context(websocket: WebSocket) -> dict[str, object]:
    """Convert transport authentication into claims for the App Server."""
    cfg = getattr(config.load(reload=True), "app_server", None)
    supplied = _bearer_from_headers(websocket.headers)
    if (
        getattr(cfg, "authorization_identity_mode", "local") == "oidc"
        and supplied
    ):
        try:
            return _lasp_server().resolve_bearer(supplied).to_dict()
        except IdentityError:
            return {"principalId": "anonymous", "authenticated": False}
    expected = _configured_worker_token()
    if expected:
        return {
            "principalId": "worker",
            "authenticated": True,
            "scopes": ["*"],
        }
    return {
        "principalId": "local-browser",
        "authenticated": _is_local_origin(websocket.headers.get("origin")),
        "scopes": ["*"],
    }

router=APIRouter(
    prefix='/api/agent',
    dependencies=[Depends(local_origin), Depends(_require_lasp_authorization)],
)
websocket_router = APIRouter(prefix='/api/agent')


@websocket_router.websocket('/ws')
async def agent_websocket(websocket: WebSocket):
    """Bidirectional LASP bridge for Web clients and desktop clients."""
    if not _websocket_authorized(websocket):
        await websocket.close(code=1008)
        return
    worker = getattr(config.load(reload=True), "worker", None)
    await WebSocketConnection(
        _lasp_server(),
        max_messages_per_window=int(getattr(worker, "websocket_max_messages_per_minute", 120)),
        max_subscriptions=int(getattr(worker, "websocket_max_subscriptions", 32)),
        auth_context=_websocket_auth_context(websocket),
    ).serve(websocket)


def _command_ack(run_id: str, command: str, *, accepted: bool = True,
                 status: str = "accepted", command_id: str | None = None,
                 error: dict | None = None) -> dict:
    return CommandAck(
        command_id=command_id or f"cmd-{uuid.uuid4().hex}", run_id=run_id,
        command=command, accepted=accepted, status=status, error=error,
    ).to_dict()


def _resolve_intent_session(body: dict, query: str) -> str:
    session_id = body.get('sessionId')
    if session_id is not None and not isinstance(session_id, str):
        raise HTTPException(422, '会话标识无效')
    if not session_id:
        title = next((line.strip() for line in query.splitlines() if line.strip()), '新投研任务')[:120]
        return store.create_session(title or '新投研任务')
    if store.get_session(session_id) is None:
        raise HTTPException(404, '会话不存在')
    return session_id


def _runtime_dependency_metadata(cfg) -> dict:
    """Snapshot the same tool/skill versions used by the canonical runtime."""
    registry = build_configured_registry(cfg)
    return canonical_runtime_metadata({
        'toolVersions': {
            spec.id: str(getattr(spec, 'version', ''))
            for spec in (registry.tool_registry.all_specs()
                         if registry.tool_registry else ())
        },
        'skillVersions': {
            str(getattr(skill, 'id', '')): str(getattr(skill, 'version', ''))
            for skill in registry.skills if getattr(skill, 'id', '')
        },
    })


def _upgrade_checkpoint_dependencies(run_id: str, envelope: dict, status: str, cfg) -> None:
    """Backfill dependency metadata for pre-runtime/legacy checkpoints only."""
    state = envelope.get('state') if isinstance(envelope, dict) else None
    metadata = state.get('runtime_metadata') if isinstance(state, dict) else None
    if (isinstance(metadata, dict)
            and isinstance(metadata.get('tools'), dict)
            and isinstance(metadata.get('skills'), dict)
            and 'versions' in metadata['tools']
            and 'versions' in metadata['skills']):
        return
    if not isinstance(state, dict):
        return
    state['runtime_metadata'] = _runtime_dependency_metadata(cfg)
    agent_store.checkpoint(run_id, envelope, status)


def _worker_environment() -> SqliteAsyncExecutionEnvironment:
    return SqliteAsyncExecutionEnvironment()


def _resume_lasp_run_after_execution(task: Any, request: Request) -> bool | None:
    """Resume a LASP-owned run after its durable node task settles.

    ``None`` identifies a pre-LASP run that still uses the isolated migration
    bridge; native runs always resume through the App Server command boundary.
    """
    if not task.run_id:
        return None
    server = _lasp_server()
    task_id_for_run = getattr(server.store, "task_id_for_run", None)
    task_id = task_id_for_run(task.run_id) if callable(task_id_for_run) else None
    if not task_id:
        return None
    protocol_task = server.store.get_task(task_id)
    if protocol_task is None:
        raise HTTPException(409, "LASP task 与 worker run 关联已失效")
    if protocol_task.status != "awaiting_execution":
        # A fast worker may finish before the runtime reaches its pause. In
        # that case the active runtime consumes the durable result itself.
        return False

    command_id = f"execution-settled-{uuid.uuid5(uuid.NAMESPACE_URL, f'{task.task_id}:{task.revision}:{task.status}').hex}"
    command = Envelope.make_command(
        "task.resume",
        {"reason": f"execution_task_{task.status}", "executionTaskId": task.task_id},
        command_id=command_id,
        session_id=protocol_task.session_id,
        task_id=task_id,
        correlation_id=task.task_id,
    )
    messages = server.handle(command, auth_context=_http_auth_context(request))
    ack = next((message for message in messages if message.get("messageType") == "ack"), None)
    if ack is None or ack.get("error") or ack.get("payload", {}).get("status") == "rejected":
        detail = (ack or {}).get("error", {}).get("message") or "App Server 未接受恢复命令"
        raise HTTPException(409, str(detail))
    return True


_LEGACY_RESUME_DISABLED = (
    "legacy worker resume disabled (runtime.allow_legacy_worker_resume=false); "
    "run `python -m lumavest.app_server.legacy_drain` to census unmapped workers, "
    "then keep False only after the drain queue is clear"
)


def _resume_legacy_worker_run(run_id: str | None) -> bool:
    """Drain-only fallback for execution tasks with no LASP mapping."""
    if not run_id:
        return False
    cfg = config.load()
    if not cfg.runtime.allow_legacy_worker_resume:
        raise HTTPException(409, _LEGACY_RESUME_DISABLED)
    logger.warning(
        "legacy_worker_resume used run_id=%s "
        "(runtime.allow_legacy_worker_resume=true; "
        "census with python -m lumavest.app_server.legacy_drain before disabling)",
        run_id,
    )
    return bool(control.resume_async_run(run_id))


@router.post('/execution/claim-next')
async def claim_next_execution_task(request: Request):
    """Lease one queued remote task, returning 204 when the queue is empty."""
    _require_worker_authorization(request)
    body = await request.json()
    worker_id = str(body.get('workerId') or '').strip() if isinstance(body, dict) else ''
    lease_sec = float(body.get('leaseSec', 30)) if isinstance(body, dict) else 30.0
    if not worker_id:
        raise HTTPException(422, '缺少 workerId')
    task = _worker_environment().claim_next(
        worker_id, lease_sec, environment_id='sqlite-queued',
    )
    return task.to_dict() if task is not None else Response(status_code=204)


@router.post('/execution/tasks/{task_id}/claim')
async def claim_execution_task(task_id: str, request: Request):
    _require_worker_authorization(request)
    body = await request.json()
    worker_id = str(body.get('workerId') or '').strip() if isinstance(body, dict) else ''
    lease_sec = float(body.get('leaseSec', 30)) if isinstance(body, dict) else 30.0
    if not worker_id:
        raise HTTPException(422, '缺少 workerId')
    try:
        return _worker_environment().claim(task_id, worker_id, lease_sec).to_dict()
    except KeyError as error:
        raise HTTPException(404, str(error)) from None
    except RuntimeError as error:
        raise HTTPException(409, str(error)) from None


@router.post('/execution/tasks/{task_id}/heartbeat')
async def heartbeat_execution_task(task_id: str, request: Request):
    _require_worker_authorization(request)
    body = await request.json()
    worker_id = str(body.get('workerId') or '').strip() if isinstance(body, dict) else ''
    lease_id = str(body.get('leaseId') or '').strip() if isinstance(body, dict) else ''
    lease_sec = float(body.get('leaseSec', 30)) if isinstance(body, dict) else 30.0
    if not worker_id or not lease_id:
        raise HTTPException(422, '缺少 workerId 或 leaseId')
    try:
        environment = _worker_environment()
        task = environment.poll(task_id)
        if task.lease_id != lease_id:
            raise HTTPException(409, 'leaseId 已失效')
        return environment.heartbeat(task_id, worker_id, lease_sec).to_dict()
    except KeyError as error:
        raise HTTPException(404, str(error)) from None
    except RuntimeError as error:
        raise HTTPException(409, str(error)) from None


@router.post('/execution/tasks/{task_id}/dispatch')
async def load_execution_task_dispatch(task_id: str, request: Request):
    """Return a claimed task's declarative spec and durable state snapshot."""
    _require_worker_authorization(request)
    body = await request.json()
    worker_id = str(body.get('workerId') or '').strip() if isinstance(body, dict) else ''
    lease_id = str(body.get('leaseId') or '').strip() if isinstance(body, dict) else ''
    if not worker_id or not lease_id:
        raise HTTPException(422, '缺少 workerId 或 leaseId')
    try:
        task = _worker_environment().poll(task_id)
    except KeyError as error:
        raise HTTPException(404, str(error)) from None
    if task.status not in {'pending', 'running'}:
        raise HTTPException(409, f'任务当前不可执行：{task.status}')
    if task.worker_id != worker_id or task.lease_id != lease_id:
        raise HTTPException(409, 'worker 或 leaseId 已失效')
    if not task.task_spec or not task.run_id:
        raise HTTPException(409, '任务缺少远程 worker 执行声明')
    try:
        server = _lasp_server()
        protocol_task_id = server.store.task_id_for_run(task.run_id)
        checkpoint_store = getattr(server, "runtime_store", None)
        if protocol_task_id:
            if checkpoint_store is None:
                raise HTTPException(503, "LASP RuntimeStore 不可用，拒绝读取旧 checkpoint")
            envelope, persisted_status = checkpoint_store.load_checkpoint(task.run_id)
        else:
            envelope, persisted_status = agent_store.load_checkpoint(task.run_id)
    except ValueError as error:
        raise HTTPException(409, str(error)) from None
    values = envelope.get('state') if isinstance(envelope, dict) else None
    if not isinstance(values, dict):
        raise HTTPException(409, '任务 checkpoint 缺少状态')
    return {
        'task': task.to_dict(),
        'graphVersion': str(envelope.get('graph_version') or ''),
        'runState': {
            'values': values,
            'activeWorkflow': envelope.get('active_workflow'),
            'currentNode': envelope.get('current_node'),
            'status': str(envelope.get('status') or persisted_status),
        },
    }


@router.post('/execution/tasks/{task_id}/complete')
async def complete_execution_task(task_id: str, request: Request):
    _require_worker_authorization(request)
    body = await request.json()
    worker_id = str(body.get('workerId') or '').strip() if isinstance(body, dict) else ''
    lease_id = str(body.get('leaseId') or '').strip() if isinstance(body, dict) else ''
    result = body.get('result') if isinstance(body, dict) else None
    if not worker_id or not lease_id:
        raise HTTPException(422, '缺少 workerId 或 leaseId')
    try:
        task = _worker_environment().complete(task_id, worker_id, lease_id, result)
        resumed = _resume_lasp_run_after_execution(task, request)
        if resumed is None:
            resumed = _resume_legacy_worker_run(task.run_id)
        return {**task.to_dict(), 'resumeStarted': resumed}
    except KeyError as error:
        raise HTTPException(404, str(error)) from None
    except RuntimeError as error:
        raise HTTPException(409, str(error)) from None


@router.post('/execution/tasks/{task_id}/fail')
async def fail_execution_task(task_id: str, request: Request):
    _require_worker_authorization(request)
    body = await request.json()
    worker_id = str(body.get('workerId') or '').strip() if isinstance(body, dict) else ''
    lease_id = str(body.get('leaseId') or '').strip() if isinstance(body, dict) else ''
    error = str(body.get('error') or 'worker failed')[:1000] if isinstance(body, dict) else 'worker failed'
    if not worker_id or not lease_id:
        raise HTTPException(422, '缺少 workerId 或 leaseId')
    try:
        task = _worker_environment().fail(task_id, worker_id, lease_id, error)
        resumed = _resume_lasp_run_after_execution(task, request)
        if resumed is None:
            resumed = _resume_legacy_worker_run(task.run_id)
        return {**task.to_dict(), 'resumeStarted': resumed}
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from None
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from None


@router.post('/execution/tasks/{task_id}/cancel')
async def cancel_execution_task(task_id: str, request: Request):
    """Cancel a claimed task without allowing a stale worker to cancel it."""
    _require_worker_authorization(request)
    body = await request.json()
    worker_id = str(body.get('workerId') or '').strip() if isinstance(body, dict) else ''
    lease_id = str(body.get('leaseId') or '').strip() if isinstance(body, dict) else ''
    if not worker_id or not lease_id:
        raise HTTPException(422, '缺少 workerId 或 leaseId')
    try:
        environment = _worker_environment()
        current = environment.poll(task_id)
        if (current.worker_id, current.lease_id) != (worker_id, lease_id):
            raise HTTPException(409, 'worker 或 leaseId 已失效')
        return environment.cancel(task_id).to_dict()
    except KeyError as error:
        raise HTTPException(404, str(error)) from None
    except RuntimeError as error:
        raise HTTPException(409, str(error)) from None

@router.post('/intent')
async def recognize_intent(request: Request):
    """Compatibility preview: run the same LLM IntentStage used by LASP submit."""
    body = await request.json()
    query = str(body.get('query') or '').strip()
    if not query and not body.get('hasImage'):
        raise HTTPException(422, '请输入需求')
    requested_session_id = body.get('sessionId')
    if requested_session_id is not None and not isinstance(requested_session_id, str):
        raise HTTPException(422, '会话标识无效')
    if requested_session_id and store.get_session(requested_session_id) is None:
        raise HTTPException(404, '会话不存在')
    session_id = _resolve_intent_session(body, query)
    try:
        decision = _native_lasp_intent_stage({
            **body,
            'query': query,
            'sessionId': session_id,
            'text': query,
        })
    except ProtocolError as error:
        raise HTTPException(502, str(error)) from None
    from lumavest.llm import estimate_tokens
    if query:
        store.add_message(session_id, 'user', query, token_est=estimate_tokens(query))
    plan = decision.pop('planDecision', None) if isinstance(decision, dict) else None
    return {**decision, 'planDecision': plan, 'sessionId': session_id}

@router.post('/plan')
async def create_plan(request: Request):
    """Preview the fixed plan bound from an intent decision (no planner LLM)."""
    from lumavest.agent_runtime.intent_plan import plan_from_intent
    body = await request.json()
    query = str(body.get('query') or '').strip()
    decision = body.get('intentDecision') or {}
    capability = str(decision.get('capability') or '').lower()
    if not query or capability not in {'analyze', 'query', 'ingest', 'clarify', 'chat', 'agent'}:
        raise HTTPException(422, '请提供有效意图后再预览执行计划')
    try:
        if 'semanticEnvelope' not in decision:
            decision = attach_semantic_envelope(decision)
        semantic = build_semantic_envelope(decision)
        plan = plan_from_intent(decision, query=query, has_image=bool(body.get('images')))
        action = plan.get('action') or {}
        return {'action': action, 'reason': plan.get('reason', ''),
                'intentDecision': decision, 'semanticEnvelope': semantic.to_dict(),
                'planDecision': plan}
    except ValueError as e:
        raise HTTPException(422, str(e)) from None

@router.get('/insights/today')
def insights_today():
    """Proactive one-liner from local holdings. Fail-closed: empty when thin."""
    from lumavest.insights import build_today_insight
    try:
        insight = build_today_insight()
    except Exception:  # noqa: BLE001 - never crash the shell for a banner
        return {'insight': None}
    if not insight or not insight.get('source') or not insight.get('fetchedAt'):
        return {'insight': None}
    return {'insight': insight}


@router.get('/settings')
def settings():
    c=config.load().context
    extensions_health = None
    try:
        from lumavest.extensions import health_summary
        summary = health_summary(config.load())
        extensions_health = {
            'enabled': summary.get('enabled'),
            'checkedAt': summary.get('checkedAt'),
            'summary': summary.get('summary') or {},
        }
    except Exception:  # noqa: BLE001 - 设置页不能因扩展摘要失败而空白
        extensions_health = None
    return {'maxRunTokens':c.max_run_tokens,'dailyTokenBudget':c.daily_token_budget,
            'runTimeoutSec':c.run_timeout_sec,'maxTurns':c.max_turns,
            'extensionsHealth': extensions_health}

@router.get('/extensions/health')
def extensions_health():
    """MCP / Skill 健康摘要（不含密钥）。与 ``/api/extensions/health`` 同形。"""
    from lumavest.extensions import health_summary
    return health_summary(config.load())

@router.put('/settings')
async def update_settings(request:Request):
    body=await request.json()
    if not isinstance(body,dict): raise HTTPException(422,'设置必须为对象')
    mapping={'maxRunTokens':('max_run_tokens',1000,2000000),'dailyTokenBudget':('daily_token_budget',0,100000000),
             'runTimeoutSec':('run_timeout_sec',5,3600),'maxTurns':('max_turns',1,100)}
    cfg=config.load(reload=True)
    for key,(attr,low,high) in mapping.items():
        if key not in body: continue
        value=body[key]
        if isinstance(value,bool) or not isinstance(value,int) or not low<=value<=high:
            raise HTTPException(422,f'{key} 必须在 {low}–{high} 之间')
        setattr(cfg.context,attr,value)
    config.save_config(cfg)
    return settings()

@router.post('/attachments')
async def upload(request:Request):
    data=bytearray()
    async for chunk in request.stream():
        if len(data)+len(chunk)>attachments.MAX_BYTES: raise HTTPException(413,'图片不能超过15MB')
        data.extend(chunk)
    try: return attachments.save(bytes(data))
    except ValueError as e: raise HTTPException(415,str(e)) from None

@router.get('/sessions')
def sessions(limit:int=30, q:str=''):
    """List recent sessions from the LASP/legacy session read projection."""
    capped = max(1, min(limit, 100))
    active_sessions = {item.get('session_id') for item in control.ACTIVE.values()}
    try:
        legacy_rows = [dict(row) for row in store.recent_sessions(capped)]
    except Exception:  # noqa: BLE001 - LASP-only installs may still list Protocol Store sessions
        logger.warning('legacy recent_sessions unavailable', exc_info=True)
        legacy_rows = []
    rows = project_session_list(
        protocol_store=_protocol_store(),
        legacy_rows=legacy_rows,
        runtime_store=_runtime_store(),
        active_session_ids=active_sessions,
        include_closed=False,
        limit=capped,
        query=q,
        legacy_message_count=store.message_count,
    )
    return {'sessions': rows}

@router.get('/data/sessions')
def managed_sessions(limit: int = 100):
    """List active and closed conversations for local data management."""
    capped = max(1, min(limit, 500))
    active_sessions = {item.get('session_id') for item in control.ACTIVE.values()}
    try:
        legacy_rows = [dict(row) for row in store.all_sessions(capped)]
    except Exception:  # noqa: BLE001 - keep managed list available from Protocol Store alone
        logger.warning('legacy all_sessions unavailable', exc_info=True)
        legacy_rows = []
    rows = project_session_list(
        protocol_store=_protocol_store(),
        legacy_rows=legacy_rows,
        runtime_store=_runtime_store(),
        active_session_ids=active_sessions,
        include_closed=True,
        limit=capped,
        legacy_message_count=store.message_count,
    )
    return {'sessions': rows}

@router.get('/sessions/{sid}/export')
def export_session(sid: str):
    data = store.conversation_export(sid)
    if data is None: raise HTTPException(404, '会话不存在')
    filename = f"lumavest-conversation-{sid}.json"
    return Response(
        content=json.dumps(data, ensure_ascii=False, indent=2),
        media_type='application/json',
        headers={'Content-Disposition': f'attachment; filename="{filename}"'},
    )

@router.delete('/sessions/{sid}')
def delete_managed_session(sid: str):
    if any(item.get('session_id') == sid for item in control.ACTIVE.values()):
        raise HTTPException(409, '会话正在运行，请先停止任务')
    if not store.delete_session(sid): raise HTTPException(404, '会话不存在')
    return {'ok': True, 'sessionId': sid}

@router.post('/data/conversations/purge')
async def purge_managed_conversations(request: Request):
    body = await request.json()
    days = body.get('retentionDays', 30) if isinstance(body, dict) else 30
    if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= 3650:
        raise HTTPException(422, '保留天数必须在 1–3650 之间')
    removed = store.purge_conversations(days)
    return {'ok': True, 'removed': removed, 'retentionDays': days}

@router.post('/sessions')
async def create_session(request:Request):
    body=await request.json()
    title=str(body.get('title') or '新投研任务').strip()[:120]
    session_id = create_projected_session(
        title or '新投研任务',
        protocol_store=_protocol_store(),
        legacy_create=store.create_session,
    )
    return {'sessionId': session_id}

@router.get('/attachments/{ref}')
def attachment(ref:str):
    try:
        path=attachments.resolve(ref)
        mime=attachments.image_type(path.read_bytes())
    except ValueError as e: raise HTTPException(404,str(e)) from None
    return FileResponse(path,media_type=mime,headers={'Cache-Control':'no-store','X-Content-Type-Options':'nosniff'})

@router.get('/governance/authorization-audit')
def authorization_audit(
    request: Request,
    tenant_id: str | None = Query(default=None, alias='tenantId'),
    limit: int = Query(default=100, ge=1, le=500),
    cursor: str | None = Query(default=None),
):
    """Read sanitized authorization records for an authorized operator."""
    try:
        page = _lasp_server().authorization_audit_page(
            tenant_id=tenant_id,
            limit=limit,
            auth_context=_http_auth_context(request),
            cursor=cursor,
        )
    except AuthorizationDenied as error:
        raise HTTPException(403, f'authorization denied: {error.decision.reason}') from None
    except ProtocolError as error:
        raise HTTPException(400, str(error)) from None
    return {
        'records': page['records'],
        'count': page['count'],
        'tenantId': page['tenantId'],
        'nextCursor': page['nextCursor'],
    }


@router.get('/governance/status')
def governance_status(request: Request):
    """Protected operator status; does not expose credentials or payloads."""
    runtime_cfg = config.load(reload=True)
    archive_path = runtime_cfg.app_server.authorization_audit_archive_path
    if runtime_cfg.app_server.authorization_audit_archive_backend != 'local_jsonl':
        archive_path = None
    try:
        return _lasp_server().governance_status(
            archive_path=archive_path,
            auth_context=_http_auth_context(request),
        )
    except AuthorizationDenied as error:
        raise HTTPException(403, f'authorization denied: {error.decision.reason}') from None


@router.get('/governance/audit-integrity')
def audit_integrity(request: Request):
    """Verify the durable audit chain for an admin principal."""
    runtime_cfg = config.load(reload=True)
    archive_path = runtime_cfg.app_server.authorization_audit_archive_path
    if runtime_cfg.app_server.authorization_audit_archive_backend != 'local_jsonl':
        archive_path = None
    try:
        return _lasp_server().audit_integrity(
            archive_path=archive_path,
            auth_context=_http_auth_context(request),
        )
    except AuthorizationDenied as error:
        raise HTTPException(403, f'authorization denied: {error.decision.reason}') from None


@router.post('/governance/audit-maintenance')
def audit_maintenance(request: Request):
    """Run configured archive/purge using server-side retention settings only."""
    runtime_cfg = config.load(reload=True)
    retention_days = runtime_cfg.app_server.authorization_audit_retention_days
    archive_path = runtime_cfg.app_server.authorization_audit_archive_path
    archive_backend = runtime_cfg.app_server.authorization_audit_archive_backend
    if retention_days <= 0:
        raise HTTPException(409, 'authorization audit retention/archive is not configured')
    if archive_backend == 'local_jsonl' and not archive_path:
        raise HTTPException(409, 'local authorization audit archive path is not configured')
    if archive_backend == 'http_worm' and not runtime_cfg.app_server.authorization_audit_archive_endpoint:
        raise HTTPException(409, 'http_worm authorization audit endpoint is not configured')
    try:
        return _lasp_server().maintain_authorization_audit(
            retention_days=retention_days,
            archive_path=archive_path or '',
            archive_sink=build_audit_archive_sink(runtime_cfg.app_server),
            auth_context=_http_auth_context(request),
        )
    except AuthorizationDenied as error:
        raise HTTPException(403, f'authorization denied: {error.decision.reason}') from None
    except ProtocolError as error:
        raise HTTPException(400, str(error)) from None

@router.post('/runs/{rid}/cancel')
def cancel(rid: str):
    protocol_task_id = _lasp_task_id_for_run(rid)
    if protocol_task_id:
        ack = _require_lasp_ack(_lasp_server().handle(
            _legacy_lasp_adapter().cancel(rid, body={'taskId': protocol_task_id}).to_dict()
        ))
        # Native LASP owns task cancellation and RuntimeStore lifecycle
        # projection. Do not fall through to the legacy ACTIVE registry.
        return {'cancelled': True, 'ack': ack}
    if control.cancel(rid):
        return {'cancelled': True, 'ack': _command_ack(rid, 'cancel')}
    return {'cancelled': False, 'ack': _command_ack(rid, 'cancel', accepted=False, status='not_found')}

@router.post('/runs/{rid}/fork')
async def fork_run(rid: str, request: Request):
    """Create an isolated branch from the latest durable checkpoint."""
    body = await request.json()
    reason = str(body.get('reason') or 'manual').strip()[:500] if isinstance(body, dict) else 'manual'
    try:
        child_run_id = agent_store.fork_run(rid, reason=reason)
    except ValueError as error:
        raise HTTPException(409, str(error)) from None
    return {'ok': True, 'runId': child_run_id, 'parentRunId': rid,
            'status': 'accepted', 'ack': _command_ack(child_run_id, 'fork')}

@router.post('/runs/{rid}/resolve-tool')
async def resolve_tool_execution(rid: str, request: Request):
    """Resolve a tool interrupted after claim and before durable result commit."""
    body = await request.json()
    decision = str(body.get('decision') or '').strip() if isinstance(body, dict) else ''
    if decision not in {'mark_succeeded', 'allow_retry'}:
        raise HTTPException(422, 'decision 必须为 mark_succeeded 或 allow_retry')
    protocol_task_id = _lasp_task_id_for_run(rid)
    if protocol_task_id:
        server = _lasp_server()
        pending = next(
            (
                item for item in server.store.list_pending_requests(task_id=protocol_task_id)
                if item.payload.get('kind') == 'tool_execution_unknown'
            ),
            None,
        )
        if pending is None:
            raise HTTPException(409, '运行当前没有待恢复的工具调用')
        task = server.store.get_task(protocol_task_id)
        if task is None:
            raise HTTPException(404, '运行任务不存在')
        try:
            ack = _require_lasp_ack(server.handle(Envelope.make_command(
                'approval.respond',
                {
                    'requestId': pending.request_id,
                    'decision': decision,
                    'result': body.get('result') if isinstance(body, dict) else None,
                },
                session_id=task.session_id,
                task_id=protocol_task_id,
            )))
        except ProtocolError as error:
            raise HTTPException(409, str(error)) from None
        return {'ok': True, 'runId': rid, 'decision': decision,
                'status': 'accepted', 'ack': ack}
    if rid in control.ACTIVE:
        raise HTTPException(409, '运行仍在执行中')
    try:
        recovery = _resolve_tool_execution_checkpoint(
            rid,
            decision,
            body.get('result') if isinstance(body, dict) else None,
        )
    except ValueError as error:
        message = str(error)
        code = 404 if '不存在' in message else 409
        raise HTTPException(code, message) from None
    return {'ok': True, 'runId': rid, 'decision': decision, 'status': 'accepted',
            'ack': _command_ack(rid, 'resolve_tool')}

def _run_accepts_steering(rid: str) -> tuple[bool, str | None]:
    """Return (active, destination) where destination is runtime|legacy|None."""
    protocol_task_id = _lasp_task_id_for_run(rid)
    if protocol_task_id:
        server = _lasp_server()
        controller = getattr(server, 'runtime_controller', None)
        handle = controller.get(protocol_task_id) if controller is not None else None
        if handle is not None and not getattr(handle, 'done', True):
            return True, 'runtime'
        task = server.store.get_task(protocol_task_id)
        if task is not None and str(getattr(task, 'status', '')) in {
            'pending', 'running', 'awaiting_user', 'awaiting_confirmation',
        }:
            return True, 'runtime'
    try:
        _state, status = agent_store.load_checkpoint(rid)
    except ValueError:
        return False, None
    if status in {'done', 'completed', 'failed', 'cancelled', 'interrupted'}:
        return False, None
    return True, 'legacy'


def _format_widget_feedback_message(body: dict[str, Any]) -> str:
    title = str(body.get('title') or '').strip()
    widget_type = str(body.get('widgetType') or body.get('type') or '').strip()
    topic = str(body.get('topicKey') or '').strip()
    widget_id = str(body.get('widgetId') or body.get('id') or '').strip()
    note = str(body.get('message') or body.get('note') or '').strip()
    stance = str(body.get('stance') or 'disagree').strip() or 'disagree'
    label = title or widget_type or widget_id or '该结论'
    parts = [f'用户反对此结论：{label}']
    meta = []
    if widget_type:
        meta.append(f'type={widget_type}')
    if widget_id:
        meta.append(f'id={widget_id}')
    if topic:
        meta.append(f'topic={topic}')
    if meta:
        parts.append('（' + ', '.join(meta) + '）')
    if note:
        parts.append(f'补充：{note[:500]}')
    if stance != 'disagree':
        parts.append(f'立场：{stance}')
    text = ''.join(parts)
    return text[:4000]


@router.post('/runs/{rid}/steer')
async def steer_run(rid: str, request: Request):
    """Queue user guidance for the next safe Runtime turn."""
    body = await request.json()
    text = str(body.get('message') or body.get('input') or '').strip() if isinstance(body, dict) else ''
    if not text or len(text) > 4000:
        raise HTTPException(422, 'steer 输入必须为 1–4000 个字符')
    protocol_task_id = _lasp_task_id_for_run(rid)
    if protocol_task_id:
        ack = _require_lasp_ack(_lasp_server().handle(
            _legacy_lasp_adapter().steer(
                rid, {**body, 'taskId': protocol_task_id, 'message': text},
            ).to_dict()
        ))
        # The bound RuntimeController enqueues into RuntimeStore. The legacy
        # checkpoint/input/event writes below are only for old REST runs.
        input_id = str(body.get('inputId') or '') if isinstance(body, dict) else ''
        return {'ok': True, 'runId': rid, 'inputId': input_id or None,
                'status': 'accepted', 'ack': ack}
    try:
        _state, status = agent_store.load_checkpoint(rid)
    except ValueError as error:
        raise HTTPException(404, str(error)) from None
    if status in {'done', 'completed'}:
        raise HTTPException(409, '运行已完成，不能 steer')
    input_id = str(body.get('inputId') or uuid.uuid4().hex) if isinstance(body, dict) else uuid.uuid4().hex
    try:
        agent_store.enqueue_run_input(rid, input_id, 'user_steering', {'message': text})
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    agent_store.event(rid, 'run.steering_accepted', {
        'runId': rid, 'inputId': input_id, 'kind': 'user_steering',
    })
    return {'ok': True, 'runId': rid, 'inputId': input_id, 'status': 'accepted',
            'ack': _command_ack(rid, 'steer', command_id=input_id)}


@router.post('/widget-feedback')
async def widget_feedback(request: Request):
    """Disagree with a widget conclusion → active-run steering or session memory."""
    body = await request.json() if request.headers.get('content-type', '').startswith('application/json') else {}
    if not isinstance(body, dict):
        raise HTTPException(422, '请求体必须是对象')
    widget_id = str(body.get('widgetId') or body.get('id') or '').strip()
    widget_type = str(body.get('widgetType') or body.get('type') or '').strip()
    if not widget_id and not widget_type:
        raise HTTPException(422, '缺少 widgetId 或 widgetType')
    rid = str(body.get('runId') or '').strip() or None
    sid = str(body.get('sessionId') or '').strip() or None
    if sid and not store.get_session(sid):
        raise HTTPException(404, '会话不存在')
    stance = str(body.get('stance') or 'disagree').strip() or 'disagree'
    message = _format_widget_feedback_message(body)
    input_id = str(body.get('inputId') or uuid.uuid4().hex)
    payload = {
        'kind': 'widget_feedback',
        'stance': stance,
        'message': message,
        'widgetId': widget_id,
        'widgetType': widget_type,
        'topicKey': str(body.get('topicKey') or '').strip(),
        'title': str(body.get('title') or '').strip(),
        'runId': rid,
        'sessionId': sid,
    }
    active, destination = (False, None)
    if rid:
        active, destination = _run_accepts_steering(rid)
    if active and rid:
        try:
            if destination == 'runtime':
                runtime_store = getattr(_lasp_server(), 'runtime_store', None)
                enqueue = getattr(runtime_store, 'enqueue_run_input', None)
                if not callable(enqueue):
                    raise HTTPException(503, 'LASP RuntimeStore 不可用')
                enqueue(rid, input_id, 'widget_feedback', payload)
            else:
                agent_store.enqueue_run_input(rid, input_id, 'widget_feedback', payload)
                agent_store.event(rid, 'run.steering_accepted', {
                    'runId': rid, 'inputId': input_id, 'kind': 'widget_feedback',
                })
        except ValueError as error:
            raise HTTPException(422, str(error)) from None
        return {
            'ok': True, 'status': 'queued', 'destination': 'run_input',
            'runId': rid, 'sessionId': sid, 'inputId': input_id, 'kind': 'widget_feedback',
        }
    # No active run: attach as session (or global) correction for the next turn.
    try:
        key = agent_store.remember(
            message, 'user', 'feedback',
            key=f"widget_fb_{widget_id or widget_type}_{uuid.uuid4().hex[:8]}",
            session_id=sid,
            category='working',
            importance=0.7,
            confidence=1.0,
            source_ref=widget_id or widget_type,
            task_id=rid,
        )
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    return {
        'ok': True, 'status': 'remembered', 'destination': 'session_memory',
        'runId': rid, 'sessionId': sid, 'memoryKey': key, 'kind': 'widget_feedback',
    }

@router.post('/runs/{rid}/approve')
async def approve_run_tool(rid: str, request: Request):
    body = await request.json()
    tool_id = str(body.get('toolId') or '').strip() if isinstance(body, dict) else ''
    if not tool_id:
        raise HTTPException(422, '缺少 toolId')
    protocol_task_id = _lasp_task_id_for_run(rid)
    if protocol_task_id:
        server = _lasp_server()
        pending = next(
            (
                item for item in server.store.list_pending_requests(task_id=protocol_task_id)
                if item.payload.get('tool') == tool_id
            ),
            None,
        )
        if pending is None:
            raise HTTPException(409, '运行当前不在等待该工具审批状态')
        task = server.store.get_task(protocol_task_id)
        if task is None:
            raise HTTPException(404, '运行任务不存在')
        ack = _require_lasp_ack(server.handle(Envelope.make_command(
            'approval.respond',
            {
                'requestId': pending.request_id,
                'decision': 'approved',
                'approvalId': pending.payload.get('approvalId'),
                'actionId': pending.payload.get('actionId'),
                'argsDigest': pending.payload.get('argsDigest'),
            },
            session_id=task.session_id,
            task_id=protocol_task_id,
        )))
        return {'ok': True, 'runId': rid, 'toolId': tool_id,
                'ack': ack, 'status': 'accepted'}
    if rid in control.ACTIVE:
        raise HTTPException(409, '运行仍在执行中')
    try:
        envelope, status = agent_store.load_checkpoint(rid)
    except ValueError as error:
        raise HTTPException(404, str(error)) from None
    if status != 'awaiting_confirmation' or not isinstance(envelope.get('state'), dict):
        raise HTTPException(409, '运行当前不在等待审批状态')
    pending = envelope['state'].get('approval_request') or envelope['state'].get('pending_approval') or {}
    if pending.get('tool') != tool_id:
        raise HTTPException(409, '审批工具与 checkpoint 中的待审批 action 不一致')
    expected_action_id = pending.get('actionId')
    last_action = envelope['state'].get('last_action') or {}
    actual_action_id = str(expected_action_id or "")
    if expected_action_id and not last_action:
        raise HTTPException(409, 'checkpoint 缺少待审批 action，拒绝恢复')
    if expected_action_id and last_action:
        actual_action_id = args_digest({
            'kind': last_action.get('kind'), 'name': last_action.get('name'),
            'args': last_action.get('args') or {},
        })
        if actual_action_id != expected_action_id:
            raise HTTPException(409, '待审批 action 已变化，拒绝恢复')
    try:
        policy_decision = _validate_pending_policy_binding(
            envelope['state'], pending, last_action, str(expected_action_id or actual_action_id),
        )
    except ValueError as error:
        raise HTTPException(409, str(error)) from None
    expires_at = pending.get('expiresAt')
    if expires_at is not None:
        try:
            if time.time() >= float(expires_at):
                envelope['state'].pop('approval_request', None)
                envelope['state'].pop('pending_approval', None)
                agent_store.checkpoint(rid, envelope, 'failed')
                agent_store.event(rid, 'approval.expired', {'runId': rid, 'tool': tool_id})
                raise HTTPException(409, '审批请求已过期，请重新发起运行')
        except (TypeError, ValueError):
            raise HTTPException(409, '审批请求过期时间无效') from None
    protocol_task_id = _lasp_task_id_for_run(rid)
    protocol_request_id = str(pending.get('approvalId') or '').strip()
    if protocol_task_id and protocol_request_id:
        protocol_pending = _lasp_server().store.get_pending_request(protocol_request_id)
        if protocol_pending is not None:
            _require_lasp_ack(_lasp_server().handle(
                Envelope.make_command(
                    'approval.respond',
                    {'requestId': protocol_request_id, 'decision': 'approved', 'legacyRunId': rid},
                    session_id=_lasp_server().store.get_task(protocol_task_id).session_id,
                    task_id=protocol_task_id,
                )
            ))
    approval_id = str(pending.get('approvalId') or f'approval:{rid}:{expected_action_id or tool_id}')
    approval_claim = agent_store.claim_approval(
        rid, approval_id, str(expected_action_id or f'tool:{tool_id}'), tool_id,
    )
    if approval_claim.get('status') != 'claimed':
        raise HTTPException(409, '审批请求已被其他恢复请求处理')
    approved = set(envelope['state'].get('approved_tools') or [])
    approved.add(tool_id)
    envelope['state']['approved_tools'] = sorted(approved)
    # Bind approval to the exact action that was reviewed. The resumed runtime
    # must execute this action before asking the planner for a new one.
    if last_action.get('kind') == 'tool' and expected_action_id:
        envelope['state']['approved_action'] = {
            'kind': last_action.get('kind'), 'name': last_action.get('name'),
            'args': last_action.get('args') or {}, 'reason': last_action.get('reason') or '',
            'actionId': expected_action_id,
        }
    envelope['state'].pop('approval_request', None)
    envelope['state'].pop('pending_approval', None)
    if agent_store.complete_approval(
            rid, approval_id, approval_claim['claimToken'], 'approved') != 1:
        raise HTTPException(409, '审批状态提交失败，请重新读取运行状态')
    agent_store.checkpoint(rid, envelope, 'awaiting_confirmation')
    agent_store.event(rid, 'approval.granted', {
        'runId': rid, 'tool': tool_id, 'actionId': expected_action_id or '',
        'toolVersion': pending.get('toolVersion', ''),
        'decisionId': policy_decision.get('decisionId', ''),
        'policyVersion': policy_decision.get('policyVersion', ''),
    })
    return {'ok': True, 'runId': rid, 'toolId': tool_id,
            'ack': _command_ack(rid, 'approve'),
            'approval': Approval(
                id=approval_id,
                run_id=rid, action_id=str(expected_action_id or f'tool:{tool_id}'), status='approved',
                tool=tool_id, args_digest=str(pending.get('argsDigest') or ''),
            ).to_dict()}

@router.post('/runs/{rid}/reject')
async def reject_run_tool(rid: str, request: Request):
    """拒绝待审批动作，保证工具不会被调用。"""
    body = await request.json()
    tool_id = str(body.get('toolId') or '').strip() if isinstance(body, dict) else ''
    reason = str(body.get('reason') or 'user rejected approval').strip()[:500] if isinstance(body, dict) else 'user rejected approval'
    if not tool_id:
        raise HTTPException(422, '缺少 toolId')
    protocol_task_id = _lasp_task_id_for_run(rid)
    if protocol_task_id:
        server = _lasp_server()
        pending = next(
            (
                item for item in server.store.list_pending_requests(task_id=protocol_task_id)
                if item.payload.get('tool') == tool_id
            ),
            None,
        )
        if pending is None:
            raise HTTPException(409, '运行当前不在等待该工具审批状态')
        task = server.store.get_task(protocol_task_id)
        if task is None:
            raise HTTPException(404, '运行任务不存在')
        ack = _require_lasp_ack(server.handle(Envelope.make_command(
            'approval.respond',
            {
                'requestId': pending.request_id,
                'decision': 'rejected',
                'reason': reason,
                'approvalId': pending.payload.get('approvalId'),
                'actionId': pending.payload.get('actionId'),
                'argsDigest': pending.payload.get('argsDigest'),
            },
            session_id=task.session_id,
            task_id=protocol_task_id,
        )))
        return {'ok': True, 'runId': rid, 'toolId': tool_id,
                'status': 'failed', 'ack': ack}
    if rid in control.ACTIVE:
        raise HTTPException(409, '运行仍在执行中')
    try:
        envelope, status = agent_store.load_checkpoint(rid)
    except ValueError as error:
        raise HTTPException(404, str(error)) from None
    if status != 'awaiting_confirmation' or not isinstance(envelope.get('state'), dict):
        raise HTTPException(409, '运行当前不在等待审批状态')
    state = envelope['state']
    pending = state.get('approval_request') or state.get('pending_approval') or {}
    if pending.get('tool') != tool_id:
        raise HTTPException(409, '审批工具与 checkpoint 中的待审批 action 不一致')
    protocol_task_id = _lasp_task_id_for_run(rid)
    protocol_request_id = str(pending.get('approvalId') or '').strip()
    if protocol_task_id and protocol_request_id:
        protocol_pending = _lasp_server().store.get_pending_request(protocol_request_id)
        if protocol_pending is not None:
            _require_lasp_ack(_lasp_server().handle(
                Envelope.make_command(
                    'approval.respond',
                    {'requestId': protocol_request_id, 'decision': 'rejected', 'reason': reason,
                     'legacyRunId': rid},
                    session_id=_lasp_server().store.get_task(protocol_task_id).session_id,
                    task_id=protocol_task_id,
                )
            ))
    approval_id = str(pending.get('approvalId') or f'approval:{rid}:{pending.get("actionId") or tool_id}')
    approval_claim = agent_store.claim_approval(
        rid, approval_id, str(pending.get('actionId') or f'tool:{tool_id}'), tool_id,
    )
    if approval_claim.get('status') != 'claimed':
        raise HTTPException(409, '审批请求已被其他恢复请求处理')
    state.pop('approval_request', None)
    state.pop('pending_approval', None)
    state['approval_rejection'] = {'tool': tool_id, 'reason': reason}
    if agent_store.complete_approval(
            rid, approval_id, approval_claim['claimToken'], 'rejected', reason) != 1:
        raise HTTPException(409, '审批状态提交失败，请重新读取运行状态')
    agent_store.checkpoint(rid, envelope, 'failed')
    agent_store.event(rid, 'approval.rejected', {'runId': rid, 'tool': tool_id, 'reason': reason})
    return {'ok': True, 'runId': rid, 'toolId': tool_id, 'status': 'failed',
            'ack': _command_ack(rid, 'reject'),
            'approval': Approval(
                id=approval_id,
                run_id=rid, action_id=str(pending.get('actionId') or f'tool:{tool_id}'), status='rejected',
                tool=tool_id, reason=reason,
            ).to_dict()}

@router.get('/runs/{rid}/replay')
def replay(rid:str):
    protocol_task_id = _sync_lasp_replay(rid)
    runtime_projection = _runtime_replay_projection(rid)
    legacy_events = agent_store.replay(rid)
    events = (
        runtime_projection['events']
        if runtime_projection is not None and runtime_projection.get('events')
        else legacy_events
    )
    rows = store.query_rows('SELECT query,session_id FROM agent_runs WHERE run_id=?', (rid,))
    result={'query': rows[0]['query'] if rows else '',
            'sessionId': rows[0]['session_id'] if rows else None}
    runtime_widgets = _runtime_widgets(rid)
    if runtime_widgets:
        result['widgets'] = runtime_widgets
    if protocol_task_id:
        result['protocolTaskId'] = protocol_task_id
        result['protocolEvents'] = _protocol_replay(protocol_task_id)
    checkpoint = runtime_projection.get('checkpoint') if runtime_projection else None
    if isinstance(checkpoint, dict):
        status = str(runtime_projection.get('checkpointStatus') or checkpoint.get('status') or 'running')
        persisted_status = to_persisted_status(status)
        view_payload = dict(checkpoint)
        view_payload.setdefault('status', persisted_status)
        view = RunView.from_persisted(
            rid, events, view_payload,
            items=RunView.items_from_events(rid, events),
        )
        state = checkpoint.get('state') if isinstance(checkpoint.get('state'), dict) else {}
        result.update(
            view.to_api_dict(),
            sessionId=state.get('session_id') or result.get('sessionId'),
            nextStep=state.get('next_step'),
            resumable=persisted_status != 'done' and rid not in control.ACTIVE,
        )
        result['approval'] = view.approval
    else:
        try:
            state,status=agent_store.load_checkpoint(rid)
            persisted_status = to_persisted_status(status)
            view_payload = dict(state)
            view_payload.setdefault('status', persisted_status)
            view = RunView.from_persisted(rid, events, view_payload,
                                          items=RunView.items_from_events(rid, events))
            result.update(view.to_api_dict(), sessionId=state.get('session_id'),
                          nextStep=state.get('next_step'),
                          resumable=persisted_status!='done' and rid not in control.ACTIVE)
            result['approval'] = view.approval
        except ValueError:
            view = RunView.from_persisted(rid, events, items=RunView.items_from_events(rid, events))
            result.update(view.to_api_dict(), resumable=False)
    return result

@router.get('/sessions/{sid}/replay')
def replay_session(sid: str):
    """Replay every completed or interrupted turn in a session for the transcript UI."""
    if not session_exists(sid, protocol_store=_protocol_store(), legacy_get=store.get_session):
        raise HTTPException(404, '会话不存在')
    run_entries = []
    legacy_run_ids = set()
    for row in store.session_runs(sid):
        rid = row['run_id']
        rid = str(rid or '').strip()
        if not rid:
            continue
        try:
            protocol_task_id = _sync_lasp_replay(rid)
            projected = _session_replay_run(
                rid, sid, str(row['query'] or ''), fallback_status=str(row['status'] or 'running'),
                error=row['error'] or None, protocol_task_id=protocol_task_id,
                allow_legacy_fallback=True,
            )
            run_entries.append((str(row['created_at'] or ''), rid, projected))
            legacy_run_ids.add(rid)
        except Exception:  # noqa: BLE001 - one damaged legacy turn must not hide other history
            logger.exception('failed to project legacy session run %s', rid)

    try:
        lasp_tasks = _lasp_server().store.list_tasks(sid)
    except Exception:  # noqa: BLE001 - keep legacy history available if LASP store is unavailable
        logger.warning('LASP task listing unavailable for session replay %s', sid, exc_info=True)
        lasp_tasks = []
    seen_run_ids = set(legacy_run_ids)
    for task in lasp_tasks:
        rid = str(getattr(task, 'run_id', '') or '').strip()
        if not rid or rid in seen_run_ids:
            continue
        seen_run_ids.add(rid)
        input_payload = getattr(task, 'input_payload', {})
        text = input_payload.get('text') if isinstance(input_payload, dict) else None
        query = text if isinstance(text, str) else ''
        try:
            projected = _session_replay_run(
                rid, sid, query,
                fallback_status=str(getattr(task, 'status', '') or 'running'),
                protocol_task_id=str(getattr(task, 'task_id', '') or '') or None,
                allow_legacy_fallback=False,
            )
            run_entries.append((str(getattr(task, 'created_at', '') or ''), rid, projected))
        except Exception:  # noqa: BLE001 - isolate a malformed task from sibling LASP history
            logger.exception('failed to project LASP session task %s', getattr(task, 'task_id', ''))
    run_entries.sort(key=lambda entry: (entry[0], entry[1]))
    return {'sessionId': sid, 'runs': [entry[2] for entry in run_entries]}


_DIAG_LOG_SOURCES = frozenset({'agent', 'server'})
_DIAG_EVENT_SKIP = frozenset({
    'trace.span', 'widget.emit', 'widget.patch', 'agent.status',
})


def _span_tree(span: ReplaySpan) -> dict[str, Any]:
    """Serialize a ReplaySpan tree for the settings diagnostics UI."""
    return {
        'spanId': span.span_id,
        'parentSpanId': span.parent_span_id,
        'kind': span.kind,
        'name': span.name,
        'status': span.status,
        'durationMs': span.duration_ms,
        'children': [_span_tree(child) for child in span.children],
    }


def _diag_timeline(items: list[dict[str, Any]], *, limit: int = 200) -> list[dict[str, Any]]:
    """Compact protocol items into a readable process timeline."""
    timeline: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        event = str(item.get('itemType') or item.get('event') or item.get('type') or '')
        if not event or event in _DIAG_EVENT_SKIP:
            continue
        data = item.get('payload') if isinstance(item.get('payload'), dict) else None
        if data is None:
            data = item.get('data') if isinstance(item.get('data'), dict) else {}
        summary_parts: list[str] = []
        for key in ('node', 'tool', 'name', 'agent', 'status', 'phase', 'reason'):
            value = data.get(key) if data else item.get(key)
            if value not in (None, '', []):
                summary_parts.append(f'{key}={value}')
        timeline.append({
            'sequence': item.get('sequence') or item.get('seq') or len(timeline) + 1,
            'event': event,
            'summary': ' · '.join(summary_parts) if summary_parts else '',
            'ts': item.get('ts') or item.get('createdAt') or data.get('ts'),
        })
        if len(timeline) >= limit:
            break
    return timeline


def _diag_run_row(row: dict[str, Any], *, source: str = 'legacy') -> dict[str, Any]:
    return {
        'runId': str(row.get('run_id') or row.get('runId') or ''),
        'sessionId': row.get('session_id') or row.get('sessionId'),
        'query': str(row.get('query') or '')[:240],
        'status': str(row.get('status') or 'running'),
        'intent': row.get('intent'),
        'createdAt': row.get('created_at') or row.get('createdAt'),
        'finishedAt': row.get('finished_at') or row.get('finishedAt'),
        'error': row.get('error'),
        'tokensUsed': row.get('tokens_used') or row.get('tokensUsed'),
        'source': source,
        'taskId': row.get('task_id') or row.get('taskId'),
    }


@router.get('/diagnostics/runs')
def diagnostics_runs(limit: int = 50):
    """List recent Agent runs for the settings log/process viewer."""
    capped = max(1, min(int(limit or 50), 200))
    by_id: dict[str, dict[str, Any]] = {}
    try:
        for row in store.recent_runs(capped):
            payload = _diag_run_row(dict(row), source='legacy')
            if payload['runId']:
                by_id[payload['runId']] = payload
    except Exception:  # noqa: BLE001 - diagnostics stay available without legacy table
        logger.warning('diagnostics legacy run list unavailable', exc_info=True)

    try:
        lasp_rows = store.query_rows(
            'SELECT task_id, session_id, run_id, status, input_json, created_at, updated_at '
            'FROM lasp_tasks WHERE COALESCE(run_id, "") <> "" '
            'ORDER BY created_at DESC LIMIT ?',
            (capped,),
        )
        for row in lasp_rows:
            rid = str(row.get('run_id') or '').strip()
            if not rid:
                continue
            query = ''
            try:
                payload = json.loads(row.get('input_json') or '{}')
                if isinstance(payload, dict):
                    text = payload.get('text') or payload.get('query') or ''
                    query = text if isinstance(text, str) else ''
            except (TypeError, ValueError):
                query = ''
            entry = _diag_run_row({
                'run_id': rid,
                'session_id': row.get('session_id'),
                'query': query,
                'status': row.get('status') or 'running',
                'created_at': row.get('created_at'),
                'finished_at': row.get('updated_at'),
                'task_id': row.get('task_id'),
            }, source='lasp')
            existing = by_id.get(rid)
            if existing is None:
                by_id[rid] = entry
            else:
                existing.setdefault('taskId', entry.get('taskId'))
                if not existing.get('query') and entry.get('query'):
                    existing['query'] = entry['query']
                if entry.get('source') == 'lasp':
                    existing['source'] = 'both' if existing.get('source') == 'legacy' else existing.get('source')
    except Exception:  # noqa: BLE001 - LASP table may be absent during early installs
        logger.warning('diagnostics LASP run list unavailable', exc_info=True)

    rows = sorted(
        by_id.values(),
        key=lambda item: (str(item.get('createdAt') or ''), str(item.get('runId') or '')),
        reverse=True,
    )[:capped]
    return {
        'rows': rows,
        'count': len(rows),
        'logDir': str(paths.data_dir() / 'logs'),
    }


@router.get('/diagnostics/runs/{rid}')
def diagnostics_run_detail(rid: str):
    """Return replay + process timeline + span tree for one run."""
    rid = str(rid or '').strip()
    if not rid:
        raise HTTPException(404, '运行不存在')
    detail = replay(rid)
    events = (
        (_runtime_replay_projection(rid) or {}).get('events')
        or agent_store.replay(rid)
        or []
    )
    production = replay_production(
        events,
        checkpoint={'status': detail.get('status'), 'state': {
            'phase': detail.get('phase'),
            'current_node': detail.get('currentNode'),
            'active_workflow': detail.get('activeWorkflow'),
        }},
    )
    return {
        **detail,
        'timeline': _diag_timeline(detail.get('items') or []),
        'trace': [_span_tree(root) for root in production.roots],
        'eventNames': production.event_names[:300],
        'traceFailures': production.failures,
        'eventCount': len(events),
    }


@router.get('/diagnostics/logs')
def diagnostics_logs(source: str = 'agent', tail: int = 200):
    """Tail local operational log files (agent.log / server.log)."""
    kind = str(source or 'agent').strip().lower()
    if kind not in _DIAG_LOG_SOURCES:
        raise HTTPException(422, 'source 仅支持 agent 或 server')
    capped = max(1, min(int(tail or 200), 2000))
    log_path = paths.data_dir() / 'logs' / f'{kind}.log'
    if not log_path.is_file():
        return {
            'source': kind,
            'path': str(log_path),
            'exists': False,
            'lines': [],
            'truncated': False,
            'sizeBytes': 0,
        }
    try:
        raw = log_path.read_text(encoding='utf-8', errors='replace')
    except OSError as exc:
        raise HTTPException(500, f'读取日志失败：{exc}') from None
    all_lines = raw.splitlines()
    lines = all_lines[-capped:]
    return {
        'source': kind,
        'path': str(log_path),
        'exists': True,
        'lines': lines,
        'truncated': len(all_lines) > len(lines),
        'totalLines': len(all_lines),
        'sizeBytes': log_path.stat().st_size,
    }


def _session_replay_run(
    run_id: str,
    session_id: str,
    query: str,
    *,
    fallback_status: str,
    error: str | None = None,
    protocol_task_id: str | None = None,
    allow_legacy_fallback: bool,
) -> dict[str, Any]:
    """Project one LASP or legacy run using the existing canonical RunView."""
    runtime_projection = _runtime_replay_projection(run_id)
    checkpoint = runtime_projection.get('checkpoint') if runtime_projection else None
    if isinstance(checkpoint, dict):
        state = checkpoint.get('state') if isinstance(checkpoint.get('state'), dict) else {}
        checkpoint_status = str(
            runtime_projection.get('checkpointStatus') or checkpoint.get('status') or 'running'
        )
        resumable = to_persisted_status(checkpoint_status) != 'done' and run_id not in control.ACTIVE
    elif allow_legacy_fallback:
        try:
            state, checkpoint_status = agent_store.load_checkpoint(run_id)
            resumable = to_persisted_status(checkpoint_status) != 'done' and run_id not in control.ACTIVE
        except ValueError:
            state = None
            checkpoint_status = fallback_status
            resumable = False
    else:
        state = None
        checkpoint_status = fallback_status
        resumable = to_persisted_status(checkpoint_status) != 'done' and run_id not in control.ACTIVE

    if runtime_projection is not None and runtime_projection.get('events'):
        events = runtime_projection['events']
    elif allow_legacy_fallback:
        events = agent_store.replay(run_id)
    else:
        events = []

    widgets = _runtime_widgets(run_id)
    if not widgets:
        for widget in store.run_widgets(run_id):
            spec = json.loads(widget['spec_json']) if widget['spec_json'] else {
                'id': widget['id'], 'type': widget['widget_type'], 'agent': widget['agent'],
                'topicKey': widget['topic_key'], 'title': widget['title'],
                'layout': {'zone': widget['zone'], 'span': widget['span'], 'order': widget['order_idx']},
                'state': widget['state'], 'data': json.loads(widget['payload_json'] or '{}'),
            }
            if spec.get('id', '').startswith(run_id + ':'):
                spec['id'] = spec['id'][len(run_id) + 1:]
            widgets.append(spec)
    if not widgets:
        widgets = _rebuild_widgets(run_id, events)

    view_payload = dict(state or {})
    view_payload.setdefault(
        'status', checkpoint_status if state or not allow_legacy_fallback else fallback_status,
    )
    view = RunView.from_persisted(
        run_id, events, view_payload,
        items=RunView.items_from_events(run_id, events, session_id),
    )
    result = {
        **view.to_api_dict(), 'query': query, 'error': error,
        'resumable': resumable, 'widgets': widgets, 'sessionId': session_id,
    }
    if protocol_task_id:
        result.update(
            protocolTaskId=protocol_task_id,
            protocolEvents=_protocol_replay(protocol_task_id),
        )
    return result


def _rebuild_widgets(run_id: str, events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Reconstruct result widgets for runs created before agent_widgets writes."""
    widgets: dict[str, dict[str, Any]] = {}
    for item in events:
        event = item.get('event')
        data = item.get('data') or {}
        if event == 'widget.emit' and isinstance(data.get('widget'), dict):
            widget = dict(data['widget'])
            if widget.get('id'):
                widgets[str(widget['id'])] = widget
        elif event == 'widget.patch':
            widget = widgets.get(str(data.get('id', '')))
            if not widget:
                continue
            target = widget.setdefault('data', {})
            keys = [key for key in str(data.get('dataPath') or '').split('.') if key]
            for key in keys[:-1]:
                child = target.get(key)
                if not isinstance(child, dict):
                    child = {}
                    target[key] = child
                target = child
            if keys:
                target[keys[-1]] = data.get('value')
            if data.get('state'):
                widget['state'] = data['state']
    return list(widgets.values())

@router.get('/previews/{pid}')
def preview(pid:str):
    try: return agent_store.preview(pid)
    except ValueError as e: raise HTTPException(404,str(e)) from None

@router.put('/previews/{pid}')
async def edit(pid:str,request:Request):
    body=await request.json()
    try: return edit_runtime_preview(pid,body.get('payload'),body.get('revision'))
    except ValueError as e: raise HTTPException(409,str(e)) from None

@router.post('/previews/{pid}/confirm')
async def confirm(pid:str,request:Request):
    body=await request.json()
    p=preview(pid)
    context=type('PreviewContext', (), {'run_id': p['run_id']})()
    actor = str(body.get('actor') or request.headers.get('x-lumavest-actor') or 'user')
    from lumavest.agent_runtime.financial_audit_gate import FinancialAuditGateError
    from lumavest.agent_runtime.ingest_commit import gated_ledger_commit
    from lumavest.tools import ToolError
    runtime_store = getattr(_lasp_server(), 'runtime_store', None)
    try:
        payload = await asyncio.to_thread(
            gated_ledger_commit,
            preview_id=pid,
            revision=body.get('revision'),
            actor=actor,
            run_id=str(p.get('run_id') or ''),
            session_id=str(p.get('session_id') or p.get('sessionId') or ''),
            runtime_store=runtime_store,
            ctx=context,
        )
    except FinancialAuditGateError as error:
        raise HTTPException(403, str(error)) from None
    except ToolError as error:
        code = getattr(error, 'code', '') or ''
        status = 403 if code.startswith('financial_') else 409
        raise HTTPException(status, str(error) or '确认失败，请核对预览') from None
    except (ValueError, Exception) as error:
        raise HTTPException(409, str(error) or '确认失败，请核对预览') from None
    return {
        'result': {'ok': True, 'data': payload.get('data')},
        'runId': payload.get('runId') or p['run_id'],
        'financialAudit': payload.get('financialAudit'),
    }

@router.post('/previews/{pid}/cancel')
async def cancel_preview(pid:str, request:Request):
    body = {}
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    p = None
    try:
        p = preview(pid)
    except HTTPException:
        p = None
    if p:
        actor = str(body.get('actor') or request.headers.get('x-lumavest-actor') or 'user')
        from lumavest.agent_runtime.financial_confirm import seal_human_ledger_confirm
        try:
            seal_human_ledger_confirm(
                run_id=str(p.get('run_id') or ''),
                preview_id=pid,
                revision=body.get('revision') or p.get('revision') or 'cancelled',
                actor=actor,
                session_id=str(p.get('session_id') or p.get('sessionId') or ''),
                reject=True,
                reason='preview cancelled by human',
            )
        except Exception:  # noqa: BLE001 - cancel should still mark preview cancelled
            pass
    with store.connect() as conn:
        conn.execute("UPDATE agent_previews SET status='cancelled' WHERE id=? AND status='pending'",(pid,))
    return {'ok':True}

@router.get('/memories')
def memories(sessionId:str|None=None, status:str='active', includeArchived:bool=False):
    if sessionId and not store.get_session(sessionId): raise HTTPException(404,'会话不存在')
    try:
        return {'rows': agent_store.list_memories(
            sessionId, status=status, include_archived=bool(includeArchived),
        )}
    except ValueError as e:
        raise HTTPException(422, str(e)) from None

@router.post('/memories')
async def remember(request:Request):
    body=await request.json()
    try:
        sid=body.get('sessionId')
        if sid and not store.get_session(sid): raise ValueError('会话不存在')
        return {'key':agent_store.remember(body.get('value',''), 'user', body.get('type','user_pref'), body.get('key'), sid,
            category=body.get('category','semantic'), importance=body.get('importance',0.5),
            confidence=body.get('confidence',1.0), source_ref=body.get('sourceRef'),
            supersedes_key=body.get('supersedesKey'), workspace_id=body.get('workspaceId'),
            project_id=body.get('projectId'), task_id=body.get('taskId'), agent_id=body.get('agentId'))}
    except ValueError as e: raise HTTPException(422,str(e)) from None

@router.delete('/memories/{key}')
def forget(key:str, hard:bool=False):
    try:
        return agent_store.forget(key, hard=bool(hard))
    except ValueError as e:
        raise HTTPException(404 if '不存在' in str(e) else 422, str(e)) from None

@router.post('/memories/{key}/restore')
def restore_memory(key:str):
    try:
        return agent_store.restore_memory(key)
    except ValueError as e:
        raise HTTPException(404 if '不存在' in str(e) else 422, str(e)) from None

@router.post('/memories/reindex')
def reindex_memories():
    return {'ok': True, 'indexed': agent_store.rebuild_memory_index()}

@router.get('/memory-conflicts')
def memory_conflicts(sessionId:str|None=None, projectId:str|None=None, status:str='pending', scan:bool=True):
    return {'rows': agent_store.list_conflicts(
        session_id=sessionId, project_id=projectId, status=status, scan=bool(scan),
    )}

@router.post('/memory-conflicts/{conflict_id}/resolve')
async def resolve_memory_conflict(conflict_id:int, request:Request):
    body = await request.json()
    try:
        return agent_store.resolve_conflict(
            conflict_id,
            resolution=str(body.get('resolution') or 'keep_both'),
            merge_value=body.get('mergeValue') or body.get('value'),
        )
    except ValueError as e:
        raise HTTPException(422, str(e)) from None

@router.post('/sessions/{sid}/close')
def close(sid:str):
    try:
        close_projected_session(
            sid,
            protocol_store=_protocol_store(),
            legacy_close=store.close_session,
            legacy_get=store.get_session,
        )
    except LookupError:
        raise HTTPException(404, '会话不存在') from None
    except ProtocolError as error:
        raise HTTPException(409, str(error)) from None
    return {'ok': True}

@router.put('/sessions/{sid}')
async def rename(sid:str, request:Request):
    body = await request.json()
    title = str(body.get('title') or '').strip()[:120]
    if not title:
        raise HTTPException(422, '任务标题不能为空')
    try:
        cleaned = rename_projected_session(
            sid,
            title,
            protocol_store=_protocol_store(),
            legacy_rename=store.rename_session,
            legacy_get=store.get_session,
        )
    except LookupError:
        raise HTTPException(404, '会话不存在') from None
    except ValueError as error:
        raise HTTPException(422, str(error) or '任务标题不能为空') from None
    except ProtocolError as error:
        raise HTTPException(409, str(error)) from None
    return {'ok': True, 'title': cleaned}
