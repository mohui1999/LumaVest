"""用户自建行情源接入层 —— 让你的 MCP / Skill 成为自己的实时行情来源。

为什么需要这一层
----------------
``adapters/market.py`` 里只有 4 个公开内建源（yahoo / tencent / sina / eastmoney）。
但用户往往有自己的行情来源：自建服务、数据商提供的 MCP server、
本地桥接进程（通达信 / 同花顺）…… 这些**不可能内置进开源仓库**
（项目红线：适配层零硬编码，禁止出现任何真实域名 / IP / Token）。

所以设计成**声明式绑定**：用户把自己的工具绑成行情源，不用改一行代码。

三类来源
--------
========  =======================================  ==========================
kind      含义                                      能力由谁提供
========  =======================================  ==========================
builtin   随包内置的公开源                            内置适配器
mcp       用户在配置里直连一个 MCP 工具                MCP server
skill     用户在已装 Skill 里声明该绑定                 MCP server（Skill 转交）
========  =======================================  ==========================

**Skill 不新增能力，它只是帮你把 MCP 工具绑成行情源。**
这正是「MCP 加能力 / Skill 教怎么用」这条边界在行情场景的落地：
数据还是 MCP 拿的，Skill 负责声明「用哪个工具、字段怎么对」。

字段映射
--------
任意数据源出参格式都不同，所以绑定里带一份**声明式映射**（支持点路径）。
全部留空时走 :func:`detect_quote_map` 自动探测：先猜 rows 路径，
再按常见键名猜各字段。**猜不出来会明确告知哪一项没匹配上**，
绝不静默返回 0 条 —— 否则用户会以为「这个源没数据」。

红线
----
1. 本模块只接受**只读/联网**工具（权限闸由 ``ToolRegistry`` 统一把关）。
2. 出参一律经 ``normalize_quote`` 归一化，并带上 ``source`` / ``provider`` 保溯源。
3. 源自己给了 ``change`` / ``changePct`` 就**原样引用**；只有源没给时才派生，
   且在 ``derived`` 字段里显式标记，不假装是源给的。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from lumavest.adapters.base import PortfolioAdapter, QuoteAdapter, normalize_quote

# ---------------------------------------------------------------------------
# 常量：别名表
# ---------------------------------------------------------------------------
#: rows 数组可能藏在这些点路径下（按尝试顺序）
ROWS_PATHS: tuple[str, ...] = (
    "", "rows", "quotes", "quoteList", "list", "items", "data", "result", "results",
    "data.rows", "data.quotes", "data.list", "data.items", "data.result", "data.results",
    "data.data", "data.diff", "payload", "payload.rows", "payload.data", "body", "body.data",
)

#: 行情字段 → 常见键名（顺序即优先级）
FIELD_ALIASES: dict[str, tuple[str, ...]] = {
    "symbol": ("symbol", "code", "ticker", "secid", "sec_id", "symbolCode", "symbol_code",
               "stockCode", "stock_code", "id", "代码", "股票代码"),
    "price": ("price", "last", "lastPrice", "last_price", "close", "current", "latest",
              "now", "trade", "newPrice", "new_price", "price_current", "最新价", "现价"),
    "change": ("change", "chg", "diff", "delta", "changeAmount", "change_amount",
               "priceChange", "price_change", "涨跌", "涨跌额"),
    "changePct": ("changePct", "change_pct", "pct", "pctChange", "pct_change",
                  "changePercent", "change_percent", "changeRate", "change_rate",
                  "chgPct", "chg_pct", "percent", "涨跌幅", "涨幅"),
    "volume": ("volume", "vol", "turnover", "amount", "volumeAmount", "volume_amount",
               "成交量", "成交额"),
    "currency": ("currency", "ccy", "cur", "币种", "货币"),
    "prevClose": ("prevClose", "prev_close", "preClose", "pre_close", "previousClose",
                  "previous_close", "lastClose", "last_close", "yesterday", "昨收"),
}

#: K 线字段 → 常见键名
CHART_ALIASES: dict[str, tuple[str, ...]] = {
    "time": ("time", "date", "datetime", "timestamp", "ts", "day", "tradeDate", "trade_date",
             "时间", "日期"),
    "open": ("open", "o", "openPrice", "open_price", "开盘"),
    "high": ("high", "h", "highPrice", "high_price", "最高"),
    "low": ("low", "l", "lowPrice", "low_price", "最低"),
    "close": ("close", "c", "closePrice", "close_price", "收盘"),
    "volume": ("volume", "vol", "v", "成交量"),
}

#: ``quote_map`` / ``chart_map`` 里除字段外还允许的结构键（值同样是点路径）
MAPPING_STRUCTURAL_KEYS: frozenset[str] = frozenset({"rows"})

#: ``quote_map`` 的合法键全集 —— 校验用
ALLOWED_QUOTE_MAP_KEYS: frozenset[str] = frozenset(FIELD_ALIASES) | MAPPING_STRUCTURAL_KEYS

#: ``chart_map`` 的合法键全集 —— 校验用
ALLOWED_CHART_MAP_KEYS: frozenset[str] = frozenset(CHART_ALIASES) | MAPPING_STRUCTURAL_KEYS

#: 入参里 symbol 列表的常见参数名（顺序即优先级）
SYMBOL_ARG_ALIASES: tuple[str, ...] = (
    "symbols", "symbol", "codes", "code", "tickers", "ticker", "syms", "sym",
    "secids", "secid", "stocks", "stock", "list", "keys",
)

#: ``kind`` 合法值
KINDS: tuple[str, ...] = ("builtin", "mcp", "skill")

_SYMBOL_SUFFIXES = (".SS", ".SH", ".SZ", ".HK", ".US", ".BJ", ".OF")


class ProviderError(RuntimeError):
    """行情源不可用。``code`` 供上层决定是否继续故障转移。"""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code
        self.message = message or code


# ---------------------------------------------------------------------------
# 取值工具
# ---------------------------------------------------------------------------
def dig(obj: Any, path: str | None, default: Any = None) -> Any:
    """点路径取值，支持数组下标：``data.list.0.price``。空路径返回 ``obj`` 本身。"""
    if not path:
        return obj
    cur = obj
    for part in str(path).split("."):
        if isinstance(cur, dict):
            if part in cur:
                cur = cur[part]
            else:
                return default
        elif isinstance(cur, (list, tuple)):
            try:
                cur = cur[int(part)]
            except (ValueError, IndexError):
                return default
        else:
            return default
    return cur


def as_float(value: Any) -> float | None:
    """尽量转 float —— 兼容 ``"1,234.5"`` / ``"+2.31%"`` / ``"--"`` 这类脏值。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", "").replace("%", "").replace("+", "")
    if not text or text in {"-", "--", "null", "None", "nan"}:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def as_int(value: Any) -> int | None:
    """尽量转 int（用于券商 ID 这类整数；``None``/空串/脏值一律返回 ``None``）。"""
    number = as_float(value)
    return int(number) if number is not None else None


def _norm_key(key: Any) -> str:
    """键名归一：小写 + 去掉非字母数字，``changePct`` 与 ``change_pct`` 等价。"""
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", str(key).lower())


def _match_key(row: Any, aliases: tuple[str, ...]) -> str:
    """在 row 里按别名找到真实键名（大小写/下划线不敏感）。"""
    if not isinstance(row, dict):
        return ""
    index = {_norm_key(k): k for k in row}
    for alias in aliases:
        hit = index.get(_norm_key(alias))
        if hit is not None:
            return str(hit)
    return ""


def _pick(row: Any, path: str, aliases: tuple[str, ...]) -> Any:
    """取字段：显式点路径优先，取不到再按别名兜底。"""
    if path:
        value = dig(row, path)
        if value is not None:
            return value
    return _ci_get(row, aliases)


def _ci_get(row: Any, aliases: tuple[str, ...]) -> Any:
    key = _match_key(row, aliases)
    return row.get(key) if key else None


def symbol_key(symbol: Any) -> str:
    """标的比对键：去后缀、去前导零，让 ``600519`` 能匹配 ``600519.SS``。"""
    text = str(symbol or "").strip().upper()
    for suffix in _SYMBOL_SUFFIXES:
        if text.endswith(suffix):
            text = text[: -len(suffix)]
            break
    if text.isdigit():
        text = text.lstrip("0") or "0"
    return text


def _looks_like_row(obj: Any) -> bool:
    """判断一个 dict 是否「长得像一条行情」—— 同时有价格类与代码类键。"""
    if not isinstance(obj, dict):
        return False
    keys = {_norm_key(k) for k in obj}
    has_price = any(_norm_key(a) in keys for a in FIELD_ALIASES["price"])
    has_symbol = any(_norm_key(a) in keys for a in FIELD_ALIASES["symbol"])
    return has_price and has_symbol


