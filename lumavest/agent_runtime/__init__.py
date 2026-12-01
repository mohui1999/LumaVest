"""通用 Agent runtime 基础契约。

这一层只负责把动态 Action、固定 Workflow 和执行状态抽象出来；具体的
LLM、工具、SSE 与数据库适配留给上层接入。
"""

from .protocol import (Action, ActionKind, AgentEvent, Approval, CommandAck, Item, NodeResult,
                       ProtocolError, Run, RunState, Turn, ToolCallEnvelope,
                       ToolResultEnvelope, event_to_item)
from .guard import GuardResult, PlannerGuard
from .workflow import Workflow, WorkflowNode, WorkflowRuntime
from .planner import DynamicPlanner, PlannerDecision, PlannerError, PlannerPolicy
from .workflows import (
    INGEST_REQUIRED_NODES, RESEARCH_REQUIRED_NODES,
    build_ingest_workflow, build_research_workflow, workflow_stage_order,
    build_canonical_workflows,
    CANONICAL_GRAPH_VERSION, CANONICAL_GRAPH_CONTRACT, CANONICAL_GRAPH_CONTENT_HASH,
    GRAPH_SCHEMA_VERSION, validate_canonical_workflows,
)
from .contracts import (
    ACTION_KINDS, ACTION_SCHEMA_VERSION, ActionEnvelope, CHECKPOINT_SCHEMA_VERSION,
    CONTRACT_VERSION, ContractError, EVENT_SCHEMA_VERSION, ITEM_SCHEMA_VERSION,
    TOOL_CALL_SCHEMA_VERSION, TOOL_RESULT_SCHEMA_VERSION, TRACE_SCHEMA_VERSION,
    action_identity, canonical_json, content_hash, graph_content_hash,
    validate_contract_version,
)
from .registry import RuntimeRegistry, build_default_registry, build_configured_registry
from .tool_adapter import RegistryToolExecutor
from .approval import ApprovalDecision, ApprovalPolicy, normalize_permission
from .policy_engine import PolicyDecisionEngine
from .financial_audit_gate import (
    FinancialAuditGate, FinancialAuditGateError, FinancialAuditStep,
    FinancialOpClass, GateReadiness, default_financial_audit_gate,
)
from .financial_confirm import seal_human_ledger_confirm
from .side_effects import SideEffectPolicyError, SideEffectRequest, authorize_side_effect
from lumavest.policy import PolicyDecision
from .hybrid import HybridRuntime
from .dependencies import RuntimeDependencies
from .ingest_nodes import make_ingest_nodes
from .ingest_validation import validate_payload
from .ingest_commit import commit_preview, gated_ledger_commit
from .ingest_recognition import recognize_preview
from .ingest_preview import edit_preview
from .research_nodes import make_research_nodes
from .research_service import analyze_research, make_analyze_research
from .llm_persona import fanout_llm_reports, gateway_usable
from .query_service import execute_query
from .planner_adapter import make_planner_decider
from .intent_plan import make_intent_decider, plan_from_intent
from .persistence import PersistenceHooks
from .checkpoint import (CheckpointEnvelope, to_persisted_status, to_runtime_status,
                         transition_id, validate_checkpoint_contract,
                         validate_dependency_versions, validate_graph_version)
from .agent_store_adapter import AgentStoreAdapter
from .lifecycle import NodeExecutor, NodePolicy, NodeCancelled, NodeTimedOut
from .execution import (ExecutionEnvironment, ExecutionError, ExecutionTimeout,
                        LocalExecutionEnvironment, ProcessExecutionEnvironment,
                        ExecutionEnvironmentRegistry, default_execution_environment_registry,
                        WorkerExecutionEnvironment,
                        AsyncExecutionEnvironment, ExecutionTask,
                        InMemoryAsyncExecutionEnvironment, recover_execution_task,
                        cancel_execution_task, AsyncTaskCoordinator,
                        SqliteAsyncExecutionEnvironment, QueuedSqliteAsyncExecutionEnvironment,
                        DurableTaskWorker, HttpDurableTaskWorker, HttpWorkerRunner,
                        WorkerDispatch, WorkerOperationRegistry,
                        build_execution_environment)
from .metadata import canonical_runtime_metadata
from .trace import (OTLPBatchingTransport, OTLPHTTPTransport, OTLPTraceExporter,
                    OTLPMetricsExporter, PeriodicOTLPMetricsExporter, TraceExporter, TraceRecorder,
                    TraceSpan, build_metrics_exporter, build_trace_recorder, digest)
from .observability import (AlertmanagerHTTPTransport, AlertmanagerNotifier, ObservabilityFanout,
                            PrometheusRemoteWriteExporter, PrometheusRemoteWriteHTTPTransport,
                            build_observability_exporter, encode_remote_write)
from .semantic import CAPABILITIES, SemanticEnvelope, attach_semantic_envelope, build_semantic_envelope
from .replay import (ExecutionReplay, ProductionReplay, ReplaySpan, normalize_otlp_spans,
                     replay_execution, replay_production, replay_trace)
from .context import RunContext, prepare_run_context
from .eval import (TrajectoryCase, TrajectoryReport, EvalSummary, ScriptedPlanner,
                   evaluate_trajectory, evaluate_production_run, load_trajectory_cases,
                   run_trajectory_case, run_eval_suite, run_eval_file)
