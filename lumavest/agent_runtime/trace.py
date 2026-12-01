"""轻量、脱敏的 Agent trace/span 记录器。"""
from __future__ import annotations
import hashlib, json, time, uuid
from copy import deepcopy
from dataclasses import dataclass, field
from contextlib import contextmanager
from threading import Event, RLock, Thread, current_thread
from typing import Any, Callable, Iterator, Protocol
from urllib.request import Request, urlopen
from .contracts import TRACE_SCHEMA_VERSION

def digest(value: Any) -> str:
    blob = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
    return "sha256:" + hashlib.sha256(blob.encode()).hexdigest()[:32]


def _merge_metadata(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Merge nested runtime metadata without discarding version envelopes."""
    merged = deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _merge_metadata(merged[key], value)
        else:
            merged[key] = deepcopy(value)
    return merged


def canonical_trace_metadata(raw: dict[str, Any] | None = None) -> dict[str, Any]:
    """Return the minimum version envelope attached to every trace span.

    Trace spans can be created by a worker that only knows a subset of the
    runtime metadata. Keeping the shape stable here makes database, OTLP and
    replay consumers independent of which process emitted the span.
    """
    data = dict(raw or {})
    environment = data.get("executionEnvironment") or {}
    if isinstance(environment, str):
        value = environment
        environment = {
            "id": value.rsplit("-", 1)[0] if "-" in value else value,
            "version": value.rsplit("-", 1)[-1] if "-" in value else "",
        }
    defaults = {
        "metadataVersion": "1",
        "model": {
            "providerId": str(data.get("providerId") or ""),
            "version": str(data.get("modelVersion") or ""),
        },
        "prompt": {
            "version": str(data.get("promptVersion") or "planner-v1"),
        },
        "tools": {"versions": dict(data.get("toolVersions") or {})},
        "skills": {"versions": dict(data.get("skillVersions") or {})},
        "executionEnvironment": {
            **dict(environment),
            "capabilities": list(environment.get("capabilities") or []),
        },
    }
    return _merge_metadata(defaults, data)

@dataclass
class TraceSpan:
    trace_id: str; span_id: str; parent_span_id: str | None; kind: str; name: str; started_at: float
    duration_ms: int = 0; status: str = "ok"; metadata: dict[str, Any] = field(default_factory=dict)
    input_digest: str | None = None; output_digest: str | None = None
    started_at_unix_ns: int = 0
    schema_version: str = TRACE_SCHEMA_VERSION


class TraceExporter(Protocol):
    def export(self, span: TraceSpan) -> None: ...


class OTLPHTTPTransport:
    """Dependency-free OTLP/HTTP JSON transport for a real collector."""

    def __init__(self, endpoint: str, *, headers: dict[str, str] | None = None,
                 bearer_token: str | None = None, timeout: float = 2.0,
                 max_attempts: int = 1, retry_backoff_sec: float = 0.05,
                 opener: Callable[..., Any] = urlopen) -> None:
        if not str(endpoint).strip():
            raise ValueError("OTLP endpoint is required")
        self.endpoint = str(endpoint)
        self.headers = {str(key): str(value) for key, value in (headers or {}).items()}
        if bearer_token:
            self.headers.setdefault("Authorization", f"Bearer {bearer_token}")
        self.timeout = float(timeout)
        self.max_attempts = max(1, int(max_attempts))
        self.retry_backoff_sec = max(0.0, float(retry_backoff_sec))
        self.opener = opener

    def __call__(self, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        request_headers = {"Content-Type": "application/json", **self.headers}
        request = Request(self.endpoint, data=body, headers=request_headers, method="POST")
        retryable_statuses = {408, 429, 500, 502, 503, 504}
        for attempt in range(1, self.max_attempts + 1):
            try:
                response = self.opener(request, timeout=self.timeout)
                try:
                    status = int(getattr(response, "status", 200) or 200)
                    if status < 400:
                        return
                    if status not in retryable_statuses or attempt >= self.max_attempts:
                        raise RuntimeError(f"OTLP collector returned HTTP {status}")
                finally:
                    close = getattr(response, "close", None)
                    if callable(close):
                        close()
            except RuntimeError:
                raise
            except Exception:
                if attempt >= self.max_attempts:
                    raise
            if self.retry_backoff_sec:
                time.sleep(self.retry_backoff_sec * (2 ** (attempt - 1)))


class OTLPBatchingTransport:
    """Buffer OTLP payloads and send one merged request per batch."""

    def __init__(self, transport: Callable[[dict[str, Any]], None], *,
                 max_batch_size: int = 20,
                 payload_key: str = "resourceSpans") -> None:
        self.transport = transport
        self.max_batch_size = max(1, int(max_batch_size))
        self.payload_key = str(payload_key)
        self._pending: list[dict[str, Any]] = []

    def __call__(self, payload: dict[str, Any]) -> None:
        self._pending.append(payload)
        if len(self._pending) >= self.max_batch_size:
            self.flush()

    def flush(self) -> None:
        if not self._pending:
            return
        merged: dict[str, Any] = {self.payload_key: []}
        for payload in self._pending:
            merged[self.payload_key].extend(payload.get(self.payload_key, []))
        self._pending.clear()
        self.transport(merged)


def _metrics_endpoint(trace_cfg: Any) -> str | None:
    configured = str(getattr(trace_cfg, "metrics_endpoint", None) or "").strip()
    if configured:
        return configured
    endpoint = str(getattr(trace_cfg, "endpoint", None) or "").strip()
    if endpoint.endswith("/v1/traces"):
        return endpoint[:-len("/v1/traces")] + "/v1/metrics"
    return None


def _secret_value(value: Any) -> str | None:
    return (
        value.get_secret_value() if hasattr(value, "get_secret_value")
        else str(value) if value is not None else None
    )


def build_trace_recorder(cfg: Any, *, trace_id: str,
                         sink: Callable[[TraceSpan], None] | None = None,
                         metadata: dict[str, Any] | None = None) -> "TraceRecorder":
    """Build the production recorder from config without making telemetry mandatory."""
    trace_cfg = getattr(cfg, "trace", None)
    exporter: TraceExporter | None = None
    if bool(getattr(cfg, "telemetry", False)) and trace_cfg is not None:
        endpoint = getattr(trace_cfg, "endpoint", None)
        if endpoint:
            token_value = _secret_value(getattr(trace_cfg, "bearer_token", None))
            http_transport = OTLPHTTPTransport(
                endpoint,
                headers=getattr(trace_cfg, "headers", None),
                bearer_token=token_value,
                timeout=float(getattr(trace_cfg, "timeout_sec", 2.0)),
                max_attempts=int(getattr(trace_cfg, "max_attempts", 1)),
                retry_backoff_sec=float(getattr(trace_cfg, "retry_backoff_sec", 0.05)),
            )
            exporter = OTLPTraceExporter(
                OTLPBatchingTransport(
                    http_transport,
                    max_batch_size=int(getattr(trace_cfg, "batch_size", 20)),
                ),
                service_name=str(getattr(trace_cfg, "service_name", "lumavest-agent")),
            )
    return TraceRecorder(trace_id=trace_id, sink=sink, exporter=exporter,
                         metadata=metadata)


def _otlp_attributes(values: dict[str, Any]) -> list[dict[str, Any]]:
    attributes = []
    for key, value in values.items():
        if isinstance(value, bool):
            attributes.append({"key": str(key), "value": {"boolValue": value}})
        elif isinstance(value, int):
            attributes.append({"key": str(key), "value": {"intValue": value}})
        elif isinstance(value, float):
            attributes.append({"key": str(key), "value": {"doubleValue": value}})
        else:
            attributes.append({"key": str(key), "value": {
                "stringValue": value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str),
            }})
    return attributes


def _otel_id(value: str, length: int) -> str:
    raw = str(value or "").replace("-", "")
    if len(raw) >= length and all(char in "0123456789abcdefABCDEF" for char in raw):
        return raw[:length].lower()
    return hashlib.sha256(str(value).encode("utf-8")).hexdigest()[:length]


class OTLPTraceExporter:
    """Small OTLP/HTTP JSON compatible exporter with an injectable transport.

    The transport owns networking, authentication and batching. Keeping that
    boundary outside the runtime makes local runs dependency-free and lets a
    deployment replace it with the OpenTelemetry SDK or an OTLP collector.
    """

    def __init__(self, transport: Callable[[dict[str, Any]], None], *,
                 service_name: str = "lumavest-agent",
                 resource: dict[str, Any] | None = None) -> None:
        self.transport = transport
        self.service_name = service_name
        self.resource = dict(resource or {})

    def export(self, span: TraceSpan) -> None:
        attributes = dict(span.metadata)
        if span.input_digest:
            attributes["agent.input_digest"] = span.input_digest
        if span.output_digest:
            attributes["agent.output_digest"] = span.output_digest
        payload = {
            "resourceSpans": [{
                "resource": {"attributes": _otlp_attributes({
                    "service.name": self.service_name, **self.resource,
                })},
                "scopeSpans": [{"scope": {"name": "lumavest.agent_runtime", "version": "1"},
                                 "spans": [{
                                     "traceId": _otel_id(span.trace_id, 32),
                                     "spanId": _otel_id(span.span_id, 16),
                                     "parentSpanId": _otel_id(span.parent_span_id, 16) if span.parent_span_id else "",
                                     "name": span.name,
                                     "kind": "INTERNAL",
                                     "startTimeUnixNano": span.started_at_unix_ns,
                                     "endTimeUnixNano": span.started_at_unix_ns + span.duration_ms * 1_000_000,
                                     "attributes": _otlp_attributes(attributes),
                                     "status": {"code": "OK" if span.status not in {"error", "failed"} else "ERROR"},
                                 }]}],
            }]}
        self.transport(payload)

    def flush(self) -> None:
        flush = getattr(self.transport, "flush", None)
        if callable(flush):
            flush()


_METRIC_COUNTER_KEYS = {
    "connectErrors", "invalidMessages", "published", "publishErrors",
    "received", "receiveErrors", "queueDrops", "reconnects",
}


def _metric_points(snapshot: dict[str, Any]) -> list[tuple[str, float, dict[str, str], bool]]:
    """Flatten the bounded LASP metrics snapshot into OTLP metric points."""

    points: list[tuple[str, float, dict[str, str], bool]] = [
        ("lumavest_app_server_up", 1.0, {}, False),
    ]
    broker = snapshot.get("eventBroker")
    if isinstance(broker, dict):
        backend = str(broker.get("backend") or "unknown")
        for key, value in broker.items():
            if key in {"backend", "metrics"} or isinstance(value, (dict, list)):
                continue
            if isinstance(value, bool):
                number = float(int(value))
            elif isinstance(value, (int, float)):
                number = float(value)
            else:
                continue
            points.append((
                "lumavest_event_broker_" + _metric_name(key), number,
                {"backend": backend}, key in _METRIC_COUNTER_KEYS,
            ))
    store = snapshot.get("store")
    if isinstance(store, dict):
        for key, value in store.items():
            if key == "taskStatusCounts" and isinstance(value, dict):
                for status, count in value.items():
                    if isinstance(count, (int, float)) and not isinstance(count, bool):
                        points.append((
                            "lumavest_store_task_status", float(count),
                            {"status": str(status)}, False,
                        ))
                continue
            if isinstance(value, bool):
                number = float(int(value))
            elif isinstance(value, (int, float)):
                number = float(value)
            else:
                continue
            points.append(("lumavest_store_" + _metric_name(key), number, {}, False))
    slo = snapshot.get("slo")
    if isinstance(slo, dict):
        targets = slo.get("targets") if isinstance(slo.get("targets"), dict) else {}
        global_summary = slo.get("global")
        if isinstance(global_summary, dict):
            for key, metric_name in (
                ("availabilityRatio", "lumavest_slo_availability_ratio"),
                ("latencyP95Ms", "lumavest_slo_latency_p95_ms"),
                ("sloViolation", "lumavest_slo_violation"),
            ):
                value = global_summary.get(key)
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    points.append((metric_name, float(value), {}, False))
        for key, metric_name in (
            ("availability", "lumavest_slo_target_availability_ratio"),
            ("latencyP95Ms", "lumavest_slo_target_latency_p95_ms"),
        ):
            value = targets.get(key)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                points.append((metric_name, float(value), {}, False))
        tenants = slo.get("tenants")
        if isinstance(tenants, dict):
            for tenant, summary in tenants.items():
                if not isinstance(summary, dict):
                    continue
                labels = {"tenant": str(tenant), "route": str(summary.get("route") or "default")}
                for key, metric_name in (
                    ("availabilityRatio", "lumavest_slo_tenant_availability_ratio"),
                    ("latencyP95Ms", "lumavest_slo_tenant_latency_p95_ms"),
                    ("sloViolation", "lumavest_slo_tenant_violation"),
                ):
                    value = summary.get(key)
                    if isinstance(value, (int, float)) and not isinstance(value, bool):
                        points.append((metric_name, float(value), labels, False))
    return points


def _metric_name(value: str) -> str:
    import re
    return re.sub(r"[^a-zA-Z0-9_]+", "_", re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", str(value))).strip("_").lower()


class OTLPMetricsExporter:
    """Export bounded App Server metric snapshots using the existing OTLP path."""

    def __init__(self, transport: Callable[[dict[str, Any]], None], *,
                 service_name: str = "lumavest-agent",
                 resource: dict[str, Any] | None = None,
                 scope_name: str = "lumavest.app_server") -> None:
        self.transport = transport
        self.service_name = service_name
        self.resource = dict(resource or {})
        self.scope_name = scope_name

    def export(self, snapshot: dict[str, Any]) -> None:
        now = str(time.time_ns())
        metrics = []
        for name, value, labels, counter in _metric_points(snapshot):
            data_point: dict[str, Any] = {
                "attributes": _otlp_attributes(labels),
                "timeUnixNano": now,
                "asDouble": value,
            }
            if counter:
                metrics.append({
                    "name": name,
                    "description": "LumaVest LASP metric.",
                    "unit": "1",
                    "sum": {
                        "dataPoints": [data_point],
                        "aggregationTemporality": 2,
                        "isMonotonic": True,
                    },
                })
            else:
                metrics.append({
                    "name": name,
                    "description": "LumaVest LASP metric.",
                    "unit": "1",
                    "gauge": {"dataPoints": [data_point]},
                })
        self.transport({
            "resourceMetrics": [{
                "resource": {"attributes": _otlp_attributes({
                    "service.name": self.service_name, **self.resource,
                })},
                "scopeMetrics": [{
                    "scope": {"name": self.scope_name, "version": "1"},
                    "metrics": metrics,
                }],
            }],
        })

    def flush(self) -> None:
        flush = getattr(self.transport, "flush", None)
        if callable(flush):
            flush()


class PeriodicOTLPMetricsExporter(OTLPMetricsExporter):
    """Keep the latest snapshot and push it periodically without scrape traffic."""

    def __init__(self, transport: Callable[[dict[str, Any]], None], *,
                 interval_sec: float = 15.0,
                 service_name: str = "lumavest-agent",
                 resource: dict[str, Any] | None = None,
                 scope_name: str = "lumavest.app_server") -> None:
        super().__init__(
            transport,
            service_name=service_name,
            resource=resource,
            scope_name=scope_name,
        )
        if float(interval_sec) < 1.0:
            raise ValueError("metrics interval must be at least one second")
        self.interval_sec = float(interval_sec)
        self._snapshot: dict[str, Any] | None = None
        self._lock = RLock()
        self._stop = Event()
        self._thread: Thread | None = None

    def export(self, snapshot: dict[str, Any]) -> None:
        with self._lock:
            self._snapshot = deepcopy(snapshot)
            if self._thread is None or not self._thread.is_alive():
                self._stop.clear()
                self._thread = Thread(
                    target=self._run,
                    name="lumavest-otlp-metrics",
                    daemon=True,
                )
                self._thread.start()

    def flush(self) -> None:
        with self._lock:
            snapshot = deepcopy(self._snapshot)
        if snapshot is None:
            return
        super().export(snapshot)
        super().flush()

    def close(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread is not current_thread():
            thread.join(timeout=min(self.interval_sec, 2.0))
        self.flush()

    def _run(self) -> None:
        while not self._stop.wait(self.interval_sec):
            try:
                self.flush()
            except Exception:  # noqa: BLE001 - periodic telemetry is fail-open
                continue


def build_metrics_exporter(cfg: Any) -> OTLPMetricsExporter | None:
    """Build the opt-in metrics/alert exporter fanout."""
    from .observability import build_observability_exporter

    return build_observability_exporter(cfg)

class TraceRecorder:
    def __init__(self, *, trace_id: str = "trace-local", sink: Callable[[TraceSpan], None] | None = None,
                 exporter: TraceExporter | None = None,
                 metadata: dict[str, Any] | None = None) -> None:
        self.trace_id, self.sink, self.exporter, self.spans, self._counter = trace_id, sink, exporter, [], 0
        self.metadata = canonical_trace_metadata(metadata)
        self.root_span_id: str | None = None
        self.current_span_id: str | None = None

    def start(self, kind: str, name: str, *, parent_span_id: str | None = None, input_value: Any = None, metadata: dict[str, Any] | None = None) -> TraceSpan:
        self._counter += 1
        # A recorder is recreated when a run resumes in another worker. IDs
        # therefore cannot depend on the recorder-local counter alone.
        span_id = f"span-{uuid.uuid4().hex}"
        if kind == "run" and parent_span_id is None and self.root_span_id is None:
            self.root_span_id = span_id
        span_metadata = _merge_metadata(self.metadata, metadata or {})
        return TraceSpan(self.trace_id, span_id, parent_span_id, kind, name, time.monotonic(),
                         metadata=span_metadata, input_digest=digest(input_value) if input_value is not None else None,
                         started_at_unix_ns=time.time_ns())

    def begin_run(self, name: str = "agent.run", *, parent_span_id: str | None = None,
                  input_value: Any = None, metadata: dict[str, Any] | None = None) -> TraceSpan:
        """Create and register the single root run span for a trace."""
        if self.root_span_id is not None:
            raise ValueError("trace already has a root run span")
        span = self.start("run", name, parent_span_id=parent_span_id,
                          input_value=input_value, metadata=metadata)
        self.root_span_id = span.span_id
        self.current_span_id = span.span_id
        return span

    @contextmanager
    def span(self, kind: str, name: str, *, parent_span_id: str | None = None,
             input_value: Any = None, metadata: dict[str, Any] | None = None) -> Iterator[TraceSpan]:
        """Record a nested span while preserving the caller's active parent."""
        parent = parent_span_id if parent_span_id is not None else self.current_span_id
        span = self.start(kind, name, parent_span_id=parent,
                          input_value=input_value, metadata=metadata)
        previous = self.current_span_id
        self.current_span_id = span.span_id
        try:
            yield span
        except Exception as error:
            self.finish(span, output_value={"errorType": type(error).__name__}, status="error")
            raise
        else:
            self.finish(span)
        finally:
            self.current_span_id = previous
    def finish(self, span: TraceSpan, *, output_value: Any = None, status: str = "ok") -> TraceSpan:
        span.duration_ms = int((time.monotonic() - span.started_at) * 1000); span.status = status
        if output_value is not None: span.output_digest = digest(output_value)
        self.spans.append(span)
        if self.sink:
            try:
                self.sink(span)
            except Exception:  # noqa: BLE001 - observability failure must not fail the Agent run
                pass
        if self.exporter:
            try:
                self.exporter.export(span)
            except Exception:  # noqa: BLE001 - observability failure must not fail the Agent run
                pass
        return span

    def flush(self) -> None:
        """Flush buffered exporters without making observability mandatory."""
        if self.exporter:
            try:
                flush = getattr(self.exporter, "flush", None)
                if callable(flush):
                    flush()
            except Exception:  # noqa: BLE001 - observability must remain fail-open
                pass
