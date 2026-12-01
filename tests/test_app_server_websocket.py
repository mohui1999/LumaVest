import asyncio
import json
import unittest

from uvicorn import Config

from lumavest.app_server import (
    AppServer,
    ConnectionRateLimiter,
    Envelope,
    InMemoryProtocolStore,
    SessionCoordinator,
    WebSocketConnection,
)


class WebSocketDisconnect(Exception):
    pass


class FakeWebSocket:
    def __init__(self, incoming):
        self.incoming = list(incoming)
        self.sent = []
        self.accepted = False

    async def accept(self):
        self.accepted = True

    async def receive_text(self):
        if not self.incoming:
            raise WebSocketDisconnect()
        return self.incoming.pop(0)

    async def send_text(self, value):
        self.sent.append(json.loads(value))


class WebSocketConnectionTests(unittest.TestCase):
    def test_uvicorn_can_upgrade_lasp_websocket(self):
        config = Config("lumavest.server:app")
        config.load()
        self.assertIsNotNone(config.ws_protocol_class, "Install the LumaVest web extra for LASP")

    def test_rate_limiter_returns_retry_after(self):
        now = [100.0]
        limiter = ConnectionRateLimiter(
            max_messages=2, window_seconds=10, clock=lambda: now[0],
        )
        self.assertIsNone(limiter.consume())
        self.assertIsNone(limiter.consume())
        retry_after = limiter.consume()
        self.assertIsNotNone(retry_after)
        self.assertAlmostEqual(retry_after, 10.0)
        now[0] += 10.1
        self.assertIsNone(limiter.consume())

    def test_subscribe_returns_catchup_and_preserves_cursor(self):
        server = AppServer(InMemoryProtocolStore())
        session_id = "session-ws"
        task_id = "task-ws"
        commands = [
            Envelope.make_command(
                "session.open", {"sessionId": session_id}, command_id="open-ws",
            ),
            Envelope.make_command(
                "task.submit", {"taskId": task_id, "text": "WebSocket"},
                session_id=session_id, command_id="submit-ws",
            ),
            Envelope.make_command(
                "task.events.subscribe", {"afterSequence": 0},
                session_id=session_id, task_id=task_id, command_id="subscribe-ws",
            ),
        ]
        websocket = FakeWebSocket([json.dumps(command.to_dict()) for command in commands])

        asyncio.run(WebSocketConnection(server, poll_interval=0.02).serve(websocket))

        self.assertTrue(websocket.accepted)
        self.assertEqual(websocket.sent[0]["messageType"], "ack")
        subscribe_ack = next(
            item for item in websocket.sent
            if item.get("command") == "task.events.subscribe" and item["messageType"] == "ack"
        )
        self.assertTrue(subscribe_ack["payload"]["follow"])
        self.assertEqual(
            [item["eventType"] for item in websocket.sent if item["messageType"] == "event"],
            ["task.accepted"],
        )

    def test_reconnect_after_sequence_receives_only_new_events(self):
        server = AppServer(InMemoryProtocolStore())
        session_id = server.handle(
            Envelope.make_command("session.open", {"sessionId": "session-reconnect"}).to_dict()
        )[0]["payload"]["session"]["sessionId"]
        task_id = server.handle(
            Envelope.make_command(
                "task.submit", {"taskId": "task-reconnect", "text": "断线恢复"},
                session_id=session_id,
            ).to_dict()
        )[0]["taskId"]
        server.handle(
            Envelope.make_command(
                "task.steer", {"message": "补充风险"},
                session_id=session_id, task_id=task_id,
            ).to_dict()
        )
        websocket = FakeWebSocket([
            json.dumps(Envelope.make_command(
                "task.events.subscribe", {"afterSequence": 1},
                session_id=session_id, task_id=task_id,
            ).to_dict())
        ])

        asyncio.run(WebSocketConnection(server, poll_interval=0.02).serve(websocket))

        events = [item for item in websocket.sent if item["messageType"] == "event"]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["eventType"], "task.steered")
        self.assertEqual(events[0]["sequence"], 2)

    def test_coordinator_fans_out_same_task_to_independent_connections(self):
        store = InMemoryProtocolStore()
        server = AppServer(store)
        session = server.handle(
            Envelope.make_command("session.open", {"sessionId": "session-fanout"}).to_dict()
        )[0]["payload"]["session"]
        task = server.handle(
            Envelope.make_command(
                "task.submit", {"taskId": "task-fanout", "text": "fanout"},
                session_id=session["sessionId"],
            ).to_dict()
        )[0]["payload"]["task"]
        coordinator = SessionCoordinator(store)
        for connection_id in ("ws-a", "ws-b"):
            coordinator.attach(connection_id)
            coordinator.subscribe(
                connection_id,
                session_id=session["sessionId"],
                task_id=task["taskId"],
                after_sequence=0,
            )

        self.assertEqual(
            [event.sequence for event in coordinator.poll("ws-a")],
            [1],
        )
        self.assertEqual(
            [event.sequence for event in coordinator.poll("ws-b")],
            [1],
        )
        store.append_event(task["taskId"], "task.progress", {"step": 2})
        self.assertEqual(
            [event.event_type for event in coordinator.poll("ws-a")],
            ["task.progress"],
        )
        self.assertEqual(
            [event.event_type for event in coordinator.poll("ws-b")],
            ["task.progress"],
        )

    def test_coordinator_ignores_late_broker_events_already_delivered(self):
        store = InMemoryProtocolStore()
        server = AppServer(store)
        session_id = "session-broker-replay"
        task_id = "task-broker-replay"
        connection_id = "ws-replay"
        server.handle(Envelope.make_command("session.open", {"sessionId": session_id}).to_dict())
        server.handle(Envelope.make_command(
            "task.submit", {"taskId": task_id, "text": "Check the stock price"},
            session_id=session_id,
        ).to_dict())
        coordinator = SessionCoordinator(store)
        coordinator.attach(connection_id)
        coordinator.subscribe(connection_id, session_id=session_id, task_id=task_id, after_sequence=0)

        # The notification can arrive after its durable event was delivered.
        delivered = coordinator.poll(connection_id)
        self.assertEqual([event.sequence for event in delivered], [1])
        coordinator.broker.publish(delivered[0], scope_id=session_id)
        store.append_event(task_id, "task.progress", {"step": 2})

        self.assertEqual([event.sequence for event in coordinator.poll(connection_id)], [2])
        self.assertEqual(coordinator.poll(connection_id), [])

    def test_coordinator_replays_pending_server_request_once_and_recovers_after_disconnect(self):
        store = InMemoryProtocolStore()
        server = AppServer(store)
        session_id = server.handle(
            Envelope.make_command("session.open", {"sessionId": "session-approval"}).to_dict()
        )[0]["payload"]["session"]["sessionId"]
        task_id = server.handle(
            Envelope.make_command(
                "task.submit", {"taskId": "task-approval", "text": "approval"},
                session_id=session_id,
            ).to_dict()
        )[0]["taskId"]
        request = server.request_approval(
            session_id=session_id, task_id=task_id, action_id="action-1",
            permission="write", reason="需要用户确认",
        )[1]
        coordinator = SessionCoordinator(store)
        coordinator.attach("ws-approval")
        coordinator.subscribe(
            "ws-approval", session_id=session_id, task_id=task_id, after_sequence=1,
        )

        first = coordinator.poll("ws-approval")
        self.assertEqual([item.message_type for item in first], ["event", "server_request"])
        self.assertEqual(first[1].request_id, request["requestId"])
        self.assertEqual(coordinator.poll("ws-approval"), [])

        coordinator.detach("ws-approval")
        coordinator.attach("ws-approval-reconnected")
        coordinator.subscribe(
            "ws-approval-reconnected", session_id=session_id, task_id=task_id, after_sequence=2,
        )
        replayed = coordinator.poll("ws-approval-reconnected")
        self.assertEqual(
            [item.request_id for item in replayed if item.message_type == "server_request"],
            [request["requestId"]],
        )
        server.handle(Envelope.make_command(
            "approval.respond", {"requestId": request["requestId"], "decision": "approved"},
            session_id=session_id, task_id=task_id,
        ).to_dict())
        self.assertFalse(
            [item for item in coordinator.poll("ws-approval-reconnected")
             if item.message_type == "server_request"]
        )

    def test_coordinator_emits_resync_once_when_retained_cursor_has_gap(self):
        store = InMemoryProtocolStore()
        server = AppServer(store)
        session_id = server.handle(
            Envelope.make_command("session.open", {"sessionId": "session-gap"}).to_dict()
        )[0]["payload"]["session"]["sessionId"]
        task_id = server.handle(
            Envelope.make_command(
                "task.submit", {"taskId": "task-gap", "text": "gap"},
                session_id=session_id,
            ).to_dict()
        )[0]["taskId"]
        store.append_event(task_id, "task.progress", {"step": 2})
        del store.events[task_id][0]
        replay = server.handle(
            Envelope.make_command(
                "task.events.subscribe", {"afterSequence": 0},
                session_id=session_id, task_id=task_id,
            ).to_dict()
        )
        self.assertTrue(replay[0]["payload"]["resyncRequired"])
        self.assertEqual(replay[1]["eventType"], "connection.resync_required")
        coordinator = SessionCoordinator(store)
        coordinator.subscribe(
            "ws-gap", session_id=session_id, task_id=task_id, after_sequence=0,
        )

        first = coordinator.poll("ws-gap")
        second = coordinator.poll("ws-gap")
        self.assertEqual([event.event_type for event in first], ["connection.resync_required"])
        self.assertEqual(second, [])
        self.assertEqual(first[0].payload["earliestSequence"], 2)

    def test_connection_rate_limit_rejects_without_dispatching_command(self):
        server = AppServer(InMemoryProtocolStore())
        commands = [
            Envelope.make_command("initialize", {"capabilities": {}}),
            Envelope.make_command("initialize", {"capabilities": {}}),
        ]
        websocket = FakeWebSocket([json.dumps(command.to_dict()) for command in commands])

        asyncio.run(
            WebSocketConnection(
                server, poll_interval=0.02, max_messages_per_window=1,
            ).serve(websocket)
        )

        self.assertEqual(websocket.sent[0]["payload"]["status"], "ready")
        self.assertEqual(websocket.sent[1]["error"]["code"], "rate_limited")

    def test_connection_subscription_limit_rejects_new_subscription(self):
        server = AppServer(InMemoryProtocolStore())
        session_id = server.handle(
            Envelope.make_command("session.open", {"sessionId": "session-limit"}).to_dict()
        )[0]["payload"]["session"]["sessionId"]
        task_ids = []
        for task_id in ("task-limit-a", "task-limit-b"):
            task_ids.append(
                server.handle(
                    Envelope.make_command(
                        "task.submit", {"taskId": task_id, "text": task_id},
                        session_id=session_id,
                    ).to_dict()
                )[0]["taskId"]
            )
        websocket = FakeWebSocket([
            json.dumps(Envelope.make_command(
                "task.events.subscribe", {"afterSequence": 0},
                session_id=session_id, task_id=task_ids[0],
            ).to_dict()),
            json.dumps(Envelope.make_command(
                "task.events.subscribe", {"afterSequence": 0},
                session_id=session_id, task_id=task_ids[1],
            ).to_dict()),
        ])

        asyncio.run(
            WebSocketConnection(
                server, poll_interval=0.02, max_subscriptions=1,
            ).serve(websocket)
        )

        rejected = [item for item in websocket.sent if item.get("error")]
        self.assertEqual(rejected[0]["error"]["code"], "subscription_limit")
