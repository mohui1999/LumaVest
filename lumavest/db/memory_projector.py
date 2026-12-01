"""LASP / runtime event → explicit memory projection.

Projects only preference-like and decision summaries. Never invents portfolio
numbers and never blocks the event path (callers must fail-open).
"""

from __future__ import annotations

import logging
import re
import sqlite3
from typing import Any

from lumavest.db import agent_store, store

logger = logging.getLogger(__name__)

_PROJECTABLE_WIDGET_TYPES = frozenset({"VerdictCard"})
_PROJECTABLE_TOPICS = frozenset({"verdict", "final"})
# Strip bare numeric sentences so episodic memory stays preference/decision text.
_DIGIT_SENTENCE = re.compile(r"[。！？\n]")


def _projection_exists(projection_key: str) -> bool:
    try:
        rows = store.query_rows(
            "SELECT 1 AS ok FROM memory_projections WHERE projection_key=?",
            (projection_key,),
        )
        return bool(rows)
    except sqlite3.OperationalError:
        return False


def _record_projection(projection_key: str, memory_key: str, *, event_type: str,
                       run_id: str | None, task_id: str | None, session_id: str | None) -> None:
    with store.connect() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO memory_projections"
            "(projection_key,memory_key,event_type,run_id,task_id,session_id) "
            "VALUES(?,?,?,?,?,?)",
            (projection_key, memory_key, event_type, run_id, task_id, session_id),
        )


def _clean_decision_text(text: str) -> str:
    text = re.sub(r"\s+", " ", str(text or "").strip())
    if not text:
        return ""
    # Keep the narrative; drop clauses that are primarily numeric facts.
    parts = [
        part.strip() for part in _DIGIT_SENTENCE.split(text)
        if part.strip() and not re.search(r"\d", part)
    ]
    cleaned = "。".join(parts) if parts else text
    return cleaned[:500]


def _project_verdict_widget(
    widget: dict[str, Any],
    *,
    event_type: str,
    session_id: str | None,
    task_id: str | None,
    run_id: str | None,
) -> str | None:
    widget_id = str(widget.get("id") or widget.get("widgetId") or "verdict")
    data = widget.get("data") if isinstance(widget.get("data"), dict) else {}
    summary = str(data.get("summary") or widget.get("title") or "").strip()
    stance = str(data.get("verdict") or data.get("stance") or "").strip()
    raw = f"{stance}：{summary}" if stance and summary else (summary or stance)
    cleaned = _clean_decision_text(raw)
    if len(cleaned) < 4:
        return None
    projection_key = f"run:{run_id or 'na'}:widget:{widget_id}"
    if _projection_exists(projection_key):
        return None
    key = agent_store.remember(
        cleaned,
        source="lasp:projector",
        kind="decision",
        session_id=session_id,
        category="episodic",
        importance=0.55,
        confidence=0.7,
        source_ref=projection_key,
    )
    _record_projection(
        projection_key, key, event_type=event_type,
        run_id=run_id, task_id=task_id, session_id=session_id,
    )
    return key


def project_runtime_event(
    event_type: str,
    payload: dict[str, Any] | None,
    *,
    session_id: str | None = None,
    task_id: str | None = None,
    run_id: str | None = None,
) -> str | None:
    """Project one runtime event into explicit memory when appropriate.

    Returns the memory key when a new row was written, otherwise ``None``.
    """
    payload = payload if isinstance(payload, dict) else {}
    run_id = run_id or str(payload.get("runId") or payload.get("run_id") or "") or None
    try:
        if event_type == "widget.emit":
            widget = payload.get("widget")
            if not isinstance(widget, dict):
                return None
            wtype = str(widget.get("type") or "")
            topic = str(widget.get("topicKey") or widget.get("topic") or "")
            if wtype not in _PROJECTABLE_WIDGET_TYPES and topic not in _PROJECTABLE_TOPICS:
                return None
            return _project_verdict_widget(
                widget, event_type=event_type, session_id=session_id,
                task_id=task_id, run_id=run_id,
            )
        if event_type == "run.verdict":
            summary = str(payload.get("summary") or "").strip()
            stance = str(payload.get("verdict") or payload.get("stance") or "").strip()
            raw = f"{stance}：{summary}" if stance and summary else (summary or stance)
            cleaned = _clean_decision_text(raw)
            if len(cleaned) < 4 or not run_id:
                return None
            projection_key = f"run:{run_id}:verdict"
            if _projection_exists(projection_key):
                return None
            key = agent_store.remember(
                cleaned,
                source="lasp:projector",
                kind="decision",
                session_id=session_id,
                category="episodic",
                importance=0.55,
                confidence=0.7,
                source_ref=projection_key,
            )
            _record_projection(
                projection_key, key, event_type=event_type,
                run_id=run_id, task_id=task_id, session_id=session_id,
            )
            return key
    except Exception:  # noqa: BLE001 - projection must never break the event bus
        logger.warning("memory projection failed for %s", event_type, exc_info=True)
    return None


__all__ = ["project_runtime_event"]
