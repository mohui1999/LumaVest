import json
import unittest
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from threading import Thread
from urllib.error import HTTPError

from lumavest.agent_runtime.observability import (
    AlertmanagerHTTPTransport,
    AlertmanagerNotifier,
    PrometheusRemoteWriteHTTPTransport,
    encode_remote_write,
)
from lumavest.config import AppServerConfig, Config, ObservabilityConfig, validate_runtime_config


class _Response:
    status = 200

    def close(self):
        return None


class ObservabilityTests(unittest.TestCase):
    def test_remote_write_encoder_contains_series_and_fixed64_sample(self):
        body = encode_remote_write([
            ("lumavest_event_broker_published", 1.0, {"route": "default"}, True),
        ], timestamp_ms=123)
        self.assertIn(b"lumavest_event_broker_published_total", body)
        self.assertIn(b"route", body)
        self.assertIn(bytes([0x09]), body)
        self.assertIn(bytes([0x10, 0x7b]), body)

    def test_remote_write_transport_sets_protocol_headers(self):
        requests = []

        def opener(request, **_kwargs):
            requests.append(request)
            return _Response()

        transport = PrometheusRemoteWriteHTTPTransport(
            "https://remote.example/api/v1/write",
            opener=opener,
            compressor=lambda value: b"compressed:" + value,
        )
        transport([("lumavest_app_server_up", 1.0, {}, False)])
        request = requests[0]
        self.assertEqual(request.get_header("Content-type"), "application/x-protobuf")
        self.assertEqual(request.get_header("Content-encoding"), "snappy")
        self.assertEqual(request.data[:11], b"compressed:")

    def test_alertmanager_notifier_deduplicates_and_resolves(self):
        sent = []
        notifier = AlertmanagerNotifier(
            sent.append,
            service_name="test-agent",
            clock=lambda: datetime(2026, 1, 1, tzinfo=timezone.utc),
        )
        violated = {
            "slo": {
                "global": {"violations": ["latency"]},
                "tenants": {"tenant-hash": {"route": "ops", "violations": ["availability"]}},
            },
        }
        notifier.export(violated)
        notifier.export(violated)
        self.assertEqual(len(sent), 1)
        self.assertEqual(len(sent[0]), 2)
        notifier.export({"slo": {"global": {"violations": []}, "tenants": {}}})
        self.assertEqual(len(sent), 2)
        self.assertTrue(all("endsAt" in item for item in sent[1]))

    def test_alertmanager_transport_uses_v2_endpoint_and_json(self):
        requests = []

        def opener(request, **_kwargs):
            requests.append(request)
            return _Response()

        transport = AlertmanagerHTTPTransport("https://alerts.example", opener=opener)
        transport([{"labels": {"alertname": "test"}}])
        self.assertEqual(requests[0].full_url, "https://alerts.example/api/v2/alerts")
        self.assertEqual(json.loads(requests[0].data), [{"labels": {"alertname": "test"}}])

    def test_external_transports_round_trip_against_local_http_receiver(self):
        received = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802 - BaseHTTPRequestHandler API
                body = self.rfile.read(int(self.headers["Content-Length"]))
                received.append({
                    "path": self.path,
                    "authorization": self.headers.get("Authorization"),
                    "contentType": self.headers.get("Content-Type"),
                    "encoding": self.headers.get("Content-Encoding"),
                    "body": body,
                })
                self.send_response(204)
                self.end_headers()

            def log_message(self, *_args):
                return

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base = f"http://127.0.0.1:{server.server_port}"
            PrometheusRemoteWriteHTTPTransport(
                f"{base}/api/v1/write",
                bearer_token="metrics-secret",
                compressor=lambda payload: payload,
                max_attempts=1,
            )([("lumavest_app_server_up", 1.0, {}, False)])
            AlertmanagerHTTPTransport(
                f"{base}/alertmanager",
                bearer_token="alerts-secret",
                max_attempts=1,
            )([{"labels": {"alertname": "test"}}])
        finally:
            server.shutdown()
            thread.join(timeout=2)
            server.server_close()

        self.assertEqual(
            [item["path"] for item in received],
            ["/api/v1/write", "/alertmanager/api/v2/alerts"],
        )
        self.assertEqual(received[0]["authorization"], "Bearer metrics-secret")
        self.assertEqual(received[0]["encoding"], "snappy")
        self.assertIn(b"lumavest_app_server_up", received[0]["body"])
        self.assertEqual(received[1]["authorization"], "Bearer alerts-secret")
        self.assertEqual(json.loads(received[1]["body"]), [{"labels": {"alertname": "test"}}])

    def test_external_transport_does_not_retry_non_retryable_http_error(self):
        attempts = []

        def opener(_request, **_kwargs):
            attempts.append(1)
            raise HTTPError(
                "https://metrics.example/api/v1/write",
                400,
                "bad request",
                {},
                BytesIO(b"bad"),
            )

        with self.assertRaises(RuntimeError):
            PrometheusRemoteWriteHTTPTransport(
                "https://metrics.example/api/v1/write",
                opener=opener,
                compressor=lambda payload: payload,
                max_attempts=3,
                retry_backoff_sec=0,
            )([("lumavest_app_server_up", 1.0, {}, False)])
        self.assertEqual(len(attempts), 1)

    def test_remote_write_only_telemetry_configuration_is_valid(self):
        cfg = Config(
            telemetry=True,
            observability=ObservabilityConfig(
                remote_write_endpoint="https://metrics.example/api/v1/write",
            ),
        )
        self.assertIs(validate_runtime_config(cfg), cfg)

    def test_invalid_external_observability_url_is_rejected(self):
        cfg = Config(
            telemetry=True,
            observability=ObservabilityConfig(remote_write_endpoint="not-a-url"),
        )
        with self.assertRaises(ValueError):
            validate_runtime_config(cfg)

    def test_http_worm_archive_requires_endpoint(self):
        cfg = Config(
            telemetry=True,
            trace={"endpoint": "https://collector.example/v1/traces"},
            app_server=AppServerConfig(
                authorization_audit_retention_days=1,
                authorization_audit_archive_backend="http_worm",
            ),
        )
        with self.assertRaises(ValueError):
            validate_runtime_config(cfg)

    def test_http_worm_archive_endpoint_is_validated(self):
        cfg = Config(
            telemetry=True,
            trace={"endpoint": "https://collector.example/v1/traces"},
            app_server=AppServerConfig(
                authorization_audit_retention_days=1,
                authorization_audit_archive_backend="http_worm",
                authorization_audit_archive_endpoint="not-a-url",
            ),
        )
        with self.assertRaises(ValueError):
            validate_runtime_config(cfg)


if __name__ == "__main__":
    unittest.main()
