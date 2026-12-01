"""Widget 栅格样式规范 + 预制配方（LLM / Agent / Skill 共用）。

目标
----
1. 把「12 栅格内部怎么摆、卡片怎么长」写成可校验 token，而不是散落在各处的魔法数。
2. 提供多样预制栅格配方（GRID_RECIPES），LLM 可直接点名，也可在 token 边界内创新组合。
3. ``prompt_catalog()`` 注入 Planner / Synthesizer，保证模型知道允许什么、推荐什么。

硬边界（创新不得越界）
----------------------
- ``type`` 必须属于 REGISTERED_WIDGET_TYPES（未知类型前端降级 GenericCard，但仍应优先选已知类型）。
- ``layout.zone`` ∈ {hero, main, side, evidence}；``layout.span`` ∈ {3,4,6,8,12}。
- ``visual.*`` 只能取下方枚举；非法值在 emit 前被 normalize 回默认，不拖垮整轮。
- 大段文字只许 MarkdownSummary / MarkdownDetail / NoteBlock；超限走右上角展开，禁止灌水聊天窗。
- 每个数字仍须可溯源（evidence / source+fetchedAt）；禁止伪造。
"""

from __future__ import annotations

from typing import Any


# ---------------------------------------------------------------------------
# 内部样式 token（WidgetSpec.visual / layout）
# ---------------------------------------------------------------------------

VALID_ZONES = frozenset({"hero", "main", "side", "evidence"})
VALID_SPANS = frozenset({3, 4, 6, 8, 12})
VALID_SIZES = frozenset({"compact", "medium", "large", "hero"})
VALID_DENSITIES = frozenset({"compact", "comfortable", "dense"})
VALID_EMPHASIS = frozenset({"quiet", "normal", "strong"})
VALID_CHROME = frozenset({"glass", "solid", "bare"})
VALID_TONES = frozenset({"neutral", "bull", "bear", "warn", "info"})
VALID_ACCENTS = frozenset({"inherit", "agent", "verdict"})

DEFAULT_VISUAL: dict[str, str] = {
    "size": "medium",
    "density": "comfortable",
    "emphasis": "normal",
    "chrome": "glass",
    "tone": "neutral",
    "accent": "agent",
}

#: span 语义别名 —— 方便 LLM / Skill 用自然语言档位，而不是硬记数字
SPAN_ALIASES: dict[str, int] = {
    "quarter": 3,
    "third": 4,
    "half": 6,
    "wide": 8,
    "full": 12,
}

#: zone 用途说明（prompt 用）
ZONE_GUIDE: dict[str, str] = {
    "hero": "裁决/总览，通常 1–2 个宽组件，span 常 12 或 8+4",
    "main": "主分析区：图表、表格、对比，可多列拼装",
    "side": "辅助卡：雷达、情绪、行动清单，常 half/third",
    "evidence": "溯源区：证据链、来源列表，默认 full",
}


# ---------------------------------------------------------------------------
# 已注册组件类型 + 推荐落位（创新时优先从这里挑）
# ---------------------------------------------------------------------------

