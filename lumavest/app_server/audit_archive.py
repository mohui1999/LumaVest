"""Append-only authorization audit archive sinks.

The App Server must not purge durable audit rows until an archive sink has
acknowledged the complete batch.  Sinks therefore expose one small,
provider-neutral contract: append a batch and return an explicit receipt.
"""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import time
from typing import Any, Protocol, Sequence
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .governance import verify_audit_chain
from .protocol import ProtocolError


def _canonical_json(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def archive_batch_hash(records: Sequence[dict[str, Any]]) -> str:
    """Return the deterministic digest used for idempotency and receipts."""

    return sha256(_canonical_json(list(records))).hexdigest()


@dataclass(frozen=True)
class AuditArchiveReceipt:
    """Positive acknowledgement from an archive sink."""

    accepted: bool
    accepted_count: int
    backend: str
    reference: str = ""
    batch_hash: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "accepted": self.accepted,
            "acceptedCount": self.accepted_count,
            "backend": self.backend,
            "reference": self.reference,
            "batchHash": self.batch_hash,
        }


class AuditArchiveSink(Protocol):
    """Durable append-only archive boundary."""

    def append(self, records: Sequence[dict[str, Any]]) -> AuditArchiveReceipt:
        """Persist the complete batch or raise without authorizing purge."""


class LocalJsonlAuditArchiveSink:
    """0600 JSONL sink with fsync and record-hash deduplication."""

    backend = "local_jsonl"

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def append(self, records: Sequence[dict[str, Any]]) -> AuditArchiveReceipt:
        batch = [dict(record) for record in records]
        batch_hash = archive_batch_hash(batch)
        existing_hashes: set[str] = set()
        if self.path.exists():
            with self.path.open("r", encoding="utf-8") as stream:
                for line in stream:
                    try:
                        item = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    record_hash = str(item.get("recordHash") or "")
                    if record_hash:
                        existing_hashes.add(record_hash)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as stream:
            for record in batch:
                if str(record.get("recordHash") or "") in existing_hashes:
                    continue
                stream.write(json.dumps({"archiveVersion": 1, **record}, ensure_ascii=False, sort_keys=True) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(self.path, 0o600)
        return AuditArchiveReceipt(
            accepted=True,
            accepted_count=len(batch),
            backend=self.backend,
            reference=str(self.path),
            batch_hash=batch_hash,
        )


def load_local_jsonl_archive(path: str | Path) -> list[dict[str, Any]]:
    """Load and structurally validate a local archive without changing it."""

    archive_path = Path(path)
    if not archive_path.exists():
        return []
    records: list[dict[str, Any]] = []
    with archive_path.open("r", encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, start=1):
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ProtocolError(f"invalid audit archive JSON at line {line_number}") from exc
            if not isinstance(item, dict) or item.get("archiveVersion") != 1:
                raise ProtocolError(f"unsupported audit archive record at line {line_number}")
            records.append(item)
    return records


def verify_local_jsonl_archive(path: str | Path) -> dict[str, Any]:
    """Verify the archive hash chain and return a sanitized summary."""

    archive_path = Path(path)
    try:
        records = load_local_jsonl_archive(archive_path)
    except ProtocolError as exc:
        return {
            "ok": False,
            "backend": "local_jsonl",
            "path": str(archive_path),
            "records": 0,
            "reason": str(exc),
        }
    return {
        **verify_audit_chain(records),
        "backend": "local_jsonl",
        "path": str(archive_path),
    }


class HttpWormAuditArchiveSink:
    """Provider-neutral HTTP adapter for an external WORM archive gateway.

    The gateway must durably commit the batch before returning 2xx and must
    treat ``Idempotency-Key``/``batchHash`` as an idempotent append key.  A
    successful response must be JSON with ``accepted: true`` and an optional
    receipt/reference.  This deliberately does not pretend to implement a
    cloud provider's Object Lock protocol; it provides the stable boundary
    that such a gateway can implement.
    """

    backend = "http_worm"

    def __init__(
        self,
        endpoint: str,
        *,
        bearer_token: str | None = None,
        headers: dict[str, str] | None = None,
        timeout_sec: float = 5.0,
        max_attempts: int = 2,
        retry_backoff_sec: float = 0.2,
    ) -> None:
        if not endpoint or not endpoint.startswith(("http://", "https://")):
            raise ProtocolError("audit archive endpoint must be an http(s) URL")
        self.endpoint = endpoint
        self.bearer_token = bearer_token
        self.headers = dict(headers or {})
        self.timeout_sec = timeout_sec
        self.max_attempts = max_attempts
        self.retry_backoff_sec = retry_backoff_sec

    def append(self, records: Sequence[dict[str, Any]]) -> AuditArchiveReceipt:
        batch = [dict(record) for record in records]
        batch_hash = archive_batch_hash(batch)
        payload = _canonical_json({
            "archiveVersion": 1,
            "batchHash": batch_hash,
            "records": batch,
        })
        request_headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Idempotency-Key": batch_hash,
            **self.headers,
        }
        if self.bearer_token:
            request_headers["Authorization"] = f"Bearer {self.bearer_token}"
        last_error: Exception | None = None
        for attempt in range(1, self.max_attempts + 1):
            request = Request(self.endpoint, data=payload, headers=request_headers, method="POST")
            try:
                with urlopen(request, timeout=self.timeout_sec) as response:  # noqa: S310 - endpoint is configured by the operator
                    status = int(response.status)
                    raw = response.read()
                if status < 200 or status >= 300:
                    raise ProtocolError(f"audit archive returned HTTP {status}")
                try:
                    body = json.loads(raw.decode("utf-8") or "{}")
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise ProtocolError("audit archive returned invalid JSON acknowledgement") from exc
                if body.get("accepted") is not True:
                    raise ProtocolError("audit archive did not acknowledge durable acceptance")
                if body.get("batchHash") != batch_hash:
                    raise ProtocolError("audit archive acknowledgement batchHash does not match request")
                accepted_count = int(body.get("acceptedCount", len(batch)))
                if accepted_count < len(batch):
                    raise ProtocolError("audit archive acknowledged an incomplete batch")
                return AuditArchiveReceipt(
                    accepted=True,
                    accepted_count=len(batch),
                    backend=self.backend,
                    reference=str(body.get("reference") or body.get("receipt") or ""),
                    batch_hash=batch_hash,
                )
            except HTTPError as exc:
                last_error = exc
                if exc.code < 500 or attempt == self.max_attempts:
                    break
            except (OSError, URLError, ProtocolError) as exc:
                last_error = exc
                if attempt == self.max_attempts:
                    break
            if self.retry_backoff_sec:
                time.sleep(self.retry_backoff_sec * attempt)
        raise ProtocolError(f"audit archive append failed after {self.max_attempts} attempts: {last_error}")


