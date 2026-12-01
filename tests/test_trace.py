import unittest
from lumavest.agent_runtime import (OTLPBatchingTransport, OTLPHTTPTransport,
                                    OTLPTraceExporter, OTLPMetricsExporter,
                                    PeriodicOTLPMetricsExporter, TraceRecorder,
                                    build_metrics_exporter,
                                    build_trace_recorder)
from lumavest.config import Config, validate_runtime_config

class TraceTests(unittest.TestCase):
    def test_otlp_http_transport_posts_json_with_auth_and_timeout(self):
        captured = {}

        class Response:
            status = 200
            def close(self):
                captured["closed"] = True

        def opener(request, timeout):
            captured.update({"url": request.full_url, "headers": dict(request.headers),
                              "body": request.data, "timeout": timeout})
            return Response()

        transport = OTLPHTTPTransport(
            "http://collector.local/v1/traces", bearer_token="secret", timeout=1.5,
            opener=opener,
        )
        transport({"resourceSpans": []})
        self.assertEqual(captured["url"], "http://collector.local/v1/traces")
        self.assertEqual(captured["headers"]["Authorization"], "Bearer secret")
        self.assertEqual(captured["timeout"], 1.5)
        self.assertIn(b"resourceSpans", captured["body"])
        self.assertTrue(captured["closed"])

    def test_otlp_http_transport_surfaces_collector_error(self):
        class Response:
            status = 503
            def close(self):
                pass

        with self.assertRaises(RuntimeError):
            OTLPHTTPTransport("http://collector.local", opener=lambda *_args, **_kwargs: Response())({})

    def test_otlp_http_transport_retries_transient_collector_error(self):
        calls = []

        class Response:
            def __init__(self, status): self.status = status
            def close(self): pass

        def opener(*_args, **_kwargs):
            calls.append(True)
            return Response(503 if len(calls) == 1 else 200)

        OTLPHTTPTransport("http://collector.local", max_attempts=2,
                          retry_backoff_sec=0, opener=opener)({})
        self.assertEqual(len(calls), 2)

    def test_otlp_batching_transport_flushes_merged_resource_spans(self):
        sent = []
        transport = OTLPBatchingTransport(sent.append, max_batch_size=2)
        transport({"resourceSpans": [{"id": 1}]})
        self.assertEqual(sent, [])
        transport({"resourceSpans": [{"id": 2}]})
        self.assertEqual(sent, [{"resourceSpans": [{"id": 1}, {"id": 2}]}])
        transport({"resourceSpans": [{"id": 3}]})
        transport.flush()
        self.assertEqual(len(sent), 2)

    def test_otlp_batching_transport_merges_metrics_payloads(self):
        sent = []
        transport = OTLPBatchingTransport(
            sent.append, max_batch_size=2, payload_key="resourceMetrics",
        )
        transport({"resourceMetrics": [{"id": 1}]})
        transport({"resourceMetrics": [{"id": 2}]})
        self.assertEqual(sent, [{"resourceMetrics": [{"id": 1}, {"id": 2}]}])

    def test_trace_records_parent_duration_and_digests(self):
        saved = []; recorder = TraceRecorder(sink=saved.append)
        parent = recorder.start("planner", "decide", input_value={"token": "secret"})
        child = recorder.start("tool", "market.quote", parent_span_id=parent.span_id, metadata={"toolVersion": "1"})
        recorder.finish(child, output_value={"price": 1}); recorder.finish(parent, output_value={"name": "market.quote"})
        self.assertEqual(saved[0].parent_span_id, parent.span_id)
        self.assertGreaterEqual(saved[0].duration_ms, 0)
        self.assertTrue(saved[1].input_digest.startswith("sha256:")); self.assertNotIn("secret", str(saved[1]))

    def test_otlp_exporter_maps_parent_and_metadata(self):
        payloads = []
        recorder = TraceRecorder(trace_id="trace-1", exporter=OTLPTraceExporter(
            payloads.append, service_name="test-agent",
        ))
        parent = recorder.start("run", "agent.run", metadata={"model": {"version": "m1"}})
        child = recorder.start("tool", "quote", parent_span_id=parent.span_id)
        recorder.finish(child, status="error")
        exported = payloads[0]["resourceSpans"][0]
        span = exported["scopeSpans"][0]["spans"][0]
        self.assertEqual(len(span["traceId"]), 32)
        self.assertEqual(len(span["parentSpanId"]), 16)
        self.assertEqual(span["status"]["code"], "ERROR")

    def test_production_trace_factory_is_opt_in_and_reads_config(self):
        disabled = build_trace_recorder(Config(), trace_id="local")
        self.assertIsNone(disabled.exporter)

        cfg = Config(telemetry=True)
        cfg.trace.endpoint = "http://collector.local/v1/traces"
        cfg.trace.service_name = "test-agent"
        cfg.trace.bearer_token = "secret"
        recorder = build_trace_recorder(cfg, trace_id="production")
        self.assertIsInstance(recorder.exporter, OTLPTraceExporter)
        batching = recorder.exporter.transport
        self.assertIsInstance(batching, OTLPBatchingTransport)
        transport = batching.transport
        self.assertIsInstance(transport, OTLPHTTPTransport)
        self.assertEqual(transport.endpoint, cfg.trace.endpoint)
        self.assertEqual(transport.headers["Authorization"], "Bearer secret")
        self.assertEqual(transport.max_attempts, 1)
        self.assertEqual(batching.max_batch_size, 20)
        self.assertEqual(recorder.exporter.service_name, "test-agent")

    def test_otlp_metrics_exporter_maps_lasp_snapshot(self):
        payloads = []
        exporter = OTLPMetricsExporter(payloads.append, service_name="test-agent")
        exporter.export({
            "eventBroker": {"backend": "memory", "published": 3, "queueDrops": 1},
            "store": {"taskStatusCounts": {"running": 2}},
        })
        payload = payloads[0]
        self.assertIn("resourceMetrics", payload)
        metrics = payload["resourceMetrics"][0]["scopeMetrics"][0]["metrics"]
        names = {metric["name"] for metric in metrics}
        self.assertIn("lumavest_event_broker_published", names)
        self.assertIn("lumavest_store_task_status", names)
        published = next(item for item in metrics if item["name"].endswith("published"))
        self.assertTrue(published["sum"]["isMonotonic"])

    def test_production_metrics_factory_derives_endpoint_and_reuses_auth(self):
        cfg = Config(telemetry=True)
        cfg.trace.endpoint = "https://collector.example/v1/traces"
        cfg.trace.bearer_token = "secret"
        exporter = build_metrics_exporter(cfg)
        self.assertIsInstance(exporter, PeriodicOTLPMetricsExporter)
        batching = exporter.transport
        self.assertIsInstance(batching, OTLPBatchingTransport)
        self.assertEqual(batching.payload_key, "resourceMetrics")
        self.assertEqual(batching.transport.endpoint, "https://collector.example/v1/metrics")
        self.assertEqual(batching.transport.headers["Authorization"], "Bearer secret")

    def test_periodic_metrics_exporter_flushes_latest_snapshot_and_closes(self):
        payloads = []
        exporter = PeriodicOTLPMetricsExporter(
            payloads.append, interval_sec=3600, service_name="test-agent",
        )
        exporter.export({"eventBroker": {"backend": "memory", "published": 1}})
        exporter.flush()
        exporter.close()
        self.assertGreaterEqual(len(payloads), 1)
        self.assertIn("resourceMetrics", payloads[-1])

    def test_runtime_config_validates_enabled_collector_endpoint(self):
        with self.assertRaises(ValueError):
            validate_runtime_config(Config(telemetry=True))
        cfg = Config(telemetry=True)
        cfg.trace.endpoint = "https://collector.example/v1/traces"
        self.assertIs(validate_runtime_config(cfg), cfg)
        cfg.trace.metrics_endpoint = "not-a-url"
        with self.assertRaises(ValueError):
            validate_runtime_config(cfg)

if __name__ == "__main__": unittest.main()
