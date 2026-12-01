"""Deterministic LASP protocol conformance scenarios.

These checks exercise the App Server through the same client command boundary
used by transports.  They are intentionally small and deterministic: a
failure names the lifecycle contract that regressed instead of only reporting
that a lower-level unit test failed.
"""

from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable

from .client import (
    AppServerClient,
    AsyncAppServerClient,
    InProcessTransport,
    JsonlClientTransport,
    ResyncRequired,
    WebSocketClientTransport,
)
from .compatibility import LegacyCommandAdapter
from .connection import JsonlConnection
from .protocol import Envelope, decode_line, encode_line
from .server import AppServer
from .store import InMemoryProtocolStore


@dataclass(frozen=True)
class ConformanceCheck:
    name: str
    passed: bool
    detail: str = ""


@dataclass
class ConformanceCaseResult:
    name: str
    checks: list[ConformanceCheck] = field(default_factory=list)
    observations: list[dict[str, Any]] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return all(check.passed for check in self.checks)

    @property
    def failures(self) -> list[str]:
        return [
            f"{check.name}: {check.detail}"
            for check in self.checks
            if not check.passed
        ]


@dataclass
class ConformanceReport:
    cases: list[ConformanceCaseResult]

    @property
    def passed(self) -> bool:
        return all(case.passed for case in self.cases)

    @property
    def failures(self) -> list[str]:
        return [
            f"{case.name}: {failure}"
            for case in self.cases
            for failure in case.failures
        ]

    @property
    def check_count(self) -> int:
        return sum(len(case.checks) for case in self.cases)

    @property
    def passed_count(self) -> int:
        return sum(sum(check.passed for check in case.checks) for case in self.cases)

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "checks": {"passed": self.passed_count, "total": self.check_count},
            "failures": list(self.failures),
            "cases": [
                {
                    "name": case.name,
                    "passed": case.passed,
                    "checks": [check.__dict__ for check in case.checks],
                    "observations": list(case.observations),
                }
                for case in self.cases
            ],
        }


@dataclass
class TransportMatrixRow:
    """Results for one supported client or compatibility transport."""

    name: str
    supported: bool = True
    checks: list[ConformanceCheck] = field(default_factory=list)
    observations: list[dict[str, Any]] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return self.supported and all(check.passed for check in self.checks)

    @property
    def failures(self) -> list[str]:
        return [
            f"{check.name}: {check.detail}"
            for check in self.checks
            if not check.passed
        ]


@dataclass
class TransportMatrixReport:
    """CI-friendly capability matrix for the public LASP boundaries."""

    rows: list[TransportMatrixRow]

    @property
    def passed(self) -> bool:
        return all(row.passed for row in self.rows)

    @property
    def failures(self) -> list[str]:
        return [
            f"{row.name}: {failure}"
            for row in self.rows
            for failure in row.failures
        ]

    @property
    def check_count(self) -> int:
        return sum(len(row.checks) for row in self.rows)

    @property
    def passed_count(self) -> int:
        return sum(sum(check.passed for check in row.checks) for row in self.rows)

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "checks": {"passed": self.passed_count, "total": self.check_count},
            "failures": list(self.failures),
            "rows": [
                {
                    "name": row.name,
                    "supported": row.supported,
                    "passed": row.passed,
                    "checks": [check.__dict__ for check in row.checks],
                    "observations": list(row.observations),
                }
                for row in self.rows
            ],
        }


def _check(
    result: ConformanceCaseResult | TransportMatrixRow,
    name: str,
    condition: bool,
    detail: str = "",
) -> None:
    result.checks.append(ConformanceCheck(name, bool(condition), detail))


class _MatrixJsonlDuplex:
    """Small in-memory JSONL pipe used by the transport matrix eval."""

    def __init__(self, server: AppServer) -> None:
        self.connection = JsonlConnection(server)
        self.lines: deque[str] = deque()

    def write(self, value: str) -> None:
        response = self.connection.handle_line(value)
        if response:
            self.lines.extend(response.splitlines())

    def flush(self) -> None:
        return None

    def readline(self) -> str:
        if not self.lines:
            return ""
        return self.lines.popleft() + "\n"


class _MatrixWebSocket:
    """WebSocket-like loopback for the async client transport eval."""

    def __init__(self, server: AppServer) -> None:
        self.server = server
        self.incoming: deque[str] = deque()

    async def send(self, value: str) -> None:
        for message in self.server.handle(decode_line(value)):
            self.incoming.append(encode_line(message))

    async def recv(self) -> str:
        if not self.incoming:
            raise RuntimeError("matrix websocket has no queued message")
        return self.incoming.popleft()


