"""App Server SLO observation, tenant alert routing and authorization audit."""

from __future__ import annotations

from collections import defaultdict, deque
import base64
from dataclasses import dataclass, field
from hashlib import sha256
import json
from statistics import quantiles
from threading import RLock
from time import time
from typing import Any, Mapping


_AUDIT_HASH_FIELDS = (
    "auditId", "occurredAt", "tenantId", "principalId", "action",
    "decision", "reason", "sessionId", "taskId", "commandId",
)


def audit_record_hash(record: Mapping[str, Any], previous_hash: str = "") -> str:
    """Hash one sanitized audit record together with its chain predecessor."""
    payload = {
        "previousHash": str(previous_hash or ""),
        **{field: record.get(field) for field in _AUDIT_HASH_FIELDS},
    }
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256(canonical.encode("utf-8")).hexdigest()


def encode_audit_cursor(occurred_at: str, audit_id: str, sequence: int | None = None) -> str:
    value: dict[str, Any] = {"occurredAt": str(occurred_at), "auditId": str(audit_id)}
    if sequence is not None:
        value["sequence"] = int(sequence)
    payload = json.dumps(
        value,
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


def decode_audit_cursor(cursor: str) -> tuple[str, str, int | None]:
    try:
        padded = str(cursor).encode("ascii") + b"=" * (-len(str(cursor)) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
        occurred_at = str(payload["occurredAt"])
        audit_id = str(payload["auditId"])
        sequence = payload.get("sequence")
        sequence = int(sequence) if sequence is not None else None
    except (ValueError, KeyError, TypeError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("invalid authorization audit cursor") from exc
    if not occurred_at or not audit_id:
        raise ValueError("invalid authorization audit cursor")
    return occurred_at, audit_id, sequence


def verify_audit_chain(records: list[Mapping[str, Any]]) -> dict[str, Any]:
    """Verify records in oldest-to-newest order, allowing an archive anchor."""
    previous_hash = ""
    anchor_hash = ""
    for index, record in enumerate(records):
        supplied_previous = str(record.get("previousHash") or "")
        if index == 0:
            anchor_hash = supplied_previous
            previous_hash = supplied_previous
        elif supplied_previous != previous_hash:
            return {
                "ok": False,
                "records": len(records),
                "failedAt": record.get("auditId"),
                "reason": "previous_hash_mismatch",
                "headHash": previous_hash,
            }
        expected = audit_record_hash(record, previous_hash)
        supplied = str(record.get("recordHash") or "")
        if not supplied or supplied != expected:
            return {
                "ok": False,
                "records": len(records),
                "failedAt": record.get("auditId"),
                "reason": "record_hash_mismatch",
                "headHash": previous_hash,
            }
        previous_hash = supplied
    return {
        "ok": True,
        "records": len(records),
        "anchorHash": anchor_hash,
        "headHash": previous_hash,
    }


def tenant_key(tenant_id: str) -> str:
    """Return a stable, non-reversible label for a tenant/workspace scope."""

    value = str(tenant_id or "global").strip() or "global"
    return sha256(value.encode("utf-8")).hexdigest()[:16]


@dataclass(frozen=True)
class SLOConfig:
    window_size: int = 1000
    latency_target_ms: float = 1000.0
    availability_target: float = 0.995
    default_alert_route: str = "default"
    tenant_alert_routes: Mapping[str, str] = field(default_factory=dict)


class TenantAlertRouter:
    """Resolve a tenant scope to an operator-defined alert route."""

    def __init__(
        self,
        routes: Mapping[str, str] | None = None,
        *,
        default_route: str = "default",
    ) -> None:
        self.routes = {
            str(key): str(value)
            for key, value in (routes or {}).items()
            if str(key).strip() and str(value).strip()
        }
        self.default_route = str(default_route or "default")

    def route_for(self, tenant_id: str) -> str:
        return self.routes.get(str(tenant_id), self.default_route)


@dataclass(frozen=True)
class AuthorizationAuditRecord:
    audit_id: str
    occurred_at: str
    tenant_id: str
    principal_id: str
    action: str
    decision: str
    reason: str
    session_id: str | None = None
    task_id: str | None = None
    command_id: str | None = None
    previous_hash: str | None = None
    record_hash: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "auditId": self.audit_id,
            "occurredAt": self.occurred_at,
            "tenantId": self.tenant_id,
            "principalId": self.principal_id,
            "action": self.action,
            "decision": self.decision,
            "reason": self.reason,
            "sessionId": self.session_id,
            "taskId": self.task_id,
            "commandId": self.command_id,
            "previousHash": self.previous_hash,
            "recordHash": self.record_hash,
        }


class SLORecorder:
    """Bounded command observations with per-tenant SLO summaries."""

    def __init__(
        self,
        config: SLOConfig | None = None,
        *,
        alert_router: TenantAlertRouter | None = None,
    ) -> None:
        self.config = config or SLOConfig()
        if self.config.window_size < 1:
            raise ValueError("SLO window_size must be positive")
        self.alert_router = alert_router or TenantAlertRouter(
            self.config.tenant_alert_routes,
            default_route=self.config.default_alert_route,
        )
        self._observations: deque[dict[str, Any]] = deque(maxlen=self.config.window_size)
        self._lock = RLock()

    def observe(
        self,
        *,
        tenant_id: str,
        operation: str,
        latency_ms: float,
        success: bool,
    ) -> None:
        with self._lock:
            self._observations.append({
                "tenantId": str(tenant_id or "global"),
                "operation": str(operation or "unknown"),
                "latencyMs": max(0.0, float(latency_ms)),
                "success": bool(success),
                "observedAt": time(),
            })

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            observations = list(self._observations)
        grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for observation in observations:
            grouped[str(observation["tenantId"])].append(observation)
        global_summary = self._summary("global", observations)
        tenants = {
            tenant_key(tenant_id): self._summary(tenant_id, items)
            for tenant_id, items in sorted(grouped.items())
        }
        return {
            "windowSize": self.config.window_size,
            "observations": len(observations),
            "targets": {
                "availability": self.config.availability_target,
                "latencyP95Ms": self.config.latency_target_ms,
            },
            "global": global_summary,
            "tenants": tenants,
        }

    def health(self) -> dict[str, Any]:
        snapshot = self.snapshot()
        return {
            "ok": True,
            "sloViolation": bool(snapshot["global"]["sloViolation"]),
            "observations": snapshot["observations"],
            "tenantCount": len(snapshot["tenants"]),
        }

    def _summary(self, tenant_id: str, observations: list[dict[str, Any]]) -> dict[str, Any]:
        total = len(observations)
        successes = sum(bool(item["success"]) for item in observations)
        availability = successes / total if total else 1.0
        latencies = sorted(float(item["latencyMs"]) for item in observations)
        if len(latencies) < 2:
            p95 = latencies[0] if latencies else 0.0
        else:
            p95 = quantiles(latencies, n=20, method="inclusive")[18]
        violations: list[str] = []
        if total and availability < self.config.availability_target:
            violations.append("availability")
        if total and p95 > self.config.latency_target_ms:
            violations.append("latency")
        route = self.alert_router.route_for(tenant_id)
        return {
            "tenant": tenant_key(tenant_id),
            "route": route,
            "observations": total,
            "successes": successes,
            "availabilityRatio": round(availability, 6),
            "latencyP95Ms": round(float(p95), 3),
            "sloViolation": int(bool(violations)),
            "violations": violations,
        }


def build_slo_recorder(settings: Any | None = None) -> SLORecorder:
    """Build an SLO recorder from an AppServerConfig-like object or mapping."""

    def get(name: str, default: Any) -> Any:
        if isinstance(settings, Mapping):
            return settings.get(name, default)
        return getattr(settings, name, default)

    config = SLOConfig(
        window_size=int(get("slo_window_size", 1000) or 1000),
        latency_target_ms=float(get("slo_latency_target_ms", 1000.0) or 1000.0),
        availability_target=float(get("slo_availability_target", 0.995) or 0.995),
        default_alert_route=str(get("slo_default_alert_route", "default") or "default"),
        tenant_alert_routes=dict(get("slo_tenant_alert_routes", {}) or {}),
    )
    return SLORecorder(config)


__all__ = [
    "AuthorizationAuditRecord",
    "audit_record_hash",
    "decode_audit_cursor",
    "encode_audit_cursor",
    "SLOConfig",
    "SLORecorder",
    "TenantAlertRouter",
    "build_slo_recorder",
    "tenant_key",
    "verify_audit_chain",
]
