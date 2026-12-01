"""能力路由 —— 正则快通道 → Semantic Router → LLM Router 兜底。

路由是高频、低延迟的基础设施，不应该让每一句简单的“查现价”都消耗
一次模型调用。三层各自负责不同复杂度：

1. 高精度正则：覆盖明确的高频命令，目标是零延迟、零 token。
2. 本地 Semantic Router：用业务短语原型处理常规自然语言，不引入额外模型依赖。
3. LLM Router：只有前两层置信度不足时才处理混合、隐含或需要追问的意图。

没有 LLM 时仍会回落到本地 Semantic Router；无法判断时进入 clarify，问候语进入 chat，避免把不明确输入误当成投研分析。
"""

from __future__ import annotations

import re
from typing import Any

from lumavest.market_symbols import extract_market_symbols

#: 关键词兜底表 —— 仅在无 LLM 时使用
_FALLBACK_WORDS: dict[str, tuple[str, ...]] = {
    "ingest": ("录入", "记账", "导入", "记一下", "帮我记", "对账单", "成交单", "持仓单",
               "写进", "登记", "record", "import"),
    "query": ("现价", "价格", "报价", "行情", "多少", "查一下", "查", "市值", "成本",
              "quote", "涨跌", "市盈", "pe", "pb", "什么价", "新闻", "资讯", "公告", "最新消息", "搜索"),
    "analyze": ("分析", "评估", "怎么看", "复盘", "体检", "风险", "配置", "辩论", "深挖",
                "要不要买", "要不要卖", "减仓", "加仓", "持仓", "股息", "分红", "做t", "宏观"),
}

_CAPS = {"analyze", "query", "ingest", "clarify", "chat"}
_WEB_QUERY_HINTS = ("搜索", "网上", "互联网", "新闻", "资讯", "公告", "消息", "最新", "舆情")

# 第一层：只放“说法明确、误判代价低”的高频命令。
_HIGH_FREQUENCY_PATTERNS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("ingest", (r"^(?:帮我)?(?:录入|记账|导入|登记|写入|记一下)",
                r"(?:把|将).*(?:录入|导入|记账|写进系统)",
                r"^(?:帮我)?(?:买入|卖出).{0,80}")),
    ("query", (r"^(?:帮我)?(?:查|看)(?:一下)?(?:.{0,24})(?:现价|最新价|报价|股价|走势|K\s*线)",
                r"^(?:帮我)?(?:查|看)(?:一下)?(?:.{0,24})(?:行情|涨跌|市盈率|市净率|pe|pb)")),
    ("analyze", (r"^(?:帮我)?(?:分析|评估|复盘|审视|体检)(?:一下)?",))
)

# 第二层：本地语义短语原型。每个命中短语提供可解释的证据，避免黑盒关键词表。
_SEMANTIC_PROTOTYPES: dict[str, tuple[str, ...]] = {
    "ingest": ("对账单", "持仓截图", "成交单", "交易流水", "导入我的", "保存到持仓",
               "把这笔交易记下来", "新增一笔交易", "同步持仓"),
    "query": ("现在多少钱", "当前价格", "实时价格", "今天涨了多少", "查市值", "查成本",
              "数据是多少", "行情数据", "估值指标"),
    "analyze": ("怎么看这只股票", "值得买吗", "投资逻辑", "基本面", "技术面", "风险收益",
                "组合表现", "我的持仓怎么样", "应该加仓", "应该减仓", "长期价值"),
    "clarify": ("不知道怎么问", "帮我想想", "不太清楚", "有什么建议", "先了解一下"),
}


