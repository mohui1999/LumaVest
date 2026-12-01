"""LumaVest bidirectional App Server.

The package contains the transport-neutral LASP protocol, in-memory control
plane, runtime bridge and legacy REST control adapters.
"""

from .connection import JsonlConnection
from .conformance import (
    ConformanceCaseResult,
    ConformanceCheck,
    ConformanceReport,
    TransportMatrixReport,
    TransportMatrixRow,
    run_conformance_suite,
    run_transport_matrix,
)
from .client import (
    AsyncAppServerClient,
    AsyncClientTransport,
    AppServerClient,
    ClientError,
    ClientResponse,
    InProcessTransport,
    JsonlClientTransport,
    ResyncRequired,
    WebSocketClientTransport,
)
from .compatibility import LegacyCommandAdapter
from .protocol import (
    LASP_VERSION,
    Envelope,
    ProtocolError,
    decode_line,
    encode_line,
)
from .server import AppServer, IntentStage, SERVER_CAPABILITIES
from .sqlite_store import SqliteProtocolStore
from .runtime_sync import sync_run_events_to_lasp
from .session_coordinator import SessionCoordinator, Subscription
from .websocket import ConnectionRateLimiter, WebSocketConnection
from .runtime_controller import RuntimeController, RuntimeHandle, RuntimeLeaseBusy
from .runtime_store import ProtocolRuntimeStore, RuntimeStore
from .store import InMemoryProtocolStore, PendingRequest, SessionRecord, TaskRecord
from .metrics import render_prometheus
from .governance import (
    AuthorizationAuditRecord,
    SLOConfig,
    SLORecorder,
    TenantAlertRouter,
    audit_record_hash,
    build_slo_recorder,
    decode_audit_cursor,
    encode_audit_cursor,
    tenant_key,
    verify_audit_chain,
)
from .authorization import (
    AuthorizationContext,
    AuthorizationDecision,
    AuthorizationDenied,
    AuthorizationPolicy,
    COMMAND_SCOPES,
    TenantAuthorizationPolicy,
)
from .identity import (
    BearerIdentityProvider,
    IdentityError,
    JwtBearerIdentityProvider,
    StaticBearerIdentityProvider,
    build_identity_provider,
)
from .broker import (
    EventBroker,
    InMemoryEventBroker,
    NATSEventBroker,
    NATSAsyncClientBridge,
    RedisEventBroker,
    build_event_broker,
)
from .audit_archive import (
    AuditArchiveReceipt,
    AuditArchiveSink,
    HttpWormAuditArchiveSink,
    LocalJsonlAuditArchiveSink,
    archive_batch_hash,
    build_audit_archive_sink,
    load_local_jsonl_archive,
    verify_local_jsonl_archive,
)

__all__ = [
    "AppServer",
    "IntentStage",
    "Envelope",
    "InMemoryProtocolStore",
    "JsonlConnection",
    "ConformanceCaseResult",
    "ConformanceCheck",
    "ConformanceReport",
    "TransportMatrixReport",
    "TransportMatrixRow",
    "run_conformance_suite",
    "run_transport_matrix",
    "AppServerClient",
    "AsyncAppServerClient",
    "AsyncClientTransport",
    "ClientError",
    "ClientResponse",
    "InProcessTransport",
    "JsonlClientTransport",
    "ResyncRequired",
    "WebSocketClientTransport",
    "LegacyCommandAdapter",
    "LASP_VERSION",
    "PendingRequest",
    "ProtocolError",
    "RuntimeController",
    "RuntimeHandle",
    "RuntimeLeaseBusy",
    "ProtocolRuntimeStore",
    "RuntimeStore",
    "SqliteProtocolStore",
    "sync_run_events_to_lasp",
    "SessionCoordinator",
    "Subscription",
    "WebSocketConnection",
    "ConnectionRateLimiter",
    "SessionRecord",
    "SERVER_CAPABILITIES",
    "TaskRecord",
    "EventBroker",
    "InMemoryEventBroker",
    "RedisEventBroker",
    "NATSEventBroker",
    "NATSAsyncClientBridge",
    "build_event_broker",
    "render_prometheus",
    "AuthorizationAuditRecord",
    "SLOConfig",
    "SLORecorder",
    "TenantAlertRouter",
    "audit_record_hash",
    "build_slo_recorder",
    "decode_audit_cursor",
    "encode_audit_cursor",
    "tenant_key",
    "verify_audit_chain",
    "AuthorizationContext",
    "AuthorizationDecision",
    "AuthorizationDenied",
    "AuthorizationPolicy",
    "COMMAND_SCOPES",
    "TenantAuthorizationPolicy",
    "BearerIdentityProvider",
    "IdentityError",
    "JwtBearerIdentityProvider",
    "StaticBearerIdentityProvider",
    "build_identity_provider",
    "AuditArchiveReceipt",
    "AuditArchiveSink",
    "HttpWormAuditArchiveSink",
    "LocalJsonlAuditArchiveSink",
    "archive_batch_hash",
    "build_audit_archive_sink",
    "load_local_jsonl_archive",
    "verify_local_jsonl_archive",
    "decode_line",
    "encode_line",
]
