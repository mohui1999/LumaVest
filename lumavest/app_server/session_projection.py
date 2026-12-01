"""Session list / metadata read model for the legacy Agent REST surface.

Protocol Store is the preferred source for session rows and task metadata.
Legacy AgentStore rows are merged only when a session id is absent from LASP,
so historical conversations remain visible while native LASP-only sessions no
longer depend on AgentStore as the sole source of truth.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any

from lumavest.agent_runtime import to_persisted_status

from .protocol import ProtocolError
from .store import SessionRecord, TaskRecord

logger = logging.getLogger(__name__)

DEFAULT_SESSION_TITLE = "新投研任务"
_SOURCE_LASP = "lasp"
_SOURCE_LEGACY = "legacy"


def project_session_list(
    *,
    protocol_store: Any | None,
    legacy_rows: Sequence[Mapping[str, Any]] | None = None,
    runtime_store: Any | None = None,
    active_session_ids: Iterable[str] | None = None,
    include_closed: bool = False,
    limit: int = 40,
    query: str = "",
    legacy_message_count: Callable[[str], int] | None = None,
) -> list[dict[str, Any]]:
    """Merge LASP sessions with legacy AgentStore rows into the REST shape."""

    capped = max(1, min(int(limit or 1), 500))
    needle = str(query or "").strip().casefold()[:120]
    active = {str(item) for item in (active_session_ids or ()) if item}

    projected: dict[str, dict[str, Any]] = {}
    if protocol_store is not None:
        try:
            sessions = protocol_store.list_sessions(
                include_closed=include_closed, limit=max(capped, len(legacy_rows or ())),
            )
        except Exception:  # noqa: BLE001 - keep legacy list available if LASP is down
            logger.warning("LASP session listing unavailable", exc_info=True)
            sessions = []
        for session in sessions:
            item = _project_lasp_session(
                session,
                protocol_store=protocol_store,
                runtime_store=runtime_store,
                active_session_ids=active,
                legacy_message_count=legacy_message_count,
            )
            projected[str(item["id"])] = item

    for row in legacy_rows or ():
        item = _project_legacy_row(row, active_session_ids=active)
        session_id = str(item.get("id") or "").strip()
        if not session_id:
            continue
        if not include_closed and item.get("status") == "closed":
            continue
        if session_id in projected:
            projected[session_id] = _merge_legacy_enrichment(projected[session_id], item)
            continue
        projected[session_id] = item

    rows = list(projected.values())
    if needle:
        rows = [
            item for item in rows
            if needle in str(item.get("title") or "").casefold()
        ]
    rows.sort(key=lambda item: (str(item.get("updated_at") or ""), str(item.get("id") or "")), reverse=True)
    return rows[:capped]


def session_exists(session_id: str, *, protocol_store: Any | None, legacy_get: Callable[[str], Any]) -> bool:
    """True when Protocol Store or legacy AgentStore knows the session."""
    if protocol_store is not None:
        try:
            if protocol_store.get_session(session_id) is not None:
                return True
        except Exception:  # noqa: BLE001 - fall through to legacy existence check
            logger.warning("LASP get_session failed for %s", session_id, exc_info=True)
    return legacy_get(session_id) is not None


def create_projected_session(
    title: str,
    *,
    protocol_store: Any | None,
    legacy_create: Callable[[str], str],
) -> str:
    """Create via Protocol Store when available; otherwise legacy AgentStore."""
    cleaned = str(title or "").strip()[:120] or DEFAULT_SESSION_TITLE
    if protocol_store is not None:
        try:
            record = protocol_store.create_session(title=cleaned)
            return str(record.session_id)
        except Exception:  # noqa: BLE001 - keep REST create available if LASP is down
            logger.warning("LASP session create failed; falling back to AgentStore", exc_info=True)
    return legacy_create(cleaned)


def rename_projected_session(
    session_id: str,
    title: str,
    *,
    protocol_store: Any | None,
    legacy_rename: Callable[[str, str], None],
    legacy_get: Callable[[str], Any],
) -> str:
    """Rename LASP-owned sessions through Protocol Store; else legacy."""
    cleaned = str(title or "").strip()[:120]
    if not cleaned:
        raise ValueError("session title cannot be empty")
    if protocol_store is not None:
        try:
            if protocol_store.get_session(session_id) is not None:
                record = protocol_store.rename_session(session_id, cleaned)
                # Shared SQLite sessions already share the row; keep legacy
                # helper as a no-op-safe mirror for dual-store test setups.
                try:
                    if legacy_get(session_id) is not None:
                        legacy_rename(session_id, cleaned)
                except Exception:  # noqa: BLE001 - Protocol Store write already succeeded
                    logger.warning("legacy rename mirror failed for %s", session_id, exc_info=True)
                return str(record.title)
        except ProtocolError:
            raise
        except Exception:  # noqa: BLE001 - fall back to legacy rename path
            logger.warning("LASP rename failed for %s", session_id, exc_info=True)
    if legacy_get(session_id) is None:
        raise LookupError("session does not exist")
    legacy_rename(session_id, cleaned)
    return cleaned


def close_projected_session(
    session_id: str,
    *,
    protocol_store: Any | None,
    legacy_close: Callable[[str], None],
    legacy_get: Callable[[str], Any],
) -> None:
    """Close/archive UX: Protocol Store first when the session is LASP-owned."""
    if protocol_store is not None:
        try:
            if protocol_store.get_session(session_id) is not None:
                protocol_store.close_session(session_id)
                try:
                    if legacy_get(session_id) is not None:
                        legacy_close(session_id)
                except Exception:  # noqa: BLE001 - Protocol Store write already succeeded
                    logger.warning("legacy close mirror failed for %s", session_id, exc_info=True)
                return
        except ProtocolError:
            raise
        except Exception:  # noqa: BLE001 - fall back to legacy close path
            logger.warning("LASP close failed for %s", session_id, exc_info=True)
    if legacy_get(session_id) is None:
        raise LookupError("session does not exist")
    legacy_close(session_id)


def archive_projected_session(
    session_id: str,
    *,
    protocol_store: Any | None,
    legacy_close: Callable[[str], None] | None = None,
    legacy_get: Callable[[str], Any] | None = None,
) -> None:
    """Archive through Protocol Store; legacy stores only support close."""
    if protocol_store is None:
        raise LookupError("session does not exist")
    try:
        if protocol_store.get_session(session_id) is None:
            raise LookupError("session does not exist")
        protocol_store.archive_session(session_id)
    except ProtocolError:
        raise
    if legacy_close is not None and legacy_get is not None:
        try:
            if legacy_get(session_id) is not None:
                legacy_close(session_id)
        except Exception:  # noqa: BLE001 - Protocol Store archive already succeeded
            logger.warning("legacy archive mirror failed for %s", session_id, exc_info=True)


def _project_lasp_session(
    session: SessionRecord,
    *,
    protocol_store: Any,
    runtime_store: Any | None,
    active_session_ids: set[str],
    legacy_message_count: Callable[[str], int] | None,
) -> dict[str, Any]:
    tasks: list[TaskRecord] = []
    try:
        tasks = list(protocol_store.list_tasks(session.session_id) or [])
    except Exception:  # noqa: BLE001 - metadata enrichment must not hide the session
        logger.warning("LASP task listing failed for session %s", session.session_id, exc_info=True)

    run_ids: list[str] = []
    seen_runs: set[str] = set()
    for task in sorted(tasks, key=lambda item: (item.created_at, item.task_id)):
        run_id = str(task.run_id or "").strip()
        if run_id and run_id not in seen_runs:
            seen_runs.add(run_id)
            run_ids.append(run_id)

    latest_task = _latest_task(tasks)
    latest_run_id = str(getattr(latest_task, "run_id", "") or "") or None
    latest_run_status = _latest_status(latest_task, runtime_store=runtime_store)

    title = str(session.title or "").strip()
    if not title or title == DEFAULT_SESSION_TITLE:
        inferred = _first_task_query(tasks)
        if inferred:
            title = inferred[:120]
        elif not title:
            title = DEFAULT_SESSION_TITLE

    message_count = 0
    if legacy_message_count is not None:
        try:
            message_count = int(legacy_message_count(session.session_id) or 0)
        except Exception:  # noqa: BLE001 - message count is optional enrichment
            message_count = 0

    running = session.session_id in active_session_ids or _is_live_status(latest_run_status)
    return {
        "id": session.session_id,
        "title": title or DEFAULT_SESSION_TITLE,
        "status": session.status,
        "created_at": session.created_at,
        "updated_at": session.updated_at,
        "message_count": message_count,
        "run_count": len(run_ids),
        "latest_run_id": latest_run_id,
        "latest_run_status": latest_run_status,
        "running": running,
        "progress_pct": _progress_pct(latest_run_status, running=running),
        "progress_label": _progress_label(latest_run_status, running=running),
        "source": _SOURCE_LASP,
    }


def _project_legacy_row(
    row: Mapping[str, Any],
    *,
    active_session_ids: set[str],
) -> dict[str, Any]:
    item = dict(row)
    session_id = str(item.get("id") or "")
    latest_run_status = str(item.get("latest_run_status") or "")
    running = session_id in active_session_ids or _is_live_status(latest_run_status)
    item["running"] = running
    item["progress_pct"] = _progress_pct(latest_run_status, running=running)
    item["progress_label"] = _progress_label(latest_run_status, running=running)
    item["source"] = _SOURCE_LEGACY
    return item


def _merge_legacy_enrichment(
    lasp_item: dict[str, Any],
    legacy_item: dict[str, Any],
) -> dict[str, Any]:
    """Prefer LASP ownership while retaining legacy run/message aggregates."""
    merged = dict(lasp_item)
    merged["message_count"] = max(
        int(lasp_item.get("message_count") or 0),
        int(legacy_item.get("message_count") or 0),
    )
    merged["run_count"] = max(
        int(lasp_item.get("run_count") or 0),
        int(legacy_item.get("run_count") or 0),
    )
    if not lasp_item.get("latest_run_id") and legacy_item.get("latest_run_id"):
        merged["latest_run_id"] = legacy_item.get("latest_run_id")
        merged["latest_run_status"] = legacy_item.get("latest_run_status")
    lasp_title = str(lasp_item.get("title") or "").strip()
    legacy_title = str(legacy_item.get("title") or "").strip()
    if (not lasp_title or lasp_title == DEFAULT_SESSION_TITLE) and legacy_title:
        merged["title"] = legacy_title
    # Keep the freshest timestamp when both stores share the same session id.
    if str(legacy_item.get("updated_at") or "") > str(lasp_item.get("updated_at") or ""):
        merged["updated_at"] = legacy_item.get("updated_at")
    merged["running"] = bool(lasp_item.get("running") or legacy_item.get("running"))
    status = str(merged.get("latest_run_status") or "")
    merged["progress_pct"] = _progress_pct(status, running=bool(merged["running"]))
    merged["progress_label"] = _progress_label(status, running=bool(merged["running"]))
    merged["source"] = _SOURCE_LASP
    return merged


def _is_live_status(status: str | None) -> bool:
    return str(status or "").strip().lower() in {
        "running", "accepted", "awaiting_execution",
        "awaiting_user", "awaiting_confirmation", "resume_blocked",
    }


def _progress_pct(status: str | None, *, running: bool) -> int | None:
    """Coarse progress for sidebar visibility — not a precise % complete."""
    key = str(status or "").strip().lower()
    mapping = {
        "accepted": 8,
        "awaiting_execution": 15,
        "running": 55,
        "awaiting_user": 40,
        "awaiting_confirmation": 40,
        "resume_blocked": 35,
        "completed": 100,
        "done": 100,
        "failed": 100,
        "cancelled": 100,
        "error": 100,
    }
    if key in mapping:
        return mapping[key]
    if running:
        return 50
    return None


def _progress_label(status: str | None, *, running: bool) -> str:
    key = str(status or "").strip().lower()
    labels = {
        "accepted": "已受理",
        "awaiting_execution": "排队中",
        "running": "分析中",
        "awaiting_user": "等待补充",
        "awaiting_confirmation": "等待确认",
        "resume_blocked": "待恢复",
        "completed": "已完成",
        "done": "已完成",
        "failed": "失败",
        "cancelled": "已取消",
        "error": "失败",
        "interrupted": "已中断",
    }
    if key in labels:
        return labels[key]
    if running:
        return "分析中"
    return ""


def _latest_task(tasks: Sequence[TaskRecord]) -> TaskRecord | None:
    if not tasks:
        return None
    return max(tasks, key=lambda item: (item.updated_at, item.created_at, item.task_id))


def task_query(payload: object) -> str:
    """Read the original prompt from supported task input fields."""
    if isinstance(payload, dict):
        for key in ("query", "text", "prompt"):
            value = payload.get(key)
            if isinstance(value, str) and value.strip():
                return value
    return ""


def _first_task_query(tasks: Sequence[TaskRecord]) -> str:
    for task in sorted(tasks, key=lambda item: item.created_at):
        text = task_query(task.input_payload)
        if text:
            return text.strip()
    return ""


def _latest_status(task: TaskRecord | None, *, runtime_store: Any | None) -> str | None:
    if task is None:
        return None
    run_id = str(task.run_id or "").strip()
    if run_id and runtime_store is not None:
        load = getattr(runtime_store, "load_checkpoint", None)
        if callable(load):
            try:
                _checkpoint, status = load(run_id)
                return to_persisted_status(str(status or task.status or ""))
            except Exception:  # noqa: BLE001 - task status remains a valid fallback
                pass
    return to_persisted_status(str(task.status or "")) or None
