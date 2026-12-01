"""Prometheus exposition for non-sensitive LASP control-plane metrics."""

from __future__ import annotations

import math
import re
from numbers import Real
from typing import Any


_COUNTER_KEYS = {
    "connectErrors",
    "invalidMessages",
    "published",
    "publishErrors",
    "received",
    "receiveErrors",
    "queueDrops",
    "reconnects",
}


def _snake(value: str) -> str:
    value = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", str(value))
    value = re.sub(r"[^a-zA-Z0-9_]+", "_", value).strip("_").lower()
    return value or "value"


def _label(value: Any) -> str:
    return str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _number(value: Any) -> float | int | None:
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, Real):
        number = float(value)
        if math.isfinite(number):
            return value
    return None


def _emit(
    lines: list[str],
    name: str,
    value: Any,
    *,
    labels: dict[str, Any] | None = None,
    counter: bool = False,
) -> None:
    number = _number(value)
    if number is None:
        return
    metric_name = f"{name}_total" if counter else name
    label_text = ""
    if labels:
        label_text = "{" + ",".join(
            f'{key}="{_label(labels[key])}"' for key in sorted(labels)
        ) + "}"
    lines.extend(
        [
            f"# HELP {metric_name} LumaVest LASP metric.",
            f"# TYPE {metric_name} {'counter' if counter else 'gauge'}",
            f"{metric_name}{label_text} {number}",
        ]
    )


def render_prometheus(snapshot: dict[str, Any], *, namespace: str = "lumavest") -> str:
    """Render an AppServer metrics snapshot as Prometheus text format.

    The snapshot intentionally contains only counters and gauges.  Free-form
    payloads, task IDs, session IDs and Redis URLs are ignored to avoid
    creating high-cardinality or sensitive labels.
    """

    lines: list[str] = []
    _emit(lines, f"{namespace}_app_server_up", 1)
    broker = snapshot.get("eventBroker")
    if isinstance(broker, dict):
        backend = str(broker.get("backend") or "unknown")
        for key, value in broker.items():
            if key in {"backend", "metrics"}:
                continue
            _emit(
                lines,
                f"{namespace}_event_broker_{_snake(key)}",
                value,
                labels={"backend": backend},
                counter=key in _COUNTER_KEYS,
            )

    store = snapshot.get("store")
    if isinstance(store, dict):
        for key, value in store.items():
            if key == "taskStatusCounts" and isinstance(value, dict):
                for status, count in value.items():
                    _emit(
                        lines,
                        f"{namespace}_store_task_status",
                        count,
                        labels={"status": status},
                    )
                continue
            _emit(lines, f"{namespace}_store_{_snake(key)}", value)

    slo = snapshot.get("slo")
    if isinstance(slo, dict):
        targets = slo.get("targets") if isinstance(slo.get("targets"), dict) else {}
        global_summary = slo.get("global")
        if isinstance(global_summary, dict):
            _emit(lines, f"{namespace}_slo_availability_ratio", global_summary.get("availabilityRatio"))
            _emit(lines, f"{namespace}_slo_latency_p95_ms", global_summary.get("latencyP95Ms"))
            _emit(lines, f"{namespace}_slo_violation", global_summary.get("sloViolation"))
        _emit(lines, f"{namespace}_slo_target_availability_ratio", targets.get("availability"))
        _emit(lines, f"{namespace}_slo_target_latency_p95_ms", targets.get("latencyP95Ms"))
        tenants = slo.get("tenants")
        if isinstance(tenants, dict):
            for tenant, summary in tenants.items():
                if not isinstance(summary, dict):
                    continue
                labels = {"tenant": tenant, "route": summary.get("route", "default")}
                _emit(
                    lines,
                    f"{namespace}_slo_tenant_availability_ratio",
                    summary.get("availabilityRatio"),
                    labels=labels,
                )
                _emit(
                    lines,
                    f"{namespace}_slo_tenant_latency_p95_ms",
                    summary.get("latencyP95Ms"),
                    labels=labels,
                )
                _emit(
                    lines,
                    f"{namespace}_slo_tenant_violation",
                    summary.get("sloViolation"),
                    labels=labels,
                )
    return "\n".join(lines) + "\n"


__all__ = ["render_prometheus"]
