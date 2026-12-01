"""Small transport-neutral client for the LumaVest Agent Session Protocol.

The client owns request construction, session/task identity and response
normalization.  A transport only needs to send one command envelope and return
the server's response envelopes; this keeps WebSocket, stdio and in-process
clients on the same contract.
"""

from __future__ import annotations

import inspect
from dataclasses import dataclass
from typing import Any, Iterable, Protocol, TextIO

from .protocol import Envelope, ProtocolError, decode_line, encode_line


class ClientTransport(Protocol):
    def send(self, command: Envelope) -> Iterable[Envelope | dict[str, Any]]:
        """Send one command and return its ack plus immediate messages."""


class InProcessTransport:
    """Adapter useful for local CLI, tests and embedded desktop hosts."""

    def __init__(self, server: Any) -> None:
        self.server = server

    def send(self, command: Envelope) -> list[dict[str, Any]]:
        return self.server.handle(command)


class JsonlClientTransport:
    """Synchronous JSONL request/response transport.

    LASP acks include ``payload.responseCount`` so a client can read the full
    immediate response batch, including events and server requests, without
    guessing where one command's output ends.
    """

    def __init__(self, reader: TextIO, writer: TextIO) -> None:
        self.reader = reader
        self.writer = writer

    def send(self, command: Envelope) -> list[Envelope]:
        self.writer.write(encode_line(command) + "\n")
        self.writer.flush()
        first_line = self.reader.readline()
        if not first_line:
            raise ProtocolError("JSONL transport closed before command ack")
        first = decode_line(first_line)
        response_count = first.payload.get("responseCount", 1)
        if (
            not isinstance(response_count, int)
            or isinstance(response_count, bool)
            or response_count < 1
        ):
            raise ProtocolError("ack responseCount must be a positive integer")
        messages = [first]
        for _ in range(response_count - 1):
            line = self.reader.readline()
            if not line:
                raise ProtocolError("JSONL transport closed inside response batch")
            messages.append(decode_line(line))
        return messages


class AsyncClientTransport(Protocol):
    async def send(self, command: Envelope) -> Iterable[Envelope | dict[str, Any]]:
        """Send one command and return its immediate response batch."""


class WebSocketClientTransport:
    """Async LASP transport over a WebSocket-like client object.

    The wrapped object may expose either ``send_text/receive_text`` (ASGI,
    Starlette) or ``send/recv`` (the ``websockets`` package).  Unsolicited
    server events can be consumed with :meth:`receive` after a subscription.
    """

    def __init__(self, websocket: Any) -> None:
        self.websocket = websocket

    async def send(self, command: Envelope) -> list[Envelope]:
        await self._send_text(encode_line(command))
        first = decode_line(await self._receive_text())
        response_count = first.payload.get("responseCount", 1)
        if (
            not isinstance(response_count, int)
            or isinstance(response_count, bool)
            or response_count < 1
        ):
            raise ProtocolError("ack responseCount must be a positive integer")
        messages = [first]
        for _ in range(response_count - 1):
            messages.append(decode_line(await self._receive_text()))
        return messages

    async def receive(self) -> Envelope:
        """Receive one unsolicited event or server request."""

        return decode_line(await self._receive_text())

    async def _send_text(self, value: str) -> None:
        method = getattr(self.websocket, "send_text", None) or getattr(self.websocket, "send", None)
        if method is None:
            raise ProtocolError("WebSocket client does not provide a send method")
        result = method(value)
        if inspect.isawaitable(result):
            await result

    async def _receive_text(self) -> str:
        method = getattr(self.websocket, "receive_text", None) or getattr(self.websocket, "recv", None)
        if method is None:
            raise ProtocolError("WebSocket client does not provide a receive method")
        result = method()
        if inspect.isawaitable(result):
            result = await result
        if not isinstance(result, str):
            raise ProtocolError("WebSocket client returned a non-text message")
        return result


@dataclass(frozen=True)
class ClientResponse:
    """Normalized result of one client command."""

    command: Envelope
    messages: tuple[Envelope, ...]

    @property
    def ack(self) -> Envelope:
        for message in self.messages:
            if message.message_type == "ack":
                return message
        raise ProtocolError("App Server response did not contain an ack")

    @property
    def events(self) -> tuple[Envelope, ...]:
        return tuple(message for message in self.messages if message.message_type == "event")

    @property
    def server_requests(self) -> tuple[Envelope, ...]:
        return tuple(
            message for message in self.messages
            if message.message_type == "server_request"
        )


class ClientError(RuntimeError):
    """A command was rejected by the App Server."""

    def __init__(self, message: str, response: ClientResponse) -> None:
        super().__init__(message)
        self.response = response
        self.ack = response.ack
        self.code = str((self.ack.error or {}).get("code") or "command_rejected")


class ResyncRequired(ClientError):
    """The server cannot satisfy a subscription cursor from retained events."""