def _transport_journey(client: AppServerClient, row: TransportMatrixRow) -> None:
    """Exercise the minimum client lifecycle shared by all sync transports."""

    initialized = client.initialize({"resume": True})
    client.open_session(title="transport matrix")
    submitted = client.submit({"text": "transport matrix"})
    task_id = submitted.ack.payload["task"]["taskId"]
    steered = client.steer(task_id, "follow-up")
    replay = client.subscribe(task_id, after_sequence=1)
    _check(row, "initialize_ack_ready", initialized.ack.payload.get("status") == "ready")
    _check(row, "submit_event_visible", [event.event_type for event in submitted.events] == ["task.accepted"])
    _check(row, "steer_event_visible", [event.event_type for event in steered.events] == ["task.steered"])
    _check(row, "cursor_replay_is_ordered", [event.sequence for event in replay.events] == [2])
    _check(row, "cursor_advances", client.task_cursors.get(task_id) == 2)
    row.observations.append({"sessionId": client.session_id, "taskId": task_id})


async def _async_transport_journey(
    client: AsyncAppServerClient,
    row: TransportMatrixRow,
) -> None:
    """Async equivalent of :func:`_transport_journey` for WebSocket."""

    initialized = await client.initialize({"resume": True})
    await client.open_session(title="transport matrix")
    submitted = await client.submit({"text": "transport matrix"})
    task_id = submitted.ack.payload["task"]["taskId"]
    steered = await client.steer(task_id, "follow-up")
    replay = await client.subscribe(task_id, after_sequence=1)
    _check(row, "initialize_ack_ready", initialized.ack.payload.get("status") == "ready")
    _check(row, "submit_event_visible", [event.event_type for event in submitted.events] == ["task.accepted"])
    _check(row, "steer_event_visible", [event.event_type for event in steered.events] == ["task.steered"])
    _check(row, "cursor_replay_is_ordered", [event.sequence for event in replay.events] == [2])
    _check(row, "cursor_advances", client.task_cursors.get(task_id) == 2)
    row.observations.append({"sessionId": client.session_id, "taskId": task_id})


def _matrix_row(name: str, runner: Callable[[TransportMatrixRow], None]) -> TransportMatrixRow:
    row = TransportMatrixRow(name)
    try:
        runner(row)
    except Exception as exc:  # noqa: BLE001 - report matrix row failure, don't abort suite
        row.checks.append(
            ConformanceCheck("unexpected_error", False, f"{type(exc).__name__}: {exc}")
        )
    return row


def _in_process_row(row: TransportMatrixRow) -> None:
    _transport_journey(AppServerClient(InProcessTransport(AppServer(InMemoryProtocolStore()))), row)


def _jsonl_row(row: TransportMatrixRow) -> None:
    server = AppServer(InMemoryProtocolStore())
    pipe = _MatrixJsonlDuplex(server)
    _transport_journey(AppServerClient(JsonlClientTransport(pipe, pipe)), row)


def _websocket_row(row: TransportMatrixRow) -> None:
    async def run() -> None:
        server = AppServer(InMemoryProtocolStore())
        websocket = _MatrixWebSocket(server)
        await _async_transport_journey(
            AsyncAppServerClient(WebSocketClientTransport(websocket)), row,
        )

    asyncio.run(run())


def _legacy_adapter_row(row: TransportMatrixRow) -> None:
    adapter = LegacyCommandAdapter()
    cancel = adapter.cancel("legacy-run", body={"taskId": "task-matrix"})
    steer = adapter.steer("legacy-run", {"taskId": "task-matrix", "message": "follow-up"})
    approval = adapter.approval("legacy-run", {"taskId": "task-matrix", "decision": "approved"})
    replay = adapter.replay("legacy-run", after_sequence=3, body={"taskId": "task-matrix"})
    _check(row, "cancel_maps_to_task_interrupt", cancel.command == "task.interrupt")
    _check(row, "steer_maps_to_task_steer", steer.command == "task.steer" and steer.payload.get("message") == "follow-up")
    _check(row, "approval_maps_to_server_response", approval.command == "approval.respond" and approval.payload.get("decision") == "approved")
    _check(row, "replay_maps_to_cursor_replay", replay.command == "task.events.replay" and replay.payload.get("afterSequence") == 3)
    row.observations.append({"legacyRoutes": [
        "/api/agent/runs/{id}/cancel",
        "/api/agent/runs/{id}/steer",
        "/api/agent/runs/{id}/approve",
        "/api/agent/runs/{id}/replay",
    ]})