# ---------------------------------------------------------------------------
# 绑定契约
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class QuoteBinding:
    """一条「用我的数据源取行情」的声明。

    可以来自两处：

    * ``config.toml`` 的 ``[[market.providers]]`` —— ``kind = "mcp"``（或 ``builtin``）
    * 已启用 Skill 的 ``[[data_sources]]``         —— ``kind = "skill"``
    """

    id: str
    kind: str = "mcp"
    tool: str = ""                       # mcp:{server}.{tool}；kind=builtin 时是适配器名
    enabled: bool = True
    priority: int = 0                    # 越大越优先
    label: str = ""
    symbols_arg: str = ""                # 空 = 自动探测
    currency: str = ""
    timeout_sec: int = 20
    extra_args: dict[str, Any] = field(default_factory=dict)
    quote_map: dict[str, str] = field(default_factory=dict)
    chart_tool: str = ""
    chart_symbol_arg: str = ""
    chart_range_arg: str = "range"
    chart_interval_arg: str = "interval"
    chart_map: dict[str, str] = field(default_factory=dict)
    skill_id: str = ""                   # kind=skill 时，声明它的 Skill

    def source_label(self) -> str:
        """写进 quote.source 的溯源标签 —— 一眼看出数据从哪来。"""
        if self.kind == "builtin":
            return self.tool or self.id
        if self.kind == "skill":
            return f"skill:{self.skill_id or self.id}"
        return f"mcp:{self.id}"

    def display_name(self) -> str:
        return self.label or f"{self.id}（{self.tool or '未绑定工具'}）"

    def to_public(self) -> dict[str, Any]:
        """给 CLI / 前端展示。字段完整到足以原样回读（避免序列化丢配置）。"""
        return {
            "id": self.id, "kind": self.kind, "tool": self.tool,
            "enabled": self.enabled, "priority": self.priority,
            "label": self.label, "symbolsArg": self.symbols_arg,
            "currency": self.currency, "timeoutSec": self.timeout_sec,
            "extraArgs": dict(self.extra_args),
            "quoteMap": dict(self.quote_map),
            "chartTool": self.chart_tool, "chartSymbolArg": self.chart_symbol_arg,
            "chartRangeArg": self.chart_range_arg, "chartIntervalArg": self.chart_interval_arg,
            "chartMap": dict(self.chart_map), "skillId": self.skill_id,
            "sourceLabel": self.source_label(),
        }


def normalize_tool_id(tool: str, kind: str = "mcp") -> str:
    """把工具 id 补全成规范形式。

    ``mcp`` / ``skill`` 绑定的工具恒是 MCP 工具，所以允许用户写简写
    ``my-server.quote``，这里自动补 ``mcp:`` 前缀。``builtin`` 的工具名是
    适配器名（如 ``tencent``），**不加前缀**。
    """
    text = str(tool or "").strip()
    if not text or ":" in text or kind == "builtin":
        return text
    return f"mcp:{text}"


def binding_from_dict(data: dict[str, Any], *, default_kind: str = "mcp",
                      skill_id: str = "") -> QuoteBinding:
    """从配置 / Skill 声明的原始字典构造绑定。字段名 snake 与 camel 都认。"""
    if not isinstance(data, dict):
        raise ProviderError("invalid_binding", "绑定必须是对象")

    ext_id = str(data.get("id") or "").strip()
    if not ext_id:
        raise ProviderError("invalid_binding", "绑定缺少 id")

    kind = str(data.get("kind") or default_kind).strip().lower()
    if kind not in KINDS:
        raise ProviderError("invalid_binding", f"kind 必须是 {KINDS} 之一，收到 {kind}")

    tool = normalize_tool_id(str(data.get("tool") or "").strip(), kind)

    def _map(*keys: str) -> dict[str, str]:
        for k in keys:
            v = data.get(k)
            if isinstance(v, dict):
                return {str(a): str(b) for a, b in v.items() if str(b).strip()}
        return {}

    def _int(*keys: str, default: int) -> int:
        for k in keys:
            v = data.get(k)
            if v is not None and str(v).strip() != "":
                try:
                    return int(v)
                except (TypeError, ValueError):
                    continue
        return default

    extra = data.get("extra_args") or data.get("extraArgs")
    return QuoteBinding(
        id=ext_id,
        kind=kind,  # type: ignore[arg-type]
        tool=tool,
        enabled=bool(data.get("enabled", True)),
        priority=_int("priority", default=0),
        label=str(data.get("label") or data.get("name") or ""),
        symbols_arg=str(data.get("symbols_arg") or data.get("symbolsArg") or ""),
        currency=str(data.get("currency") or ""),
        timeout_sec=_int("timeout_sec", "timeoutSec", default=20),
        extra_args=dict(extra) if isinstance(extra, dict) else {},
        quote_map=_map("quote_map", "quoteMap", "map"),
        chart_tool=normalize_tool_id(str(data.get("chart_tool") or data.get("chartTool") or "").strip(), kind),
        chart_symbol_arg=str(data.get("chart_symbol_arg") or data.get("chartSymbolArg") or ""),
        chart_range_arg=str(data.get("chart_range_arg") or data.get("chartRangeArg") or "range"),
        chart_interval_arg=str(data.get("chart_interval_arg") or data.get("chartIntervalArg") or "interval"),
        chart_map=_map("chart_map", "chartMap"),
        skill_id=skill_id or str(data.get("skill_id") or data.get("skillId") or ""),
    )


def sorted_bindings(bindings: list[QuoteBinding]) -> list[QuoteBinding]:
    """按 ``priority`` 降序（同优先级按 id 稳定排序）。"""
    return sorted(bindings, key=lambda b: (-int(b.priority), b.id))


# ---------------------------------------------------------------------------
# 自动探测
# ---------------------------------------------------------------------------
def detect_symbols_arg(schema: dict[str, Any] | None) -> str:
    """从工具入参 schema 猜「标的列表」参数名。"""
    props = (schema or {}).get("properties") or {}
    if not isinstance(props, dict) or not props:
        return ""
    index = {_norm_key(k): k for k in props}
    for alias in SYMBOL_ARG_ALIASES:
        hit = index.get(_norm_key(alias))
        if hit is not None:
            return str(hit)
    for key, piece in props.items():
        if isinstance(piece, dict) and piece.get("type") == "array":
            items = piece.get("items") or {}
            if not isinstance(items, dict) or items.get("type") in (None, "string"):
                return str(key)
    for key, piece in props.items():
        if isinstance(piece, dict) and piece.get("type") == "string":
            return str(key)
    return ""


def _deep_row_lists(
    payload: Any, *, max_depth: int = 4
) -> list[tuple[str, list[dict[str, Any]]]]:
    """广度优先收集所有「字典数组」及其点号路径（深度受限）。

    固定候选表覆盖不了 ``{"result": {"records": [...]}}`` 这类嵌套返回。
    这里做一次有限深度的搜索：**恰好一条**候选才敢用，多于一条就是有歧义，
    宁可返回空让用户显式映射，也不猜。
    """
    out: list[tuple[str, list[dict[str, Any]]]] = []
    queue: list[tuple[str, Any, int]] = [("", payload, 0)]
    while queue:
        path, node, depth = queue.pop(0)
        if depth >= max_depth:
            continue
        if isinstance(node, dict):
            for key, value in node.items():
                child = f"{path}.{key}" if path else str(key)
                if isinstance(value, list):
                    rows = [r for r in value if isinstance(r, dict)]
                    if rows:
                        out.append((child, rows))
                elif isinstance(value, dict):
                    queue.append((child, value, depth + 1))
        elif isinstance(node, list):
            for i, value in enumerate(node):
                if isinstance(value, dict):
                    queue.append((f"{path}[{i}]", value, depth + 1))
    return out


def find_rows(payload: Any, rows_path: str = "") -> tuple[list[dict[str, Any]], str]:
    """定位结果数组。返回 ``(rows, used_path)``。路径留空时按候选顺序猜。"""
    if payload is None:
        return [], ""

    if isinstance(payload, list):
        rows = [r for r in payload if isinstance(r, dict)]
        return (rows, "(root)") if rows else ([], "")

    if not isinstance(payload, dict):
        return [], ""

    if _looks_like_row(payload):
        return [payload], "(root)"

    candidates = (rows_path,) if rows_path else ROWS_PATHS
    for path in candidates:
        if not path:
            continue
        value = dig(payload, path)
        if isinstance(value, list):
            rows = [r for r in value if isinstance(r, dict)]
            if rows:
                return rows, path
        elif isinstance(value, dict) and _looks_like_row(value):
            return [value], path

    # 候选表没命中：退一步做有限深度的搜索（先看顶层只有一条的简单情形）
    lists = [v for v in payload.values() if isinstance(v, list) and v and isinstance(v[0], dict)]
    if len(lists) == 1:
        return [r for r in lists[0] if isinstance(r, dict)], "(inferred)"
    found = _deep_row_lists(payload)
    if len(found) == 1:
        path, rows = found[0]
        return rows, path
    return [], ""


def detect_field_map(row: Any, aliases: dict[str, tuple[str, ...]]) -> tuple[dict[str, str], list[str]]:
    """按别名表在样例行里找每个标准字段的真实键名。"""
    fields: dict[str, str] = {}
    missing: list[str] = []
    for name, names in aliases.items():
        hit = _match_key(row, names)
        if hit:
            fields[name] = hit
        elif name in ("symbol", "price"):
            missing.append(name)
    return fields, missing


