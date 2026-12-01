import json
import tempfile
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from unittest.mock import patch

from lumavest.app_server.audit_archive import (
    HttpWormAuditArchiveSink,
    LocalJsonlAuditArchiveSink,
    archive_batch_hash,
    verify_local_jsonl_archive,
)
from lumavest.app_server.protocol import ProtocolError


class _Response:
    status = 200

    def __init__(self, body: dict):
        self.body = json.dumps(body).encode("utf-8")

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


class AuditArchiveSinkTests(unittest.TestCase):
    def test_local_sink_is_idempotent_and_acknowledges_full_batch(self):
        records = [{"auditId": "a-1", "recordHash": "hash-1", "tenantId": "t"}]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "audit.jsonl"
            sink = LocalJsonlAuditArchiveSink(path)
            first = sink.append(records)
            second = sink.append(records)
            lines = path.read_text(encoding="utf-8").splitlines()

        self.assertTrue(first.accepted)
        self.assertEqual(first.accepted_count, 1)
        self.assertEqual(second.accepted_count, 1)
        self.assertEqual(len(lines), 1)
        self.assertEqual(first.batch_hash, archive_batch_hash(records))

    def test_local_archive_verifier_rejects_malformed_record(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "audit.jsonl"
            path.write_text('{"archiveVersion": 99}\n', encoding="utf-8")
            result = verify_local_jsonl_archive(path)

        self.assertFalse(result["ok"])
        self.assertIn("unsupported audit archive record", result["reason"])

    def test_http_worm_sink_sends_idempotency_and_requires_ack(self):
        records = [{"auditId": "a-1", "recordHash": "hash-1"}]
        with patch(
            "lumavest.app_server.audit_archive.urlopen",
            return_value=_Response({
                "accepted": True,
                "acceptedCount": 1,
                "batchHash": archive_batch_hash(records),
                "receipt": "worm-1",
            }),
        ) as urlopen:
            receipt = HttpWormAuditArchiveSink(
                "https://archive.example.test/v1/audit",
                bearer_token="secret",
                max_attempts=1,
            ).append(records)

        request = urlopen.call_args.args[0]
        self.assertEqual(request.get_header("Authorization"), "Bearer secret")
        self.assertEqual(request.get_header("Idempotency-key"), receipt.batch_hash)
        self.assertEqual(receipt.reference, "worm-1")

    def test_http_worm_sink_rejects_non_durable_ack(self):
        with patch(
            "lumavest.app_server.audit_archive.urlopen",
            return_value=_Response({"accepted": False}),
        ):
            with self.assertRaises(ProtocolError):
                HttpWormAuditArchiveSink(
                    "https://archive.example.test/v1/audit",
                    max_attempts=1,
                ).append([{"auditId": "a-1"}])

    def test_http_worm_sink_round_trips_against_local_gateway(self):
        received = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802 - BaseHTTPRequestHandler API
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                received.append((
                    self.headers.get("Authorization"),
                    self.headers.get("Idempotency-Key"),
                    body,
                ))
                response = json.dumps({
                    "accepted": True,
                    "acceptedCount": len(body["records"]),
                    "batchHash": body["batchHash"],
                    "receipt": "local-worm-1",
                }).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(response)))
                self.end_headers()
                self.wfile.write(response)

            def log_message(self, *_args):
                return

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            records = [{"auditId": "a-1", "recordHash": "hash-1"}]
            receipt = HttpWormAuditArchiveSink(
                f"http://127.0.0.1:{server.server_port}/append",
                bearer_token="secret",
                max_attempts=1,
            ).append(records)
        finally:
            server.shutdown()
            thread.join(timeout=2)
            server.server_close()

        self.assertEqual(receipt.reference, "local-worm-1")
        self.assertEqual(received[0][0], "Bearer secret")
        self.assertEqual(received[0][1], archive_batch_hash(records))
        self.assertEqual(received[0][2]["batchHash"], receipt.batch_hash)


if __name__ == "__main__":
    unittest.main()
