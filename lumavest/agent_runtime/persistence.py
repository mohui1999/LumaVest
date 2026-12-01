"""runtime 持久化钩子，隔离具体数据库实现。"""
from __future__ import annotations
from dataclasses import dataclass
from typing import Callable
from .protocol import AgentEvent, RunState
from .trace import TraceSpan

@dataclass
class PersistenceHooks:
    save_checkpoint: Callable[[RunState], None] | None = None
    save_event: Callable[[RunState, AgentEvent], None] | None = None
    save_trace: Callable[[TraceSpan], None] | None = None
    def checkpoint(self, state: RunState) -> None:
        if self.save_checkpoint: self.save_checkpoint(state)
    def event(self, state: RunState, event: AgentEvent) -> None:
        if self.save_event: self.save_event(state, event)
    def trace(self, span: TraceSpan) -> None:
        if self.save_trace: self.save_trace(span)
