"""混合编排的默认能力注册表。

DynamicPlanner 只接触这里暴露的名字；workflow 的内部节点仍由
WorkflowRuntime 负责，避免动态层直接操纵业务图。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .guard import PlannerGuard
from .workflow import Workflow
from lumavest.tools import ToolRegistry
from .workflows import build_canonical_workflows


@dataclass(frozen=True)
class RuntimeRegistry:
    workflows: dict[str, Workflow]
    guard: PlannerGuard
    tool_registry: ToolRegistry | None = None
    skills: tuple[Any, ...] = ()


def build_default_registry(*, tools: set[str] | None = None) -> RuntimeRegistry:
    workflows = build_canonical_workflows()
    guard = PlannerGuard(
        tools=tools or set(),
        workflows=workflows,
        protected_workflows={"ingest", "research"},
    )
    return RuntimeRegistry(workflows=workflows, guard=guard)


def build_configured_registry(cfg: Any | None = None) -> RuntimeRegistry:
    """使用 extensions 的真实装配链，包含 builtin、MCP 和启用 Skill。"""
    from lumavest.extensions import build_registry, enabled_skills
    configured = cfg
    tool_registry = build_registry(configured)
    skills = tuple(enabled_skills(configured))
    workflows = build_canonical_workflows()
    tool_ids = {spec.id for spec in tool_registry.all_specs()}
    guard = PlannerGuard(
        tools=tool_ids, workflows=workflows, protected_workflows=set(workflows),
        tool_schemas={spec.id: spec.parameters for spec in tool_registry.all_specs()},
        skill_tools={tool for skill in skills for tool in getattr(skill, "declares_tools", ())},
    )
    return RuntimeRegistry(workflows, guard, tool_registry, skills)


__all__ = ["RuntimeRegistry", "build_default_registry", "build_configured_registry"]