REGISTERED_WIDGET_TYPES: dict[str, dict[str, Any]] = {
    "VerdictCard": {
        "role": "结论", "spans": (12, 8), "zones": ("hero",),
        "data": "verdict/confidence/tally/summary",
    },
    "ConsensusGauge": {
        "role": "共识", "spans": (6, 4), "zones": ("hero", "side"),
        "data": "agents[]/score",
    },
    "TrendChart": {
        "role": "走势", "spans": (12, 8, 6), "zones": ("main",),
        "data": "series[]/xKey/lines",
    },
    "PercentageChart": {
        "role": "占比", "spans": (6, 4), "zones": ("main", "side"),
        "data": "items[{label,value}]/unit",
    },
    "PositionTable": {
        "role": "持仓表", "spans": (12, 8), "zones": ("main",),
        "data": "rows[]",
    },
    "RiskRadar": {
        "role": "风险", "spans": (6, 4), "zones": ("side", "main"),
        "data": "axes[]/note",
    },
    "SentimentDial": {
        "role": "情绪", "spans": (4, 3, 6), "zones": ("side", "main"),
        "data": "score/label",
    },
    "DebateStage": {
        "role": "辩论", "spans": (12, 8), "zones": ("main",),
        "data": "rounds[]/bull/bear",
    },
    "ActionPlan": {
        "role": "行动", "spans": (6, 4, 8), "zones": ("side", "main"),
        "data": "rows[{symbol,action,reason}]",
    },
    "EvidenceList": {
        "role": "溯源", "spans": (12, 6), "zones": ("evidence", "side"),
        "data": "items[{label,value,source,fetchedAt}]",
    },
    "NoteBlock": {
        "role": "短注", "spans": (12, 6), "zones": ("side", "main"),
        "data": "text≤200；更长走展开",
    },
    "MarketOverview": {
        "role": "行情条", "spans": (12, 8), "zones": ("hero", "main"),
        "data": "rows[{symbol,name,price,changePct}]",
    },
    "MetricTile": {
        "role": "指标组", "spans": (12, 8, 6, 4), "zones": ("main", "hero", "side"),
        "data": "metrics[{label,value,delta?}]",
    },
    "InsightList": {
        "role": "洞察列表", "spans": (6, 4, 8), "zones": ("main", "side"),
        "data": "items[{title,text,tone,icon?}]",
    },
    "ComparisonTable": {
        "role": "对比表", "spans": (12, 8, 6), "zones": ("main",),
        "data": "columns[]/rows[]",
    },
    "Timeline": {
        "role": "时间线", "spans": (6, 4, 8), "zones": ("main", "side"),
        "data": "items[{time,title,text}]",
    },
    "MarkdownSummary": {
        "role": "短概要", "spans": (12, 8, 6), "zones": ("hero", "main"),
        "data": "markdown≤240；超限自动可展开",
    },
    "MarkdownDetail": {
        "role": "长概要", "spans": (12, 8), "zones": ("hero", "main"),
        "data": "markdown + previewLimit；卡片预览+右上角展开",
    },
    "WebSearchResults": {
        "role": "检索结果", "spans": (12, 8, 6), "zones": ("main", "side"),
        "data": "results[{title,url,snippet}]",
    },
}


# ---------------------------------------------------------------------------
# 预制栅格配方：一组 slot → 多 Widget 构图
# slot: type / topic / title / zone / span / order / visual? / dataKey?
# ---------------------------------------------------------------------------

def _slot(
    type_: str,
    topic: str,
    title: str,
    *,
    zone: str = "main",
    span: int = 6,
    order: int = 0,
    agent: str = "host",
    visual: dict[str, str] | None = None,
    data_key: str = "",
) -> dict[str, Any]:
    return {
        "type": type_,
        "topic": topic,
        "title": title,
        "zone": zone,
        "span": span,
        "order": order,
        "agent": agent,
        "visual": {**DEFAULT_VISUAL, **(visual or {})},
        "dataKey": data_key or topic,
    }