def detect_quote_map(payload: Any) -> dict[str, Any]:
    """一步到位：从一份**样例返回**推断 rows 路径与字段映射。

    结果直接可以填进绑定的 ``quote_map`` —— 但请注意样例只代表一次返回，
    不同标的/不同时段字段可能变，所以探测结果建议先 ``probe`` 验证再落盘。
    """
    rows, used_path = find_rows(payload)
    sample = rows[0] if rows else (payload if isinstance(payload, dict) else {})
    fields, missing = detect_field_map(sample, FIELD_ALIASES)
    return {
        "rowsPath": "" if used_path == "(root)" else used_path,
        "usedPath": used_path,
        "rowCount": len(rows),
        "sampleRow": sample if isinstance(sample, dict) else {},
        "fields": fields,
        "missing": missing,
        "ok": not missing and bool(rows),
    }


def detect_chart_map(payload: Any) -> dict[str, Any]:
    """K 线版本的推断（字段名与行情不同：time/open/high/low/close/volume）。"""
    rows, used_path = find_rows(payload)
    sample = rows[0] if rows else (payload if isinstance(payload, dict) else {})
    fields, missing = detect_field_map(sample, CHART_ALIASES)
    return {
        "rowsPath": "" if used_path == "(root)" else used_path,
        "usedPath": used_path,
        "rowCount": len(rows),
        "sampleRow": sample if isinstance(sample, dict) else {},
        "fields": fields,
        "missing": missing,
        "ok": not missing and bool(rows),
    }


# ---------------------------------------------------------------------------
# 归一化
# ---------------------------------------------------------------------------
def to_quote(row: Any, binding: QuoteBinding, symbol: str) -> dict[str, Any]:
    """把数据源的一行原始记录转成标准 Quote。"""
    price = as_float(_pick(row, binding.quote_map.get("price", ""), FIELD_ALIASES["price"]))
    if price is None:
        raise ProviderError("bad_row", f"取不到价格字段：{sorted(row)[:12] if isinstance(row, dict) else row}")

    change = as_float(_pick(row, binding.quote_map.get("change", ""), FIELD_ALIASES["change"]))
    change_pct = as_float(_pick(row, binding.quote_map.get("changePct", ""), FIELD_ALIASES["changePct"]))
    prev_close = as_float(_pick(row, binding.quote_map.get("prevClose", ""), FIELD_ALIASES["prevClose"]))

    derived: list[str] = []
    if prev_close and change is None:
        change = round(price - prev_close, 6)
        derived.append("change")
    if prev_close and change_pct is None:
        change_pct = round((price - prev_close) / prev_close * 100, 6) if prev_close else 0.0
        derived.append("changePct")

    currency = (
        str(_pick(row, binding.quote_map.get("currency", ""), FIELD_ALIASES["currency"]) or "")
        or binding.currency
        or "CNY"
    )

    raw_symbol = _pick(row, binding.quote_map.get("symbol", ""), FIELD_ALIASES["symbol"])
    quote = normalize_quote({
        "symbol": symbol or str(raw_symbol or ""),
        "apiSymbol": str(raw_symbol or symbol or ""),
        "price": price,
        "change": change,
        "changePct": change_pct,
        "volume": as_float(_pick(row, binding.quote_map.get("volume", ""), FIELD_ALIASES["volume"])),
        "currency": currency,
    }, source=binding.source_label())

    quote["provider"] = binding.id
    if derived:
        quote["derived"] = derived
    return quote


def to_bar(row: Any, binding: QuoteBinding) -> dict[str, Any] | None:
    """把一行原始 K 线转成标准 bar；关键字段缺失则丢弃该行。"""
    bar = {
        "time": _pick(row, binding.chart_map.get("time", ""), CHART_ALIASES["time"]),
        "open": as_float(_pick(row, binding.chart_map.get("open", ""), CHART_ALIASES["open"])),
        "high": as_float(_pick(row, binding.chart_map.get("high", ""), CHART_ALIASES["high"])),
        "low": as_float(_pick(row, binding.chart_map.get("low", ""), CHART_ALIASES["low"])),
        "close": as_float(_pick(row, binding.chart_map.get("close", ""), CHART_ALIASES["close"])),
        "volume": as_float(_pick(row, binding.chart_map.get("volume", ""), CHART_ALIASES["volume"])),
    }
    if bar["close"] is None and bar["open"] is None:
        return None
    if bar["time"] is None:
        return None
    return bar


# ---------------------------------------------------------------------------
# 适配器
# ---------------------------------------------------------------------------
class ProviderQuoteAdapter(QuoteAdapter):
    """把一个**已注册的工具**（MCP / Skill 绑定）包装成行情适配器。

    调用走 ``ToolRegistry.invoke_by_id`` —— 因此白名单、权限闸、超时、审计、
    脱敏全部自动继承，本层不需要也不应该自己实现这些。
    """

    def __init__(self, binding: QuoteBinding, registry: Any) -> None:
        self.binding = binding
        self.registry = registry
        self.name = binding.source_label()

    # -- 内部 ---------------------------------------------------------------
    def _ctx(self, tool_id: str) -> Any:
        """每次调用都重新构造上下文。

        ⚠️ allowlist 必须写**本次要调的那个工具**，不能图省事写 ``binding.tool`` ——
        绑定可以同时挂一个 K 线工具（``chart_tool``），
        若 allowlist 只放了行情工具，K 线调用会被自己的角色闸挡住，
        然后静默回落到内建源，表现为「绑了 K 线源却不生效」。
        """
        from lumavest.tools import ToolContext

        return ToolContext(
            run_id="", agent="market-provider", market="",
            max_permission="network",
            allow={tool_id} if tool_id else None,
            audit=True,
        )

    def _call(self, tool_id: str, args: dict[str, Any]) -> Any:
        if not tool_id:
            raise ProviderError("not_bound", f"{self.binding.id} 未绑定工具")
        spec = self.registry.get(tool_id)
        if spec is None:
            raise ProviderError("tool_missing",
                                f"工具未注册：{tool_id}（MCP 是否已启用 / Skill 是否已安装？）")
        result = self.registry.invoke_by_id(tool_id, args, ctx=self._ctx(tool_id))
        if not result.get("ok"):
            raise ProviderError(str(result.get("error") or "invoke_failed"),
                                str(result.get("message") or ""))
        return result.get("data")

    def _extra(self, name: str) -> dict[str, Any]:
        return {k: v for k, v in self.binding.extra_args.items() if k != name}

    # -- 契约 ---------------------------------------------------------------
    def fetch_quotes(self, symbols: list[str]) -> list[dict[str, Any]]:
        arg = self.binding.symbols_arg or "symbols"
        args = {arg: list(symbols), **self._extra(arg)}
        payload = self._call(self.binding.tool, args)

        rows, used_path = find_rows(payload, self.binding.quote_map.get("rows", ""))
        if not rows:
            raise ProviderError(
                "empty_result",
                f"{self.binding.id} 返回里找不到行情数组（rows 路径试过 "
                f"{self.binding.quote_map.get('rows') or '常见候选'}）",
            )

        # 建索引：源可能一次返回多只，也可能只返回一只
        by_symbol: dict[str, Any] = {}
        for row in rows:
            key = symbol_key(_pick(row, self.binding.quote_map.get("symbol", ""),
                                   FIELD_ALIASES["symbol"]) or "")
            if key:
                by_symbol.setdefault(key, row)

        out: list[dict[str, Any]] = []
        for sym in symbols:
            row = by_symbol.get(symbol_key(sym))
            if row is None and len(rows) == 1 and len(symbols) == 1:
                row = rows[0]          # 单标的工具常直接返回一个对象
            if row is None:
                out.append({"symbol": sym,
                            "error": f"{self.binding.id} 未返回该标的（rows 路径={used_path or 'root'}）"})
                continue
            try:
                out.append(to_quote(row, self.binding, sym))
            except ProviderError as e:
                out.append({"symbol": sym, "error": e.message})
        return out

    def probe(self, symbols: list[str]) -> dict[str, Any]:
        """真调一次，把「原始返回 → rows 路径 → 字段映射 → 归一化」全链路摊开。

        用户接自己的数据源时**最该先跑这个**：探测出来的映射只是按键名猜的，
        只有真调一次才知道对不对得上。
        """
        arg = self.binding.symbols_arg or "symbols"
        payload = self._call(self.binding.tool, {arg: list(symbols), **self._extra(arg)})
        rows, used_path = find_rows(payload, self.binding.quote_map.get("rows", ""))
        try:
            quotes = self.fetch_quotes(symbols)
        except ProviderError as e:
            quotes = [{"symbol": s, "error": e.message} for s in symbols]
        return {
            "provider": self.binding.id,
            "kind": self.binding.kind,
            "tool": self.binding.tool,
            "sourceLabel": self.binding.source_label(),
            "symbolsArg": arg,
            "raw": payload,
            "rowCount": len(rows),
            "rowsPath": used_path,
            "detected": detect_quote_map(payload),
            "effectiveMap": dict(self.binding.quote_map),
            "quotes": quotes,
        }

    def fetch_chart(self, symbol: str, range_: str = "3mo", interval: str = "1d") -> list[dict[str, Any]]:
        tool_id = self.binding.chart_tool
        if not tool_id:
            raise ProviderError("no_chart_tool", f"{self.binding.id} 未绑定 K 线工具")

        # ⚠️ 不要退回到 binding.symbols_arg —— 行情工具常收**数组**（``symbols``），
        # 而 K 线工具几乎都收**单个**（``symbol``）。把 ``symbols`` 拿去调 K 线工具
        # 会被对方以「缺少必填参数 symbol」拒绝，然后整条源静默回落到内建 ——
        # 表现为「明明绑了 K 线源却不生效」。所以这里只认 chart_symbol_arg，
        # 没有再退到 K 线工具的通用名 ``symbol``（绑定时会尽量自动探测）。
        sym_arg = self.binding.chart_symbol_arg or "symbol"
        args: dict[str, Any] = {sym_arg: symbol, **self._extra(sym_arg)}
        if self.binding.chart_range_arg:
            args[self.binding.chart_range_arg] = range_
        if self.binding.chart_interval_arg:
            args[self.binding.chart_interval_arg] = interval

        payload = self._call(tool_id, args)
        rows, _ = find_rows(payload, self.binding.chart_map.get("rows", ""))
        bars = [b for b in (to_bar(r, self.binding) for r in rows if isinstance(r, dict)) if b]
        if not bars:
            raise ProviderError("empty_chart", f"{self.binding.id} 未返回可用 K 线")
        return bars


