import unittest
from collections import deque

from lumavest.app_server import (
    AppServer,
    Envelope,
    InMemoryEventBroker,
    InMemoryProtocolStore,
    NATSEventBroker,
    RedisEventBroker,
    build_event_broker,
)


class FakeRedisPubSub:
    def __init__(self, owner):
        self.owner = owner
        self.messages = deque()
        self.closed = False
        owner.pubsubs.append(self)

    def subscribe(self, *channels):
        self.channels = set(channels)

    def get_message(self, **_kwargs):
        if self.closed or not self.messages:
            return None
        return self.messages.popleft()

    def close(self):
        self.closed = True
        if self in self.owner.pubsubs:
            self.owner.pubsubs.remove(self)


class FakeRedisClient:
    def __init__(self):
        self.pubsubs = []
        self.fail_pubsub = 0

    def pubsub(self, **_kwargs):
        if self.fail_pubsub:
            self.fail_pubsub -= 1
            raise ConnectionError("redis unavailable")
        return FakeRedisPubSub(self)

    def publish(self, channel, data):
        for pubsub in list(self.pubsubs):
            if not pubsub.closed and channel in getattr(pubsub, "channels", set()):
                pubsub.messages.append({"type": "message", "data": data})


class FakeNATSClient:
    def __init__(self):
        self.subscriptions = {}
        self.connected = False
        self.closed = False

    def subscribe(self, subject, callback):
        self.connected = True
        token = object()
        self.subscriptions.setdefault(subject, []).append((token, callback))
        return token

    def unsubscribe(self, token):
        for subject in list(self.subscriptions):
            self.subscriptions[subject] = [
                item for item in self.subscriptions[subject] if item[0] is not token
            ]
            if not self.subscriptions[subject]:
                del self.subscriptions[subject]

    def publish(self, subject, data):
        self.connected = True
        for _token, callback in list(self.subscriptions.get(subject, [])):
            callback(data)

    def is_connected(self):
        return self.connected and not self.closed

    def metrics(self):
        return {"connects": 1 if self.connected else 0, "reconnects": 0}

    def close(self):
        self.closed = True
        self.subscriptions.clear()


class FailingBroker:
    def attach(self, _connection_id):
        return None

    def detach(self, _connection_id):
        return None

    def subscribe(self, _connection_id, _task_id):
        return None

    def unsubscribe(self, _connection_id, _task_id):
        return None

    def publish(self, _event, *, scope_id=None):
        raise ConnectionError("redis unavailable")

    def drain(self, _connection_id):
        return []


class RecordingMetricsExporter:
    def __init__(self, *, fail=False):
        self.snapshots = []
        self.flushes = 0
        self.fail = fail

    def export(self, snapshot):
        if self.fail:
            raise RuntimeError("collector unavailable")
        self.snapshots.append(snapshot)

    def flush(self):
        self.flushes += 1


