"""统一 runtime 输入上下文。"""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any

@dataclass
class RunContext:
    query: str = ""
    run_id: str = ""
    resume_run_id: str | None = None
    session_id: str | None = None
    images: list[str] = field(default_factory=list)
    selected_agents: list[str] = field(default_factory=list)
    provider_id: str | None = None
    model: str | None = None
    intent_decision: dict[str, Any] | None = None
    plan_decision: dict[str, Any] | None = None

def prepare_run_context(*, query: str = "", run_id: str = "", session_id: str | None = None,
                        images: list[str] | None = None, selected_agents: list[str] | None = None,
                        resume_run_id: str | None = None,
                        provider_id: str | None = None, model: str | None = None,
                        intent_decision: dict[str, Any] | None = None,
                        plan_decision: dict[str, Any] | None = None) -> RunContext:
    return RunContext(query=query, run_id=run_id, resume_run_id=resume_run_id, session_id=session_id,
                      images=list(images or []), selected_agents=list(selected_agents or []),
                      provider_id=provider_id, model=model,
                      intent_decision=intent_decision, plan_decision=plan_decision)
