"""组合数据源 —— 把任意来源的持仓 / 交易 / 股息取成标准结构，写进本地库。

本地库才是事实来源
------------------
无论数据来自哪里（用户自建的 MCP 工具、Skill 声明的工具、自托管 REST 后端、
演示假数据、手工导入），流程都是同一条：

    来源 → 取数 → 归一化（adapters.providers）→ 入库（adapters.ingest）→ 本地库

Agent 与前端永远只读本地库。所以「换个来源」是一次同步配置的事，
不动 Agent、不动角色分工、不动展示层。

隐私红线
--------
本文件里**没有任何**真实域名、账户或 Token。``base_url`` 与 ``token`` 全部来自：

    环境变量        LUMAVEST_PORTFOLIO__BASE_URL / LUMAVEST_PORTFOLIO__TOKEN
    凭据文件        ~/.config/lumavest/credentials.toml   (权限 0600)

fork 后部署了自己的后端，用 ``lumavest config set-source <URL> --token <TOKEN>``
配置即可，**切勿把任何凭据写进代码或提交到 git**。

幂等
----
所有写入都以业务主键 upsert，重复同步不会产生重复数据。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx

from lumavest.adapters.base import PortfolioAdapter, normalize_quote
from lumavest.adapters.ingest import import_bundle
from lumavest.adapters.providers import (
    PORTFOLIO_RESOURCES,
    PortfolioBinding,
    PortfolioProviderAdapter,
    ProviderError,
    norm_market,
    portfolio_binding_from_dict,
    sorted_portfolio_bindings,
)
from lumavest.config import Config

# ---------------------------------------------------------------------------
# 自托管组合后端适配器（REST / JSON）
# ---------------------------------------------------------------------------
class RestPortfolioAdapter(PortfolioAdapter):
    """适配 ``/portfolio/{market}/*`` 风格的 REST 组合后端。

    市场参数 ``{market}`` ∈ ``us`` | ``cn`` | ``hk``。
    这是**可选**的兜底来源：不配也能用 —— 只要你有一个能取数的 MCP / Skill 源，
    或者手工导入。历史配置里写的 ``adapter = "usstock-openapi"`` 仍然有效。
    """

    name = "rest-openapi"

    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        self.base_url = (cfg.portfolio.base_url or "").rstrip("/")
        if not self.base_url:
            raise ValueError(
                "未配置组合数据源地址。\n"
                "  lumavest config set-source https://<your-host>/api/backend --token <TOKEN>\n"
                "  （也可以完全不配：用 lumavest portfolio bind 接自己的 MCP / Skill 源）"
            )
        self._client = httpx.Client(
            timeout=cfg.portfolio.timeout_sec,
            headers=self._headers(),
            follow_redirects=True,
        )

    # ------------------------------------------------------------------
    def _headers(self) -> dict[str, str]:
        h = {"Accept": "application/json", "User-Agent": "lumavest/0.1"}
        token = self.cfg.portfolio.token
        if token:
            h["Authorization"] = f"Bearer {token.get_secret_value()}"
        return h

    def _get(self, path: str, **params: Any) -> Any:
        r = self._client.get(f"{self.base_url}{path}", params={k: v for k, v in params.items() if v is not None})
        r.raise_for_status()
        return r.json()

    def source_of(self, path: str) -> str:
        """生成溯源标记（不记录 token，只记录域名与路径）。"""
        host = self.base_url.split("//")[-1].split("/")[0]
        return f"portfolio-api:{host}{path}"

    # ------------------------------------------------------------------
    def brokers(self, market: str) -> list[dict[str, Any]]:
        return self._get(f"/portfolio/{market}/brokers") or []

    def holdings(self, market: str) -> list[dict[str, Any]]:
        return self._get(f"/portfolio/{market}/holdings") or []

    def trades(self, market: str) -> list[dict[str, Any]]:
        return self._get(f"/portfolio/{market}/trades") or []

    def securities(self, market: str) -> list[dict[str, Any]]:
        return self._get(f"/portfolio/{market}/securities") or []

    def dividends(self, market: str, year: str = "all") -> list[dict[str, Any]]:
        data = self._get("/dividends", market=market, year=year)
        return data.get("records", []) if isinstance(data, dict) else (data or [])

    def quote(self, symbols: list[str], source: str = "yahoo") -> list[dict[str, Any]]:
        raw = self._get("/market/quote", source=source, symbols=",".join(symbols))
        out = []
        for q in raw or []:
            q.setdefault("symbol", q.get("symbol"))
            q.setdefault("apiSymbol", q.get("symbol"))
            q.setdefault("source", f"{source}(via portfolio-api)")
            out.append(normalize_quote(q, source=q.get("source", source)))
        return out


#: 历史类名 —— 老代码 import 它也能用（仅保留，不再对外宣传）
USStockOpenAPIAdapter = RestPortfolioAdapter


class MockAdapter(PortfolioAdapter):
    """演示适配器 —— 纯假数据，用于 CI / 首次体验，不含任何真实持仓。

    只在你**显式**把 ``portfolio.adapter`` 设成 ``mock`` 时才会被使用，
    绝不会混进真实来源链 —— 往真实库里写假持仓比不写更糟。
    """

    name = "mock"

    def brokers(self, market: str) -> list[dict[str, Any]]:
        return [{"id": 1, "code": "DEMO", "name": "演示券商", "market": market, "currency": "USD"}]

    def holdings(self, market: str) -> list[dict[str, Any]]:
        return [
            {
                "symbol": "AAPL", "market": market, "brokerId": 1, "brokerName": "演示券商",
                "quantity": 55, "avgCost": 206.40,
                "currentPrice": 228.52, "marketValue": 12568.6, "pnl": 1216.6, "pnlPct": 10.72,
                "currency": "USD",
            },
            {
                "symbol": "MSFT", "market": market, "brokerId": 1, "brokerName": "演示券商",
                "quantity": 20, "avgCost": 402.10,
                "currentPrice": 388.45, "marketValue": 7769.0, "pnl": -273.0, "pnlPct": -3.39,
                "currency": "USD",
            },
        ]

    def trades(self, market: str) -> list[dict[str, Any]]:
        return [
            {"symbol": "AAPL", "market": market, "brokerId": 1, "tradeDate": "2026-03-11", "tradeTime": "10:15:00",
             "action": "BUY", "orderType": "买入", "quantity": 30, "price": 198.20,
             "amount": 5946.0, "commission": 0.5, "currency": "USD",
             "tradeUid": "AAPL_20260311_101500"},
        ]

    def dividends(self, market: str, year: str = "all") -> list[dict[str, Any]]:
        return [
            {"symbol": "MSFT", "market": market, "date": "2026-05-14", "action": "dividend",
             "amount": 16.60, "grossAmount": 16.60, "currency": "USD"},
        ]


# ---------------------------------------------------------------------------
# 工厂
# ---------------------------------------------------------------------------
#: 适配器 id → 类
_ADAPTERS: dict[str, type[PortfolioAdapter]] = {
    "rest-openapi": RestPortfolioAdapter,
    "mock": MockAdapter,
}

#: 历史 / 口语写法 → 规范 id
ADAPTER_ALIASES: dict[str, str] = {
    "usstock-openapi": "rest-openapi",
    "usstockopenapi": "rest-openapi",
    "usstock": "rest-openapi",
    "us-stock": "rest-openapi",
    "openapi": "rest-openapi",
    "rest": "rest-openapi",
    "selfhosted": "rest-openapi",
    "demo": "mock",
    "fake": "mock",
}


def normalize_adapter_id(value: Any) -> str:
    """把适配器写法归一（含历史别名），未知的返回空串。"""
    text = str(value or "").strip().lower()
    if not text:
        return ""
    text = ADAPTER_ALIASES.get(text, text)
    return text if text in _ADAPTERS else ""


def get_adapter(cfg: Config | None = None) -> PortfolioAdapter:
    """按配置返回**兜底**适配器实例。

    注意这是来源链的最后一环，不是唯一一环：用户自建的 MCP / Skill 源优先。
    """
    from lumavest.config import load

    cfg = cfg or load()
    adapter_id = normalize_adapter_id(cfg.portfolio.adapter)
    if adapter_id == "mock":
        return MockAdapter()
    if adapter_id == "rest-openapi":
        return RestPortfolioAdapter(cfg)
    raise ValueError(
        f"未知适配器：{cfg.portfolio.adapter}（可选 {' | '.join(sorted(_ADAPTERS))}）。"
        "若要接自己的数据源，用 `lumavest portfolio bind` 绑定 MCP 工具。"
    )


# ---------------------------------------------------------------------------
# 用户自建来源的解析
# ---------------------------------------------------------------------------
#: 把内建只读工具绑成组合源 = 自己读自己刚写的东西，必然错乱
_SELF_REFERENTIAL_TOOLS: frozenset[str] = frozenset({
    "builtin:portfolio.holdings", "builtin:portfolio.trades", "builtin:portfolio.dividends",
    "builtin:portfolio.metrics", "builtin:portfolio.provenance", "builtin:local.sql",
})


@dataclass
class ResolvedPortfolioSource:
    """来源链上的一环。``adapter`` 为 None 表示解析失败（原因见 ``reason``）。"""

    name: str
    kind: str                                        # builtin | mcp | skill
    adapter: PortfolioAdapter | None = None
    binding: PortfolioBinding | None = None
    reason: str = ""
    markets: tuple[str, ...] = ()

    @property
    def usable(self) -> bool:
        return self.adapter is not None

    def to_public(self) -> dict[str, Any]:
        return {
            "name": self.name, "kind": self.kind, "usable": self.usable,
            "bindingId": self.binding.id if self.binding else "",
            "tools": dict(self.binding.tools) if self.binding else {},
            "resources": self.binding.resources() if self.binding else [],
            "markets": list(self.markets),
            "reason": self.reason,
        }


def collect_portfolio_bindings(cfg: Any | None = None) -> list[PortfolioBinding]:
    """汇总所有组合源绑定：``config.toml`` 直连的 + 已启用 Skill 声明的。"""
    from lumavest import config as cfg_mod

    cfg = cfg or cfg_mod.load()
    out: list[PortfolioBinding] = []
    for raw in cfg.portfolio.providers:
        try:
            payload = raw.model_dump(mode="json") if hasattr(raw, "model_dump") else dict(raw)
            out.append(portfolio_binding_from_dict(payload, default_kind=str(payload.get("kind") or "mcp")))
        except ProviderError:
            continue                                  # 单条坏配置不该让整条来源链失效
    try:                                              # Skill 声明要读 DB，失败必须可降级
        from lumavest.extensions import skill_portfolio_bindings
        out.extend(skill_portfolio_bindings(cfg))
    except Exception:  # noqa: BLE001
        pass
    return sorted_portfolio_bindings(out)


def _lazy_registry(cfg: Any | None = None, *, force: bool = False) -> Any | None:
    """按需装配工具注册表 —— 没有用户绑定就绝不启动 MCP 子进程。"""
    if not force:
        try:
            needed = [
                b for b in collect_portfolio_bindings(cfg)
                if b.enabled and b.kind in ("mcp", "skill") and b.resources()
            ]
        except Exception:  # noqa: BLE001
            needed = []
        if not needed:
            return None
    try:
        from lumavest.extensions import build_registry
        return build_registry(cfg)
    except Exception:  # noqa: BLE001 - 扩展子系统任何问题都不该阻断本地库读写
        return None


def _binding_markets(binding: PortfolioBinding, cfg: Any) -> tuple[str, ...]:
    """一条绑定覆盖哪些市场。

    ``market = "all"``  → us / cn / hk
    ``market = "cn"``   → 只 cn
    留空                → 配置里的 default_market（**不猜**，避免把同一批数据写三份）
    """
    if binding.market == "all":
        return ("us", "cn", "hk")
    if binding.market:
        return (binding.market,)
    default = norm_market(getattr(getattr(cfg, "portfolio", None), "default_market", "")) or "us"
    return (default,)


def resolve_portfolio_sources(
    cfg: Any | None = None, registry: Any | None = None
) -> tuple[list[ResolvedPortfolioSource], list[dict[str, Any]]]:
    """解析出最终的来源顺序，并回报解析失败的原因（供 CLI / 前端展示）。

    Returns
    -------
    (sources, issues)
        ``sources`` 只包含**可用**来源；``issues`` 记录被跳过的绑定与原因。
    """
    from lumavest import config as cfg_mod

    cfg = cfg or cfg_mod.load()
    if registry is None:
        # 用户源要经工具注册表取数。不在这里按需装配的话，
        # sync / sources 会永远把 MCP 源当成「工具注册表未加载」而跳过。
        registry = _lazy_registry(cfg)
    issues: list[dict[str, Any]] = []
    user: list[ResolvedPortfolioSource] = []

    for b in collect_portfolio_bindings(cfg):
        if not b.enabled:
            issues.append({"binding": b.id, "reason": "已停用", "level": "info"})
            continue
        if not b.resources():
            issues.append({"binding": b.id, "reason": "没有绑定任何资源工具", "level": "error"})
            continue

        if b.kind == "builtin":
            adapter_id = normalize_adapter_id(b.tools.get("holdings") or b.id)
            cls = _ADAPTERS.get(adapter_id)
            if cls is None:
                issues.append({"binding": b.id, "reason": f"未知内建适配器：{b.tools.get('holdings') or b.id}", "level": "error"})
                continue
            try:
                instance = cls() if cls is MockAdapter else cls(cfg)
            except Exception as e:  # noqa: BLE001
                issues.append({"binding": b.id, "reason": str(e), "level": "error"})
                continue
            user.append(ResolvedPortfolioSource(
                name=instance.name, kind="builtin", adapter=instance, binding=b,
                markets=("us", "cn", "hk"),
            ))
            continue

        tool_ids = [tid for tid in b.tools.values() if tid]
        bad = sorted({tid for tid in tool_ids if tid in _SELF_REFERENTIAL_TOOLS})
        if bad:
            issues.append({
                "binding": b.id,
                "reason": f"不能把读本地库的内建工具绑成自己的来源（会读到自己刚写的数据）：{bad}",
                "level": "error",
            })
            continue
        if registry is None:
            issues.append({"binding": b.id, "reason": "工具注册表未加载（没有已启用的 MCP？）", "level": "warn"})
            continue
        missing = [tid for tid in tool_ids if registry.get(tid) is None]
        if missing:
            issues.append({
                "binding": b.id,
                "reason": f"工具未注册：{missing}（MCP 未启用 / Skill 未安装 / allow_tools 未放行）",
                "level": "error",
            })
            continue

        user.append(ResolvedPortfolioSource(
            name=b.source_label(), kind=b.kind,
            adapter=PortfolioProviderAdapter(b, registry), binding=b,
            markets=_binding_markets(b, cfg),
        ))

    builtin: list[ResolvedPortfolioSource] = []
    if cfg.portfolio.fallback_to_builtin:
        adapter_id = normalize_adapter_id(cfg.portfolio.adapter)
        cls = _ADAPTERS.get(adapter_id)
        if cls is None:
            issues.append({
                "binding": f"builtin:{cfg.portfolio.adapter}",
                "reason": f"未知兜底适配器：{cfg.portfolio.adapter}（可选 {' | '.join(sorted(_ADAPTERS))}）",
                "level": "error",
            })
        else:
            try:
                instance = cls() if cls is MockAdapter else cls(cfg)
                builtin.append(ResolvedPortfolioSource(
                    name=instance.name, kind="builtin", adapter=instance,
                    markets=("us", "cn", "hk"),
                ))
            except Exception as e:  # noqa: BLE001 - 没配 base_url 就是正常情况，不必吵
                issues.append({"binding": f"builtin:{adapter_id}", "reason": str(e), "level": "info"})

    order = (user + builtin) if cfg.portfolio.prefer_user_sources else (builtin + user)
    return [s for s in order if s.usable], issues


def portfolio_status(cfg: Any | None = None, registry: Any | None = None) -> dict[str, Any]:
    """给 CLI / 前端看的来源链全貌（含被跳过的绑定与原因）。"""
    from lumavest import config as cfg_mod

    cfg = cfg or cfg_mod.load()
    if registry is None:
        registry = _lazy_registry(cfg)
    sources, issues = resolve_portfolio_sources(cfg, registry)
    return {
        "preferUserSources": bool(cfg.portfolio.prefer_user_sources),
        "fallbackToBuiltin": bool(cfg.portfolio.fallback_to_builtin),
        "adapter": cfg.portfolio.adapter,
        "hasRemote": bool(cfg.portfolio.base_url),
        "markets": {
            "default": cfg.portfolio.default_market,
            "all": ["us", "cn", "hk"],
        },
        "sources": [s.to_public() for s in sources],
        "issues": issues,
    }


def probe_source(
    binding: PortfolioBinding, resource: str = "holdings", market: str = "",
    registry: Any | None = None, cfg: Any | None = None,
) -> dict[str, Any]:
    """真调一次某个绑定，摊开「原始返回 → 映射 → 归一化」。"""
    from lumavest import config as cfg_mod

    cfg = cfg or cfg_mod.load()
    if registry is None:
        registry = _lazy_registry(cfg, force=True)
    if registry is None:
        raise ProviderError("no_registry", "工具注册表未能装配（检查 extensions.enabled 与 MCP 是否启用）")
    for tool_id in binding.tools.values():
        if registry.get(tool_id) is None:
            raise ProviderError("tool_missing", f"工具未注册：{tool_id}")
    adapter = PortfolioProviderAdapter(binding, registry)
    return adapter.probe(resource, market)


# ---------------------------------------------------------------------------
# 同步
# ---------------------------------------------------------------------------
def _pull_one(
    source: ResolvedPortfolioSource, market: str
) -> tuple[dict[str, list[dict[str, Any]]], list[str], set[str], list[str]]:
    """从单个来源取某市场的全部资源。

    Returns
    -------
    (bundle, errors, faulty, warnings)
        ``faulty`` 是**取数失败**的资源名集合（区别于「成功但为空」）。
        ``warnings`` 是**取到了、但部分行被跳过**之类的非致命说明 ——
        必须报出来，否则用户只看到「持仓 2 条」，不知道本来有 3 条。

    「取到 0 条」也要留下原因：用户看到「交易 0 条」时必须能知道是
    **源本来就没有**，还是**rows 路径没对上**——否则只能瞎猜。
    """
    adapter = source.adapter
    bundle: dict[str, list[dict[str, Any]]] = {}
    errors: list[str] = []
    faulty: set[str] = set()
    warnings: list[str] = []
    for resource in PORTFOLIO_RESOURCES:
        fn = getattr(adapter, resource, None)
        if fn is None:
            continue
        try:
            rows = fn(market)
        except NotImplementedError:
            continue
        except Exception as e:  # noqa: BLE001 - 单资源失败不该拖垮整轮同步
            errors.append(f"{resource}: {e}")
            faulty.add(resource)
            continue
        meta = (getattr(adapter, "last_meta", None) or {}).get(resource) or {}
        if meta.get("skipped"):
            continue                                  # 本来就没绑这个资源，不是问题
        partial = [str(x) for x in (meta.get("errors") or []) if str(x).strip()]
        if rows:
            bundle[resource] = list(rows)
            if partial:                               # 部分行没进库：说出来
                warnings.extend(f"{resource} 跳过 {len(partial)} 条：{p}" for p in partial[:5])
            continue
        reason = "; ".join(partial) or str(meta.get("note") or "")
        if reason:
            errors.append(f"{resource}: {reason}")
            faulty.add(resource)
    return bundle, errors, faulty, warnings


def sync_all(
    cfg: Config | None = None,
    *,
    markets: tuple[str, ...] | list[str] | None = None,
    sources: list[ResolvedPortfolioSource] | None = None,
    registry: Any | None = None,
    only: str = "",
) -> dict[str, Any]:
    """按来源链同步到本地库。

    规则（都为了「别把好数据搞坏」）：

    * **用户自建源优先**，兜底来源在后（顺序由 ``portfolio_status`` 给出）。
    * **只在报错时切换下一个来源**。某个来源「返回 0 条」是**合法答案**，
      不会触发切换到兜底 —— 否则会用一份陈旧的自托管快照覆盖用户刚同步的真数据。
    * 每个 (来源, 市场, 资源) 的失败都记进结果，**不静默吞掉**。

    Returns
    -------
    dict
        ``{"counts", "markets", "results", "sources", "issues", "usedSources"}``
    """
    from lumavest.config import load

    cfg = cfg or load()
    issues: list[dict[str, Any]] = []
    if sources is None:
        sources, resolved_issues = resolve_portfolio_sources(cfg, registry)
        issues.extend(resolved_issues)
    if only:
        picked = [s for s in sources if s.name == only or (s.binding and s.binding.id == only)]
        if not picked:
            issues.append({"binding": only, "reason": "来源链里没有这个来源（或不可用）", "level": "error"})
        sources = picked

    counts: dict[str, int] = {r: 0 for r in PORTFOLIO_RESOURCES}
    counts["skipped"] = 0
    results: list[dict[str, Any]] = []
    source_reports: list[dict[str, Any]] = []
    markets_report: dict[str, dict[str, int]] = {}
    used: list[str] = []

    want_all = markets is not None and (
        not [m for m in markets if str(m).strip()]
        or any(str(m).strip().lower() in ("all", "全部", "*") for m in markets)
    )
    forced: tuple[str, ...] | None = None
    if markets is not None:
        if want_all:
            forced = ("us", "cn", "hk")
        else:
            picked = tuple(dict.fromkeys(
                norm_market(m) for m in markets if norm_market(m)
            ))
            forced = picked or None

    for source in sources:
        market_scope = forced if forced is not None else (source.markets or ("us",))
        report: dict[str, Any] = {
            "name": source.name, "kind": source.kind,
            "bindingId": source.binding.id if source.binding else "",
            "markets": {}, "errors": [], "warnings": [], "meta": {},
        }
        for market in market_scope:
            bundle, errors, faulty, warnings = _pull_one(source, market)
            report["markets"][market] = {k: len(v) for k, v in bundle.items()}

            meta = getattr(source.adapter, "last_meta", None)
            if isinstance(meta, dict) and meta:
                report["meta"][market] = {
                    k: {kk: vv for kk, vv in v.items() if kk in
                        ("resource", "tool", "rowCount", "rowsPath", "normalized", "ok",
                         "errors", "missingOptional", "derivedRows", "note", "args")}
                    for k, v in meta.items()
                }

            if errors:
                report["errors"].extend(f"{market} {e}" for e in errors)
                issues.append({
                    "binding": source.name, "market": market,
                    "reason": "；".join(errors[:3]), "level": "error",
                })
            if warnings:
                # 取到了、但有行被跳过：不算故障（不影响来源顺序），但必须让用户看见
                report["warnings"].extend(f"{market} {w}" for w in warnings)
                counts["skipped"] += len(warnings)
                issues.append({
                    "binding": source.name, "market": market,
                    "reason": "；".join(warnings[:3]), "level": "warn",
                })

            # 只有**持仓**取数失败才算「这个来源在这个市场不可用」，交给下一个来源。
            # 不能拿「总共 0 条」当失败信号 —— 空仓位是合法答案，
            # 用它触发回落就会拿一份陈旧的自托管快照覆盖用户刚同步的真数据。
            if not bundle.get("holdings") and "holdings" in faulty:
                continue

            bucket = markets_report.setdefault(market, {r: 0 for r in PORTFOLIO_RESOURCES})
            for res in import_bundle(bundle, market=market, source=source.name):
                payload = res.to_public()
                results.append(payload)
                counts[res.resource] += res.rows
                counts["skipped"] += res.skipped
                bucket[res.resource] += res.rows
                if source.name not in used:
                    used.append(source.name)
                if res.errors:
                    report["errors"].extend(f"{market} {res.resource}: {e}" for e in res.errors[:5])
        source_reports.append(report)

    counts["total"] = sum(counts[r] for r in PORTFOLIO_RESOURCES)
    return {
        "counts": counts,
        "markets": markets_report,
        "results": results,
        "sources": source_reports,
        "issues": issues,
        "usedSources": used,
    }


__all__ = [
    "ADAPTER_ALIASES",
    "MockAdapter",
    "RestPortfolioAdapter",
    "ResolvedPortfolioSource",
    "USStockOpenAPIAdapter",
    "collect_portfolio_bindings",
    "get_adapter",
    "normalize_adapter_id",
    "portfolio_status",
    "probe_source",
    "resolve_portfolio_sources",
    "sync_all",
]