GRID_RECIPES: dict[str, dict[str, Any]] = {
    "research-board": {
        "label": "投研裁决板",
        "intent": "持仓/组合综合研判",
        "slots": [
            _slot("VerdictCard", "verdict", "综合结论", zone="hero", span=12, order=10,
                  visual={"size": "hero", "emphasis": "strong"}),
            _slot("MarkdownSummary", "summary", "概要", zone="hero", span=12, order=20,
                  visual={"size": "large", "density": "comfortable"}),
            _slot("MetricTile", "metrics", "组合统计", zone="main", span=6, order=30, agent="value",
                  visual={"size": "large", "density": "compact"}),
            _slot("PercentageChart", "allocation", "持仓占比", zone="main", span=6, order=40, agent="quant",
                  visual={"chrome": "glass"}),
        ],
    },
    "quote-strip": {
        "label": "行情快览条",
        "intent": "查价/指数/多标的行情",
        "slots": [
            _slot("MarketOverview", "quotes", "实时行情", zone="hero", span=12, order=10, agent="macro",
                  visual={"size": "large", "density": "compact"}),
            _slot("MetricTile", "quote-kpis", "关键指标", zone="main", span=4, order=20, agent="quant",
                  visual={"size": "compact", "density": "dense"}),
            _slot("TrendChart", "quote-trend", "走势", zone="main", span=8, order=30, agent="technic"),
        ],
    },
    "risk-cockpit": {
        "label": "风控驾驶舱",
        "intent": "风险体检/集中度/回撤",
        "slots": [
            _slot("RiskRadar", "risk", "风险雷达", zone="main", span=6, order=10, agent="risk",
                  visual={"size": "large", "tone": "warn", "emphasis": "strong"}),
            _slot("MetricTile", "risk-kpis", "风险指标", zone="main", span=6, order=20, agent="risk",
                  visual={"density": "compact", "tone": "warn"}),
            _slot("InsightList", "risk-insights", "风险提示", zone="side", span=6, order=30, agent="risk"),
            _slot("ActionPlan", "hedge", "缓释建议", zone="side", span=6, order=40, agent="quant"),
        ],
    },
    "debate-floor": {
        "label": "多空辩论场",
        "intent": "分歧大、需多空交锋",
        "slots": [
            _slot("DebateStage", "debate", "多空交锋", zone="main", span=8, order=10,
                  visual={"size": "large"}),
            _slot("ConsensusGauge", "consensus", "共识度", zone="side", span=4, order=20,
                  visual={"size": "large", "emphasis": "strong"}),
            _slot("VerdictCard", "verdict", "仲裁结论", zone="hero", span=12, order=5,
                  visual={"size": "hero", "emphasis": "strong"}),
            _slot("EvidenceList", "evidence", "论据溯源", zone="evidence", span=12, order=90, agent="evidence"),
        ],
    },
    "earnings-desk": {
        "label": "财报工位",
        "intent": "三表/财务质量/造假风险",
        "slots": [
            _slot("MetricTile", "fin-kpis", "核心财务指标", zone="hero", span=12, order=10,
                  agent="financial-report", visual={"size": "large", "density": "compact"}),
            _slot("ComparisonTable", "fin-compare", "同比/环比对比", zone="main", span=8, order=20,
                  agent="financial-report"),
            _slot("InsightList", "fin-flags", "异常与弱信号", zone="side", span=4, order=30,
                  agent="financial-report", visual={"tone": "warn"}),
            _slot("MarkdownSummary", "fin-summary", "财务解读", zone="main", span=8, order=40,
                  agent="financial-report"),
            _slot("EvidenceList", "fin-evidence", "报告证据", zone="evidence", span=12, order=90,
                  agent="evidence"),
        ],
    },
    "income-calendar": {
        "label": "股息日历台",
        "intent": "现金流/股息节奏",
        "slots": [
            _slot("MetricTile", "yield-kpis", "股息概览", zone="hero", span=4, order=10, agent="income",
                  visual={"size": "large", "density": "compact", "tone": "info"}),
            _slot("Timeline", "div-calendar", "派息时间线", zone="main", span=8, order=20, agent="income"),
            _slot("PercentageChart", "div-mix", "股息贡献占比", zone="side", span=6, order=30, agent="income"),
            _slot("InsightList", "income-notes", "覆盖与稳定性", zone="side", span=6, order=40, agent="income"),
        ],
    },
    "market-pulse": {
        "label": "市场脉搏",
        "intent": "宏观/情绪/板块轮动快照",
        "slots": [
            _slot("MarketOverview", "global", "全球市场", zone="hero", span=8, order=10, agent="macro",
                  visual={"density": "compact"}),
            _slot("SentimentDial", "sentiment", "市场情绪", zone="hero", span=4, order=20, agent="contrarian",
                  visual={"size": "large", "emphasis": "strong"}),
            _slot("InsightList", "macro-notes", "宏观要点", zone="main", span=6, order=30, agent="macro"),
            _slot("MetricTile", "macro-kpis", "宏观指标", zone="main", span=6, order=40, agent="macro",
                  visual={"density": "dense"}),
        ],
    },
    "action-brief": {
        "label": "行动简报",
        "intent": "给结论 + 可执行建议 + 证据",
        "slots": [
            _slot("VerdictCard", "verdict", "结论", zone="hero", span=8, order=10,
                  visual={"size": "hero", "emphasis": "strong"}),
            _slot("MetricTile", "brief-kpis", "关键数字", zone="hero", span=4, order=20,
                  visual={"density": "compact"}),
            _slot("ActionPlan", "actions", "下一步", zone="main", span=6, order=30, agent="quant"),
            _slot("InsightList", "why", "理由要点", zone="main", span=6, order=40),
            _slot("EvidenceList", "evidence", "数据溯源", zone="evidence", span=12, order=90, agent="evidence"),
        ],
    },
    "position-mosaic": {
        "label": "持仓马赛克",
        "intent": "持仓全景与结构",
        "slots": [
            _slot("MetricTile", "pnl", "收益概览", zone="hero", span=12, order=10, agent="value",
                  visual={"size": "large", "density": "compact"}),
            _slot("PositionTable", "positions", "持仓明细", zone="main", span=8, order=20, agent="value"),
            _slot("PercentageChart", "weights", "权重分布", zone="side", span=4, order=30, agent="quant"),
            _slot("RiskRadar", "concentration", "集中度风险", zone="side", span=4, order=40, agent="risk",
                  visual={"tone": "warn"}),
        ],
    },
    "deep-dive": {
        "label": "单股深挖台",
        "intent": "单标的基本面+技术面深挖",
        "slots": [
            _slot("VerdictCard", "verdict", "标的结论", zone="hero", span=12, order=10,
                  visual={"size": "hero", "emphasis": "strong"}),
            _slot("TrendChart", "price", "价格与均线", zone="main", span=8, order=20, agent="technic"),
            _slot("MetricTile", "fundamentals", "基本面指标", zone="side", span=4, order=30, agent="value",
                  visual={"density": "dense"}),
            _slot("ComparisonTable", "peers", "同业对比", zone="main", span=6, order=40, agent="value"),
            _slot("InsightList", "thesis", "投资论点", zone="main", span=6, order=50),
            _slot("MarkdownDetail", "memo", "研究备忘", zone="main", span=12, order=60,
                  visual={"size": "large"}),
            _slot("EvidenceList", "evidence", "证据链", zone="evidence", span=12, order=90, agent="evidence"),
        ],
    },
    "signal-board": {
        "label": "信号看板",
        "intent": "技术信号/进出场节奏",
        "slots": [
            _slot("TrendChart", "chart", "价量走势", zone="main", span=8, order=10, agent="technic",
                  visual={"size": "large"}),
            _slot("MetricTile", "signals", "关键信号", zone="side", span=4, order=20, agent="technic",
                  visual={"density": "dense", "emphasis": "strong"}),
            _slot("InsightList", "levels", "支撑压力", zone="main", span=6, order=30, agent="technic"),
            _slot("ActionPlan", "tactics", "分批计划", zone="main", span=6, order=40, agent="quant"),
        ],
    },
    "news-radar": {
        "label": "资讯雷达",
        "intent": "新闻/公告/舆情检索收口",
        "slots": [
            _slot("WebSearchResults", "hits", "检索结果", zone="main", span=8, order=10, agent="evidence"),
            _slot("InsightList", "takeaways", "要点提炼", zone="side", span=4, order=20,
                  visual={"emphasis": "normal"}),
            _slot("SentimentDial", "buzz", "舆论温度", zone="side", span=4, order=30, agent="contrarian"),
            _slot("MarkdownSummary", "brief", "资讯简报", zone="main", span=8, order=40),
            _slot("EvidenceList", "sources", "来源清单", zone="evidence", span=12, order=90, agent="evidence"),
        ],
    },
}


