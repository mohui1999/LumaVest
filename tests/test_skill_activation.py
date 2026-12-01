"""Skill 激活作用域：硬约束只对命中 Skill 生效，不能套用全部启用 Skill。"""

from __future__ import annotations

import unittest
from unittest.mock import patch

from lumavest.agent_runtime import RunState, build_lumavest_runtime, make_research_nodes
from lumavest.agent_runtime.research_service import result_widgets
from lumavest.extensions.skills import (
    activate,
    combined_prompt_addon,
    constraint_dicts,
    match,
)
from lumavest.extensions.skills.builtin import (
    FINANCIAL_REPORT_ANALYSIS_SKILL,
    PORTFOLIO_ENTRY_SKILL,
    builtin_skills,
)
from lumavest.orchestrator.prompts import analyst_prompt
from lumavest.tools import ToolRegistry


class SkillActivationTests(unittest.TestCase):
    def test_activate_prefers_explicit_skill_id(self):
        skills = builtin_skills()
        active = activate(skills, "随便问问持仓", skill_id="portfolio-entry")
        self.assertEqual([s.id for s in active], ["portfolio-entry"])

    def test_activate_matches_finance_triggers_only(self):
        skills = builtin_skills()
        active = activate(skills, "帮我看一下这份年报")
        self.assertEqual([s.id for s in active], ["finance-financial-report-analysis"])

    def test_unrelated_research_query_activates_nothing(self):
        skills = builtin_skills()
        self.assertEqual(activate(skills, "分析一下我的持仓风险"), [])
        # Bare 买入/卖出 must not pull in the entry skill.
        self.assertEqual(match(skills, "分析买入点"), [])

    def test_hybrid_runtime_scopes_constraints_to_matched_skills(self):
        registry = ToolRegistry()
        with patch("lumavest.extensions.build_registry", return_value=registry), \
             patch("lumavest.extensions.enabled_skills", return_value=builtin_skills()):
            runtime = build_lumavest_runtime(
                cfg=object(),
                planner_decide=lambda _envelope: {
                    "action": {"kind": "finish", "name": "finish"},
                },
            )

        # Ordinary research query: no hard skill constraints.
        research = RunState(values={"query": "分析一下我的持仓风险"})
        runtime.run_once(research)
        self.assertEqual(research.values["skill_constraints"], [])
        self.assertEqual(research.values["active_skill_ids"], [])
        self.assertEqual(research.values.get("skill_prompt_addon"), "")

        # Finance query activates finance skill + earnings-desk recipe.
        finance = RunState(values={"query": "分析腾讯财报质量"})
        runtime.run_once(finance)
        self.assertEqual(
            finance.values["active_skill_ids"],
            ["finance-financial-report-analysis"],
        )
        self.assertEqual(finance.values["grid_recipe"], "earnings-desk")
        self.assertIn("已激活技能", finance.values["skill_prompt_addon"])
        widgets = [c["widgets"] for c in finance.values["skill_constraints"]]
        self.assertEqual(
            widgets,
            [["MetricTile", "ComparisonTable", "MarkdownSummary", "EvidenceList"]],
        )

        # Explicit ingest skillId still activates without trigger match.
        ingest = RunState(values={
            "query": "确认一下",
            "intent_decision": {"skillId": "portfolio-entry"},
        })
        runtime.run_once(ingest)
        self.assertEqual(ingest.values["active_skill_ids"], ["portfolio-entry"])

    def test_default_research_widgets_pass_when_no_skill_matched(self):
        skills = builtin_skills()
        # Simulate the old bug: full catalog would fail; matched-none must pass.
        constraints = constraint_dicts(activate(skills, "分析持仓"))
        widgets = result_widgets(
            {"positions": 0, "totalMarketValue": 0, "totalPnl": 0, "top3Pct": 0, "rows": []},
            {"summary": "ok", "verdict": "hold", "confidence": 0.5,
             "divergenceScore": 0, "tally": {}, "veto": False},
        )
        state = RunState(values={"widgets": widgets, "skill_constraints": constraints})
        result = make_research_nodes(None)["validate_widgets"](state)
        self.assertEqual(result.state_patch["widget_errors"], [])

    def test_earnings_desk_covers_finance_skill_widgets(self):
        active = activate(builtin_skills(), "看一下这份季报")
        constraints = constraint_dicts(active)
        widgets = result_widgets(
            {"positions": 0, "totalMarketValue": 0, "totalPnl": 0, "top3Pct": 0, "rows": []},
            {"summary": "ok", "verdict": "hold", "confidence": 0.5,
             "divergenceScore": 0, "tally": {}, "veto": False},
            recipe="earnings-desk",
        )
        state = RunState(values={"widgets": widgets, "skill_constraints": constraints})
        result = make_research_nodes(None)["validate_widgets"](state)
        self.assertEqual(result.state_patch["widget_errors"], [])

    def test_analyst_prompt_injects_skill_addon(self):
        addon = combined_prompt_addon([FINANCIAL_REPORT_ANALYSIS_SKILL], agent="financial-report")
        prompt = analyst_prompt(
            "financial-report", "看年报", {"rows": []}, "US", "zh-CN",
            skill_addon=addon,
        )
        self.assertIn("已激活技能：财报深度分析", prompt)
        # portfolio-entry targets evidence only — value analyst gets nothing.
        self.assertEqual(
            combined_prompt_addon([PORTFOLIO_ENTRY_SKILL], agent="value"),
            "",
        )


if __name__ == "__main__":
    unittest.main()
