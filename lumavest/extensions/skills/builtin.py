"""随 LumaVest 发布的内置 Skill。

内置 Skill 不需要用户安装，随应用一起提供；它只负责把自然语言录入意图
约束到统一的本地账本流程，真正写库仍必须经过可编辑预览和用户确认。
"""

from __future__ import annotations

from lumavest.extensions.skills.manifest import SkillManifest


PORTFOLIO_ENTRY_SKILL = SkillManifest(
    id="portfolio-entry",
    name="证券与持仓录入",
    version="1.0.0",
    description="将券商、证券、交易、持仓和股息资料整理后写入本地 SQLite 账本。",
    author="LumaVest",
    triggers=(
        "录入", "记账", "导入", "登记", "写入", "记一下", "保存到持仓",
        "交易流水", "成交单", "持仓截图", "对账单", "买卖记录",
        "录入买入", "录入卖出", "记一笔买入", "记一笔卖出",
    ),
    targets=("evidence",),
    system_prompt=(
        "这是证券与持仓录入任务。先识别用户明确提供的市场、代码、数量、价格、日期、"
        "券商和账户信息；证券名称必须优先从本地证券主数据匹配，不要凭空创建名称。"
        "所有记录必须先生成可编辑预览，缺失或看不清的字段保留为空并提示用户核对；"
        "在用户明确确认前，不得写入本地数据库，也不得把录入意图改成投资建议。"
    ),
    expected_widgets=("EvidenceList",),
    permissions=("read_only",),
    fmt="builtin",
)

FINANCIAL_REPORT_ANALYSIS_SKILL = SkillManifest(
    id="finance-financial-report-analysis",
    name="财报深度分析",
    version="2026.09.16",
    description="串联财务数据获取、三表研读、财务造假风险识别与结构化报告输出。",
    author="SkillHub / LumaVest",
    triggers=("财报", "年报", "季报", "三大报表", "利润表", "资产负债表", "现金流量表", "财务质量", "财务分析", "财报风险"),
    targets=("financial-report",),
    system_prompt=(
        "执行财报分析员工作流：先确认公司、市场、报告期和数据来源；再获取或核验利润表、资产负债表、"
        "现金流量表及审计意见，至少覆盖近3年或近8个季度（以可用数据为准）。分别分析营收、毛利率、"
        "净利率、ROE、资产负债率、流动性、经营现金流与自由现金流，并解释同比/环比变化。将发现分为"
        "明确异常、弱信号和缺失数据；收入与现金流背离、应收/存货异常、审计意见或会计政策变化必须附"
        "报告期、来源和页码/原文证据。证据不足时只能标记待核验，不得臆测造假或编造数字。最终输出"
        "结构化的三表摘要、指标对比、风险清单、证据清单和待补充资料，不把财务分析包装成确定的买卖建议。"
    ),
    declares_tools=("builtin:web.search", "builtin:market.quote", "builtin:local.sql"),
    # 与 earnings-desk 栅格对齐；WebSearchResults 是可选检索面，不作为硬门槛。
    expected_widgets=("MetricTile", "ComparisonTable", "MarkdownSummary", "EvidenceList"),
    permissions=("read_only", "network"),
    fmt="builtin",
)


def builtin_skills() -> list[SkillManifest]:
    """返回每次运行都可用的内置 Skill 清单。"""
    return [PORTFOLIO_ENTRY_SKILL, FINANCIAL_REPORT_ANALYSIS_SKILL]


__all__ = ["PORTFOLIO_ENTRY_SKILL", "FINANCIAL_REPORT_ANALYSIS_SKILL", "builtin_skills"]
