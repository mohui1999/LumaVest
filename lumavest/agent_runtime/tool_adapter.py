"""统一把 LumaVest ToolRegistry 接入 HybridRuntime。"""
from __future__ import annotations
from typing import Any
import time
from lumavest.tools import ToolContext, ToolRegistry, args_digest
from lumavest.policy import PolicyDecision
from .protocol import (Action, AgentEvent, NodeResult, RunState,
                       ToolCallEnvelope, ToolResultEnvelope)
from .trace import TraceRecorder
from .approval import ApprovalPolicy
from .policy_engine import PolicyDecisionEngine


def _history_widget(action: Action, result: dict[str, Any]) -> list[AgentEvent]:
    if action.name != "builtin:market.chart":
        return []
    from .followups import chart_widget_from_tool_result

    widget = chart_widget_from_tool_result(result, range_=action.args.get("range") or "3mo")
    return [AgentEvent("widget.emit", {"widget": widget})] if widget else []


class RegistryToolExecutor:
    def __init__(self, registry: ToolRegistry, *, max_permission: str = "network",
                 tracer: TraceRecorder | None = None,
                 approval_policy: ApprovalPolicy | None = None,
                 policy_engine: PolicyDecisionEngine | None = None) -> None:
        self.registry = registry
        self.max_permission = max_permission
        self.tracer = tracer
        self.approval_policy = approval_policy or ApprovalPolicy(max_permission=max_permission)
        self.policy_engine = policy_engine

    def __call__(self, action: Action, state: RunState) -> NodeResult:
        ctx = ToolContext(
            run_id=str(state.values.get("run_id") or ""),
            agent=str(state.values.get("agent") or "cio"),
            market=str(state.values.get("market") or ""),
            session_id=str(state.values.get("session_id") or ""),
            max_permission=("write" if action.name in set(state.values.get("approved_tools") or [])
                            else self.max_permission),
            confirmed=set(state.values.get("approved_tools") or []),
            allow=set(state.values.get("allowed_tools") or {action.name}),
            registry=self.registry,
        )
        spec = self.registry.get(action.name)
        action_id = args_digest({"kind": action.kind, "name": action.name, "args": action.args})
        call = ToolCallEnvelope.create(
            action_id=action_id, tool=action.name, args_digest=args_digest(action.args),
            turn_id=str(state.values.get("turn_id") or ""),
            response_id=state.values.get("response_id"),
            attempt=int(state.values.get("node_attempt") or 1),
            call_id=state.values.get("tool_call_id"),
        )
        state.values["tool_call_id"] = call.call_id
        call_event = AgentEvent("tool.call", {
            **call.to_dict(),
            "source": spec.source if spec else "",
            "toolVersion": getattr(spec, "version", "") if spec else "",
        })
        permission = str(getattr(spec, "permission", None) or "read") if spec else "read"
        policy_decision = PolicyDecision(allowed=True, policy="runtime").bind_action(
            action={"kind": action.kind, "name": action.name,
                    "argsDigest": args_digest(action.args)}, action_id=action_id,
        ).to_dict()
        def policy_events() -> list[AgentEvent]:
            return [AgentEvent("policy.combined", policy_decision)] if self.policy_engine else []
        if spec and state.values.get("dry_run") and permission in {"write", "trade"}:
            result = {"ok": False, "error": "dry_run_denied", "message": "shadow 运行禁止写操作",
                      "policyDecision": policy_decision}
            return NodeResult({"last_tool_result": result}, events=[
                *policy_events(), call_event, AgentEvent("tool.result", {
                **result, **ToolResultEnvelope(call.call_id, action_id, action.name,
                                               "error", False, error=result).to_dict(),
            })], status="tool_error")
        if spec:
            approval = (self.policy_engine.evaluate_tool(action, spec, state)
                         if self.policy_engine else self.approval_policy.evaluate(spec, state.values))
            policy_decision = approval.to_dict()
            state.values["policy_decision"] = policy_decision
            if not approval.allowed:
                result = {"ok": False, "error": "permission_denied", "message": approval.reason,
                          "policyDecision": policy_decision}
                result_event = {
                    **result,
                    **ToolResultEnvelope(call.call_id, action_id, action.name,
                                         "error", False, error=result).to_dict(),
                }
                return NodeResult({"last_tool_result": result}, events=[
                    *policy_events(),
                    call_event, AgentEvent("tool.result", result_event),
                ], status="tool_error")
            if approval.requires_approval:
                action_id = args_digest({"kind": action.kind, "name": action.name, "args": action.args})
                requested_at = time.time()
                request = {"tool": action.name, "permission": permission,
                           "actionId": action_id, "argsDigest": args_digest(action.args),
                           "approvalId": f"approval:{state.values.get('run_id', '')}:{action_id}",
                           "toolVersion": getattr(spec, "version", ""),
                           "permissionContext": dict(approval.permission_context),
                           "policyDecision": policy_decision,
                           "requestedAt": requested_at,
                           "expiresAt": requested_at + self.approval_policy.approval_timeout_sec}
                approval_span = self.tracer.start(
                    "approval", f"request:{action.name}",
                    parent_span_id=state.values.get("current_span_id"),
                    input_value=action.args,
                    metadata={
                        **dict(state.values.get("runtime_metadata") or {}),
                        "approvalId": request["approvalId"],
                        "tool": action.name, "toolVersion": request["toolVersion"],
                        "permissionContext": request["permissionContext"],
                    },
                ) if self.tracer else None
                if approval_span and self.tracer:
                    self.tracer.finish(approval_span, output_value=request, status="paused")
                return NodeResult(
                    {"pending_approval": request, "approval_request": request},
                    events=[*policy_events(),
                            AgentEvent("approval.request", {**request, "reason": approval.reason})],
                    status="awaiting_confirmation",
                )
        cached_results = state.values.setdefault("tool_results_by_key", {})
        cached = cached_results.get(call.idempotency_key)
        claim_tool = state.values.get("claim_tool_execution")
        complete_tool = state.values.get("complete_tool_execution")
        durable_record = None
        if callable(claim_tool):
            durable_record = claim_tool(
                str(state.values.get("run_id") or ""), call.idempotency_key,
                call.call_id, action.name, permission,
            )
            if durable_record.get("status") == "succeeded":
                cached = durable_record.get("result")
            elif durable_record.get("status") == "unknown":
                result = {"ok": False, "error": "tool_execution_unknown",
                          "message": "工具可能已产生外部副作用，需人工确认后才能继续"}
                return NodeResult(
                    {"last_tool_result": result, "tool_execution_recovery": {
                        "tool": action.name, "actionId": action_id,
                        "callId": call.call_id, "idempotencyKey": call.idempotency_key,
                    }},
                    events=[call_event, AgentEvent("tool.result", {
                        **result, **ToolResultEnvelope(
                            call.call_id, action_id, action.name, "unknown", False, error=result,
                        ).to_dict(),
                    }), AgentEvent("approval.request", {
                        "kind": "tool_execution_unknown", "tool": action.name,
                        "actionId": action_id, "callId": call.call_id,
                        "idempotencyKey": call.idempotency_key,
                        "options": ["mark_succeeded", "allow_retry"],
                    })], status="awaiting_confirmation",
                )
        if isinstance(cached, dict) and cached.get("ok"):
            result_envelope = ToolResultEnvelope(
                call.call_id, action_id, action.name, "ok", True,
                output=cached.get("data"),
            )
            return NodeResult(
                {"last_tool_result": cached},
                events=[*policy_events(), call_event, AgentEvent("tool.result", {
                    **cached, **result_envelope.to_dict(), "replayed": True,
                }), *_history_widget(action, cached)],
            )
        metadata = dict(state.values.get("runtime_metadata") or {})
        if spec:
            metadata.update({"source": spec.source, "serverId": getattr(spec, "server_id", ""),
                        "toolVersion": getattr(spec, "version", ""),
                        "skillIds": state.values.get("skill_ids", [])})
        trace_parent_id = state.values.get("current_span_id")
        span = self.tracer.start("tool", action.name,
                                 parent_span_id=trace_parent_id,
                                 input_value=action.args, metadata=metadata) if self.tracer else None
        mcp_span = None
        network_span = None
        if span and self.tracer and spec and spec.source == "mcp":
            mcp_span = self.tracer.start(
                "mcp", action.name, parent_span_id=span.span_id,
                input_value=action.args,
                metadata={"serverId": getattr(spec, "server_id", ""),
                          "serverVersion": getattr(spec, "version", "")},
            )
            network_span = self.tracer.start(
                "network_policy", "mcp.network", parent_span_id=mcp_span.span_id,
                input_value={"tool": action.name},
                metadata={"decision": "allow", "mode": "mcp_external"},
            )
            state.values["current_span_id"] = mcp_span.span_id
        elif span and self.tracer:
            state.values["current_span_id"] = span.span_id
        try:
            result = self.registry.invoke_by_id(action.name, action.args, ctx=ctx)
        except Exception as error:
            if span and self.tracer:
                self.tracer.finish(span, output_value={
                    "errorType": type(error).__name__, "error": str(error),
                }, status="error")
            if network_span and self.tracer:
                self.tracer.finish(network_span, output_value={"decision": "allow"}, status="error")
            if mcp_span and self.tracer:
                self.tracer.finish(mcp_span, output_value={"error": str(error)}, status="error")
            state.values["current_span_id"] = trace_parent_id
            raise
        if span and self.tracer:
            self.tracer.finish(span, output_value=result, status="ok" if result.get("ok") else "error")
        if mcp_span and self.tracer:
            self.tracer.finish(mcp_span, output_value=result, status="ok" if result.get("ok", True) else "error")
        if network_span and self.tracer:
            self.tracer.finish(network_span, output_value={"decision": "allow"},
                               status="ok" if result.get("ok", True) else "error")
        state.values["current_span_id"] = trace_parent_id
        # Non-idempotent timeouts leave the claim unsettled so a later reclaim
        # surfaces as unknown and cannot auto-retry the write.
        if isinstance(result, dict) and result.get("error") == "tool_execution_unknown":
            result_envelope = ToolResultEnvelope(
                call.call_id, action_id, action.name, "unknown", False, error=result,
            )
            return NodeResult(
                {"last_tool_result": result, "tool_execution_recovery": {
                    "tool": action.name, "actionId": action_id,
                    "callId": call.call_id, "idempotencyKey": call.idempotency_key,
                }},
                events=[*policy_events(), call_event, AgentEvent("tool.result", {
                    **result, **result_envelope.to_dict(), "policyDecision": policy_decision,
                }), AgentEvent("approval.request", {
                    "kind": "tool_execution_unknown", "tool": action.name,
                    "actionId": action_id, "callId": call.call_id,
                    "idempotencyKey": call.idempotency_key,
                    "options": ["mark_succeeded", "allow_retry"],
                    "timeoutMode": result.get("timeoutMode"),
                    "safeToRetry": False,
                })],
                status="awaiting_confirmation",
            )
        result_envelope = ToolResultEnvelope(
            call.call_id, action_id, action.name,
            "ok" if result.get("ok") else "error", bool(result.get("ok")),
            output=result.get("data"), error=None if result.get("ok") else result,
        )
        result_event = {**result, **result_envelope.to_dict(), "policyDecision": policy_decision}
        if not result.get("ok"):
            return NodeResult({"last_tool_result": result}, events=[
                *policy_events(), call_event,
                AgentEvent("tool.result", result_event),
            ], status="tool_error")
        if durable_record and durable_record.get("status") == "claimed" and callable(complete_tool):
            complete_tool(
                str(state.values.get("run_id") or ""), call.idempotency_key,
                durable_record.get("claimToken", ""), result,
            )
        cached_results[call.idempotency_key] = dict(result)
        events = [
            *policy_events(), call_event,
            AgentEvent("tool.result", result_event),
            *_history_widget(action, result),
        ]
        # Phase-1「顺手挂」: durable MarketOverview so the chat turn shows quote
        # even if the frontend missed the tool.result shaping path.
        if action.name == "builtin:market.quote":
            from .followups import quote_widget_from_tool_result
            widget = quote_widget_from_tool_result(result)
            if widget is not None:
                events.append(AgentEvent("widget.emit", {"widget": widget}))
        return NodeResult({"last_tool_result": result}, events=events)
