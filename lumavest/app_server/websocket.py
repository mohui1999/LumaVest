"""FastAPI WebSocket bridge for LASP commands and durable event streams."""

from __future__ import annotations

import asyncio
import json
import time
from collections import deque
from typing import Any

from .protocol import Envelope, ProtocolError, decode_line, encode_line, new_id
from .server import AppServer
from .session_coordinator import SessionCoordinator
from .authorization import AuthorizationContext


class ConnectionRateLimiter:
    """Sliding-window message limiter for one transport connection."""

    def __init__(
        self,
        *,
        max_messages: int = 120,
        window_seconds: float = 60.0,
        clock: Any = time.monotonic,
    ) -> None:
        if max_messages < 1 or window_seconds <= 0:
            raise ValueError("rate limiter configuration must be positive")
        self.max_messages = int(max_messages)
        self.window_seconds = float(window_seconds)
        self.clock = clock
        self._timestamps: deque[float] = deque()

    def consume(self) -> float | None:
        now = float(self.clock())
        cutoff = now - self.window_seconds
        while self._timestamps and self._timestamps[0] <= cutoff:
            self._timestamps.popleft()
        if len(self._timestamps) >= self.max_messages:
            return max(0.0, self._timestamps[0] + self.window_seconds - now)
        self._timestamps.append(now)
        return None


class WebSocketConnection:
    """Serve one bidirectional LASP connection.

    The connection polls the protocol store rather than relying only on an
    in-process callback.  This keeps fanout valid when workers and API
    processes are separate, and makes reconnecting with ``afterSequence``
    deterministic.
    """

    def __init__(
        self,
        server: AppServer,
        *,
        poll_interval: float = 0.15,
        coordinator: SessionCoordinator | None = None,
        max_messages_per_window: int = 120,
        rate_window_seconds: float = 60.0,
        max_subscriptions: int = 32,
        auth_context: AuthorizationContext | dict[str, Any] | None = None,
    ) -> None:
        self.server = server
        self.poll_interval = max(0.02, float(poll_interval))
        self.connection_id = new_id("ws")
        self.coordinator = coordinator or server.session_coordinator
        self.max_subscriptions = max(1, int(max_subscriptions))
        self.auth_context = auth_context
        self.rate_limiter = ConnectionRateLimiter(
            max_messages=max_messages_per_window,
            window_seconds=rate_window_seconds,
        )

    async def serve(self, websocket: Any) -> None:
        await websocket.accept()
        delivered: dict[str, int] = {}
        self.coordinator.attach(self.connection_id)
        try:
            while True:
                await self._poll_events(websocket, delivered)
                try:
                    line = await asyncio.wait_for(
                        websocket.receive_text(), timeout=self.poll_interval,
                    )
                except asyncio.TimeoutError:
                    continue
                except Exception as exc:  # noqa: BLE001 - websocket disconnect varies by adapter
                    if type(exc).__name__ in {"WebSocketDisconnect", "EndOfStream", "ClosedResourceError"}:
                        return
                    raise
                if not line.strip():
                    continue
                retry_after = self.rate_limiter.consume()
                if retry_after is not None:
                    await websocket.send_text(
                        encode_line(self._rate_limited(line, retry_after))
                    )
                    continue
                responses = self._handle_line(line, delivered)
                for response in responses:
                    await websocket.send_text(encode_line(response))
        finally:
            self.coordinator.detach(self.connection_id)

    def _handle_line(
        self,
        line: str,
        delivered: dict[str, int],
    ) -> list[dict[str, Any]]:
        try:
            message = decode_line(line)
            if message.command == "task.events.subscribe":
                task_id = message.task_id or message.payload.get("taskId")
                if (
                    isinstance(task_id, str)
                    and not self.coordinator.has_subscription(self.connection_id, task_id)
                    and self.coordinator.subscription_count(self.connection_id) >= self.max_subscriptions
                ):
                    return [self._rejected(message, "subscription_limit", "connection subscription limit reached")]
            responses = self.server.handle(message, auth_context=self.auth_context)
        except (ProtocolError, json.JSONDecodeError) as exc:
            return [{
                "messageType": "ack",
                "messageId": new_id("msg"),
                "protocolVersion": "lasp/1",
                "payload": {"status": "rejected"},
                "error": {"code": "invalid_message", "message": str(exc)},
            }]

        filtered: list[dict[str, Any]] = []
        for response in responses:
            if response.get("messageType") == "event":
                task_id = response.get("taskId")
                sequence = response.get("sequence")
                if task_id and isinstance(sequence, int):
                    if sequence <= delivered.get(task_id, 0):
                        continue
                    delivered[task_id] = sequence
            if response.get("command") == "task.events.subscribe":
                task_id = response.get("taskId")
                response_payload = response.get("payload", {})
                if (
                    task_id
                    and response_payload.get("follow")
                    and not response_payload.get("resyncRequired")
                ):
                    self.coordinator.subscribe(
                        self.connection_id,
                        session_id=str(response.get("sessionId") or message.session_id or ""),
                        task_id=task_id,
                        after_sequence=int(response_payload.get("nextSequence") or 0),
                    )
            filtered.append(response)
        return filtered

    def _rate_limited(self, line: str, retry_after: float) -> dict[str, Any]:
        try:
            message = decode_line(line)
            return self._rejected(
                message,
                "rate_limited",
                "connection message rate limit exceeded",
                details={"retryAfterMs": int(retry_after * 1000) + 1},
            )
        except ProtocolError:
            return {
                "messageType": "ack",
                "messageId": new_id("msg"),
                "protocolVersion": "lasp/1",
                "payload": {"status": "rejected"},
                "error": {
                    "code": "rate_limited",
                    "message": "connection message rate limit exceeded",
                    "retryAfterMs": int(retry_after * 1000) + 1,
                },
            }

    @staticmethod
    def _rejected(
        message: Envelope,
        code: str,
        text: str,
        *,
        details: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return Envelope.ack(
            message.command_id or new_id("cmd"),
            message.command or "",
            {},
            status="rejected",
            error={"code": code, "message": text, **(details or {})},
            session_id=message.session_id,
            task_id=message.task_id,
        ).to_dict()

    async def _poll_events(
        self,
        websocket: Any,
        delivered: dict[str, int],
    ) -> None:
        for event in self.coordinator.poll(
            self.connection_id,
            authorize=lambda subscription: self.server.authorize_subscription(
                session_id=subscription.session_id,
                task_id=subscription.task_id,
                auth_context=self.auth_context,
            ),
        ):
            task_id = event.task_id
            sequence = event.sequence
            if task_id and isinstance(sequence, int):
                if sequence <= delivered.get(task_id, 0):
                    continue
                delivered[task_id] = sequence
            await websocket.send_text(encode_line(event))


__all__ = ["ConnectionRateLimiter", "WebSocketConnection"]
