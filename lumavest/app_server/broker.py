"""Pluggable event fanout boundary for the LASP App Server."""

from __future__ import annotations

import asyncio
from collections import deque
from concurrent.futures import Future, TimeoutError as FutureTimeoutError
import hashlib
import json
import logging
import time
from threading import Event, RLock, Thread, current_thread
from typing import Any, Protocol

from .protocol import Envelope, ProtocolError


logger = logging.getLogger(__name__)


def _normalize_scope(scope_id: str | None) -> str:
    return str(scope_id or "global").strip() or "global"


class EventBroker(Protocol):
    """Minimal broker contract used by SessionCoordinator.

    Implementations may be process-local, Redis-backed, or another durable
    pub/sub system. The protocol store remains the source of truth; broker
    delivery is an acceleration path and may safely lose notifications.
    """

    def attach(self, connection_id: str) -> None: ...

    def detach(self, connection_id: str) -> None: ...

    def subscribe(
        self,
        connection_id: str,
        task_id: str,
        *,
        scope_id: str | None = None,
    ) -> None: ...

    def unsubscribe(self, connection_id: str, task_id: str) -> None: ...

    def publish(self, event: Envelope, *, scope_id: str | None = None) -> None: ...

    def drain(self, connection_id: str) -> list[Envelope]: ...

    def health(self) -> dict[str, Any]: ...

    def metrics(self) -> dict[str, Any]: ...


class InMemoryEventBroker:
    """Bounded local broker used by tests and single-process deployments."""

    def __init__(self, *, max_queue: int = 1024) -> None:
        if max_queue < 1:
            raise ValueError("max_queue must be positive")
        self.max_queue = int(max_queue)
        self._lock = RLock()
        self._subscriptions: dict[str, dict[str, str]] = {}
        self._queues: dict[str, deque[Envelope]] = {}
        self._queue_drops = 0

    def attach(self, connection_id: str) -> None:
        with self._lock:
            self._subscriptions.setdefault(connection_id, {})
            self._queues.setdefault(connection_id, deque(maxlen=self.max_queue))

    def detach(self, connection_id: str) -> None:
        with self._lock:
            self._subscriptions.pop(connection_id, None)
            self._queues.pop(connection_id, None)

    def subscribe(
        self,
        connection_id: str,
        task_id: str,
        *,
        scope_id: str | None = None,
    ) -> None:
        with self._lock:
            self.attach(connection_id)
            self._subscriptions[connection_id][task_id] = _normalize_scope(scope_id)

    def unsubscribe(self, connection_id: str, task_id: str) -> None:
        with self._lock:
            self._subscriptions.get(connection_id, {}).pop(task_id, None)

    def publish(self, event: Envelope, *, scope_id: str | None = None) -> None:
        if event.message_type != "event" or not event.task_id:
            return
        scope = _normalize_scope(scope_id)
        with self._lock:
            for connection_id, task_scopes in self._subscriptions.items():
                if task_scopes.get(event.task_id) != scope:
                    continue
                queue = self._queues[connection_id]
                if len(queue) == self.max_queue:
                    self._queue_drops += 1
                queue.append(event)

    def drain(self, connection_id: str) -> list[Envelope]:
        with self._lock:
            queue = self._queues.get(connection_id)
            if queue is None:
                return []
            events = list(queue)
            queue.clear()
            return events

    def health(self) -> dict[str, Any]:
        with self._lock:
            return {
                "backend": "memory",
                "ok": True,
                "connections": len(self._subscriptions),
                "queueDrops": self._queue_drops,
            }

    def metrics(self) -> dict[str, Any]:
        health = self.health()
        return {"backend": health["backend"], "queueDrops": health["queueDrops"]}