# ---------------------------------------------------------------------------
# 规范化 / 装配
# ---------------------------------------------------------------------------

def resolve_span(value: Any, default: int = 6) -> int:
    if isinstance(value, str):
        alias = SPAN_ALIASES.get(value.strip().lower())
        if alias is not None:
            return alias
        try:
            value = int(value)
        except (TypeError, ValueError):
            return default
    try:
        span = int(value)
    except (TypeError, ValueError):
        return default
    return span if span in VALID_SPANS else default


def normalize_visual(raw: Any) -> dict[str, str]:
    """非法 visual token → 回落默认，保证前端 class 永远合法。"""
    src = raw if isinstance(raw, dict) else {}
    out = dict(DEFAULT_VISUAL)
    mapping = {
        "size": VALID_SIZES,
        "density": VALID_DENSITIES,
        "emphasis": VALID_EMPHASIS,
        "chrome": VALID_CHROME,
        "tone": VALID_TONES,
        "accent": VALID_ACCENTS,
    }
    for key, allowed in mapping.items():
        value = src.get(key)
        if isinstance(value, str) and value in allowed:
            out[key] = value
    return out


def normalize_layout(raw: Any) -> dict[str, Any]:
    src = raw if isinstance(raw, dict) else {}
    zone = src.get("zone", "main")
    if zone not in VALID_ZONES:
        zone = "main"
    order = src.get("order", 0)
    try:
        order_i = int(order)
    except (TypeError, ValueError):
        order_i = 0
    return {
        "zone": zone,
        "span": resolve_span(src.get("span", 6)),
        "order": order_i,
        **({"collapsible": bool(src["collapsible"])} if "collapsible" in src else {}),
    }