class AppServerClient:
    """Stateful convenience client over a LASP command transport."""

    def __init__(self, transport: ClientTransport) -> None:
        self.transport = transport
        self.session_id: str | None = None
        self.task_cursors: dict[str, int] = {}
        self.server_capabilities: dict[str, Any] = {}

    def command(
        self,
        name: str,
        payload: dict[str, Any] | None = None,
        *,
        session_id: str | None = None,
        task_id: str | None = None,
        command_id: str | None = None,
    ) -> ClientResponse:
        command = Envelope.make_command(
            name,
            payload,
            command_id=command_id,
            session_id=session_id or self.session_id,
            task_id=task_id,
        )
        messages = tuple(
            item if isinstance(item, Envelope) else Envelope.from_dict(item)
            for item in self.transport.send(command)
        )
        response = ClientResponse(command, messages)
        ack = response.ack
        if ack.payload.get("status") == "rejected" or ack.error:
            raise ClientError(
                str((ack.error or {}).get("message") or "App Server command rejected"),
                response,
            )
        return response

    def initialize(self, capabilities: dict[str, Any] | None = None) -> ClientResponse:
        response = self.command("initialize", {"capabilities": capabilities or {}})
        self.server_capabilities = dict(response.ack.payload.get("capabilities") or {})
        return response

    def open_session(
        self,
        *,
        session_id: str | None = None,
        title: str = "",
        workspace_id: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> ClientResponse:
        response = self.command(
            "session.open",
            {
                "sessionId": session_id,
                "title": title,
                "workspaceId": workspace_id,
                "metadata": metadata or {},
            },
            session_id=session_id,
        )
        self.session_id = response.ack.payload["session"]["sessionId"]
        return response

    def resume_session(self, session_id: str | None = None) -> ClientResponse:
        response = self.command("session.resume", session_id=session_id or self.session_id)
        self.session_id = response.ack.payload["session"]["sessionId"]
        return response

    def archive_session(self, session_id: str | None = None) -> ClientResponse:
        return self.command("session.archive", session_id=session_id or self.session_id)

    def clone_session(
        self,
        session_id: str | None = None,
        *,
        title: str = "",
        metadata: dict[str, Any] | None = None,
        use_clone: bool = False,
    ) -> ClientResponse:
        response = self.command(
            "session.clone",
            {"title": title, "metadata": metadata or {}},
            session_id=session_id or self.session_id,
        )
        if use_clone:
            self.session_id = response.ack.payload["session"]["sessionId"]
        return response

    def submit(self, payload: dict[str, Any]) -> ClientResponse:
        response = self.command("task.submit", payload)
        task = response.ack.payload["task"]
        self.task_cursors[task["taskId"]] = int(task.get("eventCursor") or 0)
        return response

    def resume_task(self, task_id: str, *, reason: str = "manual") -> ClientResponse:
        return self.command(
            "task.resume", {"reason": reason}, task_id=task_id,
        )

    def interrupt(self, task_id: str, *, reason: str = "user_request") -> ClientResponse:
        return self.command("task.interrupt", {"reason": reason}, task_id=task_id)

    def steer(self, task_id: str, message: str, *, input_id: str | None = None) -> ClientResponse:
        payload: dict[str, Any] = {"message": message}
        if input_id:
            payload["inputId"] = input_id
        return self.command("task.steer", payload, task_id=task_id)

    def subscribe(self, task_id: str, *, after_sequence: int | None = None) -> ClientResponse:
        cursor = self.task_cursors.get(task_id, 0) if after_sequence is None else after_sequence
        response = self.command(
            "task.events.subscribe",
            {"afterSequence": cursor},
            task_id=task_id,
        )
        if response.ack.payload.get("resyncRequired"):
            raise ResyncRequired("event cursor requires resync", response)
        self._advance_events(task_id, response.events)
        self.task_cursors[task_id] = int(
            response.ack.payload.get("nextSequence") or self.task_cursors.get(task_id, 0)
        )
        return response

    def respond_approval(
        self,
        request_id: str,
        decision: str,
        *,
        reason: str | None = None,
        task_id: str | None = None,
    ) -> ClientResponse:
        payload: dict[str, Any] = {"requestId": request_id, "decision": decision}
        if reason is not None:
            payload["reason"] = reason
        return self.command("approval.respond", payload, task_id=task_id)

    def _advance_events(self, task_id: str, events: Iterable[Envelope]) -> None:
        sequences = [event.sequence for event in events if isinstance(event.sequence, int)]
        if sequences:
            self.task_cursors[task_id] = max(self.task_cursors.get(task_id, 0), max(sequences))


class AsyncAppServerClient:
    """Async counterpart of :class:`AppServerClient` for WebSocket clients."""

    def __init__(self, transport: AsyncClientTransport) -> None:
        self.transport = transport
        self.session_id: str | None = None
        self.task_cursors: dict[str, int] = {}
        self.server_capabilities: dict[str, Any] = {}

    async def command(
        self,
        name: str,
        payload: dict[str, Any] | None = None,
        *,
        session_id: str | None = None,
        task_id: str | None = None,
        command_id: str | None = None,
    ) -> ClientResponse:
        command = Envelope.make_command(
            name,
            payload,
            command_id=command_id,
            session_id=session_id or self.session_id,
            task_id=task_id,
        )
        messages = tuple(
            item if isinstance(item, Envelope) else Envelope.from_dict(item)
            for item in await self.transport.send(command)
        )
        response = ClientResponse(command, messages)
        ack = response.ack
        if ack.payload.get("status") == "rejected" or ack.error:
            raise ClientError(
                str((ack.error or {}).get("message") or "App Server command rejected"),
                response,
            )
        return response

    async def initialize(self, capabilities: dict[str, Any] | None = None) -> ClientResponse:
        response = await self.command("initialize", {"capabilities": capabilities or {}})
        self.server_capabilities = dict(response.ack.payload.get("capabilities") or {})
        return response

    async def open_session(
        self,
        *,
        session_id: str | None = None,
        title: str = "",
        workspace_id: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> ClientResponse:
        response = await self.command(
            "session.open",
            {
                "sessionId": session_id,
                "title": title,
                "workspaceId": workspace_id,
                "metadata": metadata or {},
            },
            session_id=session_id,
        )
        self.session_id = response.ack.payload["session"]["sessionId"]
        return response

    async def resume_session(self, session_id: str | None = None) -> ClientResponse:
        response = await self.command("session.resume", session_id=session_id or self.session_id)
        self.session_id = response.ack.payload["session"]["sessionId"]
        return response

    async def archive_session(self, session_id: str | None = None) -> ClientResponse:
        return await self.command("session.archive", session_id=session_id or self.session_id)

    async def clone_session(
        self,
        session_id: str | None = None,
        *,
        title: str = "",
        metadata: dict[str, Any] | None = None,
        use_clone: bool = False,
    ) -> ClientResponse:
        response = await self.command(
            "session.clone",
            {"title": title, "metadata": metadata or {}},
            session_id=session_id or self.session_id,
        )
        if use_clone:
            self.session_id = response.ack.payload["session"]["sessionId"]
        return response

    async def submit(self, payload: dict[str, Any]) -> ClientResponse:
        response = await self.command("task.submit", payload)
        task = response.ack.payload["task"]
        self.task_cursors[task["taskId"]] = int(task.get("eventCursor") or 0)
        return response

    async def resume_task(self, task_id: str, *, reason: str = "manual") -> ClientResponse:
        return await self.command(
            "task.resume", {"reason": reason}, task_id=task_id,
        )

    async def steer(self, task_id: str, message: str) -> ClientResponse:
        return await self.command("task.steer", {"message": message}, task_id=task_id)

    async def interrupt(self, task_id: str, *, reason: str = "user_request") -> ClientResponse:
        return await self.command("task.interrupt", {"reason": reason}, task_id=task_id)

    async def respond_approval(
        self,
        request_id: str,
        decision: str,
        *,
        reason: str | None = None,
        task_id: str | None = None,
    ) -> ClientResponse:
        payload: dict[str, Any] = {"requestId": request_id, "decision": decision}
        if reason is not None:
            payload["reason"] = reason
        return await self.command("approval.respond", payload, task_id=task_id)

    async def subscribe(self, task_id: str, *, after_sequence: int | None = None) -> ClientResponse:
        cursor = self.task_cursors.get(task_id, 0) if after_sequence is None else after_sequence
        response = await self.command(
            "task.events.subscribe", {"afterSequence": cursor}, task_id=task_id,
        )
        if response.ack.payload.get("resyncRequired"):
            raise ResyncRequired("event cursor requires resync", response)
        self._advance_events(task_id, response.events)
        self.task_cursors[task_id] = int(
            response.ack.payload.get("nextSequence") or self.task_cursors.get(task_id, 0)
        )
        return response

    async def receive(self) -> Envelope:
        receiver = getattr(self.transport, "receive", None)
        if receiver is None:
            raise ProtocolError("transport does not support unsolicited messages")
        message = receiver()
        if inspect.isawaitable(message):
            message = await message
        message = message if isinstance(message, Envelope) else Envelope.from_dict(message)
        if message.message_type == "event" and message.task_id and isinstance(message.sequence, int):
            self._advance_events(message.task_id, (message,))
        return message

    def _advance_events(self, task_id: str, events: Iterable[Envelope]) -> None:
        sequences = [event.sequence for event in events if isinstance(event.sequence, int)]
        if sequences:
            self.task_cursors[task_id] = max(self.task_cursors.get(task_id, 0), max(sequences))


__all__ = [
    "AppServerClient",
    "ClientError",
    "ClientResponse",
    "ClientTransport",
    "AsyncAppServerClient",
    "AsyncClientTransport",
    "InProcessTransport",
    "JsonlClientTransport",
    "ResyncRequired",
    "WebSocketClientTransport",
]