class RedisEventBroker:
    """Redis Pub/Sub adapter with durable-store fallback semantics.

    Redis is deliberately used only as a cross-process notification bus.  A
    message may be lost while a worker is reconnecting; ``SessionCoordinator``
    still reads the durable Event Journal and therefore remains correct.
    The client is injected so the core package does not require ``redis-py``
    and tests can use a small fake client.
    """

    def __init__(
        self,
        client: Any,
        *,
        channel: str = "lumavest:lasp:events",
        max_queue: int = 1024,
        max_pump_messages: int = 4096,
        tenant_channel_isolation: bool = True,
        reconnect_initial_sec: float = 0.25,
        reconnect_max_sec: float = 30.0,
    ) -> None:
        if max_queue < 1:
            raise ValueError("max_queue must be positive")
        if max_pump_messages < 1:
            raise ValueError("max_pump_messages must be positive")
        if reconnect_initial_sec < 0 or reconnect_max_sec < reconnect_initial_sec:
            raise ValueError("invalid Redis reconnect backoff")
        self.client = client
        self.channel = channel
        self.max_queue = int(max_queue)
        self.max_pump_messages = int(max_pump_messages)
        self.tenant_channel_isolation = bool(tenant_channel_isolation)
        self.reconnect_initial_sec = float(reconnect_initial_sec)
        self.reconnect_max_sec = float(reconnect_max_sec)
        self._lock = RLock()
        self._subscriptions: dict[str, dict[str, str]] = {}
        self._queues: dict[str, deque[Envelope]] = {}
        self._pubsub: Any | None = None
        self._subscribed_channels: set[str] = set()
        self._metrics = {
            "published": 0,
            "publishErrors": 0,
            "received": 0,
            "invalidMessages": 0,
            "receiveErrors": 0,
            "queueDrops": 0,
            "connects": 0,
            "reconnects": 0,
            "connectErrors": 0,
        }
        self._connected_once = False
        self._next_reconnect_at = 0.0
        self._reconnect_delay = self.reconnect_initial_sec

    @classmethod
    def from_url(
        cls,
        url: str,
        *,
        channel: str = "lumavest:lasp:events",
        max_queue: int = 1024,
        max_pump_messages: int = 4096,
        tenant_channel_isolation: bool = True,
        reconnect_initial_sec: float = 0.25,
        reconnect_max_sec: float = 30.0,
    ) -> "RedisEventBroker":
        """Create an adapter using the optional ``redis`` package."""

        try:
            import redis
        except ImportError as exc:  # pragma: no cover - depends on deployment extras
            raise RuntimeError(
                "RedisEventBroker.from_url requires the 'redis' optional dependency"
            ) from exc
        return cls(
            redis.Redis.from_url(url),
            channel=channel,
            max_queue=max_queue,
            max_pump_messages=max_pump_messages,
            tenant_channel_isolation=tenant_channel_isolation,
            reconnect_initial_sec=reconnect_initial_sec,
            reconnect_max_sec=reconnect_max_sec,
        )

    def attach(self, connection_id: str) -> None:
        with self._lock:
            self._subscriptions.setdefault(connection_id, {})
            self._queues.setdefault(connection_id, deque(maxlen=self.max_queue))

    def detach(self, connection_id: str) -> None:
        with self._lock:
            self._subscriptions.pop(connection_id, None)
            self._queues.pop(connection_id, None)
            if not self._subscriptions:
                self._subscribed_channels.clear()
                self._close_pubsub_locked()

    def subscribe(
        self,
        connection_id: str,
        task_id: str,
        *,
        scope_id: str | None = None,
    ) -> None:
        with self._lock:
            self.attach(connection_id)
            scope = _normalize_scope(scope_id)
            self._subscriptions[connection_id][task_id] = scope
            channel = self._channel_for_scope(scope)
            already_subscribed = channel in self._subscribed_channels
            self._subscribed_channels.add(channel)
            had_pubsub = self._pubsub is not None
            if not self._ensure_pubsub_locked():
                return
            if not already_subscribed and had_pubsub:
                self._pubsub.subscribe(channel)

    def unsubscribe(self, connection_id: str, task_id: str) -> None:
        with self._lock:
            self._subscriptions.get(connection_id, {}).pop(task_id, None)

    def publish(self, event: Envelope, *, scope_id: str | None = None) -> None:
        if event.message_type != "event" or not event.task_id:
            return
        scope = _normalize_scope(scope_id)
        channel = self._channel_for_scope(scope)
        payload = json.dumps(
            {"event": event.to_dict(), "scope": scope},
            ensure_ascii=False,
        )
        try:
            self.client.publish(channel, payload)
        except Exception:
            with self._lock:
                self._metrics["publishErrors"] += 1
            raise
        with self._lock:
            self._metrics["published"] += 1

    def drain(self, connection_id: str) -> list[Envelope]:
        with self._lock:
            self._pump_locked()
            queue = self._queues.get(connection_id)
            if queue is None:
                return []
            events = list(queue)
            queue.clear()
            return events

    def close(self) -> None:
        with self._lock:
            self._subscriptions.clear()
            self._queues.clear()
            self._subscribed_channels.clear()
            self._close_pubsub_locked()

    def health(self) -> dict[str, Any]:
        with self._lock:
            connected = self._pubsub is not None
            reconnect_in = max(0.0, self._next_reconnect_at - time.monotonic())
            return {
                "backend": "redis",
                "ok": connected or not self._subscriptions,
                "connected": connected,
                "channelPrefix": self.channel,
                "scopedChannels": len(self._subscribed_channels),
                "reconnectInSec": round(reconnect_in, 3),
                "metrics": dict(self._metrics),
            }

    def metrics(self) -> dict[str, Any]:
        health = self.health()
        return {
            "backend": health["backend"],
            "connected": health["connected"],
            "scopedChannels": health["scopedChannels"],
            "reconnectInSec": health["reconnectInSec"],
            **health["metrics"],
        }

    def _pump_locked(self) -> None:
        if self._pubsub is None and self._subscribed_channels:
            if not self._ensure_pubsub_locked():
                return
        if self._pubsub is None:
            return
        for _ in range(self.max_pump_messages):
            try:
                message = self._pubsub.get_message(
                    ignore_subscribe_messages=True,
                    timeout=0,
                )
            except TypeError:
                try:
                    message = self._pubsub.get_message()
                except Exception:
                    self._metrics["receiveErrors"] += 1
                    self._close_pubsub_locked()
                    self._schedule_reconnect_locked()
                    logger.debug("LASP Redis broker receive failed", exc_info=True)
                    return
            except Exception:
                self._metrics["receiveErrors"] += 1
                self._close_pubsub_locked()
                self._schedule_reconnect_locked()
                logger.debug("LASP Redis broker receive failed", exc_info=True)
                return
            if not message:
                return
            if not isinstance(message, dict):
                continue
            if message.get("type") not in {None, "message"}:
                continue
            self._metrics["received"] += 1
            raw = message.get("data")
            if isinstance(raw, bytes):
                raw = raw.decode("utf-8")
            if not isinstance(raw, str):
                self._metrics["invalidMessages"] += 1
                continue
            try:
                decoded = json.loads(raw)
                if isinstance(decoded, dict) and "event" in decoded:
                    event_raw = decoded.get("event")
                    scope = _normalize_scope(decoded.get("scope"))
                else:
                    event_raw = decoded
                    scope = "global"
                event = Envelope.from_dict(event_raw)
            except (TypeError, ValueError, ProtocolError):
                self._metrics["invalidMessages"] += 1
                continue
            if event.message_type != "event" or not event.task_id:
                self._metrics["invalidMessages"] += 1
                continue
            for connection_id, task_scopes in self._subscriptions.items():
                if task_scopes.get(event.task_id) != scope:
                    continue
                queue = self._queues[connection_id]
                if len(queue) == self.max_queue:
                    self._metrics["queueDrops"] += 1
                queue.append(event)

    def _channel_for_scope(self, scope_id: str) -> str:
        if not self.tenant_channel_isolation:
            return self.channel
        digest = hashlib.sha256(scope_id.encode("utf-8")).hexdigest()[:32]
        return f"{self.channel}:{digest}"

    def _ensure_pubsub_locked(self) -> bool:
        if self._pubsub is not None:
            return True
        now = time.monotonic()
        if now < self._next_reconnect_at:
            return False
        try:
            pubsub = self.client.pubsub(ignore_subscribe_messages=True)
            if self._subscribed_channels:
                pubsub.subscribe(*sorted(self._subscribed_channels))
        except Exception as exc:
            self._metrics["connectErrors"] += 1
            self._schedule_reconnect_locked()
            logger.debug(
                "LASP Redis broker connect failed: %s",
                type(exc).__name__,
            )
            return False
        self._pubsub = pubsub
        if self._connected_once or self._metrics["connectErrors"]:
            self._metrics["reconnects"] += 1
        else:
            self._metrics["connects"] += 1
            self._connected_once = True
        self._next_reconnect_at = 0.0
        self._reconnect_delay = self.reconnect_initial_sec
        return True

    def _schedule_reconnect_locked(self) -> None:
        delay = self._reconnect_delay
        self._next_reconnect_at = time.monotonic() + delay
        self._reconnect_delay = min(
            self.reconnect_max_sec,
            max(self.reconnect_initial_sec, delay * 2 or self.reconnect_initial_sec),
        )

    def _close_pubsub_locked(self) -> None:
        pubsub, self._pubsub = self._pubsub, None
        if pubsub is None:
            return
        close = getattr(pubsub, "close", None)
        if callable(close):
            close()