# ===========================================================================
# 组合数据源（持仓 / 交易 / 股息 / 券商 / 标的）
# ===========================================================================
#
# 与行情源同源同构：用户把自己的工具绑成**组合数据的来源**，
# 取回来经归一化写入本地库，此后 Agent 读的都是本地库 —— 一次入库、处处可用。
#
# 红线（比行情更严，因为这里涉及真金白银）：
#   1. **绝不重算后端的会计口径**。``avgCost`` / ``marketValue`` / ``pnl`` / ``pnlPct``
#      这些是券商或用户后端按自己的规则（FIFO、手续费、汇率）算出来的，
#      源没给就留空并上报缺失，**永不本地用 数量×现价 之类补一个**。
#   2. 只接受**只读 / 联网**工具（权限闸由 ``ToolRegistry`` 统一把关）。
#   3. 每条入库记录都带 ``source``，能回答「这个数字是谁给的」。

#: 组合数据的资源类型
PORTFOLIO_RESOURCES: tuple[str, ...] = ("holdings", "trades", "dividends", "brokers", "securities")

#: ``data_sources`` / 绑定里 ``resource`` 字段的别名（中英文都认）
RESOURCE_ALIASES: dict[str, str] = {
    "holding": "holdings", "holdings": "holdings", "position": "holdings",
    "positions": "holdings", "portfolio": "portfolio", "持仓": "holdings", "仓位": "holdings",
    "trade": "trades", "trades": "trades", "transaction": "trades", "transactions": "trades",
    "成交": "trades", "交易": "trades", "流水": "trades",
    "dividend": "dividends", "dividends": "dividends", "股息": "dividends", "分红": "dividends",
    "broker": "brokers", "brokers": "brokers", "account": "brokers", "accounts": "brokers",
    "券商": "brokers", "账户": "brokers",
    "security": "securities", "securities": "securities", "标的": "securities", "证券": "securities",
    "quote": "quote", "quotes": "quote", "market": "quote", "行情": "quote", "报价": "quote",
}

#: 市场入参的常见参数名（顺序即优先级）
MARKET_ARG_ALIASES: tuple[str, ...] = (
    "market", "markets", "marketKey", "market_key", "mkt", "marketType", "market_type", "市场",
)

#: 市场取值归一
_MARKET_WORDS: dict[str, str] = {
    "us": "us", "usa": "us", "美股": "us", "美国": "us", "usstock": "us", "nasdaq": "us", "nyse": "us",
    "cn": "cn", "a": "cn", "ashare": "cn", "a股": "cn", "中国": "cn", "沪深": "cn",
    "china": "cn", "sh": "cn", "sz": "cn", "sse": "cn", "szse": "cn",
    "hk": "hk", "港股": "hk", "香港": "hk", "hongkong": "hk", "hkg": "hk", "hkex": "hk",
    "all": "all", "*": "all", "全部": "all", "所有": "all", "全市场": "all",
}

#: 持仓字段 → 常见键名
HOLDING_ALIASES: dict[str, tuple[str, ...]] = {
    "symbol": ("symbol", "code", "ticker", "secid", "secId", "sec_id", "stockCode", "stock_code",
               "securityCode", "security_code", "代码", "股票代码", "证券代码"),
    "name": ("shortName", "short_name", "stockName", "stock_name", "securityName", "security_name",
             "secName", "sec_name", "displayName", "name", "名称", "股票名称", "证券名称"),
    "market": ("marketKey", "market_key", "market", "mkt", "市场", "交易市场"),
    "brokerId": ("brokerId", "broker_id", "brokerid", "accountId", "account_id", "券商id", "账户id"),
    "brokerName": ("brokerName", "broker_name", "broker", "accountName", "account_name",
                   "券商", "账户", "券商名称"),
    "quantity": ("quantity", "qty", "shares", "shareCount", "share_count", "position",
                 "positionQty", "position_qty", "holdingAmount", "holding_amount",
                 "数量", "持仓数量", "持股数", "股数", "持仓量"),
    "avgCost": ("avgCost", "avg_cost", "averageCost", "average_cost", "costPrice", "cost_price",
                "costBasis", "cost_basis", "cost", "成本价", "均价", "持仓成本", "成本单价"),
    "currentPrice": ("currentPrice", "current_price", "lastPrice", "last_price", "price",
                     "last", "now", "close", "现价", "最新价", "市价", "当前价"),
    "marketValue": ("marketValue", "market_value", "mktValue", "mkt_value", "positionValue",
                    "position_value", "value", "市值", "持仓市值", "参考市值"),
    "pnl": ("pnl", "profitLoss", "profit_loss", "unrealizedPnl", "unrealized_pnl",
            "floatingPnl", "floating_pnl", "profit", "盈亏", "浮动盈亏", "持仓盈亏"),
    "pnlPct": ("pnlPct", "pnl_pct", "pnlPercent", "pnl_percent", "profitPct", "profit_pct",
               "profitRate", "profit_rate", "pnlRatio", "盈亏率", "盈亏比例", "收益率"),
    "currency": ("currency", "ccy", "cur", "币种", "货币"),
    "snapshotDate": ("snapshotDate", "snapshot_date", "asOf", "as_of", "updateDate", "update_date",
                     "valuationDate", "valuation_date", "快照日", "估值日"),
}

#: 交易字段 → 常见键名
TRADE_ALIASES: dict[str, tuple[str, ...]] = {
    "symbol": HOLDING_ALIASES["symbol"],
    "name": HOLDING_ALIASES["name"],
    "market": HOLDING_ALIASES["market"],
    "brokerId": HOLDING_ALIASES["brokerId"],
    "brokerName": HOLDING_ALIASES["brokerName"],
    "tradeUid": ("tradeUid", "trade_uid", "tradeId", "trade_id", "orderId", "order_id",
                 "dealId", "deal_id", "uid", "成交编号", "成交序号", "流水号", "成交ID"),
    "tradeDate": ("tradeDate", "trade_date", "dealDate", "deal_date", "date", "tradeDay",
                  "trade_day", "成交日期", "交易日期", "日期"),
    "tradeTime": ("tradeTime", "trade_time", "dealTime", "deal_time", "time", "成交时间",
                  "交易时间", "时间"),
    "action": ("action", "side", "direction", "tradeType", "trade_type", "买卖", "方向", "交易方向"),
    "orderType": ("orderType", "order_type", "type", "操作", "操作类型", "委托类型"),
    "quantity": ("quantity", "qty", "shares", "shareCount", "share_count", "volume",
                 "数量", "成交数量", "股数"),
    "price": ("price", "tradePrice", "trade_price", "dealPrice", "deal_price", "avgPrice",
              "avg_price", "成交价", "成交均价", "价格", "均价"),
    "amount": ("amount", "turnover", "tradeAmount", "trade_amount", "dealAmount", "deal_amount",
               "成交额", "金额", "成交金额"),
    "commission": ("commission", "fee", "fees", "charge", "commissionFee", "commission_fee",
                   "手续费", "佣金", "费用"),
    "realizedPnl": ("realizedPnl", "realized_pnl", "realizedProfit", "realized_profit",
                    "已实现盈亏", "实现盈亏"),
    "currency": HOLDING_ALIASES["currency"],
    "note": ("note", "remark", "remarks", "memo", "comment", "备注", "说明"),
}

