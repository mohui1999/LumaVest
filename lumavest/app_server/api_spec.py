"""Canonical public LASP API surface used by the App Server and docs.

Keep this module dependency-free: the documentation generator imports it
without booting the runtime, while ``server.py`` uses the same lists for
capability negotiation.  A new public command, event or transport belongs
here before it is exposed by the server.
"""

from __future__ import annotations

from typing import Final

COMMANDS: Final[tuple[tuple[str, str], ...]] = (
    ("initialize", "Negotiate protocol version and client capabilities."),
    ("session.open", "Create or attach to an active session."),
    ("session.resume", "Reactivate an archived session and return its tasks."),
    ("session.close", "Close the current session without deleting its history."),
    ("session.archive", "Archive a session and reject new task submissions."),
    ("session.clone", "Create a new session from the current session snapshot."),
    ("task.submit", "Create one task and append its accepted event."),
    ("task.resume", "Resume one interrupted task from its durable run checkpoint."),
    ("task.get", "Read the durable task state and current event cursor."),
    ("task.interrupt", "Request cancellation of a task or its runtime."),
    ("task.steer", "Append user guidance to an existing task."),
    ("task.events.replay", "Replay retained task events after a cursor."),
    ("task.events.subscribe", "Subscribe to task events with cursor catch-up."),
    ("approval.respond", "Resolve one pending server approval request."),
)

EVENTS: Final[tuple[tuple[str, str], ...]] = (
    ("task.accepted", "A task was created and accepted by the App Server."),
    ("task.status_changed", "The durable task status changed."),
    ("task.resumed", "A task resume was accepted and its run checkpoint will continue."),
    ("task.steered", "A steering message was appended to a task."),
    ("approval.requested", "A runtime action requires a client decision."),
    ("approval.resolved", "A pending approval request was resolved."),
    ("connection.resync_required", "The requested event cursor is no longer retained."),
)

SERVER_REQUESTS: Final[tuple[tuple[str, str], ...]] = (
    ("approval", "Ask the client to approve, reject or recover a pending action."),
)

TRANSPORTS: Final[tuple[tuple[str, str], ...]] = (
    ("jsonl", "Newline-delimited LASP messages."),
    ("stdio", "JSONL carried over a local process stdin/stdout pair."),
    ("websocket-bridge", "Bidirectional WebSocket command and event bridge."),
    ("rest-sse-adapter", "Legacy compatibility adapter; not a canonical protocol."),
)

SUPPORTED_CLIENT_CAPABILITIES: Final[frozenset[str]] = frozenset({
    "approval", "resume", "replay", "subscriptions", "steer",
})

SERVER_CAPABILITIES: Final[dict[str, list[str]]] = {
    "commands": [name for name, _description in COMMANDS],
    "events": [name for name, _description in EVENTS],
    "serverRequests": [name for name, _description in SERVER_REQUESTS],
    "transports": [name for name, _description in TRANSPORTS],
}


__all__ = [
    "COMMANDS",
    "EVENTS",
    "SERVER_CAPABILITIES",
    "SERVER_REQUESTS",
    "SUPPORTED_CLIENT_CAPABILITIES",
    "TRANSPORTS",
]
