"""LumaVest 的受保护业务 workflow 定义。

这里仅描述拓扑和安全不变量；节点 handler 由 orchestrator adapter 注入，避免
runtime 基础层反向依赖具体的投研实现。
"""

from __future__ import annotations

from typing import Callable

from .protocol import NodeResult, RunState
from .workflow import Workflow, WorkflowNode
from .contracts import GRAPH_SCHEMA_VERSION, graph_content_hash

CANONICAL_GRAPH_VERSION = "1"
CANONICAL_GRAPH_CONTRACT = {
    "ingest": {
        "entry": "recognize_image", "terminal": ("refresh_snapshot",),
        "edges": {
            "recognize_image": ("normalize_positions",),
            "normalize_positions": ("validate_payload",),
            "validate_payload": ("preview",), "preview": ("approval_required",),
            "approval_required": ("commit",), "commit": ("refresh_snapshot",),
            "refresh_snapshot": (),
        },
    },
    "research": {
        "entry": "context_builder", "terminal": ("persist_and_stream",),
        "edges": {
            "context_builder": ("casting",), "casting": ("fanout_analysts",),
            "fanout_analysts": ("evidence_gate",), "evidence_gate": ("debate_gate",),
            "debate_gate": ("debate_arena", "risk_roundtable"),
            "debate_arena": ("risk_roundtable",), "risk_roundtable": ("synthesizer",),
            "synthesizer": ("validate_widgets",), "validate_widgets": ("persist_and_stream",),
            "persist_and_stream": (),
        },
    },
}
CANONICAL_GRAPH_CONTENT_HASH = graph_content_hash(
    "lumavest", CANONICAL_GRAPH_VERSION, CANONICAL_GRAPH_CONTRACT,
)


def _placeholder(_state: RunState) -> NodeResult:
    """未配置业务依赖时的安全失败 handler。"""
    return NodeResult()


def _make_nodes(names: tuple[str, ...], handlers: dict[str, Callable] | None = None) -> dict[str, WorkflowNode]:
    handlers = handlers or {}
    return {
        name: WorkflowNode(name, handlers.get(name, _placeholder),
                           next_nodes=(names[i + 1],) if i + 1 < len(names) else ())
        for i, name in enumerate(names)
    }


def build_ingest_workflow(handlers: dict[str, Callable] | None = None) -> Workflow:
    names = (
        "recognize_image",
        "normalize_positions",
        "validate_payload",
        "preview",
        "approval_required",
        "commit",
        "refresh_snapshot",
    )
    workflow = Workflow("ingest", names[0], terminal_nodes={names[-1]})
    for node in _make_nodes(names, handlers).values():
        workflow.add_node(node)
    return workflow


def build_research_workflow(handlers: dict[str, Callable] | None = None) -> Workflow:
    names = (
        "context_builder", "casting", "fanout_analysts", "evidence_gate",
        "debate_gate", "debate_arena", "risk_roundtable", "synthesizer",
        "validate_widgets", "persist_and_stream",
    )
    workflow = Workflow("research", names[0], terminal_nodes={names[-1]})
    nodes = _make_nodes(names, handlers)
    nodes["debate_gate"] = WorkflowNode(
        "debate_gate", nodes["debate_gate"].handler,
        next_nodes=("debate_arena", "risk_roundtable"),
    )
    nodes["debate_arena"] = WorkflowNode(
        "debate_arena", nodes["debate_arena"].handler,
        next_nodes=("risk_roundtable",),
    )
    for node in nodes.values():
        workflow.add_node(node)
    return workflow


def build_canonical_workflows(*, ingest_handlers: dict[str, Callable] | None = None,
                              research_handlers: dict[str, Callable] | None = None) -> dict[str, Workflow]:
    """Build the sole runtime workflow topology used by all adapters."""
    workflows = {
        "ingest": build_ingest_workflow(ingest_handlers),
        "research": build_research_workflow(research_handlers),
    }
    validate_canonical_workflows(workflows)
    return workflows


def validate_canonical_workflows(workflows: dict[str, Workflow]) -> None:
    """Fail fast when a runtime workflow diverges from the graph contract."""
    if set(workflows) != set(CANONICAL_GRAPH_CONTRACT):
        raise ValueError("canonical workflow set does not match graph contract")
    for workflow_id, contract in CANONICAL_GRAPH_CONTRACT.items():
        workflow = workflows[workflow_id]
        expected_edges = contract["edges"]
        if workflow.entry_node != contract["entry"]:
            raise ValueError(f"{workflow_id} entry node diverges from graph contract")
        if workflow.terminal_nodes != set(contract["terminal"]):
            raise ValueError(f"{workflow_id} terminal nodes diverge from graph contract")
        if set(workflow.nodes) != set(expected_edges):
            raise ValueError(f"{workflow_id} node set diverges from graph contract")
        for node_id, expected_next in expected_edges.items():
            if workflow.nodes[node_id].next_nodes != expected_next:
                raise ValueError(f"{workflow_id}.{node_id} edges diverge from graph contract")


def workflow_stage_order(workflow: Workflow) -> tuple[str, ...]:
    """Return declared canonical topology order, including conditional branches."""
    for node in workflow.nodes.values():
        for next_node in node.next_nodes:
            if next_node not in workflow.nodes:
                raise ValueError(f"invalid workflow topology at node: {next_node}")
    if workflow.entry_node not in workflow.nodes:
        raise ValueError(f"invalid workflow entry node: {workflow.entry_node}")
    return tuple(workflow.nodes)


INGEST_REQUIRED_NODES = frozenset({
    "recognize_image", "validate_payload", "preview", "approval_required", "commit", "refresh_snapshot",
})
RESEARCH_REQUIRED_NODES = frozenset({
    "context_builder", "evidence_gate", "debate_gate", "debate_arena",
    "risk_roundtable", "synthesizer", "validate_widgets", "persist_and_stream",
})


__all__ = [
    "INGEST_REQUIRED_NODES", "RESEARCH_REQUIRED_NODES",
    "build_ingest_workflow", "build_research_workflow",
    "build_canonical_workflows",
    "CANONICAL_GRAPH_VERSION", "CANONICAL_GRAPH_CONTRACT", "validate_canonical_workflows",
    "CANONICAL_GRAPH_CONTENT_HASH", "GRAPH_SCHEMA_VERSION", "workflow_stage_order",
]
