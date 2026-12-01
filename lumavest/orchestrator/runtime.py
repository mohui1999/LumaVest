"""Canonical LumaVest runtime entry.

All runs use the HybridRuntime loop. Business nodes, tools, checkpoints, trace,
retry and resume live under ``lumavest.agent_runtime``.
"""

from __future__ import annotations

from lumavest.agent_runtime.context import prepare_run_context


def prepare_runtime_context(**kwargs):
    return prepare_run_context(**kwargs)


def stream_run(query: str = "", *, selected_agents=None, session_id=None,
               has_image=False, image_ref="", image_refs=None, resume_run_id=None,
               run_id=None, provider_id=None, model=None,
               intent_decision=None, plan_decision=None, cancel_event=None,
               runtime_event_sink=None, runtime_store=None):
    from lumavest.orchestrator.hybrid_entry import stream_hybrid_run

    context = prepare_run_context(
        query=query, run_id=run_id or "", resume_run_id=resume_run_id,
        session_id=session_id,
        images=image_refs or ([image_ref] if image_ref else []),
        selected_agents=selected_agents, provider_id=provider_id, model=model,
        intent_decision=intent_decision, plan_decision=plan_decision,
    )
    yield from stream_hybrid_run(
        context.query, session_id=context.session_id, images=context.images,
        selected_agents=context.selected_agents, run_id=context.run_id,
        provider_id=context.provider_id, model=context.model,
        resume_run_id=context.resume_run_id, persist=True,
        planner_decide=context.plan_decision,
        intent_decision=context.intent_decision,
        cancel_event=cancel_event,
        runtime_event_sink=runtime_event_sink,
        runtime_store=runtime_store,
    )


__all__ = ["prepare_runtime_context", "stream_run"]
