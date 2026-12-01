"""多 Agent 编排层。

角色分工
--------
主 Agent（CIO）不做分析，只做四件事：选角 → 打包上下文 → 控流程 → 收口。

=====================  ==============  =================================
ID                     流派 / 视角      看什么
=====================  ==============  =================================
value                  巴菲特 / 格雷厄姆  PE/PB 分位、ROE、FCF、安全边际
growth                 彼得林奇 / ARK    增速、TAM、渗透率、里程碑
technic                趋势 / 量价       MA/MACD/RSI/KDJ/BOLL、支撑压力
macro                  自上而下         利率、汇率、CPI/PMI、行业轮动
income                 吃息策略         股息率、派息稳定性、覆盖倍数
risk                   组合风险（否决权） 集中度、回撤、波动、相关矩阵
quant                  战术执行         建仓/减仓价位、分批、止损
contrarian             逆向 / 情绪极值   拥挤度、冷热换手、新闻密度
financial-report       三表与财务质量   利润趋势、资产质量、现金流、造假风险
bull / bear            多空辩论         相互攻击对方论据
evidence               事实守门         校验每个数字有无出处
host                   仲裁（不给观点）  分歧度打分、是否加赛
=====================  ==============  =================================

输出契约
--------
Agent 不得直接输出 Markdown 给终端。必须产出 ``WidgetSpec`` 结构化 payload，
由 ``lumavest.render`` 负责渲染成可视化块。这是"可视化优先"的硬性保证。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class AgentId(str, Enum):
    HOST = "host"
    VALUE = "value"
    GROWTH = "growth"
    TECHNIC = "technic"
    MACRO = "macro"
    INCOME = "income"
    RISK = "risk"
    QUANT = "quant"
    CONTRARIAN = "contrarian"
    BULL = "bull"
    BEAR = "bear"
    EVIDENCE = "evidence"
    FINANCIAL_REPORT = "financial-report"


#: 每个 Agent 的终端主题色（Rich 颜色名）
AGENT_COLORS: dict[str, str] = {
    "host": "white", "value": "gold1", "growth": "purple", "technic": "dodger_blue1",
    "macro": "spring_green3", "income": "yellow", "risk": "coral", "quant": "green3",
    "contrarian": "medium_purple1", "bull": "red", "bear": "green4", "evidence": "grey70",
    "financial-report": "cyan",
}
AGENT_EMOJI: dict[str, str] = {
    "host": "🎙", "value": "🏛", "growth": "🚀", "technic": "📉", "macro": "🌊",
    "income": "💰", "risk": "🧊", "quant": "🎲", "contrarian": "🧘", "bull": "🐂",
    "bear": "🐻", "evidence": "🔍", "financial-report": "📑",
}


@dataclass(frozen=True)
class AgentSpec:
    id: str
    name: str
    style: str
    focus: str
    emoji: str = ""
    color: str = "white"
    widgets: tuple[str, ...] = ()

    def label(self) -> str:
        return f"{self.emoji} {self.name}"


CATALOG: dict[AgentId, AgentSpec] = {
    AgentId.HOST: AgentSpec("host", "主持人", "仲裁/控场", "收敛判定、分歧度打分", "🎙", "white", ("VerdictCard",)),
    AgentId.VALUE: AgentSpec("value", "价值守夜人", "巴菲特/格雷厄姆", "PE/PB 分位、ROE、FCF、安全边际", "🏛", "gold1", ("ValuationBand",)),
    AgentId.GROWTH: AgentSpec("growth", "成长猎手", "彼得林奇/ARK", "营收利润增速、TAM、渗透率", "🚀", "purple", ("GrowthRunway",)),
    AgentId.TECHNIC: AgentSpec("technic", "技术分析官", "趋势/量价", "MA/MACD/RSI/KDJ/BOLL", "📉", "dodger_blue1", ("TrendChart", "SignalCard")),
    AgentId.MACRO: AgentSpec("macro", "宏观舵手", "自上而下", "利率汇率、CPI/PMI、行业轮动", "🌊", "spring_green3", ("MacroDial",)),
    AgentId.INCOME: AgentSpec("income", "现金流官", "吃息策略", "股息率、派息稳定性、覆盖倍数", "💰", "yellow", ("DividendCalendar",)),
    AgentId.RISK: AgentSpec("risk", "风控官", "组合风险", "集中度、回撤、波动、相关矩阵", "🧊", "coral", ("RiskRadar",)),
    AgentId.QUANT: AgentSpec("quant", "交易执行员", "战术执行", "价位、分批、止损止盈", "🎲", "green3", ("ActionPlan", "LadderGrid")),
    AgentId.CONTRARIAN: AgentSpec("contrarian", "逆向观察者", "情绪极值", "拥挤度、冷热换手", "🧘", "medium_purple1", ("SentimentDial",)),
    AgentId.BULL: AgentSpec("bull", "多头研究员", "辩论正方", "最强利多论据", "🐂", "red", ("DebateStage",)),
    AgentId.BEAR: AgentSpec("bear", "空头研究员", "辩论反方", "漏洞、尾部风险、证伪条件", "🐻", "green4", ("DebateStage",)),
    AgentId.EVIDENCE: AgentSpec("evidence", "查证员", "事实守门", "数字溯源、时效校验", "🔍", "grey70", ("EvidenceList",)),
    AgentId.FINANCIAL_REPORT: AgentSpec("financial-report", "财报分析员", "三表与财务质量", "资产负债表、利润表、现金流量表、财务风险", "📑", "cyan", ("MetricTile", "ComparisonTable", "EvidenceList", "MarkdownSummary")),
}


class Intent(str, Enum):
    POSITION_REVIEW = "POSITION_REVIEW"     # 诊断今日持仓
    STOCK_DEEPDIVE = "STOCK_DEEPDIVE"       # 单股深挖
    RISK_AUDIT = "RISK_AUDIT"               # 组合风险审查
    ALLOCATION = "ALLOCATION"               # 资产配置
    TSELL_TIMING = "TSELL_TIMING"           # 做T时机
    DIVIDEND_PLAN = "DIVIDEND_PLAN"         # 股息规划
    MACRO_BRIEF = "MACRO_BRIEF"             # 宏观速览
    WHATIF = "WHATIF"                       # 情景推演
    FINANCIAL_REPORT = "FINANCIAL_REPORT"   # 三表与财务质量


#: intent → 参与的分析师。刻意不全上，省 token 也提速。
CASTING: dict[Intent, list[AgentId]] = {
    Intent.POSITION_REVIEW: [AgentId.TECHNIC, AgentId.MACRO, AgentId.RISK, AgentId.BULL, AgentId.BEAR],
    Intent.STOCK_DEEPDIVE:  [AgentId.TECHNIC, AgentId.VALUE, AgentId.GROWTH, AgentId.BULL, AgentId.BEAR, AgentId.CONTRARIAN],
    Intent.RISK_AUDIT:      [AgentId.RISK, AgentId.VALUE, AgentId.MACRO, AgentId.BULL, AgentId.BEAR],
    Intent.ALLOCATION:      [AgentId.MACRO, AgentId.RISK, AgentId.VALUE, AgentId.CONTRARIAN],
    Intent.TSELL_TIMING:    [AgentId.TECHNIC, AgentId.QUANT, AgentId.RISK],
    Intent.DIVIDEND_PLAN:   [AgentId.INCOME, AgentId.VALUE, AgentId.BEAR],
    Intent.MACRO_BRIEF:     [AgentId.MACRO, AgentId.RISK, AgentId.CONTRARIAN],
    Intent.WHATIF:          [AgentId.RISK, AgentId.MACRO, AgentId.QUANT],
    Intent.FINANCIAL_REPORT: [AgentId.FINANCIAL_REPORT, AgentId.VALUE, AgentId.RISK],
}

EVIDENCE_AGENT = AgentId.EVIDENCE


#: 角色 → 允许调用的工具（工具级 allowlist）。
#: 权限上限（read / network）另由 ``config.extensions.max_permission`` 统一控制，
#: 所以这里只表达「谁该看什么数据」，不表达「能改什么」。
#: 主持人刻意不给工具：它只做收敛判定，不参与取证。
TOOL_POLICY: dict[str, tuple[str, ...]] = {
    "technic":    ("builtin:market.quote", "builtin:market.chart", "builtin:portfolio.holdings",
                   "builtin:memory.recall"),
    "value":      ("builtin:portfolio.holdings", "builtin:portfolio.metrics",
                   "builtin:market.quote", "builtin:local.sql", "builtin:memory.recall"),
    "growth":     ("builtin:market.quote", "builtin:market.chart", "builtin:memory.recall"),
    "macro":      ("builtin:market.quote", "builtin:portfolio.metrics", "builtin:memory.recall"),
    "income":     ("builtin:portfolio.holdings", "builtin:market.quote", "builtin:local.sql",
                   "builtin:memory.recall"),
    "risk":       ("builtin:portfolio.metrics", "builtin:risk.radar", "builtin:local.sql",
                   "builtin:memory.recall"),
    "quant":      ("builtin:market.quote", "builtin:market.chart", "builtin:portfolio.holdings",
                   "builtin:memory.recall"),
    "contrarian": ("builtin:portfolio.holdings", "builtin:market.quote", "builtin:memory.recall"),
    "bull":       ("builtin:portfolio.holdings", "builtin:portfolio.metrics", "builtin:market.quote",
                   "builtin:memory.recall"),
    "bear":       ("builtin:portfolio.holdings", "builtin:portfolio.metrics", "builtin:market.quote",
                   "builtin:memory.recall"),
    "evidence":   ("builtin:local.sql", "builtin:market.quote", "builtin:portfolio.holdings",
                   "builtin:memory.recall"),
    "financial-report": ("builtin:web.search", "builtin:market.quote", "builtin:local.sql",
                         "builtin:memory.recall"),
    # Host still has no tools: it only arbitrates. Memory writes go through Planner + approval.
    "host":       (),
}


def tools_for(agent: str, extra: tuple[str, ...] = ()) -> tuple[str, ...]:
    """某角色可用的工具 id（内建策略 + 动态追加的 MCP / Skill 工具）。"""
    base = TOOL_POLICY.get(str(agent), ())
    return tuple(dict.fromkeys((*base, *extra)))


def cast(intent: Intent) -> list[AgentSpec]:
    """按意图选角，恒附带上查证员（事实守门不可省略）。"""
    ids = [*CASTING.get(intent, []), EVIDENCE_AGENT]
    seen: list[str] = []
    specs: list[AgentSpec] = []
    for aid in ids:
        if aid.value in seen:
            continue
        seen.append(aid.value)
        specs.append(CATALOG[aid])
    return specs


def parse_intent(query: str) -> tuple[Intent, list[str]]:
    """极简关键词路由（无需 LLM，零成本、零延迟）。

    Returns
    -------
    (intent, symbols) — symbols 来自 query 里的 ``@XXX`` 引用。
    """
    symbols = [s.upper() for s in __import__("re").findall(r"@([A-Za-z0-9._]{1,12})", query)]
    q = query.lower()
    rules: list[tuple[tuple[str, ...], Intent]] = [
        (("做t", "摊成本", "接回", "网格"), Intent.TSELL_TIMING),
        (("财报", "年报", "季报", "三大报表", "利润表", "资产负债表", "现金流量表", "财务质量", "财务分析"), Intent.FINANCIAL_REPORT),
        (("股息", "分红", "吃息", "派息", "现金流"), Intent.DIVIDEND_PLAN),
        (("风险", "集中度", "回撤", "体检", "审视"), Intent.RISK_AUDIT),
        (("配置", "仓位分配", "再平衡", "比例"), Intent.ALLOCATION),
        (("宏观", "美联储", "加息", "降息", "汇率", "cpi"), Intent.MACRO_BRIEF),
        (("如果", "假如", "万一", "跌到", "涨到", "情景"), Intent.WHATIF),
        (("诊断", "今天该", "复盘", "组合怎么样", "整体"), Intent.POSITION_REVIEW),
    ]
    for kws, intent in rules:
        if any(k in q for k in kws):
            return intent, symbols
    return (Intent.STOCK_DEEPDIVE if symbols else Intent.POSITION_REVIEW), symbols


@dataclass
class WidgetSpec:
    """可视化组件契约 v1.1 —— Agent 唯一允许的输出形态。

    渲染层只认这个结构；纯文本只允许出现在 ``NoteBlock``（限 200 字）。
    ``visual`` / ``layout`` 枚举见 ``agents.widget_grid``；创新组合必须落在 token 内。
    """

    type: str
    agent: str
    topic_key: str
    title: str
    data: dict[str, Any] = field(default_factory=dict)
    evidence: list[dict[str, Any]] = field(default_factory=list)
    actions: list[dict[str, Any]] = field(default_factory=list)
    subtitle: str = ""
    zone: str = "main"          # hero | main | side | evidence
    span: int = 6               # 12 栅格占位：3|4|6|8|12
    order: int = 0
    state: str = "ready"        # skeleton | partial | ready | stale
    source: str = ""
    pin: bool = False
    visual: dict[str, str] = field(default_factory=lambda: {
        "size": "medium", "density": "comfortable", "emphasis": "normal",
        "chrome": "glass", "tone": "neutral", "accent": "agent",
    })

    def to_dict(self) -> dict[str, Any]:
        from lumavest.agents.widget_grid import normalize_widget

        return normalize_widget({
            "type": self.type, "agent": self.agent, "topicKey": self.topic_key,
            "title": self.title, "subtitle": self.subtitle, "data": self.data,
            "evidence": self.evidence, "actions": self.actions,
            "layout": {"zone": self.zone, "span": self.span, "order": self.order},
            "visual": dict(self.visual),
            "state": self.state, "source": self.source, "pin": self.pin,
            "version": "1.1", "id": f"{self.topic_key}-{self.type}",
        })


__all__ = ["AGENT_COLORS", "AGENT_EMOJI", "AgentId", "AgentSpec", "CATALOG",
           "CASTING", "Intent", "WidgetSpec", "cast", "parse_intent"]
