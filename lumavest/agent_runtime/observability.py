"""Optional external metrics and alert delivery for the LASP App Server.

The App Server remains the source of truth. These exporters are deliberately
fail-open and only receive bounded, already-redacted metric snapshots.
"""

from __future__ import annotations

from datetime import UTC, datetime
import json
import logging
import struct
import time
from threading import RLock
from typing import Any, Callable, Iterable
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from .trace import (
    OTLPBatchingTransport,
    OTLPHTTPTransport,
    OTLPMetricsExporter,
    PeriodicOTLPMetricsExporter,
    _metric_points,
    _secret_value,
)


logger = logging.getLogger(__name__)
_RETRYABLE_STATUSES = {408, 429, 500, 502, 503, 504}


def _varint(value: int) -> bytes:
    value = int(value)
    if value < 0:
        raise ValueError("remote-write varint cannot be negative")
    output = bytearray()
    while value > 0x7F:
        output.append((value & 0x7F) | 0x80)
        value >>= 7
    output.append(value)
    return bytes(output)


def _protobuf_bytes(field_number: int, payload: bytes) -> bytes:
    return bytes([(field_number << 3) | 2]) + _varint(len(payload)) + payload


def _protobuf_string(field_number: int, value: str) -> bytes:
    return _protobuf_bytes(field_number, str(value).encode("utf-8"))


def _protobuf_fixed64(field_number: int, payload: bytes) -> bytes:
    if len(payload) != 8:
        raise ValueError("protobuf fixed64 payload must be 8 bytes")
    return bytes([(field_number << 3) | 1]) + payload


def encode_remote_write(
    points: Iterable[tuple[str, float, dict[str, str], bool]],
    *,
    timestamp_ms: int | None = None,
) -> bytes:
    """Encode metric points into the Prometheus remote-write protobuf body."""

    timestamp = int(timestamp_ms if timestamp_ms is not None else time.time() * 1000)
    request = bytearray()
    for name, value, labels, _counter in points:
        # Prometheus counters use the _total wire name, matching the text
        # exposition renderer and avoiding duplicate logical series.
        metric_name = f"{name}_total" if _counter and not str(name).endswith("_total") else str(name)
        all_labels = {"__name__": metric_name, **{str(k): str(v) for k, v in labels.items()}}
        label_messages = bytearray()
        for label_name, label_value in sorted(all_labels.items()):
            label_messages.extend(_protobuf_bytes(
                1,
                _protobuf_string(1, label_name) + _protobuf_string(2, label_value),
            ))
        sample = _protobuf_fixed64(1, struct.pack("<d", float(value))) + bytes([0x10]) + _varint(timestamp)
        series = _protobuf_bytes(1, bytes(label_messages)) + _protobuf_bytes(2, sample)
        request.extend(_protobuf_bytes(1, series))
    return bytes(request)


def _post_with_retry(
    request: Request,
    *,
    timeout: float,
    max_attempts: int,
    retry_backoff_sec: float,
    opener: Callable[..., Any],
    system_name: str,
) -> None:
    for attempt in range(1, max(1, int(max_attempts)) + 1):
        try:
            response = opener(request, timeout=float(timeout))
            try:
                status = int(getattr(response, "status", 200) or 200)
                if status < 400:
                    return
                if status not in _RETRYABLE_STATUSES or attempt >= max_attempts:
                    raise RuntimeError(f"{system_name} returned HTTP {status}")
            finally:
                close = getattr(response, "close", None)
                if callable(close):
                    close()
        except RuntimeError:
            raise
        except HTTPError as exc:
            if exc.code not in _RETRYABLE_STATUSES or attempt >= max_attempts:
                raise RuntimeError(f"{system_name} returned HTTP {exc.code}") from exc
        except Exception:
            if attempt >= max_attempts:
                raise
        if retry_backoff_sec:
            time.sleep(float(retry_backoff_sec) * (2 ** (attempt - 1)))


