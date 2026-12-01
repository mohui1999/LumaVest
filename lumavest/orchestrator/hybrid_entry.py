"""Canonical HybridRuntime production entry。

This adapter only converts runtime events to the HTTP/SSE tuple shape; all
planning, workflow execution, tools and persistence stay on the canonical
agent_runtime path.
"""

from __future__ import annotations

from queue import Full, Queue
from threading import Event, Thread
from typing import Any, Iterator

from lumavest.agent_runtime import RunState, build_lumavest_runtime, PersistenceHooks, to_persisted_status
from lumavest.agent_runtime.dependencies import RuntimeDependencies
from lumavest.agent_runtime.protocol import NodeResult
from lumavest import config as cfg_mod
from lumavest.agent_runtime.registry import build_configured_registry
from lumavest.agent_runtime.agent_store_adapter import AgentStoreAdapter, trace_span_payload
from lumavest.agent_runtime.trace import build_trace_recorder
from lumavest.agent_runtime.execution import (
    AsyncTaskCoordinator, QueuedSqliteAsyncExecutionEnvironment,
    SqliteAsyncExecutionEnvironment, build_execution_environment,
    cancel_execution_task,
)
from lumavest.agent_runtime.metadata import canonical_runtime_metadata
from lumavest.agent_runtime import build_semantic_envelope
from lumavest.agent_runtime.research_context import load_research_context
from lumavest.agent_runtime.research_service import make_analyze_research
from lumavest.db import agent_store, store
from lumavest.llm import LLMGateway
from lumavest.orchestrator.context import (
    append_session_assistant_message,
    assemble_session_context,
    ensure_session_user_message,
    format_memory_preferences,
)


def _verdict_transcript(state: RunState) -> str:
    """Extract a compact assistant summary without inventing portfolio numbers."""
    verdict = state.values.get("verdict")
    if not isinstance(verdict, dict):
        return ""
    inner = verdict.get("verdict") if isinstance(verdict.get("verdict"), dict) else verdict
    if not isinstance(inner, dict):
        return ""
    summary = str(inner.get("summary") or "").strip()
    label = str(inner.get("verdict") or "").strip()
    if summary and label:
        return f"{label}：{summary}"
    return summary or label


def cancel_persisted_execution(run_id: str, runtime_store: Any = None) -> bool:
    """Cancel the async task referenced by a canonical persisted checkpoint.

    This is deliberately a recovery-side operation: it never submits or
    resumes a task, and it only marks the runtime checkpoint cancelled after
    the durable execution environment reports the task as cancelled.
    """

    if not run_id:
        return False
    adapter = AgentStoreAdapter(
        run_id,
        checkpoint_store=runtime_store,
        store_module=agent_store,
    )
    try:
        _envelope, state = adapter.load()
    except (AttributeError, KeyError, ValueError):
        return False
    checkpoint = state.values.get("execution_task") or {}
    if not isinstance(checkpoint, dict) or not checkpoint.get("task_id"):
        return False
    environment_id = str(
        checkpoint.get("environment_id") or checkpoint.get("environmentId") or ""
    )
    environment = (
        QueuedSqliteAsyncExecutionEnvironment()
        if environment_id == "sqlite-queued"
        else SqliteAsyncExecutionEnvironment()
    )
    try:
        task = cancel_execution_task(environment, checkpoint)
    except (KeyError, RuntimeError, ValueError):
        return False
    if task.status != "cancelled":
        return False
    state.values["execution_task"] = task.to_dict()
    state.status = "cancelled"
    state.values["node_error"] = {
        "type": "NodeCancelled", "message": "durable execution task cancelled",
    }
    adapter.checkpoint(state)
    return True