#: 股息字段 → 常见键名
DIVIDEND_ALIASES: dict[str, tuple[str, ...]] = {
    "symbol": HOLDING_ALIASES["symbol"],
    "name": HOLDING_ALIASES["name"],
    "market": HOLDING_ALIASES["market"],
    "brokerId": HOLDING_ALIASES["brokerId"],
    "brokerName": HOLDING_ALIASES["brokerName"],
    "date": ("recordDate", "record_date", "payDate", "pay_date", "exDate", "ex_date",
             "dividendDate", "dividend_date", "date", "登记日", "除权日", "派息日", "股息日期", "日期"),
    "time": ("recordTime", "record_time", "time", "时间"),
    "action": ("action", "dividendType", "dividend_type", "type", "类型", "股息类型"),
    "amount": ("netAmount", "net_amount", "net", "dividendAmount", "dividend_amount",
               "amount", "dividend", "税后金额", "股息金额", "净额", "金额"),
    "grossAmount": ("grossAmount", "gross_amount", "gross", "beforeTax", "before_tax",
                    "税前金额", "应发金额", "总额"),
    "taxAmount": ("taxAmount", "tax_amount", "tax", "withholdingTax", "withholding_tax",
                  "扣税", "税额", "税费"),
    "annualYield": ("annualizedDividendYieldPercent", "annualized_dividend_yield_percent",
                    "annualYield", "annual_yield", "dividendYield", "dividend_yield",
                    "yieldPercent", "yield_percent", "股息率", "年化股息率"),
    "currency": HOLDING_ALIASES["currency"],
    "note": TRADE_ALIASES["note"],
}

#: 券商字段 → 常见键名
BROKER_ALIASES: dict[str, tuple[str, ...]] = {
    "id": ("brokerId", "broker_id", "id", "accountId", "account_id", "券商标识"),
    "code": ("code", "brokerCode", "broker_code", "accountCode", "account_code", "编码", "券商代码"),
    "name": ("name", "brokerName", "broker_name", "accountName", "account_name",
             "券商", "名称", "券商名称", "账户名称"),
    "currency": HOLDING_ALIASES["currency"],
}

#: 标的字段 → 常见键名
SECURITY_ALIASES: dict[str, tuple[str, ...]] = {
    "symbol": HOLDING_ALIASES["symbol"],
    "market": HOLDING_ALIASES["market"],
    "api_symbol": ("apiSymbol", "api_symbol", "quoteSymbol", "quote_symbol", "行情代码"),
    "short_name": HOLDING_ALIASES["name"],
    "full_name": ("fullName", "full_name", "longName", "long_name", "companyName", "全称", "公司名称"),
    "currency": HOLDING_ALIASES["currency"],
    "asset_type": ("assetType", "asset_type", "type", "category", "类别", "资产类型"),
    "note": TRADE_ALIASES["note"],
}

#: 资源 → 别名表
PORTFOLIO_ALIASES: dict[str, dict[str, tuple[str, ...]]] = {
    "holdings": HOLDING_ALIASES,
    "trades": TRADE_ALIASES,
    "dividends": DIVIDEND_ALIASES,
    "brokers": BROKER_ALIASES,
    "securities": SECURITY_ALIASES,
}

#: 各资源的**必填**字段（探测时用来报「缺了什么」）
PORTFOLIO_REQUIRED: dict[str, tuple[str, ...]] = {
    "holdings": ("symbol", "quantity", "avgCost"),
    "trades": ("symbol", "tradeDate", "quantity", "price"),
    "dividends": ("symbol", "date", "amount"),
    "brokers": ("name",),
    "securities": ("symbol",),
}

#: 各资源 ``*_map`` 的合法键全集 —— 校验用
ALLOWED_PORTFOLIO_MAP_KEYS: dict[str, frozenset[str]] = {
    resource: frozenset(aliases) | MAPPING_STRUCTURAL_KEYS
    for resource, aliases in PORTFOLIO_ALIASES.items()
}

#: 买入 / 卖出词表（把各家写法归一成 BUY / SELL）
_BUY_WORDS: frozenset[str] = frozenset({
    "buy", "b", "bought", "purchase", "long", "open", "sub", "subscribe",
    "买入", "买", "建仓", "申购", "证券买入", "融资买入", "加仓",
})
_SELL_WORDS: frozenset[str] = frozenset({
    "sell", "s", "sold", "sale", "short", "close", "redeem",
    "卖出", "卖", "清仓", "赎回", "证券卖出", "融券卖出", "减仓",
})


def norm_resource(value: Any) -> str:
    """把 ``resource`` 写法归一（``持仓`` / ``position`` / ``holdings`` → ``holdings``）。"""
    return RESOURCE_ALIASES.get(_norm_key(value), "")


def norm_market(value: Any) -> str:
    """把市场写法归一成 ``us`` / ``cn`` / ``hk``；认不出来返回空串（调用方自行回退）。"""
    return _MARKET_WORDS.get(_norm_key(value), "")


def data_source_resource(data: Any) -> str:
    """读一条 ``data_sources`` 声明提供的是哪类数据。

    读不出 ``resource`` 时按「行情源」处理 —— 老 Skill 只声明行情，必须继续能用。
    """
    if not isinstance(data, dict):
        return "quote"
    for key in ("resource", "resource_type", "resourceType", "data_type", "dataType", "datatype", "what"):
        if key in data and str(data.get(key) or "").strip():
            return norm_resource(data[key]) or "quote"
    return "quote"


def detect_market_arg(schema: dict[str, Any] | None) -> str:
    """从工具入参 schema 猜「市场」参数名；猜不到返回空串（**不传**，而非瞎传）。"""
    props = (schema or {}).get("properties") or {}
    if not isinstance(props, dict) or not props:
        return ""
    index = {_norm_key(k): k for k in props}
    for alias in MARKET_ARG_ALIASES:
        hit = index.get(_norm_key(alias))
        if hit is not None:
            return str(hit)
    return ""


def _norm_action(value: Any) -> str:
    """方向归一成 ``BUY`` / ``SELL``；认不出来就原样大写返回（不猜）。"""
    text = str(value or "").strip()
    if not text:
        return ""
    key = _norm_key(text)
    if key in {_norm_key(w) for w in _BUY_WORDS}:
        return "BUY"
    if key in {_norm_key(w) for w in _SELL_WORDS}:
        return "SELL"
    return text.upper()


# ---------------------------------------------------------------------------
# 绑定契约
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class PortfolioBinding:
    """一条「用我的数据源取持仓 / 交易 / 股息」的声明。

    可以来自两处：

    * ``config.toml`` 的 ``[[portfolio.providers]]`` —— ``kind = "mcp"``（或 ``builtin``）
    * 已启用 Skill 的 ``data_sources``（``resource`` 指向组合资源）—— ``kind = "skill"``

    ``tools`` / ``maps`` 都按**资源**分槽：一个工具可以同时供持仓与交易，
    也可以各资源各用一个工具。
    """

    id: str
    kind: str = "mcp"
    enabled: bool = True
    priority: int = 0
    label: str = ""
    market: str = ""                     # 默认市场；留空 = 按请求的市场
    currency: str = ""
    market_arg: str = ""                 # 市场入参名；留空则自动探测（探测不到就不传）
    timeout_sec: int = 30
    extra_args: dict[str, Any] = field(default_factory=dict)
    tools: dict[str, str] = field(default_factory=dict)          # resource -> tool id
    maps: dict[str, dict[str, str]] = field(default_factory=dict)  # resource -> field map
    skill_id: str = ""

    def source_label(self) -> str:
        """写进 ``*.source`` 的溯源标签。"""
        if self.kind == "builtin":
            return self.tools.get("holdings") or self.id
        if self.kind == "skill":
            return f"skill:{self.skill_id or self.id}"
        return f"mcp:{self.id}"

    def display_name(self) -> str:
        return self.label or f"{self.id}（{len(self.tools)} 个资源工具）"

    def tool_for(self, resource: str) -> str:
        return str(self.tools.get(resource) or "")

    def map_for(self, resource: str) -> dict[str, str]:
        return dict(self.maps.get(resource) or {})

    def resources(self) -> list[str]:
        return [r for r in PORTFOLIO_RESOURCES if self.tools.get(r)]

    def to_public(self) -> dict[str, Any]:
        """给 CLI / 前端展示；字段完整到足以原样回读。"""
        return {
            "id": self.id, "kind": self.kind, "enabled": self.enabled,
            "priority": self.priority, "label": self.label,
            "market": self.market, "currency": self.currency,
            "marketArg": self.market_arg, "timeoutSec": self.timeout_sec,
            "extraArgs": dict(self.extra_args),
            "tools": dict(self.tools), "maps": {k: dict(v) for k, v in self.maps.items()},
            "resources": self.resources(),
            "skillId": self.skill_id, "sourceLabel": self.source_label(),
        }

    def to_config_dict(self) -> dict[str, Any]:
        """转成 ``[[portfolio.providers]]`` 能**原样回读**的字典（snake_case）。

        用 :meth:`to_public` 的 camelCase 结果直接回喂会让 ``tools`` / ``maps``
        整体丢失（构造器认的是 ``*_tool`` / ``*_map`` 平铺键），所以单独给一个。
        """
        out: dict[str, Any] = {
            "id": self.id, "kind": self.kind, "enabled": self.enabled,
            "priority": self.priority, "label": self.label, "market": self.market,
            "currency": self.currency, "market_arg": self.market_arg,
            "timeout_sec": self.timeout_sec, "extra_args": dict(self.extra_args),
        }
        for slot, tool_id in self.tools.items():
            out["tool" if slot == "holdings" else f"{slot}_tool"] = tool_id
        for slot, mapping in self.maps.items():
            out[f"{slot}_map"] = dict(mapping)
        return out


