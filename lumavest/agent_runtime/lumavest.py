"""LumaVest 混合 Agent runtime 的装配入口。"""

from __future__ import annotations

from typing import Any, Callable

from .dependencies import RuntimeDependencies
from .ingest_nodes import make_ingest_nodes
from .ingest_validation import validate_payload
from .ingest_commit import commit_preview
from .ingest_recognition import recognize_preview
from .research_nodes import make_research_nodes
from .research_context import load_research_context
from .research_service import analyze_research
from .hybrid import HybridRuntime
from .planner import DynamicPlanner, PlannerPolicy
from .registry import build_default_registry, build_configured_registry
from .tool_adapter import RegistryToolExecutor
from .workflow import WorkflowRuntime
from .lifecycle import NodeExecutor, NodePolicy
from .persistence import PersistenceHooks
from .trace import TraceRecorder
from .approval import ApprovalPolicy
from .policy_engine import PolicyDecisionEngine
from .execution import ExecutionEnvironment, ExecutionEnvironmentRegistry
from .execution import AsyncTaskCoordinator
from .metadata import canonical_runtime_metadata
from lumavest.tools.process_policy import ProcessExecutionPolicy
from pathlib import Path


def build_lumavest_runtime(
    *,
    planner_decide: Callable[[dict[str, Any]], Any],
    dependencies: RuntimeDependencies | None = None,
    tools: set[str] | None = None,
    execute_tool: Callable | None = None,
    checkpoint: Callable | None = None,
    persistence: PersistenceHooks | None = None,
    cfg: Any | None = None,
    graph_version: str = "1",
    tracer: TraceRecorder | None = None,
    cancel_requested: Callable[[], bool] | None = None,
    node_policies: dict[str, NodePolicy] | None = None,
    runtime_metadata: dict[str, Any] | None = None,
    execution_environment: ExecutionEnvironment | None = None,
    async_tasks: AsyncTaskCoordinator | None = None,
    execution_environment_registry: ExecutionEnvironmentRegistry | None = None,
) -> HybridRuntime:
    """构造混合 runtime；所有外部依赖由调用方注入。"""
    registry = build_configured_registry(cfg) if cfg is not None else build_default_registry(tools=tools)
    dependencies = dependencies or RuntimeDependencies()
    dependencies = RuntimeDependencies(
        recognize_preview=dependencies.recognize_preview or recognize_preview,
        validate_payload=dependencies.validate_payload or validate_payload,
        commit_preview=dependencies.commit_preview or commit_preview,
        run_analysis=dependencies.run_analysis or analyze_research,
        load_research_context=dependencies.load_research_context or load_research_context,
    )
    ingest = registry.workflows["ingest"]
    research = registry.workflows["research"]
    for node_id, handler in make_ingest_nodes(dependencies).items():
        ingest.nodes[node_id] = type(ingest.nodes[node_id])(
            node_id, handler, ingest.nodes[node_id].next_nodes, ingest.nodes[node_id].required,
            ingest.nodes[node_id].async_handler,
        )
    for node_id, handler in make_research_nodes(dependencies).items():
        research.nodes[node_id] = type(research.nodes[node_id])(
            node_id, handler, research.nodes[node_id].next_nodes, research.nodes[node_id].required,
            research.nodes[node_id].async_handler,
        )
    context_cfg = getattr(cfg, "context", None)
    for configured_node in getattr(context_cfg, "async_nodes", ()) or ():
        workflow_id, separator, node_id = str(configured_node).partition(".")
        workflow = registry.workflows.get(workflow_id)
        if not separator or workflow is None or node_id not in workflow.nodes:
            raise ValueError(f"unknown async workflow node: {configured_node}")
        node = workflow.nodes[node_id]
        workflow.nodes[node_id] = type(node)(
            node.id, node.handler, node.next_nodes, node.required,
            node.async_handler or node.handler,
        )
    # skill_metadata = full enabled catalog (trace / resume versions).
    # Hard constraints are resolved per-turn in HybridRuntime from query/skillId.
    skill_metadata = tuple({"id": str(getattr(skill, "id", "")), "version": str(getattr(skill, "version", ""))}
                           for skill in registry.skills if getattr(skill, "id", ""))
    skills = tuple(skill for skill in registry.skills if getattr(skill, "id", ""))
    extensions_cfg = getattr(cfg, "extensions", None)
    max_permission = str(getattr(extensions_cfg, "max_permission", "network"))
    approval_policy = ApprovalPolicy(
        max_permission=max_permission,
        approval_timeout_sec=float(getattr(extensions_cfg, "approval_timeout_sec", 900.0)),
        deny_trade=bool(getattr(extensions_cfg, "deny_trade", True)),
    )
    process_policy = ProcessExecutionPolicy(
        Path.cwd().resolve(),
        sandbox_mode=str(getattr(context_cfg, "execution_sandbox", "policy")),
        network_mode=str(getattr(context_cfg, "execution_network", "inherit")),
        memory_limit_mb=getattr(context_cfg, "execution_memory_mb", None),
        cpu_limit_sec=getattr(context_cfg, "execution_cpu_sec", None),
    )
    policy_engine = PolicyDecisionEngine(
        approval_policy, policy_version=f"policy-{graph_version}",
        execution_policy=process_policy,
    )
    executor = execute_tool or (
        RegistryToolExecutor(registry.tool_registry, max_permission=max_permission,
                             tracer=tracer, approval_policy=approval_policy,
                             policy_engine=policy_engine)
        if registry.tool_registry else None
    )
    if tracer and persistence and persistence.save_trace is None:
        tracer.sink = persistence.trace
    default_policy = NodePolicy(
        timeout_sec=float(getattr(context_cfg, "node_timeout_sec", 60)),
        max_attempts=int(getattr(context_cfg, "node_max_attempts", 1)),
    )
    policies = {
        node_id: default_policy
        for workflow in registry.workflows.values()
        for node_id in workflow.nodes
    }
    configured_policies = getattr(context_cfg, "node_policies", {}) or {}
    for key, raw in configured_policies.items():
        data = raw.model_dump() if hasattr(raw, "model_dump") else dict(raw)
        requires_hard_timeout = bool(data.get("requires_hard_timeout", False))
        requires_hard_cancel = bool(data.get("requires_hard_cancel", False))
        execution_environment = data.get("execution_environment")
        if (requires_hard_timeout or requires_hard_cancel) and not execution_environment:
            # Wire hard-boundary nodes to process isolation by default; NodeExecutor
            # still fail-closes if the selected environment lacks the capability.
            execution_environment = "isolated-process"
        policy = NodePolicy(
            timeout_sec=float(data.get("timeout_sec", default_policy.timeout_sec)),
            max_attempts=int(data.get("max_attempts", default_policy.max_attempts)),
            retryable_errors=tuple(data.get("retryable_errors") or ()),
            retry_backoff_sec=float(data.get("retry_backoff_sec", 0.0)),
            idempotent=bool(data.get("idempotent", True)),
            cancellable=bool(data.get("cancellable", True)),
            permission_ceiling=data.get("permission_ceiling"),
            requires_hard_timeout=requires_hard_timeout,
            requires_hard_cancel=requires_hard_cancel,
            execution_environment=execution_environment,
            heartbeat_interval_sec=float(data.get("heartbeat_interval_sec", 5.0)),
        )
        # Accept both ``node`` and canonical ``workflow.node`` keys.
        target = key.split(".", 1)[1] if "." in key else key
        if "." in key:
            workflow_name, target = key.split(".", 1)
            if workflow_name in registry.workflows and target in registry.workflows[workflow_name].nodes:
                policies[target] = policy
        elif target in policies:
            policies[target] = policy
    if node_policies:
        policies.update(node_policies)
    planner_policy = PlannerPolicy(
        max_turns=int(getattr(context_cfg, "max_turns", 32)),
    )
    metadata = dict(runtime_metadata or {})
    metadata.setdefault("toolVersions", {
        spec.id: str(getattr(spec, "version", ""))
        for spec in (registry.tool_registry.all_specs() if registry.tool_registry else ())
    })
    metadata.setdefault("skillVersions", {
        item["id"]: item.get("version", "") for item in skill_metadata
    })
    metadata = canonical_runtime_metadata(metadata)
    return HybridRuntime(
        planner=DynamicPlanner(planner_decide, registry.guard, planner_policy),
        workflows=registry.workflows,
        execute_tool=executor or (lambda action, state: (_ for _ in ()).throw(RuntimeError("tool executor is not configured"))),
        checkpoint=checkpoint,
        persistence=persistence,
        workflow_runtime=WorkflowRuntime(
            policies=policies,
            executor=NodeExecutor(cancel_requested=cancel_requested, environment=execution_environment,
                                  environment_registry=execution_environment_registry),
            tracer=tracer,
            policy_engine=policy_engine,
            async_tasks=async_tasks,
        ),
        graph_version=graph_version,
        tracer=tracer,
        skill_metadata=skill_metadata,
        skills=skills,
        runtime_metadata=metadata,
        max_planner_turns=planner_policy.max_turns,
        async_tasks=async_tasks,
        available_tools=frozenset(spec.id for spec in registry.tool_registry.all_specs()) if registry.tool_registry else frozenset(tools or set()),
    )


__all__ = ["build_lumavest_runtime"]