def stream_hybrid_run(
    query: str = "", *, gateway: Any = None, session_id: str | None = None,
    images: list[str] | None = None, run_id: str = "", selected_agents: list[str] | None = None,
    provider_id: str | None = None, model: str | None = None,
    intent_decision: dict[str, Any] | None = None,
    resume_run_id: str | None = None,
    persist: bool = False,
    planner_decide: Any = None, checkpoint: Any = None, event_sink: Any = None,
    cancel_event: Any = None,
    runtime_event_sink: Any = None,
    runtime_store: Any = None,
    stream_queue_size: int = 256,
) -> Iterator[tuple[str, dict[str, Any]]]:
    """Run the canonical runtime and expose events as name/payload tuples."""
    if int(stream_queue_size) < 1:
        raise ValueError("stream_queue_size must be positive")
    effective_cancel_event = cancel_event or Event()
    native_persistence = runtime_store is not None or runtime_event_sink is not None
    cfg = cfg_mod.validate_runtime_config(cfg_mod.load(reload=True))
    if planner_decide is None and resume_run_id:
        checkpoint_source = runtime_store or agent_store
        load_checkpoint = getattr(checkpoint_source, "load_checkpoint", None)
        try:
            if not callable(load_checkpoint):
                raise ValueError("checkpoint source is unavailable")
            saved_payload, _saved_status = load_checkpoint(resume_run_id)
            saved_plan = (saved_payload.get('state') or {}).get('plan_decision')
            if isinstance(saved_plan, dict):
                planner_decide = saved_plan
        except ValueError:
            pass
    # Build the prompt window once at the durable entry point.  This keeps the
    # planner and every downstream workflow on the same bounded conversation
    # context instead of letting each provider accumulate unbounded history.
    # Fresh runs and resumes both reassemble so pause/recover cannot keep a
    # stale window or skip newly written memories.
    session_context = assemble_session_context(session_id, cfg) if session_id else {
        "messages": [], "digest": None, "token_est": 0, "truncated": False,
    }
    # Memory lookup is read-only. Global prefs remain available even without a
    # session; session-scoped rows still require session_id inside recall().
    recalled_memories = agent_store.recall(query, session_id) if query else []
    user_preferences = format_memory_preferences(recalled_memories)
    runtime_registry = build_configured_registry(cfg)
    from lumavest.agent_runtime.intent_plan import make_intent_decider, plan_from_intent
    frozen_plan: dict[str, Any] | None = None
    if callable(planner_decide) and not isinstance(planner_decide, type):
        # Keep injected decide callables (tests, scripted resume, evals).
        pass
    else:
        if isinstance(planner_decide, dict):
            frozen_plan = planner_decide if planner_decide.get("action") else {
                "action": {"kind": "workflow", "name": "research"},
                "reason": "使用已确认的分析计划进入研究 workflow",
            }
        elif isinstance(intent_decision, dict) and isinstance(intent_decision.get("planDecision"), dict):
            frozen_plan = intent_decision["planDecision"]
        elif isinstance(intent_decision, dict) and intent_decision.get("capability"):
            frozen_plan = plan_from_intent(
                intent_decision,
                query=query,
                has_image=bool(images),
            )
        # IntentStage owns classification; runtime only executes the bound plan.
        planner_decide = make_intent_decider(fixed=frozen_plan)

    # Research / ingest workflows may still need an LLM for node work.
    def _llm_ready() -> bool:
        if cfg.llm.api_key or any(p.api_key for p in cfg.llm.providers):
            return True
        bases = [cfg.llm.base_url, *(p.base_url for p in cfg.llm.providers)]
        return any(
            base and any(host in str(base).lower() for host in ("127.0.0.1", "localhost", "[::1]"))
            for base in bases
        )

    if gateway is None and _llm_ready():
        gateway = LLMGateway(cfg, session_id=session_id, provider_id=provider_id, model=model)
    execution_environment = build_execution_environment(
        getattr(getattr(cfg, "context", None), "execution_environment", "local")
    )
    tool_versions = {
        spec.id: str(getattr(spec, "version", ""))
        for spec in (runtime_registry.tool_registry.all_specs()
                     if runtime_registry.tool_registry else ())
    }
    skill_versions = {
        str(getattr(skill, "id", "")): str(getattr(skill, "version", ""))
        for skill in runtime_registry.skills if getattr(skill, "id", "")
    }
    adapter = AgentStoreAdapter(
        resume_run_id or run_id,
        checkpoint_store=runtime_store,
        expected_dependency_versions={
            "toolVersions": tool_versions, "skillVersions": skill_versions,
        },
    ) if (resume_run_id or (persist and run_id)) else None
    widget_store = runtime_store if runtime_store is not None else store
    checkpoint = checkpoint or (adapter.checkpoint if adapter else None)
    if event_sink is None and adapter:
        if runtime_event_sink is not None:
            # RuntimeController is the canonical event writer for AppServer
            # runs.  The runtime event sink will persist the event and its
            # widget projection together, so do not write a legacy event or
            # widget projection from the runtime persistence hook as well.
            def event_sink(_state: RunState, _event: Any) -> None:
                return None
        else:
            def event_sink(state: RunState, event: Any) -> None:
                adapter.event(state, event)
                if event.event == "widget.emit" and isinstance(event.payload.get("widget"), dict):
                    widget_store.save_widget(adapter.run_id, event.payload["widget"])
                elif event.event == "widget.patch":
                    widget_store.patch_widget(
                        adapter.run_id, event.payload.get("id", ""),
                        event.payload.get("dataPath", ""), event.payload.get("value"),
                        event.payload.get("state"),
                    )
    tracer = build_trace_recorder(
        cfg,
        trace_id=f"run:{resume_run_id or run_id}",
        sink=adapter.trace if adapter else None,
    )
    async_backend = str(getattr(getattr(cfg, "context", None), "async_execution_environment", "local"))
    async_tasks = AsyncTaskCoordinator(
        QueuedSqliteAsyncExecutionEnvironment() if async_backend == "durable-queue"
        else SqliteAsyncExecutionEnvironment()
    ) if adapter else None
    runtime = build_lumavest_runtime(
        planner_decide=planner_decide,
        dependencies=RuntimeDependencies(
            run_analysis=make_analyze_research(gateway),
            load_research_context=load_research_context,
        ),
        checkpoint=checkpoint,
        persistence=PersistenceHooks(save_checkpoint=checkpoint, save_event=event_sink,
                                      save_trace=adapter.trace if adapter else None),
        cfg=cfg,
        cancel_requested=effective_cancel_event.is_set,
        tracer=tracer,
        execution_environment=execution_environment,
        async_tasks=async_tasks,
        runtime_metadata=canonical_runtime_metadata({
            "modelVersion": str(model or cfg.llm.model_deep),
            "providerId": str(getattr(cfg.llm, "provider", "")),
            "toolVersions": tool_versions,
            "promptVersion": "planner-v1",
            "executionEnvironment": {
                "id": execution_environment.id, "version": execution_environment.version,
                "capabilities": list(getattr(execution_environment, "capabilities", ())),
            },
        }),
    )
    if resume_run_id and adapter:
        run_id = resume_run_id
        _envelope, state = adapter.load()
        effective_query = query or state.values.get("query", "")
        effective_session = session_id or state.values.get("session_id")
        if effective_session:
            session_context = assemble_session_context(str(effective_session), cfg)
        if effective_query:
            recalled_memories = agent_store.recall(str(effective_query), effective_session)
            user_preferences = format_memory_preferences(recalled_memories)
        state.patch({"gateway": gateway, "query": effective_query,
                     "session_id": effective_session,
                     "images": images or state.values.get("images", []),
                     "selected_agents": selected_agents or state.values.get("selected_agents", []),
                     "market": cfg.portfolio.default_market,
                     "session_context": session_context,
                     "recalled_memories": recalled_memories,
                     "user_preferences": user_preferences})
    else:
        semantic_envelope = build_semantic_envelope(intent_decision or {}).to_dict() if intent_decision else {}
        # Keep messages as the multi-turn window for assemble_session_context on
        # both legacy and native LASP paths. Dedupe covers REST /intent which
        # may already have written the same user turn for analyze.
        if session_id and query:
            ensure_session_user_message(session_id, query)
        intent_payload = intent_decision or {}
        state = RunState(values={
            "query": query, "gateway": gateway, "session_id": session_id,
            "images": images or [], "run_id": run_id,
            "selected_agents": selected_agents or [],
            "intent_decision": intent_payload,
            "semantic_envelope": semantic_envelope,
            "plan_decision": frozen_plan,
            "intent": str(intent_payload.get("intent") or ""),
            "symbols": list(intent_payload.get("symbols") or []),
            "market": cfg.portfolio.default_market,
            "session_context": session_context,
            "recalled_memories": recalled_memories,
            "user_preferences": user_preferences,
        })
    # Non-persisted bridge runs may use an arbitrary synthetic run id and must
    # remain database-free; production/persisted runs get the canonical steer
    # queue.  AppServer runs use RuntimeStore; direct compatibility runs keep
    # the legacy AgentStore queue.
    if persist and adapter is not None and (
        runtime_store is not None
        or (not native_persistence and getattr(adapter, "store", None) is agent_store)
    ):
        input_store = runtime_store or agent_store
        state.values["load_pending_inputs"] = lambda: input_store.consume_run_inputs(run_id)
        state.values["finalize_pending_inputs"] = (
            lambda token, input_ids, status: input_store.finalize_run_inputs(
                run_id, token, input_ids, status,
            )
        )
        claim_store = runtime_store or agent_store
        state.values["claim_tool_execution"] = claim_store.claim_tool_execution
        state.values["complete_tool_execution"] = claim_store.complete_tool_execution
        state.values["claim_node_execution"] = claim_store.claim_node_execution
        state.values["complete_node_execution"] = claim_store.complete_node_execution
        state.values["fail_node_execution"] = claim_store.fail_node_execution
        state.values["claim_approval"] = claim_store.claim_approval
        state.values["complete_approval"] = claim_store.complete_approval
        state.values["claim_transition"] = claim_store.claim_transition
        state.values["complete_transition"] = claim_store.complete_transition
        if hasattr(claim_store, "resolve_tool_execution"):
            state.values["resolve_tool_execution"] = claim_store.resolve_tool_execution
        if hasattr(claim_store, "record_side_effect"):
            state.values["record_side_effect"] = claim_store.record_side_effect
        state.values["persist_tool_results"] = True
    queue: Queue[tuple[str, Any]] = Queue(maxsize=int(stream_queue_size))
    producer_stop = Event()

    def enqueue(event: Any) -> bool:
        if producer_stop.is_set():
            return False
        item = ("event", event)
        if getattr(event, "event", "") == "workflow.node.heartbeat":
            try:
                queue.put_nowait(item)
            except Full:
                return False
            return True
        while not producer_stop.is_set():
            try:
                queue.put(item, timeout=0.1)
                return True
            except Full:
                continue
        return False

    # Trace is an internal durable event, not a user-facing live stream item.
    # The App Server supplies this sink so trace spans share the LASP journal
    # with runtime events.  Legacy AgentStore trace writes remain available
    # only for direct non-AppServer compatibility runs.
    if runtime_event_sink is not None:
        legacy_trace_sink = None

        def persist_trace(span: Any) -> None:
            if legacy_trace_sink is not None:
                legacy_trace_sink(span)
            runtime_event_sink(
                "trace.span",
                trace_span_payload(
                    span,
                    run_id=run_id,
                    graph_id="lumavest",
                    graph_version="1",
                ),
            )

        tracer.sink = persist_trace

    def producer() -> None:
        state.values["emit_runtime_event"] = enqueue
        try:
            runtime_events = (
                runtime.resume_stream(state) if resume_run_id and state.status != "running"
                else runtime.run_until_pause_stream(state)
            )
            for event in runtime_events:
                if not enqueue(event):
                    return
            enqueue(type("StreamMarker", (), {"event": "__done__", "payload": None})())
        except BaseException as error:
            enqueue(type("StreamMarker", (), {"event": "__error__", "payload": error})())

    producer_thread = Thread(
        target=producer, name=f"lumavest-runtime-stream-{run_id or 'run'}", daemon=True,
    )
    producer_thread.start()
    completed = False
    try:
        while True:
            marker = queue.get()
            event_name = getattr(marker[1], "event", "") if marker[0] == "event" else ""
            if marker[0] == "event" and event_name not in {"__done__", "__error__"}:
                event = marker[1]
                yield event.event, {"runId": run_id, **event.payload}
                continue
            if marker[0] == "event" and event_name == "__error__":
                raise marker[1].payload
            completed = True
            break
        producer_thread.join(timeout=1.0)
        tracer.flush()
        if state.status == "completed":
            sid = state.values.get("session_id") or session_id
            transcript = _verdict_transcript(state)
            if sid and transcript:
                append_session_assistant_message(str(sid), transcript)
        if persist and adapter:
            # RuntimeController projects native terminal state into the
            # AppServer RunAttempt. Only the legacy direct worker keeps the
            # old agent_runs terminal projection.
            if not native_persistence:
                if state.status == "completed":
                    store.finish_run(run_id, verdict=(state.values.get("verdict") or {}).get("verdict", ""))
                elif state.status == "failed":
                    store.finish_run(run_id, error=(state.values.get("node_error") or {}).get("message", "runtime failed"))
            persisted_status = to_persisted_status(state.status)
            end = {"runId": run_id, "status": persisted_status,
                   "graphVersion": state.values.get("graph_version", "1")}
            final_event = type("RuntimeEvent", (), {"event": "run.end", "payload": end})()
            if runtime_event_sink is None:
                adapter.event(state, final_event)
            yield final_event.event, {"runId": run_id, **final_event.payload}
            from lumavest.agent_runtime.followups import build_followups

            intent = state.values.get("intent_decision") or state.values.get("intentDecision") or {}
            if not isinstance(intent, dict):
                intent = {}
            followups = build_followups(
                query=str(state.values.get("query") or query or ""),
                capability=str(intent.get("capability") or ""),
                symbols=list(intent.get("symbols") or state.values.get("symbols") or []),
            )
            finalized = type("RuntimeEvent", (), {
                "event": "run.finalized",
                "payload": {
                    "runId": run_id,
                    "status": persisted_status,
                    "resultReady": state.status == "completed",
                    "followups": followups,
                    "capability": str(intent.get("capability") or ""),
                    "symbols": list(intent.get("symbols") or [])[:8],
                },
            })()
            if runtime_event_sink is None:
                adapter.event(state, finalized)
            yield finalized.event, {"runId": run_id, **finalized.payload}
    finally:
        if not completed:
            producer_stop.set()
            effective_cancel_event.set()
            producer_thread.join(timeout=1.0)
        state.values.pop("emit_runtime_event", None)

__all__ = ["stream_hybrid_run"]
