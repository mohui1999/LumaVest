"""行情适配器：多源 + 故障转移 + 本地缓存。

收录原则
--------
**只用公开接口**，不需要任何私有凭据。

===========  ========  ==========  ===================================
源           市场      需要 Key?   说明
===========  ========  ==========  ===================================
yahoo        us/hk     否          美股/港股首选，含日 K / 基本面
tencent      us/cn/hk  否          A 股最快，延迟低
sina         us/cn     否          备用
eastmoney    cn/hk     否          资金流、板块行情
===========  ========  ==========  ===================================

上面这 4 个是**内建**源。用户还可以把自己的数据源接进来：

* ``[[market.providers]]`` 直连一个 MCP 工具；
* 装一个 Skill，由它的 ``[[data_sources]]`` 声明绑定。

两者的解析在 :func:`resolve_sources` 里合并成**一条有序来源链**，
默认「用户源自建优先 → 内建源兜底」。详见 ``lumavest/adapters/providers.py``。

所有结果都要经 ``base.normalize_quote`` 归一化后才允许入库或渲染 ——
**任何展示给用户的数字都必须带 source 和 fetchedAt**。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

import httpx

from lumavest.adapters.base import QuoteAdapter, normalize_quote
from lumavest.adapters.providers import (
    ProviderError,
    ProviderQuoteAdapter,
    QuoteBinding,
    binding_from_dict,
    detect_quote_map,
    find_rows,
    sorted_bindings,
)
from lumavest import config
from lumavest.db import store

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)


def _client(timeout: int = 6) -> httpx.Client:
    return httpx.Client(timeout=timeout, follow_redirects=True, headers={"User-Agent": UA})


def _guess_api_symbol(symbol: str) -> str:
    """把本地代码转换成各数据源的符号。

    策略：已经带后缀的直接用；A 股 6 位数字按上交所/深交所推断。
    ⚠️ 这只是启发式猜测 —— 权威映射应以本地 ``securities.api_symbol`` 为准。
    """
    if re.fullmatch(r"[A-Za-z][A-Za-z0-9.\-]*", symbol):
        return symbol.upper()                       # AAPL / BRK.B
    if re.fullmatch(r"\d{6}", symbol):
        if symbol[0] == "6":
            return f"{symbol}.SS"
        if symbol[0] in ("0", "3"):
            return f"{symbol}.SZ"
        if symbol[:2] in ("11", "15", "16", "51", "52", "53", "56", "58"):
            return f"{symbol}.SZ" if symbol[0] == "1" else f"{symbol}.SS"
        return f"{symbol}.SH"
    if re.fullmatch(r"\d{5}", symbol):
        return f"{symbol}.HK"
    return symbol


class YahooAdapter(QuoteAdapter):
    name = "yahoo"

    def fetch_quotes(self, symbols: list[str]) -> list[dict[str, Any]]:
        api = [_guess_api_symbol(s) for s in symbols]
        out: list[dict[str, Any]] = []
        with _client() as c:
            r = c.get("https://query1.finance.yahoo.com/v7/finance/quote", params={
                "symbols": ",".join(api),
                "fields": "symbol,regularMarketPrice,regularMarketChange,"
                          "regularMarketChangePercent,regularMarketVolume,currency",
            })
            r.raise_for_status()
            data = r.json()["quoteResponse"]["result"]
        by_sym = {d["symbol"]: d for d in data}

        for sym, apis in zip(symbols, api):
            d = by_sym.get(apis)
            if not d:
                out.append({"symbol": sym, "error": "no data"})
                continue
            out.append(normalize_quote({
                "symbol": sym,
                "apiSymbol": apis,
                "price": d["regularMarketPrice"],
                "change": d.get("regularMarketChange", 0),
                "changePct": d.get("regularMarketChangePercent", 0),
                "volume": d.get("regularMarketVolume"),
                "currency": d.get("currency", "USD"),
            }, source=self.name))
        return out

    def fetch_chart(self, symbol: str, range_: str = "3mo", interval: str = "1d") -> list[dict[str, Any]]:
        api = _guess_api_symbol(symbol)
        with _client() as c:
            r = c.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{api}",
                      params={"range": range_, "interval": interval},
                      headers={"User-Agent": "Mozilla/5.0"})
            r.raise_for_status()
            j = r.json()["chart"]["result"][0]
        ts = j.get("timestamp", [])
        q = j["indicators"]["quote"][0]
        rows = []
        for i, t in enumerate(ts):
            rows.append({
                "time": t,
                "open": (q["open"] or [None])[i],
                "high": (q["high"] or [None])[i],
                "low": (q["low"] or [None])[i],
                "close": (q["close"] or [None])[i],
                "volume": (q["volume"] or [None])[i],
            })
        return rows


class TencentAdapter(QuoteAdapter):
    """腾讯行情（gtimg）—— A 股/港股首选，免 key，延迟低。"""
    name = "tencent"

    def fetch_quotes(self, symbols: list[str]) -> list[dict[str, Any]]:
        api = [_guess_api_symbol(s) for s in symbols]
        codes = []
        for a in api:
            if a.endswith(".SS"):
                codes.append("sh" + a[:-3])
            elif a.endswith(".SZ"):
                codes.append("sz" + a[:-3])
            elif a.endswith(".HK"):
                codes.append("hk" + a[:-3].lstrip("0").rjust(5, "0"))
            else:
                codes.append("us" + a)
        out: list[dict[str, Any]] = []
        with _client() as c:
            r = c.get("https://qt.gtimg.cn/q=" + ",".join(codes))
            r.encoding = "gbk"        # 腾讯返回 GBK，Windows 上尤其要注意显式声明
            text = r.text
        for sym, api_sym, block in zip(symbols, api, [x for x in text.split(";") if "=" in x]):
            try:
                payload = block.split('="')[1].strip('"')
                fields = payload.split("~")
                price = float(fields[3])
                prev = float(fields[4])
                change = round(price - prev, 4)
                pct = round(change / prev * 100, 4) if prev else 0.0
                out.append(normalize_quote({
                    "symbol": sym, "apiSymbol": api_sym, "price": price,
                    "change": change, "changePct": pct,
                    "volume": float(fields[6]) if fields[6] else None,
                    "currency": "CNY" if api_sym.endswith((".SS", ".SZ")) else "HKD" if api_sym.endswith(".HK") else "USD",
                }, source=self.name))
            except Exception as e:  # noqa: BLE001 - 单只失败不影响整批
                out.append({"symbol": sym, "error": str(e)})
        return out

    def fetch_chart(self, symbol: str, range_: str = "3mo", interval: str = "1d") -> list[dict[str, Any]]:
        api = _guess_api_symbol(symbol)
        code = api[:-3].lower() if "." in api else api
        prefix = "sh" if api.endswith(".SS") else "sz"
        with _client() as c:
            r = c.get("https://web.ifzq.gtimg.cn/appstock/app/fqkline/get",
                      params={"param": f"{prefix}{code},day,,,320,qfq"})
            j = r.json()["data"][f"{prefix}{code}"]
        key = "qfqday" if j.get("qfqday") else "day"
        rows = []
        for it in j.get(key, []):
            rows.append({
                "time": it[0], "open": float(it[1]), "close": float(it[2]),
                "high": float(it[3]), "low": float(it[4]), "volume": float(it[5]),
            })
        return rows


class SinaAdapter(QuoteAdapter):
    """新浪行情接口，作为腾讯的备用源。"""
    name = "sina"

    def fetch_quotes(self, symbols: list[str]) -> list[dict[str, Any]]:
        api = [_guess_api_symbol(s) for s in symbols]
        codes = []
        for a in api:
            if a.endswith(".SS"): codes.append("sh" + a[:-3])
            elif a.endswith(".SZ"): codes.append("sz" + a[:-3])
            elif a.endswith(".HK"): codes.append("hk" + a[:-3].zfill(5))
            else: codes.append("gb_" + a.replace(".", "_"))
        with _client() as c:
            r = c.get("https://hq.sinajs.cn/list=" + ",".join(codes))
            r.encoding = "gbk"
            blocks = [line for line in r.text.splitlines() if '="' in line]
        out = []
        for sym, api_sym, block in zip(symbols, api, blocks):
            try:
                fields = block.split('="', 1)[1].rstrip('";').split(",")
                if api_sym.endswith((".SS", ".SZ")):
                    price, prev, volume = float(fields[3]), float(fields[2]), float(fields[8])
                    currency = "CNY"
                elif api_sym.endswith(".HK"):
                    price, prev, volume = float(fields[6]), float(fields[3]), float(fields[12])
                    currency = "HKD"
                else:
                    price, prev, volume = float(fields[1]), float(fields[26]), None
                    currency = "USD"
                change = price - prev
                out.append(normalize_quote({"symbol": sym, "apiSymbol": api_sym, "price": price,
                    "change": change, "changePct": change / prev * 100 if prev else 0,
                    "volume": volume, "currency": currency}, source=self.name))
            except (IndexError, TypeError, ValueError) as e:
                out.append({"symbol": sym, "error": str(e)})
        return out

    def fetch_chart(self, symbol: str, range_: str = "3mo", interval: str = "1d") -> list[dict[str, Any]]:
        raise RuntimeError("新浪 K 线未实现，交由下一个行情源处理")


class EastmoneyAdapter(QuoteAdapter):
    """东方财富 push2 行情接口，覆盖 A 股、港股和美股快照。"""
    name = "eastmoney"

    def fetch_quotes(self, symbols: list[str]) -> list[dict[str, Any]]:
        api = [_guess_api_symbol(s) for s in symbols]
        secids = []
        for a in api:
            if a.endswith(".SS"): secids.append("1." + a[:-3])
            elif a.endswith(".SZ"): secids.append("0." + a[:-3])
            elif a.endswith(".HK"): secids.append("116." + a[:-3].zfill(5))
            else: secids.append("105." + a)
        with _client() as c:
            r = c.get("https://push2.eastmoney.com/api/qt/ulist.np/get", params={
                "fltt": "2", "fields": "f2,f3,f5,f12,f14", "secids": ",".join(secids)})
            rows = (r.json().get("data") or {}).get("diff") or []
        by_sym = {str(x.get("f12")): x for x in rows}
        out = []
        for sym, api_sym in zip(symbols, api):
            key = api_sym[:-3].lstrip("0") if api_sym.endswith(".HK") else api_sym[:-3] if "." in api_sym else api_sym
            d = by_sym.get(key)
            if not d or d.get("f2") in (None, "-"):
                out.append({"symbol": sym, "error": "no data"}); continue
            price = float(d["f2"]); pct = float(d.get("f3") or 0)
            out.append(normalize_quote({"symbol": sym, "apiSymbol": api_sym, "price": price,
                "changePct": pct, "change": price * pct / 100,
                "volume": d.get("f5"), "currency": "CNY" if api_sym.endswith((".SS", ".SZ")) else "HKD"}, source=self.name))
        return out

    def fetch_chart(self, symbol: str, range_: str = "3mo", interval: str = "1d") -> list[dict[str, Any]]:
        raise RuntimeError("东方财富 K 线未实现，交由下一个行情源处理")


# ---------------------------------------------------------------------------
# 来源解析：用户自建源（MCP / Skill）+ 内建源 → 一条有序来源链
# ---------------------------------------------------------------------------
_ADAPTERS: dict[str, type[QuoteAdapter]] = {
    "yahoo": YahooAdapter,
    "tencent": TencentAdapter,
    "sina": SinaAdapter,
    "eastmoney": EastmoneyAdapter,
}


#: 这些工具本身就是行情管线的一环，再被绑成行情源就会无限递归，必须挡掉
_SELF_REFERENTIAL_TOOLS: frozenset[str] = frozenset({
    "builtin:market.quote", "builtin:market.chart",
})


def canonical_api_symbol(symbol: str) -> str:
    """本地代码 → 缓存主键。

    缓存以这个值为准，**而不是数据源自报的 ``apiSymbol``** ——
    否则同一个标的在不同来源下会各写一份缓存，命中全靠运气。
    用户自建源报的 ``apiSymbol`` 往往是上游格式（如 ``600519`` 而非 ``600519.SS``），
    不归一化的话缓存永远打不中。
    """
    return _guess_api_symbol(symbol)


@dataclass
class ResolvedSource:
    """来源链上的一环。``adapter`` 为 None 表示这一环解析失败（原因见 ``reason``）。"""

    name: str
    kind: str                                  # builtin | mcp | skill
    adapter: QuoteAdapter | None = None
    binding: QuoteBinding | None = None
    reason: str = ""

    @property
    def usable(self) -> bool:
        return self.adapter is not None

    def to_public(self) -> dict[str, Any]:
        return {
            "name": self.name, "kind": self.kind, "usable": self.usable,
            "bindingId": self.binding.id if self.binding else "",
            "tool": self.binding.tool if self.binding else "",
            "reason": self.reason,
        }


def collect_bindings(cfg: Any | None = None) -> list[QuoteBinding]:
    """汇总所有行情源绑定：``config.toml`` 直连的 + 已启用 Skill 声明的。

    Skill 带来的绑定会带上 ``kind="skill"``，溯源时能一眼看出「这条是那个 Skill 配的」。
    """
    cfg = cfg or config.load()
    out: list[QuoteBinding] = []
    for raw in cfg.market.providers:
        try:
            payload = raw.model_dump(mode="json") if hasattr(raw, "model_dump") else dict(raw)
            out.append(binding_from_dict(payload, default_kind=str(payload.get("kind") or "mcp")))
        except ProviderError:
            continue                               # 单条坏配置不该让整条行情链失效
    try:                                           # Skill 绑定要读 DB，失败必须可降级
        from lumavest.extensions import skill_quote_bindings
        out.extend(skill_quote_bindings(cfg))
    except Exception:  # noqa: BLE001
        pass
    return sorted_bindings(out)


def _lazy_registry(cfg: Any | None = None, *, force: bool = False) -> Any | None:
    """按需装配工具注册表。

    **只在真有绑定需要工具时才装配** —— 否则每次 ``lumavest quote`` 都会去起 MCP
    子进程，白白付出启动代价。没有任何用户源时直接返回 ``None``，走纯内建路径。
    """
    if not force:
        try:
            needed = [b for b in collect_bindings(cfg) if b.enabled and b.tool and b.kind in ("mcp", "skill")]
        except Exception:  # noqa: BLE001
            needed = []
        if not needed:
            return None
    try:
        from lumavest.extensions import build_registry
        return build_registry(cfg)
    except Exception:  # noqa: BLE001 - 扩展子系统任何问题都不该阻断行情
        return None


def resolve_sources(
    cfg: Any | None = None, registry: Any | None = None
) -> tuple[list[ResolvedSource], list[dict[str, Any]]]:
    """解析出最终的来源顺序，并回报解析失败的原因（供 CLI/前端展示）。

    Returns
    -------
    (sources, issues)
        ``sources`` 只包含**可用**的来源；``issues`` 记录被跳过的绑定与原因。
    """
    cfg = cfg or config.load()
    issues: list[dict[str, Any]] = []
    user: list[ResolvedSource] = []

    for b in collect_bindings(cfg):
        if not b.enabled:
            issues.append({"binding": b.id, "reason": "已停用", "level": "info"})
            continue

        if b.kind == "builtin":
            cls = _ADAPTERS.get(b.tool or b.id)
            if cls is None:
                issues.append({"binding": b.id, "reason": f"未知内建适配器：{b.tool or b.id}", "level": "error"})
                continue
            user.append(ResolvedSource(name=cls.name, kind="builtin", adapter=cls(), binding=b))
            continue

        # mcp / skill —— 都必须落到一个真实注册的工具上
        tool_id = b.tool                       # binding_from_dict 已补全 mcp: 前缀
        if not tool_id:
            issues.append({"binding": b.id, "reason": "未指定 tool", "level": "error"})
            continue
        if tool_id in _SELF_REFERENTIAL_TOOLS:
            issues.append({
                "binding": b.id,
                "reason": f"不能把内建行情工具自己绑成行情源（会无限递归）：{tool_id}",
                "level": "error",
            })
            continue
        if registry is None:
            issues.append({"binding": b.id, "reason": "工具注册表未加载（无已启用的 MCP？）", "level": "warn"})
            continue
        if registry.get(tool_id) is None:
            issues.append({
                "binding": b.id,
                "reason": f"工具未注册：{tool_id}（MCP 未启用 / Skill 未安装 / allow_tools 未放行）",
                "level": "error",
            })
            continue

        user.append(ResolvedSource(
            name=b.source_label(), kind=b.kind,
            adapter=ProviderQuoteAdapter(b, registry), binding=b,
        ))

    builtin: list[ResolvedSource] = []
    if cfg.market.fallback_to_builtin:
        for name in cfg.market.sources:
            cls = _ADAPTERS.get(name)
            if cls is None:
                issues.append({"binding": f"builtin:{name}", "reason": f"未知内建源：{name}", "level": "error"})
                continue
            builtin.append(ResolvedSource(name=name, kind="builtin", adapter=cls()))

    order = (user + builtin) if cfg.market.prefer_user_sources else (builtin + user)
    return [s for s in order if s.usable], issues


def provider_status(cfg: Any | None = None, registry: Any | None = None) -> dict[str, Any]:
    """给 CLI / 前端看的来源链全貌（含被跳过的绑定与原因）。"""
    cfg = cfg or config.load()
    if registry is None:
        registry = _lazy_registry(cfg)
    sources, issues = resolve_sources(cfg, registry)
    return {
        "ok": True,
        "order": [s.to_public() for s in sources],
        "issues": issues,
        "bindings": [b.to_public() for b in collect_bindings(cfg)],
        "preferUserSources": cfg.market.prefer_user_sources,
        "fallbackToBuiltin": cfg.market.fallback_to_builtin,
        "builtinSources": list(cfg.market.sources),
        "registryLoaded": registry is not None,
    }


def probe_provider(
    binding: QuoteBinding, symbols: list[str], *, cfg: Any | None = None, registry: Any | None = None
) -> dict[str, Any]:
    """真实打一次用户的源，把「原始返回 → rows 路径 → 字段映射 → 归一化」全摊开。

    这是用户接自己数据源时**最该先跑的一步**：探测出来的映射只是猜测，
    只有真调一次才知道对不对。
    """
    cfg = cfg or config.load()
    if not symbols:
        return {"ok": False, "error": "invalid_args", "message": "至少要给一个标的"}

    if binding.kind == "builtin":
        cls = _ADAPTERS.get(binding.tool or binding.id)
        if cls is None:
            return {"ok": False, "error": "unknown_adapter", "message": f"未知内建适配器：{binding.tool}"}
        adapter = cls()
        return {"ok": True, "provider": binding.id, "kind": "builtin",
                "tool": cls.name, "symbolsArg": "", "raw": None,
                "quotes": adapter.fetch_quotes(list(symbols))}

    reg = registry if registry is not None else _lazy_registry(cfg, force=True)
    if reg is None:
        return {"ok": False, "error": "no_registry",
                "message": "没有可用的工具注册表：先装好并启用提供行情的 MCP server"}
    adapter = ProviderQuoteAdapter(binding, reg)
    try:
        out = adapter.probe(list(symbols))
    except ProviderError as e:
        return {"ok": False, "error": e.code, "message": e.message, "provider": binding.id}
    out["ok"] = True
    return out


# ---------------------------------------------------------------------------
# 对外主入口：带缓存 + 逐源故障转移
# ---------------------------------------------------------------------------
def _from_cache(row: Any) -> dict[str, Any]:
    """DB 行 → 与联网路径**完全一致**的标准 Quote。

    这层转换是必须的：库表列名是 snake_case（``change_pct`` / ``fetched_at``），
    而联网路径返回 camelCase（``changePct`` / ``fetchedAt``）。
    不统一的话，缓存一命中 ``changePct`` 就静默变成 ``None``，
    Agent 会拿到「有价格、没涨幅」的半残数据，而且毫无报错。
    """
    d = dict(row)
    return {
        "symbol": d.get("symbol"),
        "apiSymbol": d.get("api_symbol"),
        "price": d.get("price"),
        "change": d.get("change"),
        "changePct": d.get("change_pct"),
        "volume": d.get("volume"),
        "currency": d.get("currency"),
        "source": d.get("source"),
        "fetchedAt": d.get("fetched_at"),
        "cached": True,
    }


def fetch_quotes(
    symbols: list[str],
    *,
    force: bool = False,
    registry: Any | None = None,
    cfg: Any | None = None,
    sources: list[ResolvedSource] | None = None,
) -> list[dict[str, Any]]:
    """按解析出的来源顺序依次尝试，任一成功即采纳。结果写入本地缓存。

    用户自建源（MCP / Skill）默认排在前面，失败了自动回落到内建公开源 ——
    所以「自己配的源挂了」不会让行情整体不可用，只会多花一点重试时间。

    Parameters
    ----------
    force
        True 时跳过本地缓存直接联网。
    registry
        编排层已装配的工具注册表。**由调用方传入可以复用已启动的 MCP 会话**；
        不传则在确实存在用户绑定时才懒加载。
    """
    cfg = cfg or config.load()
    ttl = cfg.market.quote_ttl_sec

    # 1) 本地缓存命中（且 TTL 未过期）
    if cfg.market.cache_enabled and not force:
        cached: list[dict[str, Any]] = []
        missing: list[str] = []
        for s in symbols:
            row = store.get_cached_quote(canonical_api_symbol(s), max_age_sec=ttl)
            (cached.append(_from_cache(row)) if row else missing.append(s))
        if not missing:
            return cached
        symbols = missing

    # 2) 解析来源链（未显式传入时才解析，便于上层复用同一份顺序）
    #    ★ 这里必须自己去懒加载注册表：``lumavest quote`` 是一条独立命令，
    #    没有编排层帮它装配 registry。不加载的话用户绑的 MCP / Skill 源
    #    会被 resolve_sources 当成「未注册」静默跳过 —— 用户明明配了源却永远用不上。
    if sources is None:
        if registry is None:
            registry = _lazy_registry(cfg)
        chain = resolve_sources(cfg, registry)[0]
    else:
        chain = sources
    if not chain:
        return [{"symbol": s, "error": "没有任何可用行情源（内建源被关闭且用户源不可用）"} for s in symbols]

    # 3) 逐源故障转移
    last_err: Exception | None = None
    resolved: dict[str, dict[str, Any]] = {}
    pending = list(dict.fromkeys(symbols))
    for src in chain:
        if not pending or src.adapter is None:
            break
        try:
            quotes = src.adapter.fetch_quotes(pending)
        except Exception as e:  # noqa: BLE001 - 换下一个源
            last_err = e
            continue
        next_pending: list[str] = []
        for q in quotes:
            if "error" in q:
                next_pending.append(q.get("symbol"))
                continue
            resolved[q["symbol"]] = q
            if cfg.market.cache_enabled:
                # 缓存主键统一用本地代码派生的规范符号，跨来源共享同一份缓存
                store.cache_quote({**q, "apiSymbol": canonical_api_symbol(q["symbol"])})
        pending = [s for s in next_pending if s]

    return [resolved.get(s) or {"symbol": s, "error": f"所有行情源均失败：{last_err}"} for s in symbols]


def fetch_chart(
    symbol: str,
    range_: str = "3mo",
    interval: str = "1d",
    *,
    registry: Any | None = None,
    cfg: Any | None = None,
) -> list[dict[str, Any]]:
    """K 线：同样走来源链。没有绑定 K 线工具的用户源会被自动跳过。"""
    cfg = cfg or config.load()
    if registry is None:
        registry = _lazy_registry(cfg)      # 同 fetch_quotes：独立命令也要能用上用户源
    chain = resolve_sources(cfg, registry)[0]
    for src in chain:
        if src.adapter is None:
            continue
        try:
            bars = src.adapter.fetch_chart(symbol, range_, interval)
            if bars:
                return bars
        except Exception:  # noqa: BLE001, S110 - 这个源没有 K 线就换下一个
            continue
    return []


__all__ = [
    "EastmoneyAdapter",
    "ResolvedSource",
    "SinaAdapter",
    "TencentAdapter",
    "YahooAdapter",
    "canonical_api_symbol",
    "collect_bindings",
    "fetch_chart",
    "fetch_quotes",
    "probe_provider",
    "provider_status",
    "resolve_sources",
]