class PrometheusRemoteWriteHTTPTransport:
    """POST Snappy-compressed Prometheus remote-write protobuf payloads."""

    def __init__(
        self,
        endpoint: str,
        *,
        headers: dict[str, str] | None = None,
        bearer_token: str | None = None,
        timeout: float = 5.0,
        max_attempts: int = 2,
        retry_backoff_sec: float = 0.2,
        opener: Callable[..., Any] = urlopen,
        compressor: Callable[[bytes], bytes] | None = None,
        encoder: Callable[..., bytes] = encode_remote_write,
    ) -> None:
        if not str(endpoint).strip():
            raise ValueError("Prometheus remote-write endpoint is required")
        self.endpoint = str(endpoint)
        self.headers = {str(key): str(value) for key, value in (headers or {}).items()}
        if bearer_token:
            self.headers.setdefault("Authorization", f"Bearer {bearer_token}")
        self.timeout = float(timeout)
        self.max_attempts = max(1, int(max_attempts))
        self.retry_backoff_sec = max(0.0, float(retry_backoff_sec))
        self.opener = opener
        self.compressor = compressor
        self.encoder = encoder

    def __call__(self, points: Iterable[tuple[str, float, dict[str, str], bool]]) -> None:
        body = self.encoder(points)
        compressor = self.compressor
        if compressor is None:
            try:
                import snappy  # type: ignore[import-not-found]
            except ImportError as exc:
                raise RuntimeError(
                    "Prometheus remote-write requires the app-server-observability extra"
                ) from exc
            compressor = snappy.compress
        request = Request(
            self.endpoint,
            data=compressor(body),
            headers={
                "Content-Type": "application/x-protobuf",
                "Content-Encoding": "snappy",
                "X-Prometheus-Remote-Write-Version": "0.1.0",
                **self.headers,
            },
            method="POST",
        )
        _post_with_retry(
            request,
            timeout=self.timeout,
            max_attempts=self.max_attempts,
            retry_backoff_sec=self.retry_backoff_sec,
            opener=self.opener,
            system_name="Prometheus remote-write",
        )


class PrometheusRemoteWriteExporter:
    def __init__(self, transport: Callable[[Iterable[tuple[str, float, dict[str, str], bool]]], None]) -> None:
        self.transport = transport

    def export(self, snapshot: dict[str, Any]) -> None:
        self.transport(_metric_points(snapshot))

    def flush(self) -> None:
        flush = getattr(self.transport, "flush", None)
        if callable(flush):
            flush()


