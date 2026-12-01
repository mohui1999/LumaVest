"""Run explicit, bounded smoke checks against external observability systems.

This command intentionally performs writes. It therefore requires
``--confirm-external-write`` and reads credentials from environment variables
instead of accepting secrets as process arguments.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import UTC, datetime
from urllib.parse import urlparse
from uuid import uuid4

from lumavest.agent_runtime.observability import (
    AlertmanagerHTTPTransport,
    PrometheusRemoteWriteHTTPTransport,
)
from lumavest.app_server.audit_archive import HttpWormAuditArchiveSink

SMOKE_RESULT_VERSION = 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run explicit external Prometheus/Alertmanager/WORM smoke checks",
    )
    parser.add_argument("--remote-write-endpoint", help="Prometheus remote-write endpoint")
    parser.add_argument("--alertmanager-endpoint", help="Alertmanager base URL or /api/v2/alerts URL")
    parser.add_argument("--worm-endpoint", help="LumaVest HTTP WORM archive endpoint")
    parser.add_argument(
        "--remote-write-token-env",
        default="LUMAVEST_OBSERVABILITY__REMOTE_WRITE_BEARER_TOKEN",
        help="Environment variable containing the remote-write bearer token",
    )
    parser.add_argument(
        "--alertmanager-token-env",
        default="LUMAVEST_OBSERVABILITY__ALERTMANAGER_BEARER_TOKEN",
        help="Environment variable containing the Alertmanager bearer token",
    )
    parser.add_argument(
        "--worm-token-env",
        default="LUMAVEST_APP_SERVER__AUTHORIZATION_AUDIT_ARCHIVE_BEARER_TOKEN",
        help="Environment variable containing the WORM bearer token",
    )
    parser.add_argument("--timeout-sec", type=float, default=5.0)
    parser.add_argument("--max-attempts", type=int, default=2)
    parser.add_argument("--request-id", default=None, help="Stable smoke id; defaults to a generated id")
    parser.add_argument(
        "--allow-insecure-http",
        action="store_true",
        help="Allow http:// endpoints for isolated local/staging checks; HTTPS is the default",
    )
    parser.add_argument(
        "--require-token",
        action="store_true",
        help="Require a non-empty bearer-token environment variable for every selected target",
    )
    parser.add_argument(
        "--require-target",
        action="append",
        choices=("remote_write", "alertmanager", "worm"),
        default=[],
        help="Require this target to be selected; may be repeated for full acceptance",
    )
    parser.add_argument(
        "--confirm-external-write",
        action="store_true",
        help="Required acknowledgement that the command sends test data externally",
    )
    return parser


def _result(target: str, *, ok: bool, error: str | None = None, detail: dict | None = None) -> dict:
    payload = {"target": target, "ok": ok}
    if error:
        payload["error"] = error
    if detail:
        payload["detail"] = detail
    return payload


def validate_smoke_result(
    payload: object,
    *,
    required_targets: set[str] | frozenset[str] = frozenset(),
) -> dict:
    """Validate the machine-readable result before it is archived by CI."""

    if not isinstance(payload, dict):
        raise ValueError("smoke result must be an object")
    if payload.get("schemaVersion") != SMOKE_RESULT_VERSION:
        raise ValueError("unsupported smoke result schema version")
    checks = payload.get("checks")
    if not isinstance(checks, list):
        raise ValueError("smoke result checks must be an array")
    seen: set[str] = set()
    for check in checks:
        if not isinstance(check, dict) or not isinstance(check.get("target"), str):
            raise ValueError("smoke result contains an invalid check")
        target = check["target"]
        if target not in {"remote_write", "alertmanager", "worm"}:
            raise ValueError(f"smoke result contains an unknown target: {target}")
        if target in seen:
            raise ValueError(f"duplicate smoke result target: {target}")
        seen.add(target)
        if not isinstance(check.get("ok"), bool):
            raise ValueError(f"smoke result target {target} has invalid ok value")
    missing_targets = required_targets - seen
    if missing_targets:
        raise ValueError(
            "smoke result is missing required targets: " + ", ".join(sorted(missing_targets))
        )
    if not isinstance(payload.get("ok"), bool):
        raise ValueError("smoke result ok must be boolean")
    if payload["ok"] and (not checks or not all(check["ok"] for check in checks)):
        raise ValueError("successful smoke result must contain only successful checks")
    if not payload["ok"]:
        if not checks and not isinstance(payload.get("error"), str):
            raise ValueError("failed preflight smoke result must contain an error")
        if checks and all(check["ok"] for check in checks):
            raise ValueError("failed smoke result must contain a failed check")
    return payload


def _validate_endpoint(target: str, endpoint: str, *, allow_insecure_http: bool) -> str | None:
    try:
        parsed = urlparse(str(endpoint).strip())
        has_userinfo = bool(parsed.username or parsed.password)
    except ValueError:
        return f"{target} endpoint is malformed"
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return f"{target} endpoint must be an http(s) URL"
    if has_userinfo:
        return f"{target} endpoint must not contain URL credentials"
    if parsed.scheme != "https" and not allow_insecure_http:
        return f"{target} endpoint must use https unless --allow-insecure-http is set"
    return None


def run_smoke(args: argparse.Namespace) -> tuple[int, dict]:
    targets = {
        name: value
        for name, value in (
            ("remote_write", args.remote_write_endpoint),
            ("alertmanager", args.alertmanager_endpoint),
            ("worm", args.worm_endpoint),
        )
        if value
    }
    required_targets = set(getattr(args, "require_target", []))
    missing_targets = required_targets - targets.keys()
    if missing_targets:
        return 2, {
            "schemaVersion": SMOKE_RESULT_VERSION,
            "ok": False,
            "error": "required smoke targets are missing endpoints: " + ", ".join(sorted(missing_targets)),
            "checks": [],
        }
    if not targets:
        return 2, {
            "schemaVersion": SMOKE_RESULT_VERSION,
            "ok": False,
            "error": "at least one external endpoint is required",
            "checks": [],
        }
    endpoint_errors = [
        error
        for target, endpoint in targets.items()
        if (error := _validate_endpoint(
            target,
            endpoint,
            allow_insecure_http=bool(getattr(args, "allow_insecure_http", False)),
        ))
    ]
    if endpoint_errors:
        return 2, {
            "schemaVersion": SMOKE_RESULT_VERSION,
            "ok": False,
            "error": "; ".join(endpoint_errors),
            "checks": [],
        }
    if getattr(args, "require_token", False):
        token_envs = {
            "remote_write": args.remote_write_token_env,
            "alertmanager": args.alertmanager_token_env,
            "worm": args.worm_token_env,
        }
        missing_tokens = [
            f"{target}:{token_envs[target]}"
            for target in targets
            if not os.getenv(token_envs[target], "").strip()
        ]
        if missing_tokens:
            return 2, {
                "schemaVersion": SMOKE_RESULT_VERSION,
                "ok": False,
                "error": "missing required bearer token environment: " + ", ".join(missing_tokens),
                "checks": [],
            }
    if not args.confirm_external_write:
        return 2, {
            "schemaVersion": SMOKE_RESULT_VERSION,
            "ok": False,
            "error": "refusing external writes without --confirm-external-write",
            "checks": [],
        }
    if args.timeout_sec <= 0 or args.max_attempts < 1:
        return 2, {
            "schemaVersion": SMOKE_RESULT_VERSION,
            "ok": False,
            "error": "timeout-sec must be positive and max-attempts must be >= 1",
            "checks": [],
        }

    request_id = str(args.request_id or uuid4())
    checks: list[dict] = []
    if args.remote_write_endpoint:
        try:
            PrometheusRemoteWriteHTTPTransport(
                args.remote_write_endpoint,
                bearer_token=os.getenv(args.remote_write_token_env),
                timeout=args.timeout_sec,
                max_attempts=args.max_attempts,
            )([("lumavest_observability_smoke", 1.0, {"smoke_id": request_id}, False)])
            checks.append(_result("remote_write", ok=True, detail={"requestId": request_id}))
        except Exception as exc:  # noqa: BLE001 - CLI reports target failure and continues other checks
            checks.append(_result("remote_write", ok=False, error=f"{type(exc).__name__}: {exc}"))

    if args.alertmanager_endpoint:
        try:
            AlertmanagerHTTPTransport(
                args.alertmanager_endpoint,
                bearer_token=os.getenv(args.alertmanager_token_env),
                timeout=args.timeout_sec,
                max_attempts=args.max_attempts,
            )([{
                "labels": {
                    "alertname": "LumaVestObservabilitySmoke",
                    "service": "lumavest-agent",
                    "severity": "info",
                    "smoke_test": "true",
                    "smoke_id": request_id,
                },
                "annotations": {
                    "summary": "LumaVest observability smoke test",
                    "description": "Explicit deployment smoke test; no production SLO state is implied.",
                },
            }])
            checks.append(_result("alertmanager", ok=True, detail={"requestId": request_id}))
        except Exception as exc:  # noqa: BLE001 - CLI reports target failure and continues other checks
            checks.append(_result("alertmanager", ok=False, error=f"{type(exc).__name__}: {exc}"))

    if args.worm_endpoint:
        try:
            receipt = HttpWormAuditArchiveSink(
                args.worm_endpoint,
                bearer_token=os.getenv(args.worm_token_env),
                timeout_sec=args.timeout_sec,
                max_attempts=args.max_attempts,
            ).append([{
                "auditId": f"smoke-{request_id}",
                "occurredAt": datetime.now(UTC).isoformat(timespec="milliseconds"),
                "tenantId": "smoke-test",
                "principalId": "observability-smoke",
                "action": "observability.smoke",
                "decision": "allowed",
                "reason": "explicit deployment smoke test",
                "sessionId": "",
                "taskId": "",
                "commandId": request_id,
            }])
            checks.append(_result("worm", ok=True, detail=receipt.to_dict()))
        except Exception as exc:  # noqa: BLE001 - CLI reports target failure and continues other checks
            checks.append(_result("worm", ok=False, error=f"{type(exc).__name__}: {exc}"))

    payload = {
        "schemaVersion": SMOKE_RESULT_VERSION,
        "ok": all(item["ok"] for item in checks),
        "requestId": request_id,
        "checks": checks,
    }
    validate_smoke_result(payload, required_targets=required_targets)
    return (0 if payload["ok"] else 1), payload


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    status, payload = run_smoke(args)
    print(json.dumps(payload, ensure_ascii=False, sort_keys=True))
    return status


if __name__ == "__main__":
    sys.exit(main())
