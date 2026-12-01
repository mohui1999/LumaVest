"""Connection and subscription coordination for the LASP App Server.

The coordinator owns connection-local subscription cursors while reading from
the durable protocol store.  It deliberately does not own runtime execution:
multiple WebSocket connections can therefore observe the same task without
creating duplicate workers or bypassing the App Server command boundary.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from threading import RLock
from typing import Any

from .broker import EventBroker, InMemoryEventBroker
from .protocol import Envelope, ProtocolError


@dataclass
class Subscription:
    connection_id: str
    session_id: str
    task_id: str
    cursor: int
    scope_id: str = "global"
    resync_notified: bool = False


SubscriptionAuthorizer = Callable[[Subscription], bool]


class SessionCoordinator:
    """Coordinate durable task subscriptions across active connections."""

    def __init__(self, store: Any, *, broker: EventBroker | None = None) -> None:
        self.store = store
        self.broker = broker or InMemoryEventBroker()
        self._lock = RLock()
        self._connections: dict[str, set[str]] = {}
        self._subscriptions: dict[tuple[str, str], Subscription] = {}
        self._delivered_requests: dict[str, set[str]] = {}

    def attach(self, connection_id: str) -> None:
        with self._lock:
            self._connections.setdefault(connection_id, set())
            self._delivered_requests.setdefault(connection_id, set())
            self.broker.attach(connection_id)

    def detach(self, connection_id: str) -> None:
        with self._lock:
            task_ids = self._connections.pop(connection_id, set())
            for task_id in task_ids:
                self._subscriptions.pop((connection_id, task_id), None)
            self._delivered_requests.pop(connection_id, None)
            self.broker.detach(connection_id)

    def subscribe(
        self,
        connection_id: str,
        *,
        session_id: str,
        task_id: str,
        after_sequence: int,
    ) -> Subscription:
        if not isinstance(after_sequence, int) or isinstance(after_sequence, bool) or after_sequence < 0:
            raise ProtocolError("afterSequence must be a non-negative integer")
        task = self.store.get_task(task_id)
        if task is None:
            raise ProtocolError("task does not exist")
        if task.session_id != session_id:
            raise ProtocolError("task does not belong to session")
        session = self.store.get_session(session_id)
        scope_id = str(
            getattr(session, "workspace_id", "") or session_id or "global"
        )
        with self._lock:
            self._connections.setdefault(connection_id, set()).add(task_id)
            subscription = Subscription(
                connection_id,
                session_id,
                task_id,
                after_sequence,
                scope_id,
            )
            self._subscriptions[(connection_id, task_id)] = subscription
            try:
                self.broker.subscribe(connection_id, task_id, scope_id=scope_id)
            except TypeError as exc:
                # Keep injected legacy brokers usable while the optional scope
                # argument rolls out; durable replay remains the source of truth.
                if "scope_id" not in str(exc):
                    raise
                self.broker.subscribe(connection_id, task_id)
            return subscription

    def unsubscribe(self, connection_id: str, task_id: str) -> None:
        with self._lock:
            self._subscriptions.pop((connection_id, task_id), None)
            self._connections.get(connection_id, set()).discard(task_id)
            self.broker.unsubscribe(connection_id, task_id)

    def has_subscription(self, connection_id: str, task_id: str) -> bool:
        with self._lock:
            return (connection_id, task_id) in self._subscriptions

    def subscription_count(self, connection_id: str) -> int:
        with self._lock:
            return len(self._connections.get(connection_id, set()))

    def poll(
        self,
        connection_id: str,
        *,
        authorize: SubscriptionAuthorizer | None = None,
    ) -> list[Envelope]:
        """Return new events or one resync signal for each broken cursor."""

        with self._lock:
            task_ids = tuple(self._connections.get(connection_id, set()))
            subscriptions = [
                self._subscriptions[(connection_id, task_id)]
                for task_id in task_ids
                if (connection_id, task_id) in self._subscriptions
            ]

        messages: list[Envelope] = []
        authorized_subscriptions = [
            subscription
            for subscription in subscriptions
            if authorize is None or authorize(subscription)
        ]
        broker_events = self.broker.drain(connection_id)
        broker_by_task: dict[str, dict[int, Envelope]] = {}
        for event in broker_events:
            if event.task_id and isinstance(event.sequence, int):
                broker_by_task.setdefault(event.task_id, {})[event.sequence] = event
        for subscription in authorized_subscriptions:
            first, last = self.store.event_bounds(subscription.task_id)
            if self._has_gap(subscription.cursor, first, last):
                if not subscription.resync_notified:
                    messages.append(self._resync_event(subscription, first, last))
                    subscription.resync_notified = True
                continue

            events = self.store.replay_events(subscription.task_id, subscription.cursor)
            events_by_sequence = {
                int(event.sequence): event for event in events if isinstance(event.sequence, int)
            }
            events_by_sequence.update(
                (sequence, event)
                for sequence, event in broker_by_task.get(subscription.task_id, {}).items()
                if sequence > subscription.cursor
            )
            events = [events_by_sequence[key] for key in sorted(events_by_sequence)]
            expected = subscription.cursor + 1
            pending_events: list[Envelope] = []
            gap_detected = False
            for event in events:
                sequence = int(event.sequence or 0)
                if sequence != expected:
                    gap_detected = True
                    break
                pending_events.append(event)
                expected += 1
            if gap_detected:
                if not subscription.resync_notified:
                    messages.append(self._resync_event(subscription, first, last))
                    subscription.resync_notified = True
                continue
            if pending_events:
                messages.extend(pending_events)
                subscription.cursor = int(pending_events[-1].sequence or subscription.cursor)
                subscription.resync_notified = False

        subscribed_tasks = {subscription.task_id for subscription in authorized_subscriptions}
        pending_requests = self.store.list_pending_requests()
        with self._lock:
            delivered = self._delivered_requests.setdefault(connection_id, set())
        pending_ids = set()
        for request in pending_requests:
            pending_ids.add(request.request_id)
            if request.task_id not in subscribed_tasks or request.request_id in delivered:
                continue
            messages.append(
                Envelope.server_request(
                    request.request_type,
                    request.payload,
                    request_id=request.request_id,
                    session_id=request.session_id,
                    task_id=request.task_id,
                    correlation_id=request.task_id,
                )
            )
            delivered.add(request.request_id)
        delivered.intersection_update(pending_ids)
        return messages

    @staticmethod
    def _has_gap(cursor: int, first: int | None, last: int | None) -> bool:
        if first is None or last is None:
            return False
        # A cursor ahead of the current tail is a valid long-poll position:
        # future events may still arrive.  Only a cursor before the retained
        # journal can prove that historical events are no longer available.
        return cursor < first - 1

    @staticmethod
    def _resync_event(
        subscription: Subscription,
        first: int | None,
        last: int | None,
    ) -> Envelope:
        return Envelope.event(
            "connection.resync_required",
            {
                "connectionId": subscription.connection_id,
                "taskId": subscription.task_id,
                "afterSequence": subscription.cursor,
                "earliestSequence": first,
                "latestSequence": last,
                "reason": "event_cursor_gap",
            },
            session_id=subscription.session_id,
            task_id=subscription.task_id,
        )


__all__ = ["SessionCoordinator", "Subscription", "SubscriptionAuthorizer"]