def normalize_widget(widget: dict[str, Any]) -> dict[str, Any]:
    """补齐 / 纠正 layout+visual；不改 data 业务字段。"""
    out = dict(widget)
    out["layout"] = normalize_layout(out.get("layout"))
    out["visual"] = normalize_visual(out.get("visual"))
    if out.get("type") == "MarkdownSummary":
        text = str((out.get("data") or {}).get("markdown") or (out.get("data") or {}).get("text") or "")
        if len(text) > 240:
            out["type"] = "MarkdownDetail"
            data = dict(out.get("data") or {})
            data.setdefault("previewLimit", 240)
            out["data"] = data
    return out


def build_widget_from_slot(slot: dict[str, Any], data: dict[str, Any] | None = None,
                           *, recipe_id: str = "", index: int = 0) -> dict[str, Any]:
    payload = data or {}
    data_key = slot.get("dataKey") or slot.get("topic")
    body = payload.get(data_key, payload.get(slot.get("topic"), {}))
    if not isinstance(body, dict):
        # 允许配方 data 直接给 list（MetricTile metrics / Timeline items 等）
        if slot["type"] in {"MetricTile"} and isinstance(body, list):
            body = {"metrics": body}
        elif slot["type"] in {"InsightList", "Timeline", "EvidenceList", "WebSearchResults"} and isinstance(body, list):
            key = "results" if slot["type"] == "WebSearchResults" else "items"
            body = {key: body}
        elif slot["type"] == "PercentageChart" and isinstance(body, list):
            body = {"items": body}
        elif slot["type"] in {"MarkdownSummary", "MarkdownDetail", "NoteBlock"} and isinstance(body, str):
            body = {"markdown" if slot["type"] != "NoteBlock" else "text": body}
        else:
            body = {"value": body} if body is not None else {}
    widget = {
        "id": f"{recipe_id or 'grid'}-{slot['topic']}-{index}",
        "type": slot["type"],
        "version": "1.1",
        "agent": slot.get("agent", "host"),
        "topicKey": slot["topic"],
        "title": slot["title"],
        "layout": {"zone": slot["zone"], "span": slot["span"], "order": slot["order"]},
        "visual": dict(slot.get("visual") or DEFAULT_VISUAL),
        "state": "ready",
        "data": body,
        "evidence": list(payload.get(f"{data_key}Evidence") or payload.get("evidence") or []),
        "actions": [],
        "accessibility": {"summary": slot["title"]},
    }
    return normalize_widget(widget)