#: 绑定里 ``tool`` 关键字 → 资源槽位（同时兼容 ``holdings_tool`` 这类显式写法）
_TOOL_KEYS: dict[str, str] = {
    "tool": "holdings",
    "holdings_tool": "holdings", "holdingsTool": "holdings", "tool_holdings": "holdings",
    "trades_tool": "trades", "tradesTool": "trades", "tool_trades": "trades",
    "dividends_tool": "dividends", "dividendsTool": "dividends", "tool_dividends": "dividends",
    "brokers_tool": "brokers", "brokersTool": "brokers", "tool_brokers": "brokers",
    "securities_tool": "securities", "securitiesTool": "securities", "tool_securities": "securities",
}

_MAP_KEYS: dict[str, str] = {
    "holdings_map": "holdings", "holdingsMap": "holdings",
    "trades_map": "trades", "tradesMap": "trades",
    "dividends_map": "dividends", "dividendsMap": "dividends",
    "brokers_map": "brokers", "brokersMap": "brokers",
    "securities_map": "securities", "securitiesMap": "securities",
}

#: 对外暴露一份工具键映射（校验器要按它遍历），值域 = 资源名
PORTFOLIO_TOOL_KEYS: dict[str, str] = dict(_TOOL_KEYS)


def portfolio_binding_from_dict(data: dict[str, Any], *, default_kind: str = "mcp",
                                skill_id: str = "", resource: str = "") -> PortfolioBinding:
    """从配置 / Skill 声明的原始字典构造组合绑定。snake 与 camel 都认。

    ``resource`` 用于 Skill 逐资源声明（一条声明只给一个资源）时指明槽位；
    配置里的 ``[[portfolio.providers]]`` 通常一次给全（``tool`` + ``trades_tool`` …）。
    """
    if not isinstance(data, dict):
        raise ProviderError("invalid_binding", "绑定必须是对象")

    ext_id = str(data.get("id") or "").strip()
    if not ext_id:
        raise ProviderError("invalid_binding", "绑定缺少 id")

    kind = str(data.get("kind") or default_kind).strip().lower()
    if kind not in KINDS:
        raise ProviderError("invalid_binding", f"kind 必须是 {KINDS} 之一，收到 {kind}")

    def _int(*keys: str, default: int) -> int:
        for k in keys:
            v = data.get(k)
            if v is not None and str(v).strip() != "":
                try:
                    return int(v)
                except (TypeError, ValueError):
                    continue
        return default

    tools: dict[str, str] = {}
    for key, slot in _TOOL_KEYS.items():
        if key in data:
            tools[slot] = normalize_tool_id(str(data.get(key) or "").strip(), kind)

    # 单资源声明（Skill 逐条写 data_sources 时用）
    if resource and resource != "portfolio" and resource in PORTFOLIO_ALIASES:
        slot_tool = str(data.get("tool") or "").strip()
        if slot_tool:
            tools[resource] = normalize_tool_id(slot_tool, kind)

    tools = {k: v for k, v in tools.items() if v}

    maps: dict[str, dict[str, str]] = {}
    for key, slot in _MAP_KEYS.items():
        v = data.get(key)
        if isinstance(v, dict):
            maps[slot] = {str(a): str(b) for a, b in v.items() if str(b).strip()}
    # ``map`` / ``<resource>_map`` 在单资源声明里是裸映射
    raw_map = data.get("map") or data.get("field_map") or data.get("fieldMap")
    if isinstance(raw_map, dict) and resource and resource != "portfolio":
        maps[resource] = {str(a): str(b) for a, b in raw_map.items() if str(b).strip()}

    if not tools:
        raise ProviderError("invalid_binding", f"{ext_id} 没有绑定任何组合资源工具")

    extra = data.get("extra_args") or data.get("extraArgs")
    market = norm_market(data.get("market") or data.get("default_market") or data.get("defaultMarket"))
    binding = PortfolioBinding(
        id=ext_id,
        kind=kind,  # type: ignore[arg-type]
        enabled=bool(data.get("enabled", True)),
        priority=_int("priority", default=0),
        label=str(data.get("label") or data.get("name") or ""),
        market=market,
        currency=str(data.get("currency") or ""),
        market_arg=str(data.get("market_arg") or data.get("marketArg") or ""),
        timeout_sec=_int("timeout_sec", "timeoutSec", default=30),
        extra_args=dict(extra) if isinstance(extra, dict) else {},
        tools=tools,
        maps=maps,
        skill_id=skill_id or str(data.get("skill_id") or data.get("skillId") or ""),
    )
    _validate_portfolio_maps(binding)
    return binding


def _validate_portfolio_maps(binding: PortfolioBinding) -> None:
    """映射里的键必须是该资源认识的字段 —— 写错的键要报错，不能静默忽略。"""
    for resource, mapping in binding.maps.items():
        allowed = ALLOWED_PORTFOLIO_MAP_KEYS.get(resource)
        if allowed is None:
            raise ProviderError("invalid_binding", f"{binding.id} 出现未知资源：{resource}")
        bad = [k for k in mapping if k not in allowed]
        if bad:
            raise ProviderError(
                "invalid_binding",
                f"{binding.id} 的 {resource}_map 含未知字段 {sorted(bad)}；"
                f"可用字段：{sorted(allowed - MAPPING_STRUCTURAL_KEYS)}",
            )


def sorted_portfolio_bindings(bindings: list[PortfolioBinding]) -> list[PortfolioBinding]:
    """按 ``priority`` 降序（同优先级按 id 稳定排序）。"""
    return sorted(bindings, key=lambda b: (-int(b.priority), b.id))


# ---------------------------------------------------------------------------
# 自动探测
# ---------------------------------------------------------------------------
def detect_portfolio_fields(row: Any, resource: str) -> tuple[dict[str, str], list[str]]:
    """按别名表在样例行里找字段真实键名；返回 ``(fields, missing)``。

    ``missing`` 只包含该资源的**必填**字段 —— 可选字段（市值/盈亏等）缺了不算错，
    但会在 probe 输出里单列出来，提醒用户「这些数源没给，本地不会替你算」。
    """
    aliases = PORTFOLIO_ALIASES.get(resource, {})
    fields: dict[str, str] = {}
    used: set[str] = set()
    for name, names in aliases.items():
        hit = _match_key(row, names)
        if hit and hit not in used:          # 同一个键不重复占两个字段
            fields[name] = hit
            used.add(hit)
    missing = [name for name in PORTFOLIO_REQUIRED.get(resource, ()) if name not in fields]
    return fields, missing


def optional_missing_fields(fields: dict[str, str], resource: str) -> list[str]:
    """该资源「非必填」但样例里没找到的字段 —— 提示用户源没提供（本地不会重算）。"""
    required = set(PORTFOLIO_REQUIRED.get(resource, ()))
    return [name for name in PORTFOLIO_ALIASES.get(resource, {}) if name not in fields and name not in required]


def detect_portfolio_map(payload: Any, resource: str = "holdings") -> dict[str, Any]:
    """一步到位：从一份样例返回推断 rows 路径与字段映射。"""
    rows, used_path = find_rows(payload)
    sample = rows[0] if rows else (payload if isinstance(payload, dict) else {})
    fields, missing = detect_portfolio_fields(sample, resource)
    return {
        "resource": resource,
        "rowsPath": "" if used_path == "(root)" else used_path,
        "usedPath": used_path,
        "rowCount": len(rows),
        "sampleRow": sample if isinstance(sample, dict) else {},
        "fields": fields,
        "missing": missing,
        "missingOptional": optional_missing_fields(fields, resource),
        "ok": not missing and bool(rows),
    }


# ---------------------------------------------------------------------------
# 归一化（★ 只做格式对齐，绝不做会计重算）
# ---------------------------------------------------------------------------
def _row_market(row: Any, binding: PortfolioBinding, resource: str, fallback: str) -> str:
    """行里自带市场就用行里的，否则用请求的市场。

    ``all`` 是绑定层的「覆盖全部市场」标记，不是合法的单行市场值 —— 忽略它。
    """
    raw = _pick(row, binding.map_for(resource).get("market", ""), HOLDING_ALIASES["market"])
    picked = norm_market(raw)
    return picked if picked in ("us", "cn", "hk") else fallback