def build_audit_archive_sink(app_server_config: Any) -> AuditArchiveSink:
    """Build the configured sink without exposing credentials in responses."""

    backend = str(getattr(app_server_config, "authorization_audit_archive_backend", "local_jsonl"))
    if backend == "local_jsonl":
        path = getattr(app_server_config, "authorization_audit_archive_path", None)
        if not path:
            raise ProtocolError("local audit archive requires authorization_audit_archive_path")
        return LocalJsonlAuditArchiveSink(path)
    if backend == "http_worm":
        endpoint = str(getattr(app_server_config, "authorization_audit_archive_endpoint", "") or "")
        token = getattr(app_server_config, "authorization_audit_archive_bearer_token", None)
        return HttpWormAuditArchiveSink(
            endpoint,
            bearer_token=token.get_secret_value() if token else None,
            headers=getattr(app_server_config, "authorization_audit_archive_headers", {}),
            timeout_sec=float(getattr(app_server_config, "authorization_audit_archive_timeout_sec", 5.0)),
            max_attempts=int(getattr(app_server_config, "authorization_audit_archive_max_attempts", 2)),
            retry_backoff_sec=float(getattr(app_server_config, "authorization_audit_archive_retry_backoff_sec", 0.2)),
        )
    raise ProtocolError(f"unsupported authorization audit archive backend: {backend}")
