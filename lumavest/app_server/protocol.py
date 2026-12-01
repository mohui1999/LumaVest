"""Transport-neutral LASP message envelopes.

LASP is a LumaVest proposal, not a Codex or JSON-RPC implementation. The
envelope is deliberately small so JSONL, WebSocket and stdio can share the
same command/event semantics.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from typing import Any, Literal

LASP_VERSION = "lasp/1"
MessageType = Literal["command", "ack", "event", "server_request"]
MESSAGE_TYPES = frozenset({"command", "ack", "event", "server_request"})


class ProtocolError(ValueError):
    """Raised when a LASP message violates the wire contract."""


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex}"


def _required_string(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ProtocolError(f"{name} must be a non-empty string")
    return value


def _optional_string(value: Any, name: str) -> str | None:
    if value is None:
        return None
    return _required_string(value, name)


def _payload(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ProtocolError("payload must be an object")
    return dict(value)


@dataclass(frozen=True)
class Envelope:
    """One bidirectional LASP message."""

    message_type: MessageType
    message_id: str
    protocol_version: str = LASP_VERSION
    command_id: str | None = None
    command: str | None = None
    event_type: str | None = None
    request_id: str | None = None
    request_type: str | None = None
    session_id: str | None = None
    task_id: str | None = None
    sequence: int | None = None
    correlation_id: str | None = None
    causation_id: str | None = None
    payload: dict[str, Any] = field(default_factory=dict)
    error: dict[str, Any] | None = None

    def __post_init__(self) -> None:
        if self.message_type not in MESSAGE_TYPES:
            raise ProtocolError(f"unsupported messageType: {self.message_type}")
        _required_string(self.message_id, "messageId")
        _required_string(self.protocol_version, "protocolVersion")
        for value, name in (
            (self.command_id, "commandId"),
            (self.command, "command"),
            (self.event_type, "eventType"),
            (self.request_id, "requestId"),
            (self.request_type, "requestType"),
            (self.session_id, "sessionId"),
            (self.task_id, "taskId"),
            (self.correlation_id, "correlationId"),
            (self.causation_id, "causationId"),
        ):
            if value is not None:
                _required_string(value, name)
        if self.sequence is not None and (
            not isinstance(self.sequence, int) or isinstance(self.sequence, bool)
            or self.sequence < 0
        ):
            raise ProtocolError("sequence must be a non-negative integer")
        if not isinstance(self.payload, dict):
            raise ProtocolError("payload must be an object")
        if self.error is not None and not isinstance(self.error, dict):
            raise ProtocolError("error must be an object")

        if self.message_type == "command":
            _required_string(self.command_id, "commandId")
            _required_string(self.command, "command")
        elif self.message_type == "ack":
            _required_string(self.command_id, "commandId")
        elif self.message_type == "event":
            _required_string(self.event_type, "eventType")
        elif self.message_type == "server_request":
            _required_string(self.request_id, "requestId")
            _required_string(self.request_type, "requestType")

    @classmethod
    def make_command(
        cls,
        command: str,
        payload: dict[str, Any] | None = None,
        *,
        command_id: str | None = None,
        session_id: str | None = None,
        task_id: str | None = None,
        correlation_id: str | None = None,
        causation_id: str | None = None,
    ) -> "Envelope":
        return cls(
            message_type="command",
            message_id=new_id("msg"),
            command_id=command_id or new_id("cmd"),
            command=command,
            session_id=session_id,
            task_id=task_id,
            correlation_id=correlation_id,
            causation_id=causation_id,
            payload=_payload(payload),
        )

    @classmethod
    def ack(
        cls,
        command_id: str,
        command: str,
        payload: dict[str, Any] | None = None,
        *,
        status: str = "accepted",
        error: dict[str, Any] | None = None,
        session_id: str | None = None,
        task_id: str | None = None,
        correlation_id: str | None = None,
    ) -> "Envelope":
        return cls(
            message_type="ack",
            message_id=new_id("msg"),
            command_id=command_id,
            command=command,
            session_id=session_id,
            task_id=task_id,
            correlation_id=correlation_id,
            payload={"status": status, **_payload(payload)},
            error=error,
        )

    @classmethod
    def event(
        cls,
        event_type: str,
        payload: dict[str, Any] | None = None,
        *,
        session_id: str | None = None,
        task_id: str | None = None,
        sequence: int | None = None,
        correlation_id: str | None = None,
        causation_id: str | None = None,
    ) -> "Envelope":
        return cls(
            message_type="event",
            message_id=new_id("msg"),
            event_type=event_type,
            session_id=session_id,
            task_id=task_id,
            sequence=sequence,
            correlation_id=correlation_id,
            causation_id=causation_id,
            payload=_payload(payload),
        )

    @classmethod
    def server_request(
        cls,
        request_type: str,
        payload: dict[str, Any] | None = None,
        *,
        request_id: str | None = None,
        session_id: str | None = None,
        task_id: str | None = None,
        correlation_id: str | None = None,
        causation_id: str | None = None,
    ) -> "Envelope":
        return cls(
            message_type="server_request",
            message_id=new_id("msg"),
            request_id=request_id or new_id("req"),
            request_type=request_type,
            session_id=session_id,
            task_id=task_id,
            correlation_id=correlation_id,
            causation_id=causation_id,
            payload=_payload(payload),
        )

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "Envelope":
        if not isinstance(raw, dict):
            raise ProtocolError("LASP message must be an object")
        message_type = raw.get("messageType")
        if message_type not in MESSAGE_TYPES:
            raise ProtocolError("messageType must be command, ack, event or server_request")
        return cls(
            message_type=message_type,
            message_id=raw.get("messageId"),
            protocol_version=raw.get("protocolVersion", LASP_VERSION),
            command_id=raw.get("commandId"),
            command=raw.get("command"),
            event_type=raw.get("eventType"),
            request_id=raw.get("requestId"),
            request_type=raw.get("requestType"),
            session_id=raw.get("sessionId"),
            task_id=raw.get("taskId"),
            sequence=raw.get("sequence"),
            correlation_id=raw.get("correlationId"),
            causation_id=raw.get("causationId"),
            payload=_payload(raw.get("payload")),
            error=raw.get("error"),
        )

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "messageType": self.message_type,
            "messageId": self.message_id,
            "protocolVersion": self.protocol_version,
            "payload": self.payload,
        }
        fields = (
            ("commandId", self.command_id),
            ("command", self.command),
            ("eventType", self.event_type),
            ("requestId", self.request_id),
            ("requestType", self.request_type),
            ("sessionId", self.session_id),
            ("taskId", self.task_id),
            ("sequence", self.sequence),
            ("correlationId", self.correlation_id),
            ("causationId", self.causation_id),
            ("error", self.error),
        )
        result.update({key: value for key, value in fields if value is not None})
        return result


def decode_line(line: str) -> Envelope:
    try:
        raw = json.loads(line)
    except json.JSONDecodeError as exc:
        raise ProtocolError(f"invalid JSON: {exc.msg}") from exc
    return Envelope.from_dict(raw)


def encode_line(message: Envelope | dict[str, Any]) -> str:
    raw = message.to_dict() if isinstance(message, Envelope) else message
    return json.dumps(raw, ensure_ascii=False, separators=(",", ":"))
