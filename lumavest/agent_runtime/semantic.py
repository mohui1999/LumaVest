"""Canonical semantic decision shared by intent, planning and runtime."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


CAPABILITIES = frozenset({"agent", "analyze", "query", "ingest", "clarify", "chat"})


@dataclass(frozen=True)
class SemanticEnvelope:
    """Stable, bounded meaning of one user request.

    ``capability`` is chosen by the server IntentStage LLM
    (``route_capability(..., prefer_llm=True)``). Legacy ``agent`` remains
    accepted for old checkpoints but new tasks should emit analyze/query/
    ingest/clarify/chat and bind a fixed ``planDecision``.
    """

    version: str = "1"
    capability: str = "clarify"
    intent: str = ""
    symbols: tuple[str, ...] = ()
    confidence: float = 0.0
    reason: str = ""
    constraints: dict[str, Any] = field(default_factory=dict)
    reply: str = ""
    source: str = "intent_llm"

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["symbols"] = list(self.symbols)
        return payload


def build_semantic_envelope(decision: dict[str, Any]) -> SemanticEnvelope:
    """Validate and normalize one LLM intent decision."""
    if not isinstance(decision, dict):
        raise ValueError("intent decision must be an object")
    nested = decision.get("semanticEnvelope")
    source = nested if isinstance(nested, dict) else decision
    capability = str(source.get("capability") or "").strip().lower()
    if capability not in CAPABILITIES:
        raise ValueError(f"unsupported intent capability: {capability or '<empty>'}")
    confidence = float(source.get("confidence") or 0)
    if 1 < confidence <= 100:
        confidence /= 100
    if not 0 <= confidence <= 1:
        raise ValueError("intent confidence must be between 0 and 1")
    symbols = source.get("symbols") or []
    if not isinstance(symbols, (list, tuple)):
        raise ValueError("intent symbols must be an array")
    constraints = source.get("constraints") or {}
    if not isinstance(constraints, dict):
        raise ValueError("intent constraints must be an object")
    return SemanticEnvelope(
        version=str(source.get("version") or "1"),
        capability=capability,
        intent=str(source.get("intent") or ""),
        symbols=tuple(dict.fromkeys(str(item).strip().upper() for item in symbols if str(item).strip())),
        confidence=confidence,
        reason=str(source.get("reason") or ""),
        constraints=dict(constraints),
        reply=str(source.get("reply") or "").strip(),
        source=str(source.get("source") or "intent_llm"),
    )


def attach_semantic_envelope(decision: dict[str, Any]) -> dict[str, Any]:
    """Return the legacy top-level fields plus the canonical nested contract."""
    envelope = build_semantic_envelope(decision)
    return {**decision, "semanticEnvelope": envelope.to_dict()}


__all__ = ["CAPABILITIES", "SemanticEnvelope", "attach_semantic_envelope", "build_semantic_envelope"]