def _new_client(server: AppServer) -> AppServerClient:
    return AppServerClient(InProcessTransport(server))


def _initialize_case(server: AppServer) -> ConformanceCaseResult:
    result = ConformanceCaseResult("initialize_capabilities")
    client = _new_client(server)
    response = client.initialize({"resume": True, "approval": True})
    capabilities = client.server_capabilities
    required = {
        "initialize", "session.open", "session.resume", "session.archive",
        "session.clone", "task.submit", "task.events.replay",
        "task.events.subscribe", "approval.respond",
    }
    available = set(capabilities.get("commands") or [])
    _check(result, "ack_ready", response.ack.payload.get("status") == "ready")
    _check(
        result,
        "required_commands_advertised",
        required <= available,
        f"missing={sorted(required - available)}",
    )
    _check(
        result,
        "approval_capability_echoed",
        response.ack.payload["clientCapabilitiesAccepted"] == ["approval", "resume"],
    )
    result.observations.append({"commands": sorted(available)})
    return result


def _idempotency_case(server: AppServer) -> ConformanceCaseResult:
    result = ConformanceCaseResult("command_idempotency")
    client = _new_client(server)
    client.open_session(title="idempotency")
    command = Envelope.make_command(
        "task.submit", {"text": "只创建一次"},
        command_id="conformance-submit-1", session_id=client.session_id,
    )
    first = server.handle(command)
    second = server.handle(command.to_dict())
    _check(result, "duplicate_result_identical", first == second)
    _check(result, "one_task_created", len(server.store.list_tasks(client.session_id)) == 1)
    _check(result, "one_accept_event", len(server.store.replay_events(first[0]["taskId"])) == 1)
    result.observations.append({"taskId": first[0]["taskId"], "messageCount": len(first)})
    return result


def _event_cursor_case(server: AppServer) -> ConformanceCaseResult:
    result = ConformanceCaseResult("event_order_and_cursor")
    client = _new_client(server)
    client.open_session(title="cursor")
    submitted = client.submit({"text": "cursor"})
    task_id = submitted.ack.payload["task"]["taskId"]
    client.steer(task_id, "补充")
    replay = client.subscribe(task_id, after_sequence=1)
    sequences = [event.sequence for event in replay.events]
    _check(result, "replay_returns_only_new_event", sequences == [2], str(sequences))
    _check(result, "event_type_preserved", [event.event_type for event in replay.events] == ["task.steered"])
    _check(result, "cursor_advanced", client.task_cursors[task_id] == 2)
    result.observations.append({"taskId": task_id, "sequences": sequences})
    return result


def _approval_case(server: AppServer) -> ConformanceCaseResult:
    result = ConformanceCaseResult("approval_server_request")
    client = _new_client(server)
    client.open_session(title="approval")
    task_id = client.submit({"text": "approval"}).ack.payload["task"]["taskId"]
    request_messages = server.request_approval(
        session_id=client.session_id or "",
        task_id=task_id,
        action_id="conformance-action",
        permission="portfolio.write",
        reason="conformance approval",
    )
    request = request_messages[1]
    response = client.respond_approval(request["requestId"], "approved", task_id=task_id)
    _check(result, "approval_event_emitted", request_messages[0]["eventType"] == "approval.requested")
    _check(result, "server_request_emitted", request["messageType"] == "server_request")
    _check(result, "approval_resolved", response.events[0].payload["decision"] == "approved")
    duplicate = client.respond_approval(request["requestId"], "approved", task_id=task_id)
    _check(result, "duplicate_response_is_idempotent", duplicate.ack.payload["request"]["status"] == "resolved")
    recovery_messages = server.request_runtime_approval(task_id, {
        "approvalId": "conformance-recovery",
        "kind": "tool_execution_unknown",
        "tool": "portfolio.write",
        "actionId": "conformance-recovery-action",
        "options": ["mark_succeeded", "allow_retry"],
    })
    recovery_request = recovery_messages[1]
    recovery_response = client.respond_approval(
        recovery_request["requestId"], "allow_retry", task_id=task_id,
    )
    _check(result, "recovery_server_request_emitted", (
        recovery_request["messageType"] == "server_request"
        and recovery_request["payload"]["kind"] == "tool_execution_unknown"
    ))
    _check(result, "recovery_decision_preserved", (
        recovery_response.events[0].payload["decision"] == "allow_retry"
    ))
    recovery_duplicate = client.respond_approval(
        recovery_request["requestId"], "allow_retry", task_id=task_id,
    )
    _check(result, "recovery_duplicate_is_idempotent", (
        recovery_duplicate.ack.payload["request"]["status"] == "resolved"
    ))
    result.observations.append({
        "requestId": request["requestId"], "decision": "approved",
        "recoveryRequestId": recovery_request["requestId"],
        "recoveryDecision": "allow_retry",
    })
    return result


