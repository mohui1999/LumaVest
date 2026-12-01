"""Structured, local-only Agent execution logging.

The SQLite ``run_events`` table remains the replay source of truth.  This file
log is an operational projection intended for fast diagnosis after a desktop
run fails; it deliberately summarizes prompts and large tool payloads.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
from datetime import UTC, datetime
from logging.handlers import RotatingFileHandler
from typing import Any

from lumavest import paths

_LOGGER = logging.getLogger("lumavest.agent")
_LOGGER_LOCK = threading.Lock()
_SENSITIVE = {"api_key", "authorization", "cookie", "password", "secret", "token"}
_SUMMARY_KEYS = {"query", "content", "prompt", "question"}


def _safe_value(value: Any, key: str = "", depth: int = 0) -> Any:
    normalized = key.casefold().replace("-", "_")
    compact_key = normalized.replace("_", "")
    if any(part in normalized or part.replace("_", "") in compact_key for part in _SENSITIVE):
        return "[REDACTED]"
    if normalized in _SUMMARY_KEYS and isinstance(value, str):
        raw = value.encode("utf-8")
        return {"chars": len(value), "sha256": hashlib.sha256(raw).hexdigest()[:16]}
    if depth >= 4:
        return {"type": type(value).__name__}
    if isinstance(value, dict):
        return {str(k): _safe_value(v, str(k), depth + 1) for k, v in list(value.items())[:40]}
    if isinstance(value, (list, tuple)):
        items = [_safe_value(item, key, depth + 1) for item in list(value)[:20]]
        return items + ([{"truncated": len(value) - 20}] if len(value) > 20 else [])
    if isinstance(value, str):
        return value if len(value) <= 1000 else f"{value[:1000]}…[truncated {len(value) - 1000} chars]"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return str(value)[:1000]


def _logger() -> logging.Logger:
    with _LOGGER_LOCK:
        if not any(getattr(handler, "_lumavest_agent_file", False) for handler in _LOGGER.handlers):
            log_dir = paths.data_dir() / "logs"
            try:
                log_dir.mkdir(parents=True, exist_ok=True)
                paths.lockdown(log_dir, directory=True)
                handler = RotatingFileHandler(
                    log_dir / "agent.log", maxBytes=5_000_000, backupCount=5, encoding="utf-8"
                )
                handler._lumavest_agent_file = True  # type: ignore[attr-defined]
                handler.setFormatter(logging.Formatter("%(message)s"))
                _LOGGER.addHandler(handler)
                _LOGGER.setLevel(logging.INFO)
                _LOGGER.propagate = False
            except OSError:
                _LOGGER.addHandler(logging.NullHandler())
    return _LOGGER


def write_agent_event(run_id: str, event: str, payload: dict[str, Any] | None = None,
                      *, session_id: str | None = None, sequence: int | None = None) -> None:
    """Write one non-blocking operational event; observability never breaks a run."""
    record = {
        "ts": datetime.now(UTC).isoformat(timespec="milliseconds"),
        "pid": os.getpid(),
        "runId": run_id,
        "sessionId": session_id,
        "sequence": sequence,
        "event": event,
        "payload": _safe_value(payload or {}),
    }
    try:
        _logger().info(json.dumps(record, ensure_ascii=False, separators=(",", ":")))
    except Exception:  # noqa: BLE001 - diagnostics must never fail the Agent run
        return


__all__ = ["write_agent_event"]