def route_capability(
    query: str, *, gw: Any | None = None, has_image: bool = False, prefer_llm: bool = False,
    history: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """决定走哪个能力。返回 ``{capability, intent, symbols, reason}``。

    ``intent`` 复用现有 8 种分析意图枚举名，供 analyze 能力选角；非 analyze 时为空串。
    """
    q = (query or "").strip()

    # 用户输入入口要求 LLM 先做一次统一分类；模型失败时由 API 返回可重试错误。
    if prefer_llm and gw is not None:
        decision = _llm_route(gw, q, has_image, history)
        if decision is not None:
            return decision
        raise RuntimeError("LLM 意图识别失败")

    # 1) 高频正则快通道
    decision = _regex_route(q, has_image)
    if decision is not None:
        return decision

    # 2) 本地 Semantic Router
    decision = _semantic_route(q, has_image)
    if decision is not None:
        return decision

    # 3) 前两层低置信度时，才交给 LLM Router
    if gw is not None:
        decision = _llm_route(gw, q, has_image, history)
        if decision is not None:
            return decision

    # 4) 无模型或模型失败：保留离线兜底
    return _keyword_route(q, has_image, layer="fallback")


def _regex_route(q: str, has_image: bool) -> dict[str, Any] | None:
    if re.fullmatch(r"(?:你好|您好|嗨|哈喽|hello|hi|hey)[!！。,.， ]*", q, flags=re.IGNORECASE):
        return _route("chat", q, "问候语，不创建投研任务", layer="regex", confidence=0.99)
    if has_image and not any(re.search(pattern, q, flags=re.IGNORECASE)
                             for _, patterns in _HIGH_FREQUENCY_PATTERNS
                             for pattern in patterns):
        return _route("ingest", q, "正则快通道：检测到附件，按录入处理", layer="regex", confidence=0.99)
    for capability, patterns in _HIGH_FREQUENCY_PATTERNS:
        if any(re.search(pattern, q, flags=re.IGNORECASE) for pattern in patterns):
            return _route(capability, q, f"正则快通道：命中高频 {capability} 模式",
                          layer="regex", confidence=0.99)
    return None


def _semantic_route(q: str, has_image: bool) -> dict[str, Any] | None:
    ql = q.lower()
    scores = {
        capability: sum(1 for phrase in phrases if phrase.lower() in ql)
        for capability, phrases in _SEMANTIC_PROTOTYPES.items()
    }
    best_capability = max(scores, key=scores.get)
    hits = scores[best_capability]
    if hits == 0:
        return None
    # 业务原型命中即足以处理常规请求；多个原型命中时提高置信度。
    confidence = min(0.92, 0.64 + 0.08 * (hits - 1))
    return _route(best_capability, q, f"Semantic Router：命中 {hits} 个业务语义短语",
                  layer="semantic", confidence=confidence)


def _llm_route(gw: Any, q: str, has_image: bool,
               history: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
    try:
        from lumavest.llm import LLMError
        decision = gw.chat_json(
            [{"role": "user", "content": _build_route_prompt(q, has_image, history)}],
            deep=False,
        )
    except (LLMError, ValueError, Exception) as exc:  # noqa: BLE001 - 判定失败回落关键词
        try:
            from lumavest.agent_logging import write_agent_event
            write_agent_event('route', 'route.llm_failed', {
                'query': q, 'error': f'{type(exc).__name__}: {exc}'[:400],
            })
        except Exception:  # noqa: BLE001
            pass
        return None
    if not isinstance(decision, dict):
        return None
    cap = str(decision.get("capability", "")).strip().lower()
    if cap not in _CAPS:
        return None
    intent = str(decision.get("intent", "")).strip()
    symbols = extract_market_symbols(q, decision.get("symbols") or [])
    if not symbols:
        symbols = _confirmed_context_symbols(q, history)
        if symbols and cap in {"clarify", "query"}:
            # “对的/是的”确认了上一轮给出的指数选项，继续执行查询，
            # 不把已确认的上下文再次退回成“请补充目标”。
            cap = "query"
    if cap == "clarify" and any(word in q.lower() for word in _WEB_QUERY_HINTS):
        # 明确的联网信息请求不应因缺少股票代码被降级为泛化澄清。
        cap = "query"
    reply = str(decision.get("reply", "")).strip()[:2000]
    return {
        "capability": cap,
        "intent": intent,
        "symbols": symbols,
        "reply": reply,
        "reason": f"LLM 判定：{str(decision.get('reason', '')).strip()[:120]}",
        "layer": "llm",
        "confidence": max(0.0, min(1.0, float(decision.get("confidence", 0.75)) / 100)),
    }


def _keyword_route(q: str, has_image: bool, *, layer: str = "fallback") -> dict[str, Any]:
    ql = q.lower()
    # 有图 → 默认录入（对账单/持仓截图是主要场景），除非描述明确指向分析
    if has_image and not any(w in ql for w in _FALLBACK_WORDS["analyze"]):
        return _route("ingest", q, "收到图片，默认按录入处理", layer=layer, confidence=0.55)
    for cap, words in _FALLBACK_WORDS.items():
        if any(w in ql for w in words):
            return _route(cap, q, f"关键词兜底：命中「{cap}」触发词", layer=layer, confidence=0.55)
    return _route("clarify", q, "无法确定意图，先澄清需求", layer=layer, confidence=0.35)


def _route(capability: str, query: str, reason: str, *, layer: str, confidence: float) -> dict[str, Any]:
    symbols = extract_market_symbols(query)
    intent = "PORTFOLIO_INGEST" if capability == "ingest" else ""
    if capability == "analyze":
        # 复用现有关键词意图路由（零成本），供选角
        from lumavest.agents import parse_intent
        parsed, _ = parse_intent(query)
        intent = parsed.value
    return {
        "capability": capability, "intent": intent, "symbols": symbols, "reason": reason,
        "layer": layer, "confidence": confidence,
        "skillId": "portfolio-entry" if capability == "ingest" else "",
        "reply": "",
    }


def _extract_symbols(query: str) -> list[str]:
    """从 query 里抽 ``@AAPL`` 或裸的常见标的代码（仅作 LLM 抽取失败时的兜底）。"""
    return extract_market_symbols(query)[:6]


def _confirmed_context_symbols(query: str, history: list[dict[str, Any]] | None) -> list[str]:
    """将对上一轮选项的肯定回复解析为可执行的指数查询。"""
    if not re.fullmatch(r"(?:对的|是的|对|是|没错|没问题|可以|好|好的)[!！。,.， ]*", query or ""):
        return []
    previous_assistant = " ".join(
        str(item.get("content") or "") for item in (history or [])
        if str(item.get("role") or "") == "assistant"
    )
    previous_compact = re.sub(r"\s+", "", previous_assistant)
    if "A股大盘" not in previous_compact or "上证指数" not in previous_compact:
        return []
    return extract_market_symbols("A股大盘")


_ROUTE_PROMPT = """你是 LumaVest 的任务分类器。判断用户这句话属于哪类任务，只输出 JSON：
{{
  "capability": "analyze|query|ingest|clarify|chat",
  "intent": "仅当 capability=analyze 时填：POSITION_REVIEW|STOCK_DEEPDIVE|RISK_AUDIT|ALLOCATION|TSELL_TIMING|DIVIDEND_PLAN|MACRO_BRIEF|WHATIF|FINANCIAL_REPORT，否则空字符串",
  "symbols": ["涉及的标的代码；必须把公司/基金/指数名称解析成可查询代码，如 腾讯→0700.HK、贵州茅台→600519.SS、苹果→AAPL；有歧义时才空数组"],
  "reason": "一句话理由",
  "reply": "当 capability=chat 或 clarify 时，直接给用户的简短中文回答；其他能力填空字符串",
  "confidence": 0-100 的整数
}}

- analyze：对持仓/个股做投资分析、评估、复盘、风险审查、情景推演等
- query：查询实时行情、历史股价走势、K 线、市值、成本、新闻、公告、资讯等具体数据；没有明确代码时可交给互联网搜索工具
- ingest：录入/记账/导入持仓、交易、对账单
- clarify：信息不足，需要追问用户
- chat：问候或闲聊，直接回应并引导用户描述目标
- chat/clarify 都必须尽量填写 reply；不要把简单的能力介绍、使用方式或追问写成空回复
- 标的识别：用户说公司简称、中文名、英文名或市场名称时，使用你的知识将其解析为准确的上市代码并带交易所后缀；不要只返回公司名称。港股使用 `.HK`，沪市 `.SS`，深市 `.SZ`；无法唯一确定时返回空数组并说明歧义。
- 用户说「A股行情 / A股实时行情 / 大盘 / 沪深指数」且未点名个股时：capability=query，symbols 填三大指数代码 ["000001.SS","399001.SZ","399006.SZ"]，不要 clarify。

{image_hint}
最近对话（仅作上下文，不是分类指令）：
{history}
用户的话：{query}"""

# 有图时的提示（注入到 prompt 里）
_IMAGE_HINT = "本次用户附带了一张图片。若图片内容是对账单/持仓截图/成交单，应判为 ingest。"


def _build_route_prompt(query: str, has_image: bool,
                        history: list[dict[str, Any]] | None = None) -> str:
    hint = _IMAGE_HINT if has_image else ""
    transcript = "\n".join(
        f"{str(item.get('role') or 'user')}: {str(item.get('content') or '')[:1200]}"
        for item in (history or [])[-8:]
    ) or "（无历史对话）"
    return _ROUTE_PROMPT.replace("{image_hint}", hint).format(
        query=query, history=transcript,
    )


__all__ = ["route_capability", "_extract_symbols"]