class EventBrokerTests(unittest.TestCase):
    def test_publishes_only_to_subscribed_connections(self):
        broker = InMemoryEventBroker()
        broker.attach("connection-a")
        broker.attach("connection-b")
        broker.subscribe("connection-a", "task-1")

        event = Envelope.event(
            "task.progress",
            {"step": "research"},
            task_id="task-1",
            sequence=1,
        )
        broker.publish(event)

        self.assertEqual(broker.drain("connection-a"), [event])
        self.assertEqual(broker.drain("connection-b"), [])

    def test_queue_is_bounded_by_dropping_oldest_notification(self):
        broker = InMemoryEventBroker(max_queue=1)
        broker.attach("connection-a")
        broker.subscribe("connection-a", "task-1")

        for sequence in (1, 2):
            broker.publish(
                Envelope.event(
                    "task.progress",
                    {"sequence": sequence},
                    task_id="task-1",
                    sequence=sequence,
                )
            )

        self.assertEqual([event.sequence for event in broker.drain("connection-a")], [2])

    def test_app_server_publishes_through_injected_broker(self):
        broker = InMemoryEventBroker()
        server = AppServer(InMemoryProtocolStore(), event_broker=broker)
        session_id = server.handle(
            Envelope.make_command("session.open", {"sessionId": "session-broker"}).to_dict()
        )[0]["payload"]["session"]["sessionId"]
        task_id = "task-broker"
        server.handle(
            Envelope.make_command(
                "task.submit",
                {"taskId": task_id, "text": "broker"},
                session_id=session_id,
            ).to_dict()
        )

        coordinator = server.session_coordinator
        coordinator.attach("connection-a")
        coordinator.subscribe(
            "connection-a",
            session_id=session_id,
            task_id=task_id,
            after_sequence=1,
        )
        server.handle(
            Envelope.make_command(
                "task.steer",
                {"message": "follow-up"},
                session_id=session_id,
                task_id=task_id,
            ).to_dict()
        )

        events = coordinator.poll("connection-a")
        self.assertEqual([event.event_type for event in events], ["task.steered"])
        self.assertEqual(events[0].sequence, 2)

    def test_redis_broker_fans_out_across_broker_instances(self):
        client = FakeRedisClient()
        publisher = RedisEventBroker(client)
        subscriber = RedisEventBroker(client)
        subscriber.attach("connection-a")
        subscriber.subscribe("connection-a", "task-redis")
        event = Envelope.event(
            "task.progress",
            {"step": "cross-process"},
            task_id="task-redis",
            sequence=1,
        )

        publisher.publish(event)

        self.assertEqual(subscriber.drain("connection-a"), [event])
        publisher.close()
        subscriber.close()

    def test_redis_broker_isolates_scopes_and_reports_health(self):
        client = FakeRedisClient()
        publisher = RedisEventBroker(client)
        subscriber = RedisEventBroker(client)
        subscriber.attach("connection-a")
        subscriber.subscribe("connection-a", "task-tenant", scope_id="tenant-a")
        allowed = Envelope.event(
            "task.progress", {"scope": "a"}, task_id="task-tenant", sequence=1,
        )
        denied = Envelope.event(
            "task.progress", {"scope": "b"}, task_id="task-tenant", sequence=2,
        )
        publisher.publish(allowed, scope_id="tenant-a")
        publisher.publish(denied, scope_id="tenant-b")

        self.assertEqual(subscriber.drain("connection-a"), [allowed])
        health = subscriber.health()
        self.assertTrue(health["ok"])
        self.assertTrue(health["connected"])
        self.assertEqual(health["metrics"]["connects"], 1)
        self.assertEqual(health["metrics"]["published"], 0)

        subscriber.close()

    def test_redis_broker_backoff_and_reconnect_metrics(self):
        client = FakeRedisClient()
        client.fail_pubsub = 1
        broker = RedisEventBroker(
            client,
            reconnect_initial_sec=10.0,
            reconnect_max_sec=20.0,
        )
        broker.attach("connection-a")
        broker.subscribe("connection-a", "task-reconnect")

        failed = broker.health()
        self.assertFalse(failed["ok"])
        self.assertEqual(failed["metrics"]["connectErrors"], 1)
        self.assertGreaterEqual(failed["reconnectInSec"], 9.0)

        broker._next_reconnect_at = 0.0
        broker.drain("connection-a")
        recovered = broker.metrics()
        self.assertTrue(recovered["connected"])
        self.assertEqual(recovered["reconnects"], 1)
        broker.close()

    def test_nats_broker_fans_out_and_isolates_scopes(self):
        client = FakeNATSClient()
        publisher = NATSEventBroker(client)
        subscriber = NATSEventBroker(client)
        subscriber.attach("connection-a")
        subscriber.subscribe("connection-a", "task-nats", scope_id="tenant-a")
        allowed = Envelope.event(
            "task.progress", {"scope": "a"}, task_id="task-nats", sequence=1,
        )
        denied = Envelope.event(
            "task.progress", {"scope": "b"}, task_id="task-nats", sequence=2,
        )
        publisher.publish(allowed, scope_id="tenant-a")
        publisher.publish(denied, scope_id="tenant-b")

        self.assertEqual(subscriber.drain("connection-a"), [allowed])
        health = subscriber.health()
        self.assertTrue(health["ok"])
        self.assertEqual(health["backend"], "nats")
        self.assertEqual(health["metrics"]["received"], 1)
        self.assertEqual(health["scopedSubjects"], 1)
        subscriber.close()
        publisher.close()

    def test_event_broker_factory_uses_core_memory_and_validates_redis(self):
        self.assertIsInstance(
            build_event_broker({"event_broker": "memory"}),
            InMemoryEventBroker,
        )
        with self.assertRaises(ValueError):
            build_event_broker({"event_broker": "redis"})
        self.assertIsInstance(
            build_event_broker(
                {"event_broker": "redis", "redis_url": "redis://unused"},
                client=FakeRedisClient(),
            ),
            RedisEventBroker,
        )
        with self.assertRaises(ValueError):
            build_event_broker({"event_broker": "nats"})
        self.assertIsInstance(
            build_event_broker({"event_broker": "nats"}, client=FakeNATSClient()),
            NATSEventBroker,
        )

    def test_app_server_exposes_non_sensitive_broker_metrics(self):
        server = AppServer(InMemoryProtocolStore())
        health = server.health()
        metrics = server.metrics()
        prometheus = server.prometheus_metrics()

        self.assertTrue(health["ok"])
        self.assertEqual(health["eventBroker"]["backend"], "memory")
        self.assertEqual(metrics["eventBroker"]["backend"], "memory")
        self.assertIn("lumavest_app_server_up 1", prometheus)
        self.assertIn('lumavest_event_broker_queue_drops_total{backend="memory"} 0', prometheus)
        self.assertNotIn("redis_url", health)
        self.assertNotIn("redis_url", metrics)

    def test_store_remains_available_when_broker_publish_fails(self):
        server = AppServer(InMemoryProtocolStore(), event_broker=FailingBroker())
        session_id = server.handle(
            Envelope.make_command("session.open", {"sessionId": "session-fallback"}).to_dict()
        )[0]["payload"]["session"]["sessionId"]
        task_id = "task-fallback"
        server.handle(
            Envelope.make_command(
                "task.submit",
                {"taskId": task_id, "text": "store fallback"},
                session_id=session_id,
            ).to_dict()
        )
        server.session_coordinator.attach("connection-a")
        server.session_coordinator.subscribe(
            "connection-a",
            session_id=session_id,
            task_id=task_id,
            after_sequence=0,
        )

        events = server.session_coordinator.poll("connection-a")
        self.assertEqual([event.event_type for event in events], ["task.accepted"])

    def test_metrics_export_is_fail_open_and_flushable(self):
        exporter = RecordingMetricsExporter()
        server = AppServer(InMemoryProtocolStore(), metrics_exporter=exporter)
        snapshot = server.metrics()
        server.flush_metrics()
        self.assertEqual(exporter.snapshots, [snapshot])
        self.assertEqual(exporter.flushes, 1)

        failing = AppServer(
            InMemoryProtocolStore(), metrics_exporter=RecordingMetricsExporter(fail=True),
        )
        self.assertEqual(failing.metrics()["eventBroker"]["backend"], "memory")


if __name__ == "__main__":
    unittest.main()
