"""Pure adapters from legacy REST control APIs to LASP commands.

These functions do not execute a request.  They preserve the legacy run id in
the payload while allowing a host to resolve it to a LASP task id explicitly.
That makes the migration boundary observable and prevents accidental identity
conflation between the database run and the protocol task.
"""

from __future__ import annotations

from typing import Any, Callable

from .protocol import Envelope, ProtocolError


TaskIdResolver = Callable[[str], str | None]


def _body(body: dict[str, Any] | None) -> dict[str, Any]:
    if body is None:
        return {}
    if not isinstance(body, dict):
        raise ProtocolError("legacy request body must be an object")
    return dict(body)


def _task_id(
    run_id: str,
    body: dict[str, Any],
    resolver: TaskIdResolver | None,
) -> str | None:
    explicit = body.get("taskId")
    if explicit is not None:
        if not isinstance(explicit, str) or not explicit.strip():
            raise ProtocolError("taskId must be a non-empty string")
        return explicit
    return resolver(run_id) if resolver is not None else None


class LegacyCommandAdapter:
    """Translate existing REST route intent without performing side effects."""

    def __init__(self, task_id_resolver: TaskIdResolver | None = None) -> None:
        self.task_id_resolver = task_id_resolver

    def cancel(self, run_id: str, *, body: dict[str, Any] | None = None) -> Envelope:
        body = _body(body)
        return Envelope.make_command(
            "task.interrupt",
            {"legacyRunId": run_id, "reason": body.get("reason", "legacy_cancel")},
            task_id=_task_id(run_id, body, self.task_id_resolver),
            session_id=body.get("sessionId"),
            command_id=body.get("commandId"),
        )

    def steer(self, run_id: str, body: dict[str, Any]) -> Envelope:
        body = _body(body)
        message = body.get("message", body.get("input"))
        if not isinstance(message, str) or not message.strip():
            raise ProtocolError("steer message must be a non-empty string")
        return Envelope.make_command(
            "task.steer",
            {"legacyRunId": run_id, "message": message, "inputId": body.get("inputId")},
            task_id=_task_id(run_id, body, self.task_id_resolver),
            session_id=body.get("sessionId"),
            command_id=body.get("commandId") or body.get("inputId"),
        )

    def approval(self, run_id: str, body: dict[str, Any]) -> Envelope:
        body = _body(body)
        decision = body.get("decision")
        if decision is None:
            decision = "approved" if body.get("approved") is True else "rejected"
        payload = {"legacyRunId": run_id, **body, "decision": decision}
        return Envelope.make_command(
            "approval.respond",
            payload,
            task_id=_task_id(run_id, body, self.task_id_resolver),
            session_id=body.get("sessionId"),
            command_id=body.get("commandId"),
        )

    def replay(self, run_id: str, *, after_sequence: int = 0, body: dict[str, Any] | None = None) -> Envelope:
        body = _body(body)
        sequence = body.get("afterSequence", after_sequence)
        if not isinstance(sequence, int) or isinstance(sequence, bool) or sequence < 0:
            raise ProtocolError("afterSequence must be a non-negative integer")
        return Envelope.make_command(
            "task.events.replay",
            {"legacyRunId": run_id, "afterSequence": sequence},
            task_id=_task_id(run_id, body, self.task_id_resolver),
            session_id=body.get("sessionId"),
            command_id=body.get("commandId"),
        )


__all__ = ["LegacyCommandAdapter"]