def _session_lifecycle_case(server: AppServer) -> ConformanceCaseResult:
    result = ConformanceCaseResult("session_lifecycle")
    client = _new_client(server)
    client.open_session(title="lifecycle")
    client.submit({"text": "snapshot"})
    archived = client.archive_session()
    _check(result, "archive_transitions_status", archived.ack.payload["session"]["status"] == "archived")
    try:
        client.submit({"text": "rejected"})
        accepted_while_archived = True
    except Exception:
        accepted_while_archived = False
    _check(result, "archive_blocks_new_task", not accepted_while_archived)
    resumed = client.resume_session()
    _check(result, "resume_reactivates_session", resumed.ack.payload["session"]["status"] == "active")
    cloned = client.clone_session()
    clone_tasks = cloned.ack.payload["tasks"]
    _check(result, "clone_creates_active_session", cloned.ack.payload["session"]["status"] == "active")
    _check(result, "clone_does_not_reuse_run", all(task["runId"] is None for task in clone_tasks))
    result.observations.append({"cloneTaskCount": len(clone_tasks)})
    return result


def _resync_case(server: AppServer) -> ConformanceCaseResult:
    result = ConformanceCaseResult("retained_event_resync")
    client = _new_client(server)
    client.open_session(title="resync")
    task_id = client.submit({"text": "resync"}).ack.payload["task"]["taskId"]
    server.store.append_event(task_id, "task.progress", {"step": 2})
    events = getattr(server.store, "events", None)
    if not isinstance(events, dict):
        _check(result, "store_supports_gap_fixture", False, "conformance fixture requires mutable event store")
        return result
    del events[task_id][0]
    try:
        client.subscribe(task_id, after_sequence=0)
        resync_raised = False
    except ResyncRequired as exc:
        resync_raised = True
        result.observations.append({"earliestSequence": exc.response.ack.payload.get("earliestSequence")})
    _check(result, "cursor_gap_raises_resync", resync_raised)
    return result


_CASES: tuple[tuple[str, Callable[[AppServer], ConformanceCaseResult]], ...] = (
    ("initialize_capabilities", _initialize_case),
    ("command_idempotency", _idempotency_case),
    ("event_order_and_cursor", _event_cursor_case),
    ("approval_server_request", _approval_case),
    ("session_lifecycle", _session_lifecycle_case),
    ("retained_event_resync", _resync_case),
)


def run_conformance_suite(
    server_factory: Callable[[], AppServer] | None = None,
) -> ConformanceReport:
    """Run every deterministic LASP scenario in an isolated App Server."""

    factory = server_factory or (lambda: AppServer(InMemoryProtocolStore()))
    cases: list[ConformanceCaseResult] = []
    for _name, scenario in _CASES:
        try:
            cases.append(scenario(factory()))
        except Exception as exc:  # noqa: BLE001 - report scenario failure, don't abort suite
            cases.append(
                ConformanceCaseResult(
                    _name,
                    checks=[ConformanceCheck(_name, False, f"unexpected {type(exc).__name__}: {exc}")],
                )
            )
    return ConformanceReport(cases)


def run_transport_matrix() -> TransportMatrixReport:
    """Verify that every public transport preserves one LASP journey.

    The matrix uses loopback adapters, so it is deterministic and does not
    require a running network service.  It is intentionally separate from
    the protocol scenario suite: the scenario suite validates semantics while
    this matrix validates that each boundary reaches those semantics.
    """

    rows = [
        _matrix_row("in_process", _in_process_row),
        _matrix_row("jsonl", _jsonl_row),
        _matrix_row("websocket", _websocket_row),
        _matrix_row("legacy_rest_sse_adapter", _legacy_adapter_row),
    ]
    return TransportMatrixReport(rows)


__all__ = [
    "ConformanceCaseResult",
    "ConformanceCheck",
    "ConformanceReport",
    "TransportMatrixReport",
    "TransportMatrixRow",
    "run_conformance_suite",
    "run_transport_matrix",
]