def to_holding(row: Any, binding: PortfolioBinding, market: str) -> dict[str, Any]:
    """原始记录 → 标准持仓行（camelCase，直接可喂 ``store.save_holdings``）。

    ``marketValue`` / ``pnl`` / ``pnlPct`` / ``currentPrice`` 源没给就留 ``None``：
    这些是后端的会计口径，本地**不重算**。
    """
    fmap = binding.map_for("holdings")
    symbol = str(_pick(row, fmap.get("symbol", ""), HOLDING_ALIASES["symbol"]) or "").strip()
    if not symbol:
        raise ProviderError("bad_row", f"持仓行缺少标的字段：{sorted(row)[:12] if isinstance(row, dict) else row}")

    quantity = as_float(_pick(row, fmap.get("quantity", ""), HOLDING_ALIASES["quantity"]))
    if quantity is None:
        raise ProviderError("bad_row", f"{symbol} 缺持仓数量（quantity）")

    avg_cost = as_float(_pick(row, fmap.get("avgCost", ""), HOLDING_ALIASES["avgCost"]))
    if avg_cost is None:
        raise ProviderError(
            "bad_row",
            f"{symbol} 缺成本价（avgCost）—— 成本是后端的会计口径，本地不替你算，"
            f"请补 holdings_map.avgCost 指向真实字段",
        )

    return {
        "symbol": symbol,
        "market": _row_market(row, binding, "holdings", market),
        "name": str(_pick(row, fmap.get("name", ""), HOLDING_ALIASES["name"]) or "").strip(),
        "brokerId": as_int(_pick(row, fmap.get("brokerId", ""), HOLDING_ALIASES["brokerId"])) or 0,
        "brokerName": str(_pick(row, fmap.get("brokerName", ""), HOLDING_ALIASES["brokerName"]) or "").strip(),
        "quantity": quantity,
        "avgCost": avg_cost,
        "currentPrice": as_float(_pick(row, fmap.get("currentPrice", ""), HOLDING_ALIASES["currentPrice"])),
        "marketValue": as_float(_pick(row, fmap.get("marketValue", ""), HOLDING_ALIASES["marketValue"])),
        "pnl": as_float(_pick(row, fmap.get("pnl", ""), HOLDING_ALIASES["pnl"])),
        "pnlPct": as_float(_pick(row, fmap.get("pnlPct", ""), HOLDING_ALIASES["pnlPct"])),
        "currency": str(_pick(row, fmap.get("currency", ""), HOLDING_ALIASES["currency"]) or "")
                    or binding.currency or "USD",
        "snapshotDate": str(_pick(row, fmap.get("snapshotDate", ""), HOLDING_ALIASES["snapshotDate"]) or "")[:10],
    }


def to_trade(row: Any, binding: PortfolioBinding, market: str) -> dict[str, Any]:
    """原始记录 → 标准交易行。

    ``amount`` 是 schema 的必填项，源不给时用 ``price × quantity`` 补，
    并在返回里用 ``derivedFields`` 标注 —— 这是**成交金额恒等式**，
    与成本/盈亏那类会计口径不同，但仍如实告知，不悄悄替用户算。
    """
    fmap = binding.map_for("trades")
    symbol = str(_pick(row, fmap.get("symbol", ""), TRADE_ALIASES["symbol"]) or "").strip()
    if not symbol:
        raise ProviderError("bad_row", f"交易行缺少标的字段：{sorted(row)[:12] if isinstance(row, dict) else row}")

    trade_date = str(_pick(row, fmap.get("tradeDate", ""), TRADE_ALIASES["tradeDate"]) or "").strip()[:10]
    if not trade_date:
        raise ProviderError("bad_row", f"{symbol} 缺成交日期（tradeDate）")

    quantity = as_float(_pick(row, fmap.get("quantity", ""), TRADE_ALIASES["quantity"]))
    if quantity is None:
        raise ProviderError("bad_row", f"{symbol} 缺成交数量（quantity）")
    price = as_float(_pick(row, fmap.get("price", ""), TRADE_ALIASES["price"]))
    if price is None:
        raise ProviderError("bad_row", f"{symbol} 缺成交价（price）")

    action = _norm_action(_pick(row, fmap.get("action", ""), TRADE_ALIASES["action"]))
    derived: list[str] = []
    if quantity < 0:                      # 数量恒正、方向由 action 决定（schema 约定）
        quantity = abs(quantity)
        action = action or "SELL"         # 源没给方向时，负数量本身就说明是卖出
        derived.append("quantity.sign")

    amount = as_float(_pick(row, fmap.get("amount", ""), TRADE_ALIASES["amount"]))
    if amount is None:
        amount = round(price * quantity, 6)
        derived.append("amount")

    out = {
        "symbol": symbol,
        "market": _row_market(row, binding, "trades", market),
        "tradeUid": str(_pick(row, fmap.get("tradeUid", ""), TRADE_ALIASES["tradeUid"]) or "").strip(),
        "brokerId": as_int(_pick(row, fmap.get("brokerId", ""), TRADE_ALIASES["brokerId"])) or 0,
        "tradeDate": trade_date,
        "tradeTime": str(_pick(row, fmap.get("tradeTime", ""), TRADE_ALIASES["tradeTime"]) or "").strip(),
        "action": action or "BUY",
        "orderType": str(_pick(row, fmap.get("orderType", ""), TRADE_ALIASES["orderType"]) or "").strip(),
        "quantity": quantity,
        "price": price,
        "amount": amount,
        "commission": as_float(_pick(row, fmap.get("commission", ""), TRADE_ALIASES["commission"])) or 0,
        "realizedPnl": as_float(_pick(row, fmap.get("realizedPnl", ""), TRADE_ALIASES["realizedPnl"])),
        "currency": str(_pick(row, fmap.get("currency", ""), TRADE_ALIASES["currency"]) or "")
                    or binding.currency or "USD",
        "note": str(_pick(row, fmap.get("note", ""), TRADE_ALIASES["note"]) or "").strip(),
    }
    if derived:
        out["derivedFields"] = derived
    return out


def to_dividend(row: Any, binding: PortfolioBinding, market: str) -> dict[str, Any]:
    """原始记录 → 标准股息行。"""
    fmap = binding.map_for("dividends")
    symbol = str(_pick(row, fmap.get("symbol", ""), DIVIDEND_ALIASES["symbol"]) or "").strip()
    if not symbol:
        raise ProviderError("bad_row", f"股息行缺少标的字段：{sorted(row)[:12] if isinstance(row, dict) else row}")

    record_date = str(_pick(row, fmap.get("date", ""), DIVIDEND_ALIASES["date"]) or "").strip()[:10]
    if not record_date:
        raise ProviderError("bad_row", f"{symbol} 缺股息日期（date）")

    amount = as_float(_pick(row, fmap.get("amount", ""), DIVIDEND_ALIASES["amount"]))
    if amount is None:
        raise ProviderError("bad_row", f"{symbol} 缺股息金额（amount）")

    gross = as_float(_pick(row, fmap.get("grossAmount", ""), DIVIDEND_ALIASES["grossAmount"]))
    tax = as_float(_pick(row, fmap.get("taxAmount", ""), DIVIDEND_ALIASES["taxAmount"]))
    return {
        "symbol": symbol,
        "market": _row_market(row, binding, "dividends", market),
        "brokerId": as_int(_pick(row, fmap.get("brokerId", ""), DIVIDEND_ALIASES["brokerId"])) or 0,
        "date": record_date,
        "time": str(_pick(row, fmap.get("time", ""), DIVIDEND_ALIASES["time"]) or "").strip(),
        "action": str(_pick(row, fmap.get("action", ""), DIVIDEND_ALIASES["action"]) or "dividend").strip(),
        "amount": amount,
        "grossAmount": gross,
        "taxAmount": tax,
        "currency": str(_pick(row, fmap.get("currency", ""), DIVIDEND_ALIASES["currency"]) or "")
                    or binding.currency or "USD",
        "annualizedDividendYieldPercent": as_float(
            _pick(row, fmap.get("annualYield", ""), DIVIDEND_ALIASES["annualYield"])
        ),
        "note": str(_pick(row, fmap.get("note", ""), DIVIDEND_ALIASES["note"]) or "").strip(),
    }


def to_broker(row: Any, binding: PortfolioBinding, market: str) -> dict[str, Any]:
    """原始记录 → 标准券商行。"""
    fmap = binding.map_for("brokers")
    name = str(_pick(row, fmap.get("name", ""), BROKER_ALIASES["name"]) or "").strip()
    if not name:
        raise ProviderError("bad_row", f"券商行缺少名称：{sorted(row)[:12] if isinstance(row, dict) else row}")
    return {
        "market": _row_market(row, binding, "brokers", market),
        "code": str(_pick(row, fmap.get("code", ""), BROKER_ALIASES["code"]) or "").strip() or name,
        "name": name,
        "currency": str(_pick(row, fmap.get("currency", ""), BROKER_ALIASES["currency"]) or "")
                    or binding.currency or "USD",
    }


def to_security(row: Any, binding: PortfolioBinding, market: str) -> dict[str, Any]:
    """原始记录 → 标准标的行（名称来自组合源自身，不是从行情接口猜的）。"""
    fmap = binding.map_for("securities")
    symbol = str(_pick(row, fmap.get("symbol", ""), SECURITY_ALIASES["symbol"]) or "").strip()
    if not symbol:
        raise ProviderError("bad_row", f"标的行缺少代码：{sorted(row)[:12] if isinstance(row, dict) else row}")
    return {
        "symbol": symbol,
        "market": _row_market(row, binding, "securities", market),
        "api_symbol": str(_pick(row, fmap.get("api_symbol", ""), SECURITY_ALIASES["api_symbol"]) or "").strip(),
        "short_name": str(_pick(row, fmap.get("short_name", ""), SECURITY_ALIASES["short_name"]) or "").strip(),
        "full_name": str(_pick(row, fmap.get("full_name", ""), SECURITY_ALIASES["full_name"]) or "").strip(),
        "currency": str(_pick(row, fmap.get("currency", ""), SECURITY_ALIASES["currency"]) or "")
                    or binding.currency or "USD",
        "asset_type": str(_pick(row, fmap.get("asset_type", ""), SECURITY_ALIASES["asset_type"]) or "")
                      .strip() or "EQUITY",
        "note": str(_pick(row, fmap.get("note", ""), SECURITY_ALIASES["note"]) or "").strip(),
    }


