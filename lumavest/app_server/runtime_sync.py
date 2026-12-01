"""Bridge durable runtime events into the LASP Event Journal.

The legacy worker may outlive an SSE connection.  This helper is safe to call
from the request process, detached-worker watcher or replay endpoint; source
event sequences make repeated calls idempotent.
"""

from __future__ import annotations

from typing import Any

from .server import AppServer
from .sqlite_store import SqliteProtocolStore


def sync_run_events_to_lasp(run_id: str, *, server: AppServer | None = None) -> str | None:
    """Backfill one run's durable events into its mapped LASP task."""

    protocol_server = server or AppServer(SqliteProtocolStore())
    protocol_store = protocol_server.store
    resolver = getattr(protocol_store, "task_id_for_run", None)
    task_id = resolver(run_id) if callable(resolver) else None
    if not task_id:
        return None

    from lumavest.db import agent_store

    try:
        _checkpoint, checkpoint_status = agent_store.load_checkpoint(run_id)
    except ValueError:
        checkpoint_status = ""
    approval_is_pending = checkpoint_status in {"awaiting_confirmation", "awaiting_user"}

    for item in agent_store.replay(run_id):
        event_type = str(item.get("event") or "")
        payload = item.get("data") if isinstance(item.get("data"), dict) else {}
        source_sequence = item.get("sequence")
        if not isinstance(source_sequence, int) or isinstance(source_sequence, bool) or source_sequence < 1:
            source_sequence = None
        if event_type == "approval.request" and approval_is_pending:
            protocol_server.request_runtime_approval(task_id, payload)
        else:
            protocol_server.record_replayed_event(
                task_id, event_type, payload, source_sequence=source_sequence,
            )
    return task_id


__all__ = ["sync_run_events_to_lasp"]