class NATSAsyncClientBridge:
    """Synchronous facade over the official async NATS Python client.

    AppServer's EventBroker contract is intentionally synchronous. This bridge
    owns one asyncio loop in a daemon thread so the protocol core does not
    inherit an asyncio lifecycle or require every transport to be async.
    """

    def __init__(
        self,
        url: str,
        *,
        operation_timeout_sec: float = 2.0,
        reconnect_wait_sec: float = 1.0,
    ) -> None:
        if not str(url).strip():
            raise ValueError("NATS URL is required")
        self.url = str(url)
        self.operation_timeout_sec = max(0.1, float(operation_timeout_sec))
        self.reconnect_wait_sec = max(0.1, float(reconnect_wait_sec))
        self._loop = asyncio.new_event_loop()
        self._ready = Event()
        self._thread = Thread(
            target=self._run_loop,
            name="lumavest-nats-client",
            daemon=True,
        )
        self._client: Any | None = None
        self._connects = 0
        self._reconnects = 0
        self._thread.start()
        if not self._ready.wait(self.operation_timeout_sec):
            raise RuntimeError("NATS client event loop did not start")

    def publish(self, subject: str, payload: str) -> None:
        self._call(self._publish(subject, payload))

    def subscribe(self, subject: str, callback: Any) -> Any:
        return self._call(self._subscribe(subject, callback))

    def unsubscribe(self, token: Any) -> None:
        self._call(self._unsubscribe(token))

    def is_connected(self) -> bool:
        return bool(self._call(self._connection_state()))

    def metrics(self) -> dict[str, int]:
        return {"connects": self._connects, "reconnects": self._reconnects}

    def close(self) -> None:
        if not self._thread.is_alive():
            return
        try:
            self._call(self._close_client())
        except Exception:
            logger.debug("LASP NATS client close failed", exc_info=True)
        self._loop.call_soon_threadsafe(self._loop.stop)
        if current_thread() is not self._thread:
            self._thread.join(timeout=self.operation_timeout_sec)

    def _run_loop(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._ready.set()
        try:
            self._loop.run_forever()
        finally:
            self._loop.close()

    def _call(self, coroutine: Any) -> Any:
        if current_thread() is self._thread:
            raise RuntimeError("NATS bridge cannot synchronously call itself")
        future: Future[Any] = asyncio.run_coroutine_threadsafe(coroutine, self._loop)
        try:
            return future.result(timeout=self.operation_timeout_sec)
        except FutureTimeoutError as exc:
            future.cancel()
            raise TimeoutError("NATS operation timed out") from exc

    async def _ensure_client(self) -> Any:
        client = self._client
        if client is not None and not bool(getattr(client, "is_closed", False)):
            return client
        try:
            import nats
        except ImportError as exc:  # pragma: no cover - optional deployment extra
            raise RuntimeError(
                "NATSAsyncClientBridge requires the 'nats-py' optional dependency"
            ) from exc
        was_connected = client is not None
        self._client = await nats.connect(
            servers=[self.url],
            allow_reconnect=True,
            reconnect_time_wait=self.reconnect_wait_sec,
            connect_timeout=self.operation_timeout_sec,
        )
        if was_connected:
            self._reconnects += 1
        else:
            self._connects += 1
        return self._client

    async def _publish(self, subject: str, payload: str) -> None:
        client = await self._ensure_client()
        await client.publish(subject, payload.encode("utf-8"))

    async def _subscribe(self, subject: str, callback: Any) -> Any:
        client = await self._ensure_client()
        subscription = await client.subscribe(subject)

        async def consume() -> None:
            async for message in subscription:
                callback(message.data)

        task = self._loop.create_task(consume())
        return subscription, task

    async def _unsubscribe(self, token: Any) -> None:
        subscription, task = token
        task.cancel()
        await subscription.unsubscribe()

    async def _connection_state(self) -> bool:
        client = self._client
        if client is None:
            return False
        return bool(getattr(client, "is_connected", False))

    async def _close_client(self) -> None:
        client = self._client
        self._client = None
        if client is not None:
            await client.close()


class NATSEventBroker:
    """NATS core Pub/Sub adapter with Store-backed recovery semantics."""

    def __init__(
        self,
        client: Any,
        *,
        subject: str = "lumavest.lasp.events",
        max_queue: int = 1024,
        tenant_channel_isolation: bool = True,
    ) -> None:
        if max_queue < 1:
            raise ValueError("max_queue must be positive")
        self.client = client
        self.subject = str(subject).strip()
        if not self.subject:
            raise ValueError("NATS subject is required")
        self.max_queue = int(max_queue)
        self.tenant_channel_isolation = bool(tenant_channel_isolation)
        self._lock = RLock()
        self._subscriptions: dict[str, dict[str, str]] = {}
        self._queues: dict[str, deque[Envelope]] = {}
        self._subject_tokens: dict[str, Any] = {}
        self._connected = False
        self._metrics = {
            "published": 0,
            "publishErrors": 0,
            "received": 0,
            "invalidMessages": 0,
            "receiveErrors": 0,
            "queueDrops": 0,
            "connects": 0,
            "reconnects": 0,
            "connectErrors": 0,
        }

    @classmethod
    def from_url(
        cls,
        url: str,
        *,
        subject: str = "lumavest.lasp.events",
        max_queue: int = 1024,
        tenant_channel_isolation: bool = True,
        operation_timeout_sec: float = 2.0,
        reconnect_wait_sec: float = 1.0,
    ) -> "NATSEventBroker":
        return cls(
            NATSAsyncClientBridge(
                url,
                operation_timeout_sec=operation_timeout_sec,
                reconnect_wait_sec=reconnect_wait_sec,
            ),
            subject=subject,
            max_queue=max_queue,
            tenant_channel_isolation=tenant_channel_isolation,
        )

    def attach(self, connection_id: str) -> None:
        with self._lock:
            self._subscriptions.setdefault(connection_id, {})
            self._queues.setdefault(connection_id, deque(maxlen=self.max_queue))

    def detach(self, connection_id: str) -> None:
        with self._lock:
            self._subscriptions.pop(connection_id, None)
            self._queues.pop(connection_id, None)
            self._remove_unused_subjects_locked()
            if not self._subscriptions:
                self._close_client_locked()

    def subscribe(
        self,
        connection_id: str,
        task_id: str,
        *,
        scope_id: str | None = None,
    ) -> None:
        with self._lock:
            self.attach(connection_id)
            scope = _normalize_scope(scope_id)
            self._subscriptions[connection_id][task_id] = scope
            subject = self._subject_for_scope(scope)
            if subject in self._subject_tokens:
                return
            try:
                token = self.client.subscribe(
                    subject,
                    lambda raw, expected_scope=scope: self._receive(raw, expected_scope),
                )
            except Exception as exc:
                self._metrics["connectErrors"] += 1
                logger.debug("LASP NATS subscribe failed: %s", type(exc).__name__)
                return
            self._subject_tokens[subject] = token
            self._connected = True
            self._record_client_connection_metrics()

    def unsubscribe(self, connection_id: str, task_id: str) -> None:
        with self._lock:
            self._subscriptions.get(connection_id, {}).pop(task_id, None)
            self._remove_unused_subjects_locked()

    def publish(self, event: Envelope, *, scope_id: str | None = None) -> None:
        if event.message_type != "event" or not event.task_id:
            return
        scope = _normalize_scope(scope_id)
        payload = json.dumps(
            {"event": event.to_dict(), "scope": scope},
            ensure_ascii=False,
        )
        try:
            self.client.publish(self._subject_for_scope(scope), payload)
        except Exception:
            with self._lock:
                self._metrics["publishErrors"] += 1
            raise
        with self._lock:
            self._connected = True
            self._metrics["published"] += 1
            self._record_client_connection_metrics()

    def drain(self, connection_id: str) -> list[Envelope]:
        with self._lock:
            queue = self._queues.get(connection_id)
            if queue is None:
                return []
            events = list(queue)
            queue.clear()
            return events

    def close(self) -> None:
        with self._lock:
            self._close_client_locked()
            self._subscriptions.clear()
            self._queues.clear()
            self._subject_tokens.clear()

    def health(self) -> dict[str, Any]:
        with self._lock:
            connected = self._client_is_connected_locked()
            return {
                "backend": "nats",
                "ok": connected or not self._subscriptions,
                "connected": connected,
                "subjectPrefix": self.subject,
                "scopedSubjects": len(self._subject_tokens),
                "metrics": dict(self._metrics),
            }

    def metrics(self) -> dict[str, Any]:
        health = self.health()
        return {
            "backend": health["backend"],
            "connected": health["connected"],
            "scopedSubjects": health["scopedSubjects"],
            **health["metrics"],
        }

    def _receive(self, raw: Any, expected_scope: str) -> None:
        with self._lock:
            self._metrics["received"] += 1
            try:
                if isinstance(raw, bytes):
                    raw = raw.decode("utf-8")
                decoded = json.loads(raw) if isinstance(raw, str) else raw
                if not isinstance(decoded, dict) or "event" not in decoded:
                    raise ValueError("invalid NATS event envelope")
                scope = _normalize_scope(decoded.get("scope"))
                if scope != expected_scope:
                    raise ValueError("NATS event scope mismatch")
                event = Envelope.from_dict(decoded.get("event"))
                if event.message_type != "event" or not event.task_id:
                    raise ValueError("invalid NATS event")
            except (TypeError, ValueError, ProtocolError, UnicodeDecodeError):
                self._metrics["invalidMessages"] += 1
                return
            for connection_id, task_scopes in self._subscriptions.items():
                if task_scopes.get(event.task_id) != expected_scope:
                    continue
                queue = self._queues[connection_id]
                if len(queue) == self.max_queue:
                    self._metrics["queueDrops"] += 1
                queue.append(event)

    def _subject_for_scope(self, scope_id: str) -> str:
        if not self.tenant_channel_isolation:
            return self.subject
        digest = hashlib.sha256(scope_id.encode("utf-8")).hexdigest()[:32]
        return f"{self.subject}.{digest}"

    def _remove_unused_subjects_locked(self) -> None:
        active = {
            self._subject_for_scope(scope)
            for subscriptions in self._subscriptions.values()
            for scope in subscriptions.values()
        }
        for subject in list(self._subject_tokens):
            if subject in active:
                continue
            token = self._subject_tokens.pop(subject)
            unsubscribe = getattr(self.client, "unsubscribe", None)
            if callable(unsubscribe):
                try:
                    unsubscribe(token)
                except Exception:
                    self._metrics["receiveErrors"] += 1

    def _close_client_locked(self) -> None:
        for token in list(self._subject_tokens.values()):
            unsubscribe = getattr(self.client, "unsubscribe", None)
            if callable(unsubscribe):
                try:
                    unsubscribe(token)
                except Exception:
                    self._metrics["receiveErrors"] += 1
        self._subject_tokens.clear()
        close = getattr(self.client, "close", None)
        if callable(close):
            close()
        self._connected = False

    def _client_is_connected_locked(self) -> bool:
        connected = getattr(self.client, "is_connected", None)
        if callable(connected):
            try:
                return bool(connected())
            except Exception:
                return False
        if connected is not None:
            return bool(connected)
        return self._connected

    def _record_client_connection_metrics(self) -> None:
        metrics = getattr(self.client, "metrics", None)
        if not callable(metrics):
            return
        try:
            values = metrics()
        except Exception:
            return
        for key in ("connects", "reconnects"):
            value = values.get(key) if isinstance(values, dict) else None
            if isinstance(value, int):
                self._metrics[key] = max(self._metrics[key], value)


def _setting(settings: Any, name: str, default: Any = None) -> Any:
    if isinstance(settings, dict):
        return settings.get(name, default)
    return getattr(settings, name, default)


def _secret_value(value: Any) -> str:
    getter = getattr(value, "get_secret_value", None)
    return str(getter() if callable(getter) else value or "").strip()


def build_event_broker(settings: Any | None = None, *, client: Any | None = None) -> EventBroker:
    """Build the configured broker without making external brokers core dependencies."""

    kind = str(_setting(settings, "event_broker", "memory") or "memory").strip().lower()
    max_queue = int(_setting(settings, "redis_max_queue", 1024) or 1024)
    max_pump_messages = int(
        _setting(settings, "redis_max_pump_messages", 4096) or 4096
    )
    reconnect_initial_sec = float(
        _setting(settings, "redis_reconnect_initial_sec", 0.25) or 0.25
    )
    reconnect_max_sec = float(
        _setting(settings, "redis_reconnect_max_sec", 30.0) or 30.0
    )
    nats_timeout_sec = float(
        _setting(settings, "nats_operation_timeout_sec", 2.0) or 2.0
    )
    nats_reconnect_wait_sec = float(
        _setting(settings, "nats_reconnect_wait_sec", 1.0) or 1.0
    )
    if kind == "memory":
        return InMemoryEventBroker(max_queue=max_queue)
    if kind == "nats":
        url = _secret_value(_setting(settings, "nats_url", ""))
        if client is None and not url:
            raise ValueError("app_server.nats_url is required when event_broker=nats")
        kwargs = {
            "subject": str(
                _setting(settings, "nats_subject_prefix", "lumavest.lasp.events")
                or "lumavest.lasp.events"
            ),
            "max_queue": int(
                _setting(settings, "nats_max_queue", max_queue) or max_queue
            ),
            "tenant_channel_isolation": bool(
                _setting(settings, "tenant_channel_isolation", True)
            ),
        }
        if client is not None:
            return NATSEventBroker(client, **kwargs)
        return NATSEventBroker.from_url(
            url,
            **kwargs,
            operation_timeout_sec=nats_timeout_sec,
            reconnect_wait_sec=nats_reconnect_wait_sec,
        )
    if kind != "redis":
        raise ValueError(f"unsupported LASP event broker: {kind}")
    url = _secret_value(_setting(settings, "redis_url", ""))
    if client is None and not url:
        raise ValueError("app_server.redis_url is required when event_broker=redis")
    kwargs = {
        "channel": str(
            _setting(settings, "redis_channel_prefix", "lumavest:lasp:events")
            or "lumavest:lasp:events"
        ),
        "max_queue": max_queue,
        "max_pump_messages": max_pump_messages,
        "tenant_channel_isolation": bool(
            _setting(settings, "tenant_channel_isolation", True)
        ),
        "reconnect_initial_sec": reconnect_initial_sec,
        "reconnect_max_sec": reconnect_max_sec,
    }
    if client is not None:
        return RedisEventBroker(client, **kwargs)
    return RedisEventBroker.from_url(url, **kwargs)


__all__ = [
    "EventBroker",
    "InMemoryEventBroker",
    "RedisEventBroker",
    "NATSAsyncClientBridge",
    "NATSEventBroker",
    "build_event_broker",
]
