"""Skill 接入：双读 manifest（skill.toml / SKILL.md）/ 安装 / 注入 / 校验。"""

from lumavest.extensions.skills.injector import (
    SKILL_GRID_RECIPES,
    activate,
    applies_to,
    combined_prompt_addon,
    constraint_dicts,
    extra_tools,
    match,
    preferred_grid_recipe,
    prompt_addon,
    skill_id_from_state,
    targets_of,
    widget_constraints,
)
from lumavest.extensions.skills.loader import SkillStore, known_widget_types
from lumavest.extensions.skills.manifest import SkillError, SkillManifest, load_manifest, slugify

__all__ = [
    "SKILL_GRID_RECIPES",
    "SkillError",
    "SkillManifest",
    "SkillStore",
    "activate",
    "applies_to",
    "combined_prompt_addon",
    "constraint_dicts",
    "extra_tools",
    "known_widget_types",
    "load_manifest",
    "match",
    "preferred_grid_recipe",
    "prompt_addon",
    "skill_id_from_state",
    "slugify",
    "targets_of",
    "widget_constraints",
]