#: 资源 → 归一化函数
_PORTFOLIO_NORMALIZERS: dict[str, Any] = {
    "holdings": to_holding, "trades": to_trade, "dividends": to_dividend,
    "brokers": to_broker, "securities": to_security,
}


# ---------------------------------------------------------------------------
# 适配器
# ---------------------------------------------------------------------------
class PortfolioProviderAdapter(PortfolioAdapter):
    """把一个**已注册的工具**（MCP / Skill 绑定）包装成组合数据适配器。

    与行情版同理：调用走 ``ToolRegistry.invoke_by_id``，
    白名单 / 权限闸 / 超时 / 审计 / 脱敏全部自动继承。

    额外提供 :attr:`last_meta`：每次取数后记录「用了哪个工具、命中哪条 rows 路径、
    多少行归一化成功、哪些行被跳过、哪些字段源没给」，供同步结果与前端展示。
    """

    def __init__(self, binding: PortfolioBinding, registry: Any) -> None:
        self.binding = binding
        self.registry = registry
        self.name = binding.source_label()
        #: resource -> 最近一次取数的元信息
        self.last_meta: dict[str, dict[str, Any]] = {}

    # -- 内部 ---------------------------------------------------------------
    def _ctx(self, tool_id: str) -> Any:
        from lumavest.tools import ToolContext

        return ToolContext(
            run_id="", agent="portfolio-provider", market="",
            max_permission="network",
            allow={tool_id} if tool_id else None,
            audit=True,
        )

    def _call(self, tool_id: str, args: dict[str, Any]) -> Any:
        if not tool_id:
            raise ProviderError("not_bound", f"{self.binding.id} 未绑定该资源工具")
        spec = self.registry.get(tool_id)
        if spec is None:
            raise ProviderError("tool_missing",
                                f"工具未注册：{tool_id}（MCP 是否已启用 / Skill 是否已安装？）")
        result = self.registry.invoke_by_id(tool_id, args, ctx=self._ctx(tool_id))
        if not result.get("ok"):
            raise ProviderError(str(result.get("error") or "invoke_failed"),
                                str(result.get("message") or ""))
        return result.get("data")

    def _args(self, market: str) -> dict[str, Any]:
        """只传**探测到**的市场入参 —— 没探测到就不传，绝不瞎塞一个参数名。"""
        args: dict[str, Any] = {}
        arg = self.binding.market_arg
        if arg and market:
            args[arg] = market
        for key, value in self.binding.extra_args.items():
            if key != arg:
                args[key] = value
        return args

    def _fetch(self, resource: str, market: str) -> list[dict[str, Any]]:
        tool_id = self.binding.tool_for(resource)
        meta: dict[str, Any] = {
            "resource": resource, "market": market, "tool": tool_id,
            "rowCount": 0, "rowsPath": "", "ok": False, "skipped": False,
            "errors": [], "derived": {}, "missingOptional": [], "note": "",
        }
        self.last_meta[resource] = meta
        if not tool_id:
            meta["skipped"] = True
            meta["note"] = "未绑定该资源工具，跳过"
            return []

        args = self._args(market)
        meta["args"] = args
        try:
            payload = self._call(tool_id, args)
        except ProviderError as e:
            meta["errors"].append(f"{e.code}: {e.message}")
            return []
        except Exception as e:  # noqa: BLE001 - 单资源失败不该炸掉整次同步
            meta["errors"].append(f"invoke_failed: {e}")
            return []

        rows, used_path = find_rows(payload, self.binding.map_for(resource).get("rows", ""))
        meta["rowsPath"] = used_path
        meta["rowCount"] = len(rows)
        if not rows:
            meta["note"] = ("返回里找不到记录数组（rows 路径试过 "
                            f"{self.binding.map_for(resource).get('rows') or '常见候选'}）")
            return []

        normalize = _PORTFOLIO_NORMALIZERS.get(resource)
        out: list[dict[str, Any]] = []
        derived_rows = 0
        for i, row in enumerate(rows):
            try:
                item = normalize(row, self.binding, market)
            except ProviderError as e:
                if len(meta["errors"]) < 8:
                    meta["errors"].append(f"#{i} {e.message}")
                continue
            if item.pop("derivedFields", None):
                derived_rows += 1
            out.append(item)

        if out:
            sample = out[0]
            fields, _ = detect_portfolio_fields(sample, resource)
            meta["missingOptional"] = optional_missing_fields(fields, resource)
        meta["derivedRows"] = derived_rows
        meta["normalized"] = len(out)
        meta["errorsCount"] = len(meta["errors"])
        meta["ok"] = bool(out)
        return out

    # -- 契约 ---------------------------------------------------------------
    def holdings(self, market: str) -> list[dict[str, Any]]:
        return self._fetch("holdings", market)

    def trades(self, market: str) -> list[dict[str, Any]]:
        return self._fetch("trades", market)

    def dividends(self, market: str, year: str = "all") -> list[dict[str, Any]]:
        if year and year != "all":
            # 年过滤交给本地库做（SQL 更可靠），这里只取全量
            self.last_meta.setdefault("dividends", {})["yearRequested"] = year
        return self._fetch("dividends", market)

    def brokers(self, market: str) -> list[dict[str, Any]]:
        return self._fetch("brokers", market)

    def securities(self, market: str) -> list[dict[str, Any]]:
        return self._fetch("securities", market)

    # -- 探测 ---------------------------------------------------------------
    def probe(self, resource: str = "holdings", market: str = "") -> dict[str, Any]:
        """真调一次，把「原始返回 → rows 路径 → 字段映射 → 归一化」全链路摊开。"""
        resource = norm_resource(resource) or "holdings"
        if resource == "portfolio":
            resource = "holdings"
        market = market or self.binding.market or "us"
        tool_id = self.binding.tool_for(resource)
        arg = self.binding.market_arg
        args = self._args(market)
        payload: Any = None
        error = ""
        if tool_id:
            try:
                payload = self._call(tool_id, args)
            except ProviderError as e:
                error = f"{e.code}: {e.message}"
            except Exception as e:  # noqa: BLE001
                error = f"invoke_failed: {e}"
        else:
            error = "not_bound: 该资源没有绑定工具"

        rows, used_path = find_rows(payload) if payload is not None else ([], "")
        normalized: list[dict[str, Any]] = []
        for row in rows[:50]:
            try:
                normalized.append(_PORTFOLIO_NORMALIZERS[resource](row, self.binding, market))
            except ProviderError as e:
                normalized.append({"error": e.message})
        return {
            "provider": self.binding.id,
            "kind": self.binding.kind,
            "resource": resource,
            "tool": tool_id,
            "sourceLabel": self.binding.source_label(),
            "market": market,
            "marketArg": arg,
            "args": args,
            "error": error,
            "raw": payload,
            "rowCount": len(rows),
            "rowsPath": used_path,
            "detected": detect_portfolio_map(payload, resource) if payload is not None else {},
            "effectiveMap": self.binding.map_for(resource),
            "rows": normalized,
        }


__all__ = [
    "ALLOWED_CHART_MAP_KEYS",
    "ALLOWED_PORTFOLIO_MAP_KEYS",
    "ALLOWED_QUOTE_MAP_KEYS",
    "BROKER_ALIASES",
    "CHART_ALIASES",
    "DIVIDEND_ALIASES",
    "FIELD_ALIASES",
    "HOLDING_ALIASES",
    "KINDS",
    "MARKET_ARG_ALIASES",
    "MAPPING_STRUCTURAL_KEYS",
    "PORTFOLIO_ALIASES",
    "PORTFOLIO_REQUIRED",
    "PORTFOLIO_RESOURCES",
    "PORTFOLIO_TOOL_KEYS",
    "RESOURCE_ALIASES",
    "ROWS_PATHS",
    "SECURITY_ALIASES",
    "SYMBOL_ARG_ALIASES",
    "TRADE_ALIASES",
    "PortfolioBinding",
    "PortfolioProviderAdapter",
    "ProviderError",
    "ProviderQuoteAdapter",
    "QuoteBinding",
    "as_float",
    "as_int",
    "binding_from_dict",
    "data_source_resource",
    "detect_chart_map",
    "detect_field_map",
    "detect_market_arg",
    "detect_portfolio_fields",
    "detect_portfolio_map",
    "detect_quote_map",
    "detect_symbols_arg",
    "dig",
    "find_rows",
    "norm_market",
    "norm_resource",
    "normalize_tool_id",
    "optional_missing_fields",
    "portfolio_binding_from_dict",
    "sorted_bindings",
    "sorted_portfolio_bindings",
    "symbol_key",
    "to_bar",
    "to_broker",
    "to_dividend",
    "to_holding",
    "to_quote",
    "to_security",
    "to_trade",
]