def materialize_recipe(recipe_id: str, data: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """按预制配方生成一组 WidgetSpec。缺数据的 slot 仍产出 skeleton 友好空 data。"""
    recipe = GRID_RECIPES.get(recipe_id)
    if recipe is None:
        raise KeyError(f"unknown grid recipe: {recipe_id}")
    widgets = [
        build_widget_from_slot(slot, data, recipe_id=recipe_id, index=i)
        for i, slot in enumerate(recipe["slots"])
    ]
    return widgets


def list_recipes() -> list[dict[str, Any]]:
    return [
        {
            "id": rid,
            "label": meta["label"],
            "intent": meta["intent"],
            "slotCount": len(meta["slots"]),
            "types": [s["type"] for s in meta["slots"]],
        }
        for rid, meta in GRID_RECIPES.items()
    ]


def prompt_catalog() -> str:
    """压缩成可塞进 system prompt 的栅格规范 + 配方清单。"""
    type_lines = [
        f"- {name}: {meta['role']}; span∈{list(meta['spans'])}; zone∈{list(meta['zones'])}; data={meta['data']}"
        for name, meta in REGISTERED_WIDGET_TYPES.items()
    ]
    recipe_lines = [
        f"- {rid}: {meta['label']}（{meta['intent']}）→ {[s['type'] for s in meta['slots']]}"
        for rid, meta in GRID_RECIPES.items()
    ]
    return (
        "WidgetGridSpec v1.1（可视化优先；禁止自由 Markdown 灌屏）\n"
        "layout.zone: hero|main|side|evidence\n"
        f"layout.span: {sorted(VALID_SPANS)} 或别名 {SPAN_ALIASES}\n"
        f"visual.size: {sorted(VALID_SIZES)}\n"
        f"visual.density: {sorted(VALID_DENSITIES)}\n"
        f"visual.emphasis: {sorted(VALID_EMPHASIS)}\n"
        f"visual.chrome: {sorted(VALID_CHROME)}\n"
        f"visual.tone: {sorted(VALID_TONES)}（bull=涨红语义, bear=跌绿语义）\n"
        f"visual.accent: {sorted(VALID_ACCENTS)}\n"
        "zone 用途: " + "; ".join(f"{k}={v}" for k, v in ZONE_GUIDE.items()) + "\n"
        "组合规则: 每轮 2–7 个组件；hero 放裁决/总览；图表与表优先于长文；"
        "长文用 MarkdownDetail/MarkdownSummary（预览+右上角展开）；NoteBlock≤200 字。\n"
        "可创新: 在 token 与已注册 type 内自由改 span/order/visual、增删 slot；"
        "优先复用下方预制配方再微调。\n"
        "RegisteredTypes:\n" + "\n".join(type_lines) + "\n"
        "GridRecipes:\n" + "\n".join(recipe_lines)
    )


def recipe_or_default(recipe_id: str | None, data: dict[str, Any] | None = None,
                      *, fallback: str = "research-board") -> list[dict[str, Any]]:
    rid = recipe_id if recipe_id in GRID_RECIPES else fallback
    return materialize_recipe(rid, data)


__all__ = [
    "DEFAULT_VISUAL",
    "GRID_RECIPES",
    "REGISTERED_WIDGET_TYPES",
    "SPAN_ALIASES",
    "VALID_ACCENTS",
    "VALID_CHROME",
    "VALID_DENSITIES",
    "VALID_EMPHASIS",
    "VALID_SIZES",
    "VALID_SPANS",
    "VALID_TONES",
    "VALID_ZONES",
    "ZONE_GUIDE",
    "build_widget_from_slot",
    "list_recipes",
    "materialize_recipe",
    "normalize_layout",
    "normalize_visual",
    "normalize_widget",
    "prompt_catalog",
    "recipe_or_default",
    "resolve_span",
]