from .lumavest import build_lumavest_runtime
from .graph_lint import lint_canonical_graph
from .architecture_lint import lint_agent_architecture
from .run_view import RunView
from .harness import (ApprovalRecord, LifecycleError, RunAttempt, digest_action,
                      transition, APPROVAL_STATUSES, RUN_STATUSES,
                      SESSION_STATUSES, TASK_STATUSES)

__all__ = [
    "Action", "ActionKind", "AgentEvent", "NodeResult", "RunState",
    "ToolCallEnvelope", "ToolResultEnvelope", "Item", "Turn", "Run", "Approval", "CommandAck",
    "ProtocolError", "event_to_item",
    "GuardResult", "PlannerGuard", "Workflow", "WorkflowNode",
    "WorkflowRuntime",
    "DynamicPlanner", "PlannerDecision", "PlannerError", "PlannerPolicy",
    "INGEST_REQUIRED_NODES", "RESEARCH_REQUIRED_NODES",
    "build_ingest_workflow", "build_research_workflow", "build_canonical_workflows",
    "CANONICAL_GRAPH_VERSION", "CANONICAL_GRAPH_CONTRACT", "validate_canonical_workflows",
    "CANONICAL_GRAPH_CONTENT_HASH", "GRAPH_SCHEMA_VERSION",
    "workflow_stage_order",
    "ACTION_KINDS", "ACTION_SCHEMA_VERSION", "ActionEnvelope", "CHECKPOINT_SCHEMA_VERSION",
    "CONTRACT_VERSION", "ContractError", "EVENT_SCHEMA_VERSION", "ITEM_SCHEMA_VERSION",
    "TOOL_CALL_SCHEMA_VERSION", "TOOL_RESULT_SCHEMA_VERSION", "TRACE_SCHEMA_VERSION",
    "action_identity", "canonical_json", "content_hash", "graph_content_hash",
    "validate_contract_version",
    "RuntimeRegistry", "build_default_registry",
    "build_configured_registry", "RegistryToolExecutor", "PolicyDecision", "ApprovalDecision", "ApprovalPolicy",
    "normalize_permission", "PolicyDecisionEngine",
    "FinancialAuditGate", "FinancialAuditGateError", "FinancialAuditStep",
    "FinancialOpClass", "GateReadiness", "default_financial_audit_gate",
    "seal_human_ledger_confirm",
    "SideEffectPolicyError",
    "SideEffectRequest", "authorize_side_effect",
    "HybridRuntime",
    "RuntimeDependencies", "make_ingest_nodes", "make_research_nodes", "analyze_research",
    "make_analyze_research", "fanout_llm_reports", "gateway_usable",
    "execute_query", "make_planner_decider", "make_intent_decider", "plan_from_intent",
    "validate_payload", "commit_preview", "gated_ledger_commit", "recognize_preview", "edit_preview",
    "PersistenceHooks",
    "CheckpointEnvelope",
    "to_persisted_status", "to_runtime_status",
    "validate_graph_version",
    "validate_checkpoint_contract",
    "transition_id",
    "validate_dependency_versions",
    "AgentStoreAdapter",
    "NodeExecutor", "NodePolicy", "NodeCancelled", "NodeTimedOut",
    "ExecutionEnvironment", "ExecutionEnvironmentRegistry",
    "default_execution_environment_registry", "ExecutionError", "ExecutionTimeout",
    "WorkerExecutionEnvironment",
    "LocalExecutionEnvironment", "ProcessExecutionEnvironment",
    "build_execution_environment",
    "AsyncExecutionEnvironment", "ExecutionTask", "InMemoryAsyncExecutionEnvironment",
    "recover_execution_task", "cancel_execution_task",
    "AsyncTaskCoordinator", "SqliteAsyncExecutionEnvironment", "QueuedSqliteAsyncExecutionEnvironment", "DurableTaskWorker",
    "HttpDurableTaskWorker", "HttpWorkerRunner", "WorkerDispatch", "WorkerOperationRegistry",
    "canonical_runtime_metadata",
    "TraceRecorder", "TraceSpan", "TraceExporter", "OTLPTraceExporter", "OTLPMetricsExporter", "PeriodicOTLPMetricsExporter", "OTLPHTTPTransport",
    "OTLPBatchingTransport",
    "build_trace_recorder", "build_metrics_exporter", "digest",
    "AlertmanagerHTTPTransport", "AlertmanagerNotifier", "ObservabilityFanout",
    "PrometheusRemoteWriteExporter", "PrometheusRemoteWriteHTTPTransport",
    "build_observability_exporter", "encode_remote_write",
    "CAPABILITIES", "SemanticEnvelope", "attach_semantic_envelope", "build_semantic_envelope",
    "ReplaySpan", "ExecutionReplay", "ProductionReplay", "normalize_otlp_spans", "replay_trace", "replay_execution", "replay_production",
    "RunContext", "prepare_run_context",
    "TrajectoryCase", "TrajectoryReport", "evaluate_trajectory", "evaluate_production_run",
    "EvalSummary", "run_eval_suite",
    "run_eval_file",
    "ScriptedPlanner",
    "load_trajectory_cases",
    "run_trajectory_case",
    "build_lumavest_runtime",
    "lint_canonical_graph",
    "lint_agent_architecture",
    "RunView",
    "ApprovalRecord", "LifecycleError", "RunAttempt", "digest_action", "transition",
    "APPROVAL_STATUSES", "RUN_STATUSES", "SESSION_STATUSES", "TASK_STATUSES",
]
