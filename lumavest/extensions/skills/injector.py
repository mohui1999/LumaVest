"""Skill 注入 —— 命中触发词时**改编排参数**，而不是改工具注册表。

MCP 是「加能力」，Skill 是「教怎么用」。所以这里只做三件事：

1. 把命中的 Skill 的 ``system_prompt`` 追加到相关 Agent 的提示词（优先级：Skill > Agent 默认）；
2. 把 ``declares_tools`` 并进该 Agent 的工具 allowlist（工具本身仍受统一权限管控）；
3. 把 ``expected_widgets`` 作为输出约束交给校验层。

硬约束（权限天花板 / widget 校验）**只**对本次激活的 Skill 生效，
绝不能把全部已启用 Skill 做成全局门闩。
"""

from __future__ import annotations

from typing import Any

from lumavest.extensions.skills.manifest import SkillManifest

MAX_PROMPT_CHARS = 6000

# Skill id → 默认栅格配方（命中时写入 run state，供 research 收口使用）
SKILL_GRID_RECIPES: dict[str, str] = {
    "finance-financial-report-analysis": "earnings-desk",
}


def match(skills: list[SkillManifest], query: str) -> list[SkillManifest]:
    """按触发词命中 Skill（复用零成本关键词路由的思路，不额外调 LLM）。"""
    out: list[SkillManifest] = []
    for skill in skills:
        matcher = getattr(skill, "matches", None)
        if callable(matcher) and matcher(query):
            out.append(skill)
    return out


def activate(
    skills: list[SkillManifest],
    query: str = "",
    *,
    skill_id: str = "",
) -> list[SkillManifest]:
    """解析本轮应生效的 Skill。

    优先级：
    1. 路由/意图显式给出的 ``skillId``（例如 ingest → portfolio-entry）；
    2. 否则按触发词 ``match(query)``。
    未命中时返回空列表——硬约束必须 fail-open，而不是套用全部启用 Skill。
    """
    sid = str(skill_id or "").strip()
    if sid:
        by_id = [s for s in skills if getattr(s, "id", "") == sid]
        if by_id:
            return by_id
    return match(skills, query)


def skill_id_from_state(state: dict[str, Any] | None) -> str:
    """从 run state / intent_decision 抽取显式 skillId。"""
    values = state or {}
    direct = str(values.get("skill_id") or values.get("skillId") or "").strip()
    if direct:
        return direct
    intent = values.get("intent_decision") or {}
    if isinstance(intent, dict):
        return str(intent.get("skillId") or intent.get("skill_id") or "").strip()
    return ""


def constraint_dicts(skills: list[SkillManifest]) -> list[dict[str, Any]]:
    """把激活 Skill 压成 ApprovalPolicy / validate_widgets 可读的约束字典。"""
    out: list[dict[str, Any]] = []
    for skill in skills:
        sid = str(getattr(skill, "id", "") or "")
        if not sid:
            continue
        out.append({
            "id": sid,
            "tools": list(getattr(skill, "declares_tools", ()) or ()),
            "widgets": list(getattr(skill, "expected_widgets", ()) or ()),
            "permissions": list(getattr(skill, "permissions", ()) or ()),
            "targets": list(getattr(skill, "targets", ()) or ()),
        })
    return out


def extra_tools(skills: list[SkillManifest]) -> tuple[str, ...]:
    """合并所有命中 Skill 声明的工具 id。"""
    out: list[str] = []
    for s in skills:
        out.extend(s.declares_tools)
    return tuple(dict.fromkeys(out))


def targets_of(skills: list[SkillManifest]) -> set[str]:
    """命中 Skill 关心的 Agent；空集合表示「不限制」。"""
    out: set[str] = set()
    for s in skills:
        out.update(s.targets)
    return out


def applies_to(skills: list[SkillManifest], agent: str) -> SkillManifest | None:
    """返回对某 Agent 生效的 Skill（多个命中时取第一个声明的，避免提示词互相打架）。"""
    for s in skills:
        if not s.targets or agent in s.targets:
            return s
    return None


def prompt_addon(skill: SkillManifest | None) -> str:
    """生成追加到 Analyst prompt 的段落；无命中返回空串。"""
    if skill is None or not skill.system_prompt:
        return ""
    body = skill.system_prompt[:MAX_PROMPT_CHARS]
    return (
        f"\n\n--- 已激活技能：{skill.name} v{skill.version} ---\n"
        f"{body}\n"
        "--- 技能约束结束 ---\n"
        "以上技能要求优先于你的默认分析方法，但**不得**违反两条硬规则："
        "① 每个数字必须有出处，数据不足就明说不可用；② 不得编造任何数据。"
    )


def combined_prompt_addon(skills: list[SkillManifest], agent: str | None = None) -> str:
    """为分析员拼出本轮 Skill 提示词；指定 agent 时只取 applies_to 的那一个。"""
    if agent is not None:
        return prompt_addon(applies_to(skills, agent))
    parts = [prompt_addon(skill) for skill in skills]
    return "".join(part for part in parts if part)


def preferred_grid_recipe(skills: list[SkillManifest]) -> str:
    """命中 Skill 时推荐的栅格配方；无映射则返回空串。"""
    for skill in skills:
        recipe = SKILL_GRID_RECIPES.get(str(getattr(skill, "id", "") or ""))
        if recipe:
            return recipe
    return ""


def widget_constraints(skills: list[SkillManifest]) -> list[str]:
    out: list[str] = []
    for s in skills:
        out.extend(s.expected_widgets)
    return list(dict.fromkeys(out))


__all__ = [
    "MAX_PROMPT_CHARS",
    "SKILL_GRID_RECIPES",
    "activate",
    "applies_to",
    "combined_prompt_addon",
    "constraint_dicts",
    "extra_tools",
    "match",
    "preferred_grid_recipe",
    "prompt_addon",
    "skill_id_from_state",
    "targets_of",
    "widget_constraints",
]