class AlertmanagerHTTPTransport:
    """HTTP v2 alert transport with bearer/header auth and bounded retries."""

    def __init__(
        self,
        endpoint: str,
        *,
        headers: dict[str, str] | None = None,
        bearer_token: str | None = None,
        timeout: float = 5.0,
        max_attempts: int = 2,
        retry_backoff_sec: float = 0.2,
        opener: Callable[..., Any] = urlopen,
    ) -> None:
        if not str(endpoint).strip():
            raise ValueError("Alertmanager endpoint is required")
        endpoint = str(endpoint).rstrip("/")
        self.endpoint = endpoint if endpoint.endswith("/api/v2/alerts") else endpoint + "/api/v2/alerts"
        self.headers = {str(key): str(value) for key, value in (headers or {}).items()}
        if bearer_token:
            self.headers.setdefault("Authorization", f"Bearer {bearer_token}")
        self.timeout = float(timeout)
        self.max_attempts = max(1, int(max_attempts))
        self.retry_backoff_sec = max(0.0, float(retry_backoff_sec))
        self.opener = opener

    def __call__(self, alerts: list[dict[str, Any]]) -> None:
        body = json.dumps(alerts, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        request = Request(
            self.endpoint,
            data=body,
            headers={"Content-Type": "application/json", **self.headers},
            method="POST",
        )
        _post_with_retry(
            request,
            timeout=self.timeout,
            max_attempts=self.max_attempts,
            retry_backoff_sec=self.retry_backoff_sec,
            opener=self.opener,
            system_name="Alertmanager",
        )


class AlertmanagerNotifier:
    """Emit only firing/resolved transitions, avoiding scrape-driven duplicates."""

    def __init__(
        self,
        transport: Callable[[list[dict[str, Any]]], None],
        *,
        service_name: str = "lumavest-agent",
        default_route: str = "default",
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.transport = transport
        self.service_name = str(service_name)
        self.default_route = str(default_route or "default")
        self.clock = clock or (lambda: datetime.now(UTC))
        self._active: set[tuple[str, str, str]] = set()
        self._lock = RLock()

    def export(self, snapshot: dict[str, Any]) -> None:
        current = self._active_keys(snapshot)
        with self._lock:
            previous = set(self._active)
        changed = current ^ previous
        if not changed:
            return
        now = self.clock().isoformat().replace("+00:00", "Z")
        alerts = [
            self._alert_payload(key, status="firing" if key in current else "resolved", now=now)
            for key in sorted(changed)
        ]
        self.transport(alerts)
        with self._lock:
            self._active = current

    def flush(self) -> None:
        return None

    def _active_keys(self, snapshot: dict[str, Any]) -> set[tuple[str, str, str]]:
        keys: set[tuple[str, str, str]] = set()
        slo = snapshot.get("slo")
        if not isinstance(slo, dict):
            return keys
        global_summary = slo.get("global")
        if isinstance(global_summary, dict):
            for violation in global_summary.get("violations", ()) or ():
                keys.add(("global", self.default_route, str(violation)))
        tenants = slo.get("tenants")
        if isinstance(tenants, dict):
            for tenant, summary in tenants.items():
                if not isinstance(summary, dict):
                    continue
                route = str(summary.get("route") or self.default_route)
                for violation in summary.get("violations", ()) or ():
                    keys.add((str(tenant), route, str(violation)))
        return keys

    def _alert_payload(
        self,
        key: tuple[str, str, str],
        *,
        status: str,
        now: str,
    ) -> dict[str, Any]:
        tenant, route, violation = key
        payload: dict[str, Any] = {
            "labels": {
                "alertname": "LumaVestSLOViolation",
                "service": self.service_name,
                "tenant": tenant,
                "route": route,
                "violation": violation,
            },
            "annotations": {
                "summary": f"LumaVest SLO {violation} violation",
                "description": f"LumaVest App Server reported a {violation} SLO violation for route {route}.",
            },
            "generatorURL": "lumavest://lasp/slo",
        }
        if status == "resolved":
            payload["endsAt"] = now
        return payload


class ObservabilityFanout:
    """Run multiple external observers without coupling them to command flow."""

    def __init__(self, exporters: Iterable[Any]) -> None:
        self.exporters = tuple(exporter for exporter in exporters if exporter is not None)

    def export(self, snapshot: dict[str, Any]) -> None:
        for exporter in self.exporters:
            try:
                exporter.export(snapshot)
            except Exception as exc:  # noqa: BLE001 - observability is fail-open
                logger.warning("LASP observability export failed (%s): %s", type(exporter).__name__, exc)

    def flush(self) -> None:
        for exporter in self.exporters:
            try:
                flush = getattr(exporter, "flush", None)
                if callable(flush):
                    flush()
            except Exception as exc:  # noqa: BLE001 - observability is fail-open
                logger.warning("LASP observability flush failed (%s): %s", type(exporter).__name__, exc)

    def close(self) -> None:
        for exporter in self.exporters:
            try:
                close = getattr(exporter, "close", None)
                if callable(close):
                    close()
                else:
                    flush = getattr(exporter, "flush", None)
                    if callable(flush):
                        flush()
            except Exception as exc:  # noqa: BLE001 - observability is fail-open
                logger.warning("LASP observability close failed (%s): %s", type(exporter).__name__, exc)


def build_observability_exporter(cfg: Any) -> Any | None:
    """Build configured OTLP, remote-write and Alertmanager exporters."""

    if not bool(getattr(cfg, "telemetry", False)):
        return None
    trace_cfg = getattr(cfg, "trace", None)
    observability_cfg = getattr(cfg, "observability", None)
    exporters: list[Any] = []
    if trace_cfg is not None:
        endpoint = str(getattr(trace_cfg, "metrics_endpoint", None) or "").strip()
        if not endpoint:
            trace_endpoint = str(getattr(trace_cfg, "endpoint", None) or "").strip()
            if trace_endpoint.endswith("/v1/traces"):
                endpoint = trace_endpoint[:-len("/v1/traces")] + "/v1/metrics"
        if endpoint:
            transport = OTLPHTTPTransport(
                endpoint,
                headers=getattr(trace_cfg, "headers", None),
                bearer_token=_secret_value(getattr(trace_cfg, "bearer_token", None)),
                timeout=float(getattr(trace_cfg, "timeout_sec", 2.0)),
                max_attempts=int(getattr(trace_cfg, "max_attempts", 1)),
                retry_backoff_sec=float(getattr(trace_cfg, "retry_backoff_sec", 0.05)),
            )
            exporters.append(PeriodicOTLPMetricsExporter(
                OTLPBatchingTransport(
                    transport,
                    max_batch_size=int(getattr(trace_cfg, "batch_size", 20)),
                    payload_key="resourceMetrics",
                ),
                interval_sec=float(getattr(trace_cfg, "metrics_interval_sec", 15.0)),
                service_name=str(getattr(trace_cfg, "service_name", "lumavest-agent")),
            ))
    if observability_cfg is not None:
        remote_endpoint = str(getattr(observability_cfg, "remote_write_endpoint", None) or "").strip()
        if remote_endpoint:
            exporters.append(PrometheusRemoteWriteExporter(PrometheusRemoteWriteHTTPTransport(
                remote_endpoint,
                headers=getattr(observability_cfg, "remote_write_headers", None),
                bearer_token=_secret_value(getattr(observability_cfg, "remote_write_bearer_token", None)),
                timeout=float(getattr(observability_cfg, "remote_write_timeout_sec", 5.0)),
                max_attempts=int(getattr(observability_cfg, "remote_write_max_attempts", 2)),
                retry_backoff_sec=float(getattr(observability_cfg, "remote_write_retry_backoff_sec", 0.2)),
            )))
        alertmanager_endpoint = str(getattr(observability_cfg, "alertmanager_endpoint", None) or "").strip()
        if alertmanager_endpoint:
            exporters.append(AlertmanagerNotifier(
                AlertmanagerHTTPTransport(
                    alertmanager_endpoint,
                    headers=getattr(observability_cfg, "alertmanager_headers", None),
                    bearer_token=_secret_value(getattr(observability_cfg, "alertmanager_bearer_token", None)),
                    timeout=float(getattr(observability_cfg, "alertmanager_timeout_sec", 5.0)),
                    max_attempts=int(getattr(observability_cfg, "alertmanager_max_attempts", 2)),
                    retry_backoff_sec=float(getattr(observability_cfg, "alertmanager_retry_backoff_sec", 0.2)),
                ),
                service_name=str(getattr(observability_cfg, "service_name", "lumavest-agent")),
                default_route=str(getattr(getattr(cfg, "app_server", None), "slo_default_alert_route", "default")),
            ))
    if not exporters:
        return None
    return exporters[0] if len(exporters) == 1 else ObservabilityFanout(exporters)


__all__ = [
    "AlertmanagerHTTPTransport",
    "AlertmanagerNotifier",
    "ObservabilityFanout",
    "PrometheusRemoteWriteExporter",
    "PrometheusRemoteWriteHTTPTransport",
    "build_observability_exporter",
    "encode_remote_write",
]
