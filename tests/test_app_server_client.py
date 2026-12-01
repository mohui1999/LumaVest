import unittest
import asyncio
from collections import deque
from io import StringIO

from lumavest.app_server import (
    AppServer,
    AsyncAppServerClient,
    AppServerClient,
    ClientError,
    InMemoryProtocolStore,
    InProcessTransport,
    JsonlClientTransport,
    JsonlConnection,
    ResyncRequired,
    WebSocketClientTransport,
    decode_line,
    encode_line,
)


class _JsonlDuplex:
    def __init__(self, server):
        self.connection = JsonlConnection(server)
        self.reader = StringIO()

    def write(self, value):
        response = self.connection.handle_line(value.strip())
        self.reader = StringIO(response + "\n")

    def flush(self):
        return None

    def readline(self):
        return self.reader.readline()


class _WebSocketClient:
    def __init__(self, server):
        self.server = server
        self.incoming = deque()

    async def send_text(self, value):
        for message in self.server.handle(decode_line(value)):
            self.incoming.append(encode_line(message))

    async def receive_text(self):
        if not self.incoming:
            raise RuntimeError("no queued WebSocket message")
        return self.incoming.popleft()

    def push(self, message):
        self.incoming.append(encode_line(message))


class AppServerClientTests(unittest.TestCase):
    def setUp(self):
        self.server = AppServer(InMemoryProtocolStore())
        self.client = AppServerClient(InProcessTransport(self.server))

    def test_client_drives_session_task_and_cursor_recovery(self):
        initialized = self.client.initialize({"resume": True, "approval": True})
        self.assertEqual(initialized.ack.payload["status"], "ready")
        opened = self.client.open_session(title="Client SDK")
        self.assertEqual(opened.ack.payload["session"]["status"], "active")

        submitted = self.client.submit({"text": "分析 AAPL", "runId": "run-client"})
        task_id = submitted.ack.payload["task"]["taskId"]
        self.assertEqual([event.event_type for event in submitted.events], ["task.accepted"])
        self.assertEqual(self.client.task_cursors[task_id], 1)

        first = self.client.subscribe(task_id)
        self.assertEqual(list(first.events), [])
        self.assertEqual(self.client.task_cursors[task_id], 1)

        self.client.steer(task_id, "补充估值风险")
        second = self.client.subscribe(task_id)
        self.assertEqual([event.event_type for event in second.events], ["task.steered"])
        self.assertEqual(self.client.task_cursors[task_id], 2)

    def test_client_clone_can_switch_to_new_session(self):
        self.client.open_session(title="源会话")
        self.client.submit({"text": "原始任务"})
        cloned = self.client.clone_session(title="分支会话", use_clone=True)
        clone_session = cloned.ack.payload["session"]
        self.assertEqual(self.client.session_id, clone_session["sessionId"])
        self.assertEqual(cloned.ack.payload["tasks"][0]["status"], "cloned")

    def test_client_surfaces_rejected_command(self):
        self.client.open_session(title="归档测试")
        self.client.archive_session()
        with self.assertRaises(ClientError) as context:
            self.client.submit({"text": "不应执行"})
        self.assertEqual(context.exception.code, "invalid_request")

    def test_client_surfaces_resync_required(self):
        self.client.open_session(title="缺口测试")
        submitted = self.client.submit({"text": "缺口"})
        task_id = submitted.ack.payload["task"]["taskId"]
        self.server.store.append_event(task_id, "task.progress", {"step": 2})
        del self.server.store.events[task_id][0]

        with self.assertRaises(ResyncRequired) as context:
            self.client.subscribe(task_id, after_sequence=0)
        self.assertEqual(context.exception.response.ack.payload["resyncRequired"], True)

    def test_jsonl_transport_reads_the_complete_response_batch(self):
        duplex = _JsonlDuplex(self.server)
        client = AppServerClient(JsonlClientTransport(duplex, duplex))

        client.open_session(title="JSONL")
        submitted = client.submit({"text": "通过 JSONL"})

        self.assertEqual([event.event_type for event in submitted.events], ["task.accepted"])
        self.assertEqual(submitted.ack.payload["responseCount"], 2)

    def test_async_websocket_transport_handles_batch_and_unsolicited_event(self):
        async def scenario():
            websocket = _WebSocketClient(self.server)
            client = AsyncAppServerClient(WebSocketClientTransport(websocket))
            await client.open_session(title="WebSocket SDK")
            submitted = await client.submit({"text": "通过 WebSocket"})
            task_id = submitted.ack.payload["task"]["taskId"]
            self.assertEqual([event.event_type for event in submitted.events], ["task.accepted"])
            await client.subscribe(task_id)
            event = self.server.store.append_event(task_id, "task.progress", {"step": 2})
            websocket.push(event)
            received = await client.receive()
            self.assertEqual(received.event_type, "task.progress")
            self.assertEqual(client.task_cursors[task_id], 2)

        asyncio.run(scenario())


if __name__ == "__main__":
    unittest.main()
