"""LumaVest 本地 API 服务。

职责
----
1. 给前端（``web/dist``）提供数据：持仓、交易、行情、Agent 投研流。
2. **本地优先**：本地 SQLite 有数据就直接返回，没有才回源到用户自己配置的后端。
3. 服务于三种运行形态：
   * ``lumavest web``   —— 起本地服务，浏览器打开
   * ``lumavest app``   —— 桌面窗口（pywebview）内嵌同一个服务
   * 纯 CLI             —— 完全不依赖本模块

⚠️ 安全约定
-----------
* 只监听 ``127.0.0.1``，绝不对外暴露。
* 代理目标的地址与 Token 全部来自本机配置（``lumavest.config``），**代码里零硬编码**。
* 回源失败时返回明确错误，不静默伪造数据。
"""

from __future__ import annotations

import json
import csv
import logging
import mimetypes
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, AsyncIterator

from lumavest import config as cfg_mod
from lumavest import paths
from lumavest.db import store

try:
    from fastapi import FastAPI, HTTPException, Request
    from fastapi.middleware.cors import CORSMiddleware
    from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
    from fastapi.staticfiles import StaticFiles
except ImportError as e:  # pragma: no cover
    raise ImportError(
        "本地服务需要额外依赖，请安装：pip install 'lumavest[web]'"
    ) from e


app = FastAPI(
    title="LumaVest",
    description="本地优先的多 Agent 投研助手",
    version="0.1.0",
    docs_url="/api/docs",
    redoc_url=None,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://127.0.0.1:5173", "http://localhost:5173"],  # vite dev
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _configure_logging() -> logging.Logger:
    """Write local service diagnostics to a private, rotating log file."""
    logger = logging.getLogger("lumavest.server")
    logger.setLevel(logging.INFO)
    if not any(getattr(handler, "_lumavest_file", False) for handler in logger.handlers):
        log_dir = paths.data_dir() / "logs"
        try:
            log_dir.mkdir(parents=True, exist_ok=True)
            paths.lockdown(log_dir, directory=True)
            handler = RotatingFileHandler(log_dir / "server.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
            handler._lumavest_file = True  # type: ignore[attr-defined]
            handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
            logger.addHandler(handler)
        except OSError:
            # Read-only test sandboxes or locked-down environments must not
            # prevent the API from starting; production uses the private path.
            logger.addHandler(logging.NullHandler())
    return logger


def _websocket_stack_ready() -> bool:
    """Return True when uvicorn can accept LASP WebSocket upgrades."""
    try:
        import websockets  # noqa: F401
        return True
    except ImportError:
        pass
    try:
        import wsproto  # noqa: F401
        return True
    except ImportError:
        return False


@app.on_event("startup")
async def initialize_local_service() -> None:
    """Initialize schema for every ASGI entry point, including ``uvicorn server:app``."""
    logger = _configure_logging()
    try:
        cfg_mod.validate_runtime_config(cfg_mod.load(reload=True))
        db = store.init_db()
        if _websocket_stack_ready():
            logger.info("local service started; database=%s; websocket=ready", db)
        else:
            logger.error(
                "local service started; database=%s; websocket=MISSING "
                "(install websockets — LASP /api/agent/ws will fail until then)",
                db,
            )
    except Exception:
        logger.exception("local database initialization failed")
        raise


@app.middleware("http")
async def log_unhandled_errors(request: Request, call_next):
    try:
        return await call_next(request)
    except Exception:
        _configure_logging().exception("unhandled request error method=%s path=%s", request.method, request.url.path)
        raise


# ===========================================================================
# 健康检查
# ===========================================================================
def _llm_configured(cfg: cfg_mod.Config) -> bool:
    """存在可调用凭据，或已接入本地无 Key 端点时认为 LLM 已配置。"""
    keys = [cfg.llm.api_key, *(p.api_key for p in cfg.llm.providers)]
    if any(key is not None and bool(key.get_secret_value().strip()) for key in keys):
        return True
    bases = [cfg.llm.base_url, *(p.base_url for p in cfg.llm.providers)]
    return any(
        base and any(host in str(base).lower() for host in ("127.0.0.1", "localhost", "[::1]"))
        for base in bases
    )


LLM_PRESETS: tuple[dict[str, Any], ...] = (
    # Defaults follow current vendor docs (2026-11). The /models endpoint remains
    # the live source of truth because catalogs change faster than the app.
    # priceIn/Out are USD-per-1M estimate hints for local budget tracking only.
    {"id": "openai", "name": "OpenAI 官方", "category": "official", "protocol": "openai-chat-completions",
     "homepage": "https://platform.openai.com/api-keys", "baseUrl": "https://api.openai.com/v1",
     "modelFast": "gpt-6.2-sol", "modelDeep": "gpt-6.2-astra",
     "models": ["gpt-6.2-astra", "gpt-6.2-sol", "gpt-6-luna"], "modelsEndpoint": True,
     "priceIn": 1.75, "priceOut": 14.0,
     "note": "官方推荐：Astra 重推理，Sol 日常 Agent，Luna 高吞吐；带 tools 时网关走 Responses API"},
    {"id": "deepseek", "name": "DeepSeek", "category": "cn_official", "protocol": "openai-chat-completions",
     "homepage": "https://platform.deepseek.com/api_keys", "baseUrl": "https://api.deepseek.com",
     "modelFast": "deepseek-flash", "modelDeep": "deepseek-flash", "modelsEndpoint": True,
     "models": ["deepseek-flash", "deepseek-v4-pro"],
     "priceIn": 0.3, "priceOut": 1.2,
     "note": "官方主推 deepseek-flash（V4.1-Flash）；deepseek-v4-pro 已路由到 Flash 计价，目录仍保留兼容"},
    {"id": "bailian", "name": "阿里云百炼 / 通义千问", "category": "cn_official", "protocol": "openai-chat-completions",
     "homepage": "https://bailian.console.aliyun.com/", "baseUrl": "https://dashscope.aliyuncs.com/compatible-mode/v1",
     "modelFast": "qwen3.8-flash", "modelDeep": "qwen4-max",
     "models": ["qwen4-max", "qwen3.7-plus", "qwen3.8-flash"], "modelsEndpoint": True,
     "priceIn": 0.8, "priceOut": 2.0,
     "note": "百炼推荐：qwen4-max 效果优先，qwen3.7-plus 均衡，qwen3.8-flash 成本优先"},
    {"id": "zhipu", "name": "智谱 GLM", "category": "cn_official", "protocol": "openai-chat-completions",
     "homepage": "https://open.bigmodel.cn/usercenter/apikeys", "baseUrl": "https://open.bigmodel.cn/api/paas/v4",
     "modelFast": "glm-5.2", "modelDeep": "glm-5.3",
     "models": ["glm-5.3", "glm-5.2", "glm-5"], "modelsEndpoint": True,
     "priceIn": 1.0, "priceOut": 4.0,
     "note": "官方现推 glm-5.3（始终开启思考）；glm-5.4 仅 Coding Plan，标准 API 尚未开放"},
    {"id": "kimi", "name": "Kimi / Moonshot", "category": "cn_official", "protocol": "openai-chat-completions",
     "homepage": "https://platform.kimi.ai/console/api-keys", "baseUrl": "https://api.moonshot.ai/v1",
     "modelFast": "kimi-k3", "modelDeep": "kimi-k3.1-pro",
     "models": ["kimi-k3.1-pro", "kimi-k3.1-pro-highspeed", "kimi-k3"], "modelsEndpoint": True,
     "priceIn": 1.2, "priceOut": 6.0,
     "note": "kimi-k2.5 已退役；国内若仍用旧控制台可将 Base URL 改回 https://api.moonshot.cn/v1"},
    {"id": "siliconflow", "name": "硅基流动", "category": "aggregator", "protocol": "openai-chat-completions", "baseUrl": "https://api.siliconflow.cn/v1",
     "modelFast": "deepseek-ai/DeepSeek-V3.2", "modelDeep": "deepseek-ai/DeepSeek-V3.2",
     "models": ["deepseek-ai/DeepSeek-V3.2", "Qwen/Qwen3-32B"], "modelsEndpoint": True,
     "priceIn": 0.25, "priceOut": 1.0},
    {"id": "openrouter", "name": "OpenRouter", "category": "aggregator", "protocol": "openai-chat-completions", "baseUrl": "https://openrouter.ai/api/v1",
     "modelFast": "", "modelDeep": "", "modelsEndpoint": True},
    {"id": "ollama", "name": "Ollama（本地）", "category": "local", "protocol": "openai-chat-completions", "baseUrl": "http://127.0.0.1:11434/v1",
     "modelFast": "llama3.2", "modelDeep": "llama3.2", "modelsEndpoint": True, "requiresApiKey": False,
     "priceIn": 0.0, "priceOut": 0.0},
)


@app.get("/api/llm/presets")
def llm_presets() -> dict[str, Any]:
    """返回 CC Switch 风格的厂商预设；模型可通过 /models 更新。"""
    return {"presets": list(LLM_PRESETS)}


@app.post("/api/llm/models")
async def llm_models(request: Request) -> dict[str, Any]:
    """从 OpenAI-compatible 网关读取实时模型目录，不保存或记录 API Key。"""
    import httpx

    body = await request.json()
    base_url = str(body.get("baseUrl") or body.get("base_url") or "").strip().rstrip("/")
    api_key = str(body.get("apiKey") or body.get("api_key") or "").strip()
    provider_id = str(body.get("id") or body.get("providerId") or "").strip()
    if not base_url:
        return {"ok": False, "models": [], "message": "请先填写 Base URL。"}
    # 编辑已有源时前端不回传旧密钥：可按 provider id 临时借用已保存密钥（不落盘、不回传）。
    if not api_key and provider_id:
        cfg = cfg_mod.load(reload=True)
        previous = next((p for p in cfg.llm.providers if p.id == provider_id), None)
        if previous and _secret_present(previous.api_key):
            api_key = previous.api_key.get_secret_value().strip()
    local = any(host in base_url.lower() for host in ("127.0.0.1", "localhost", "[::1]"))
    if not api_key and not local and not bool(body.get("allowAnonymous")):
        return {"ok": False, "models": [], "message": "请先填写 API Key。"}
    try:
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        async with httpx.AsyncClient(timeout=15, follow_redirects=True) as client:
            response = await client.get(f"{base_url}/models", headers=headers)
        if response.status_code >= 400:
            return {"ok": False, "models": [], "message": f"获取模型失败（HTTP {response.status_code}）。"}
        payload = response.json()
        models = sorted({str(item.get("id")) for item in payload.get("data", [])
                         if isinstance(item, dict) and item.get("id")})
        return {"ok": True, "models": models, "message": f"已获取 {len(models)} 个模型。"}
    except Exception as e:  # noqa: BLE001 - UI needs a safe, readable error
        return {"ok": False, "models": [], "message": f"获取模型失败：{str(e)[:160]}"}


@app.get("/api/health")
def health() -> dict[str, Any]:
    cfg = cfg_mod.load()
    payload = {
        "ok": True,
        "version": "0.1.0",
        "market": cfg.portfolio.default_market,
        "backendConfigured": bool(cfg.portfolio.base_url),
        "llmConfigured": _llm_configured(cfg),
        "stats": store.stats(),
    }
    try:
        from lumavest.agent_api import _lasp_server

        payload["lasp"] = _lasp_server().health()
    except Exception as exc:  # health must remain readable during broker misconfiguration
        payload["lasp"] = {
            "ok": False,
            "error": f"{type(exc).__name__}: {str(exc)[:160]}",
        }
    return payload


@app.get("/api/metrics")
def metrics() -> dict[str, Any]:
    """Return non-sensitive LASP control-plane metrics for local monitoring."""
    try:
        from lumavest.agent_api import _lasp_server

        server = _lasp_server()
        payload = server.metrics()
        server.flush_metrics()
        return {"ok": True, "lasp": payload}
    except Exception as exc:  # metrics must not expose credentials or break the API
        return {
            "ok": False,
            "error": f"{type(exc).__name__}: {str(exc)[:160]}",
        }


@app.get("/api/metrics/prometheus")
def metrics_prometheus() -> Response:
    """Return LASP metrics in the Prometheus text exposition format."""
    try:
        from lumavest.agent_api import _lasp_server

        server = _lasp_server()
        content = server.prometheus_metrics()
        server.flush_metrics()
        return Response(
            content=content,
            media_type="text/plain; version=0.0.4",
        )
    except Exception as exc:  # keep the endpoint safe during local misconfiguration
        return Response(
            content=f"# LASP metrics unavailable: {type(exc).__name__}\n",
            status_code=503,
            media_type="text/plain; version=0.0.4",
        )


@app.get("/api/security-master")
def security_master(market: str | None = None, asset_type: str | None = None,
                    q: str | None = None, limit: int = 100) -> dict[str, Any]:
    """Query the bundled all-market stock/ETF directory without network access."""
    resource_root = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[1]))
    path = resource_root / "lumavest" / "data" / "security_master.csv"
    if not path.exists():
        return {"items": [], "total": 0, "bundled": False}
    with path.open(encoding="utf-8-sig", newline="") as f:
        items = list(csv.DictReader(f))
    query = (q or "").strip().upper()
    items = [x for x in items if (not market or x["market"] == market)
             and (not asset_type or x["asset_type"] == asset_type)
             and (not query or query in x["symbol"].upper() or query in x["name"].upper())]
    return {"items": items[:max(1, min(limit, 500))], "total": len(items), "bundled": True}


@app.get("/api/watchlist")
def get_watchlist() -> dict[str, Any]:
    with store.connect() as conn:
        groups = [dict(r) for r in conn.execute("SELECT * FROM watchlist_groups ORDER BY sort_order, id")]
        items = [dict(r) for r in conn.execute("SELECT * FROM watchlist_items ORDER BY group_id, sort_order, created_at")]
    return {"groups": [
        {
            "id": group["id"],
            "name": group["name"],
            "symbols": [{
                "id": f"{item['market']}:{item['symbol']}",
                "symbol": item["symbol"],
                "market": item["market"],
                "name": item.get("name") or "",
                "nameZh": item.get("name_zh") or "",
                "nameEn": item.get("name_en") or "",
                "apiSymbol": item.get("api_symbol"),
            } for item in items if item["group_id"] == group["id"]],
        } for group in groups
    ]}


@app.post("/api/watchlist")
async def add_watchlist_item(request: Request) -> dict[str, Any]:
    body = await request.json()
    group_id = str(body.get("groupId") or "core")
    symbol = str(body.get("symbol") or "").strip()
    market = str(body.get("market") or "").lower().strip()
    if not symbol or not market:
        raise HTTPException(status_code=422, detail="缺少股票代码或市场")
    with store.connect() as conn:
        conn.execute("INSERT OR IGNORE INTO watchlist_groups(id,name,sort_order) VALUES(?,?,?)", (group_id, body.get("groupName") or group_id, body.get("groupSort", 0)))
        conn.execute("INSERT OR IGNORE INTO watchlist_items(group_id,market,symbol,name,name_zh,name_en,api_symbol,sort_order) VALUES(?,?,?,?,?,?,?,?)",
                     (group_id, market, symbol, body.get("name") or "", body.get("nameZh") or "", body.get("nameEn") or "", body.get("apiSymbol"), body.get("sortOrder", 0)))
    return {"ok": True}


@app.post("/api/watchlist/groups")
async def add_watchlist_group(request: Request) -> dict[str, Any]:
    body = await request.json()
    group_id = str(body.get("id") or "").strip()
    name = str(body.get("name") or "").strip()
    if not group_id or not name:
        raise HTTPException(status_code=422, detail="缺少自选分组 ID 或名称")
    with store.connect() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO watchlist_groups(id,name,sort_order) VALUES(?,?,?)",
            (group_id, name, body.get("sortOrder", 0)),
        )
    return {"ok": True, "id": group_id, "name": name}


@app.delete("/api/watchlist/{group_id}/{market}/{symbol}")
def delete_watchlist_item(group_id: str, market: str, symbol: str) -> dict[str, Any]:
    with store.connect() as conn:
        conn.execute("DELETE FROM watchlist_items WHERE group_id=? AND market=? AND symbol=?", (group_id, market, symbol))
    return {"ok": True}


@app.get("/api/llm/providers")
def llm_providers() -> dict[str, Any]:
    """返回模型管理面板所需的非敏感信息，绝不返回 API Key。"""
    cfg = cfg_mod.load(reload=True)
    return {"providers": [_provider_public(p) for p in cfg.llm.providers],
            "quickThink": cfg.llm.quick_think_llm, "deepThink": cfg.llm.deep_think_llm,
            "dailyBudgetUsd": cfg.debate.daily_budget_usd}


@app.put("/api/llm/active")
async def set_active_llm(request: Request) -> dict[str, Any]:
    """设置当前快/深思考使用的 provider id（不改动密钥）。"""
    body = await request.json()
    cfg = cfg_mod.load(reload=True)
    known = {p.id for p in cfg.llm.providers}

    def _assign(field: str, key: str) -> None:
        if key not in body:
            return
        raw = body.get(key)
        if raw is None or str(raw).strip() == "":
            setattr(cfg.llm, field, None)
            return
        value = str(raw).strip()
        if value not in known:
            raise HTTPException(status_code=422, detail=f"未知模型源：{value}")
        setattr(cfg.llm, field, value)

    _assign("quick_think_llm", "quickThink")
    _assign("deep_think_llm", "deepThink")
    cfg_mod.save_config(cfg)
    return {
        "ok": True,
        "quickThink": cfg.llm.quick_think_llm,
        "deepThink": cfg.llm.deep_think_llm,
    }


@app.get("/api/llm/usage")
def llm_usage() -> dict[str, Any]:
    return store.llm_usage_summary()


@app.get("/api/data/management")
def data_management() -> dict[str, Any]:
    """数据管理面板：数据源接入状态 + 本地缓存统计 + 存储占用。全程只读。"""
    cfg = cfg_mod.load()
    s = store.stats()
    market_sources = " → ".join(cfg.market.sources) if cfg.market.sources else "未配置"
    provider = cfg.llm.quick_think_llm or cfg.llm.provider
    llm_configured = _llm_configured(cfg)
    return {
        "sources": [
            {"id": "portfolio", "kind": "portfolio", "name": "组合后端",
             "detail": cfg.portfolio.base_url or "未配置远端，仅使用本地库",
             "configured": bool(cfg.portfolio.base_url)},
            {"id": "market", "kind": "quote", "name": "行情源",
             "detail": f"故障转移顺序：{market_sources}",
             "configured": bool(cfg.market.sources)},
            {"id": "llm", "kind": "llm", "name": "大模型网关",
             "detail": f"{provider} · {cfg.llm.model_fast} / {cfg.llm.model_deep}",
             "configured": llm_configured},
        ],
        "cache": {
            "holdings": s.get("holdings", 0),
            "securities": s.get("securities", 0),
            "trades": s.get("trades", 0),
            "quotes": s.get("quotes", 0),
            "agent_runs": s.get("agent_runs", 0),
            "dividends": s.get("dividends", 0),
            "sessions": s.get("sessions", 0),
            "messages": s.get("messages", 0),
            "run_events": s.get("run_events", 0),
            "agent_previews": s.get("agent_previews", 0),
            "memories": s.get("memories", 0),
        },
        "storage": {"sizeKb": s.get("db_size_kb", 0), "db": str(paths.db_path())},
    }


@app.post("/api/llm/providers/test")
async def test_llm_provider(request: Request) -> dict[str, Any]:
    """测试连接；只接受内存中的 key，不落盘。

    编辑已有源且前端 api_key 留空时，沿用已保存密钥做探活（与 PUT 保存语义一致）。
    """
    from lumavest.config import LLMProviderConfig
    from lumavest.llm import LLMGateway
    body = await request.json()
    try:
        provider = LLMProviderConfig(**body)
        cfg = cfg_mod.load(reload=True)
        previous = next((p for p in cfg.llm.providers if p.id == provider.id), None)
        if not _secret_present(provider.api_key) and previous and _secret_present(previous.api_key):
            provider.api_key = previous.api_key
        base = cfg_mod.load()
        base.llm.providers = [provider]
        base.llm.quick_think_llm = provider.id
        base.llm.deep_think_llm = provider.id
        ok, message = LLMGateway(base).test_connection()
        return {"ok": ok, "message": message}
    except Exception as e:  # noqa: BLE001 - 前端需要可读的校验结果
        return {"ok": False, "message": f"配置无效：{e}"}


@app.put("/api/llm/providers/{provider_id}")
async def save_llm_provider(provider_id: str, request: Request) -> dict[str, Any]:
    """保存 provider（仅服务端凭据文件包含 key）。调用方应先完成 test。"""
    from lumavest.config import LLMProviderConfig
    body = await request.json(); body["id"] = provider_id
    # 前端空字符串 → None，避免 pydantic float 校验失败。
    for key in ("price_per_1m_in", "price_per_1m_out"):
        if key in body and (body[key] is None or str(body[key]).strip() == ""):
            body[key] = None
        elif key in body:
            try:
                body[key] = float(body[key])
            except (TypeError, ValueError) as exc:
                raise HTTPException(status_code=422, detail=f"{key} 必须是数字") from exc
    provider = LLMProviderConfig(**body)
    cfg = cfg_mod.load(reload=True)
    # 编辑已有 provider 时，前端不会回传旧密钥；空值必须沿用已保存密钥，不能覆盖成 None。
    previous = next((p for p in cfg.llm.providers if p.id == provider_id), None)
    if not _secret_present(provider.api_key) and previous and _secret_present(previous.api_key):
        provider.api_key = previous.api_key
    local = any(host in str(provider.base_url or "").lower() for host in ("127.0.0.1", "localhost", "[::1]"))
    if not _secret_present(provider.api_key) and not local:
        raise HTTPException(status_code=422, detail="请填写 API Key（本地 Ollama 可留空）")
    cfg.llm.providers = [p for p in cfg.llm.providers if p.id != provider_id] + [provider]
    # 首次接入时自动设为当前快/深思考源，避免「已保存但仍用顶层默认模型名」的错觉。
    if body.get("quickThink") is not None:
        cfg.llm.quick_think_llm = body["quickThink"]
    elif not cfg.llm.quick_think_llm:
        cfg.llm.quick_think_llm = provider_id
    if body.get("deepThink") is not None:
        cfg.llm.deep_think_llm = body["deepThink"]
    elif not cfg.llm.deep_think_llm:
        cfg.llm.deep_think_llm = provider_id
    cfg.llm.model_fast = provider.model_fast or cfg.llm.model_fast
    cfg.llm.model_deep = provider.model_deep or cfg.llm.model_deep
    if provider.base_url:
        cfg.llm.base_url = provider.base_url
    cfg_mod.save_config(cfg); cfg_mod.save_config(cfg, credentials=True)
    persisted = cfg_mod.load(reload=True)
    saved_provider = next((p for p in persisted.llm.providers if p.id == provider_id), provider)
    if not any(p.id == provider_id for p in persisted.llm.providers):
        raise HTTPException(status_code=500, detail="模型源写入后无法重新读取，请检查配置目录权限")
    return {"ok": True, "provider": _provider_public(saved_provider)}


@app.delete("/api/llm/providers/{provider_id}")
def delete_llm_provider(provider_id: str) -> dict[str, Any]:
    """删除指定模型源及其 API Key，不保留空的配置壳。"""
    cfg = cfg_mod.load(reload=True)
    provider = next((p for p in cfg.llm.providers if p.id == provider_id), None)
    if provider is None:
        raise HTTPException(status_code=404, detail="模型源不存在")
    cfg.llm.providers = [p for p in cfg.llm.providers if p.id != provider_id]
    if cfg.llm.quick_think_llm == provider_id:
        cfg.llm.quick_think_llm = None
    if cfg.llm.deep_think_llm == provider_id:
        cfg.llm.deep_think_llm = None
    cfg_mod.save_config(cfg)
    cfg_mod.save_config(cfg, credentials=True)
    persisted = cfg_mod.load(reload=True)
    if any(p.id == provider_id for p in persisted.llm.providers):
        raise HTTPException(status_code=500, detail="模型源删除后仍可读取，请检查配置文件权限")
    return {"ok": True, "id": provider_id}


def _provider_public(provider: Any) -> dict[str, Any]:
    return {"id": provider.id, "name": provider.name, "provider": provider.provider,
            "baseUrl": provider.base_url, "modelFast": provider.model_fast,
            "modelDeep": provider.model_deep,
            "pricePer1mIn": provider.price_per_1m_in,
            "pricePer1mOut": provider.price_per_1m_out,
            "hasKey": bool(provider.api_key and provider.api_key.get_secret_value().strip())}


def _secret_present(value: Any) -> bool:
    return bool(value and getattr(value, "get_secret_value", lambda: str(value))().strip())


# ===========================================================================
# 扩展（MCP / Skill）与工具
# ===========================================================================
@app.get("/api/extensions")
def extensions_overview() -> dict[str, Any]:
    """扩展总览：MCP server + Skill + 权限上限（不含任何密钥）。"""
    from lumavest.extensions import overview
    return overview(cfg_mod.load())


@app.get("/api/extensions/health")
def extensions_health() -> dict[str, Any]:
    """MCP / Skill 健康摘要：healthy|degraded|missing|disabled（不含密钥）。"""
    from lumavest.extensions import health_summary
    return health_summary(cfg_mod.load())


@app.post("/api/extensions/install")
async def extension_install(request: Request) -> dict[str, Any]:
    """安装 MCP 或 Skill。

    申请 ``write``/``trade`` 权限的 MCP 默认**拒绝**，会返回 ``needConfirm=True``
    与权限清单，等前端让用户确认后再带 ``confirm=true`` 重试。
    """
    body = await request.json()
    kind = str(body.get("kind") or "mcp").lower()
    source = body.get("source")
    enable = bool(body.get("enable", False))
    confirm = bool(body.get("confirm", False))
    credentials = body.get("credentials") if isinstance(body.get("credentials"), dict) else None
    if source is None:
        raise HTTPException(status_code=400, detail="source 不能为空")

    try:
        if kind == "skill":
            from lumavest.extensions import skill_store
            return skill_store(cfg_mod.load(reload=True)).install(source, enable=enable)
        from lumavest.extensions import get_mcp_manager
        return get_mcp_manager(cfg_mod.load(reload=True)).install(
            source, enable=enable, confirm=confirm, credentials=credentials,
        )
    except Exception as e:  # noqa: BLE001 - 前端需要可读的失败原因
        raise HTTPException(status_code=400, detail=f"{type(e).__name__}: {e}") from e


@app.post("/api/extensions/validate")
async def extension_validate(request: Request) -> dict[str, Any]:
    """校验 Skill（必填字段 / 幽灵工具 / 输出组件 / 版本兼容）。"""
    body = await request.json()
    from lumavest.extensions import build_registry, skill_store
    reg = build_registry(cfg_mod.load())
    known = {s.id for s in reg.all_specs()}
    return skill_store(cfg_mod.load()).validate(
        body.get("id") or None, path=body.get("path") or None, known_tools=known,
    )


@app.get("/api/extensions/{ext_id}")
def extension_detail(ext_id: str) -> dict[str, Any]:
    """单个扩展详情：MCP 返回清单+工具，Skill 返回清单+文件树。"""
    row = store.get_extension(ext_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"未安装：{ext_id}")
    from lumavest.extensions import get_mcp_manager, skill_store
    if row["kind"] == "skill":
        return skill_store(cfg_mod.load()).inspect(ext_id)
    return get_mcp_manager(cfg_mod.load()).inspect(ext_id)


@app.post("/api/extensions/{ext_id}/enable")
def extension_enable(ext_id: str) -> dict[str, Any]:
    """启用。MCP 会真的起子进程并做健康检查；不通过则不注入 Agent。"""
    row = store.get_extension(ext_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"未安装：{ext_id}")
    from lumavest.extensions import get_mcp_manager, skill_store
    if row["kind"] == "skill":
        return skill_store(cfg_mod.load()).enable(ext_id)
    return get_mcp_manager(cfg_mod.load()).enable(ext_id)


@app.post("/api/extensions/{ext_id}/disable")
def extension_disable(ext_id: str) -> dict[str, Any]:
    row = store.get_extension(ext_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"未安装：{ext_id}")
    from lumavest.extensions import get_mcp_manager, skill_store
    if row["kind"] == "skill":
        return skill_store(cfg_mod.load()).disable(ext_id)
    return get_mcp_manager(cfg_mod.load()).disable(ext_id)


@app.delete("/api/extensions/{ext_id}")
def extension_uninstall(ext_id: str) -> dict[str, Any]:
    row = store.get_extension(ext_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"未安装：{ext_id}")
    from lumavest.extensions import get_mcp_manager, skill_store
    if row["kind"] == "skill":
        return skill_store(cfg_mod.load()).uninstall(ext_id)
    return get_mcp_manager(cfg_mod.load()).uninstall(ext_id)


@app.get("/api/tools")
def tools_catalog(agent: str | None = None, source: str | None = None) -> dict[str, Any]:
    """当前可用工具。带 ``agent`` 时返回该角色的 allowlist。"""
    from lumavest import agents as agents_mod
    from lumavest.extensions import build_registry

    cfg = cfg_mod.load()
    reg = build_registry(cfg)
    allow = None
    if agent:
        dynamic = tuple(s.id for s in reg.all_specs() if s.source != "builtin")
        allow = list(agents_mod.tools_for(agent, dynamic))
    specs = reg.collect(allow)
    if source:
        specs = [s for s in specs if s.source == source]
    return {
        "tools": [s.to_public() for s in specs],
        "enabled": cfg.extensions.enabled,
        "maxPermission": cfg.extensions.max_permission,
        "maxToolSteps": cfg.extensions.max_tool_steps,
        "byAgent": {a: list(agents_mod.tools_for(a)) for a in agents_mod.TOOL_POLICY},
    }


@app.get("/api/tool-audit")
def tool_audit(run_id: str | None = None) -> dict[str, Any]:
    """工具调用审计。参数只存 sha256 摘要，绝不返回原文。"""
    if run_id:
        return {"rows": [dict(r) for r in store.tool_audit_for_run(run_id)]}
    return store.tool_audit_summary()


# ===========================================================================
# 行情源（用户自建：MCP / Skill）
# ===========================================================================
@app.get("/api/market/providers")
def market_providers() -> dict[str, Any]:
    """行情来源链全貌：顺序 + 被跳过的绑定及原因 + 所有绑定声明。"""
    from lumavest.adapters.market import provider_status

    return provider_status()


@app.post("/api/market/providers")
def market_bind(body: dict[str, Any]) -> dict[str, Any]:
    """绑定一个 MCP 工具为行情源（只探测入参名，不发起调用）。"""
    import dataclasses

    from lumavest.adapters.providers import ProviderError, binding_from_dict, detect_symbols_arg
    from lumavest.config import QuoteProviderConfig
    from lumavest.extensions import build_registry

    try:
        binding = binding_from_dict({**body, "kind": body.get("kind") or "mcp"})
    except ProviderError as e:
        raise HTTPException(status_code=400, detail=e.message) from e

    if binding.kind != "builtin":
        if not binding.tool:
            raise HTTPException(status_code=400, detail="需要 tool，例如 mcp:my-server.quote")
        try:
            spec = build_registry(cfg_mod.load()).get(binding.tool)
        except Exception as e:  # noqa: BLE001
            raise HTTPException(status_code=500, detail=f"装配工具注册表失败：{e}") from e
        if spec is None:
            raise HTTPException(
                status_code=404,
                detail=f"工具未注册：{binding.tool}（MCP 未启用 / Skill 未安装 / allow_tools 未放行）",
            )
        if spec.permission not in ("read", "network"):
            raise HTTPException(status_code=400, detail=f"行情源只能是只读/联网工具，该工具权限为 {spec.permission}")
        if not binding.symbols_arg:
            binding = dataclasses.replace(binding, symbols_arg=detect_symbols_arg(spec.parameters))

        # K 线工具同样要校验 + 自动探测入参名。少了这步，绑了 K 线工具也会静默不生效：
        # 行情工具收数组（symbols），K 线工具收单值（symbol），拿错名字就被对方拒掉。
        if binding.chart_tool:
            if binding.chart_tool in ("builtin:market.quote", "builtin:market.chart"):
                raise HTTPException(status_code=400, detail="K 线源不能指向内建行情工具自己（会无限递归）")
            chart_spec = build_registry(cfg_mod.load()).get(binding.chart_tool)
            if chart_spec is None:
                raise HTTPException(status_code=404, detail=f"K 线工具未注册：{binding.chart_tool}")
            if chart_spec.permission not in ("read", "network"):
                raise HTTPException(
                    status_code=400,
                    detail=f"K 线源只能是只读/联网工具，该工具权限为 {chart_spec.permission}",
                )
            if not binding.chart_symbol_arg:
                binding = dataclasses.replace(
                    binding, chart_symbol_arg=detect_symbols_arg(chart_spec.parameters)
                )

    c = cfg_mod.load(reload=True)
    c.market.providers = [p for p in c.market.providers if p.id != binding.id]
    c.market.providers.append(QuoteProviderConfig(**dataclasses.asdict(binding)))
    cfg_mod.save_config(c)

    from lumavest.adapters.market import provider_status
    return {"ok": True, "binding": binding.to_public(), "status": provider_status()}


@app.delete("/api/market/providers/{provider_id}")
def market_unbind(provider_id: str) -> dict[str, Any]:
    """解除绑定。由 Skill 声明的绑定需改那个 Skill（这里会明确拒绝）。"""
    c = cfg_mod.load(reload=True)
    kept = [p for p in c.market.providers if p.id != provider_id]
    if len(kept) == len(c.market.providers):
        from lumavest.adapters.market import collect_bindings

        owned = [b for b in collect_bindings(c) if b.id == provider_id and b.skill_id]
        if owned:
            raise HTTPException(
                status_code=409,
                detail=f"{provider_id} 由 Skill {owned[0].skill_id} 声明，请编辑该 Skill 的 data_sources",
            )
        raise HTTPException(status_code=404, detail=f"没有找到绑定：{provider_id}")
    c.market.providers = kept
    cfg_mod.save_config(c)
    return {"ok": True, "id": provider_id}


@app.post("/api/market/providers/probe")
def market_probe(body: dict[str, Any]) -> dict[str, Any]:
    """真实调一次用户的行情源，返回「原始返回 → 探测映射 → 归一化」全链路。

    带 ``save=true`` 时把探测到的映射写回绑定 —— 这是接自建源的必做一步。
    """
    import dataclasses

    from lumavest.adapters.market import collect_bindings, probe_provider
    from lumavest.adapters.providers import ProviderError, binding_from_dict
    from lumavest.config import QuoteProviderConfig

    symbols = [str(s).upper() for s in (body.get("symbols") or []) if str(s).strip()]
    if not symbols:
        raise HTTPException(status_code=400, detail="需要 symbols")

    c = cfg_mod.load(reload=True)
    target = None
    if body.get("binding"):
        target = next((b for b in collect_bindings(c) if b.id == body["binding"]), None)
        if target is None:
            raise HTTPException(status_code=404, detail=f"没有找到绑定：{body['binding']}")
    elif body.get("tool"):
        try:
            target = binding_from_dict({"id": "_probe", "kind": "mcp", "tool": body["tool"]})
        except ProviderError as e:
            raise HTTPException(status_code=400, detail=e.message) from e
    else:
        raise HTTPException(status_code=400, detail="需要 binding 或 tool")

    res = probe_provider(target, symbols, cfg=c)

    if body.get("save") and res.get("ok") and body.get("binding"):
        det = res.get("detected") or {}
        if det.get("ok"):
            merged = {**target.quote_map, **{k: v for k, v in det["fields"].items() if v}}
            if det.get("rowsPath"):
                merged["rows"] = det["rowsPath"]
            updated = dataclasses.replace(target, quote_map=merged)
            c.market.providers = [p for p in c.market.providers if p.id != updated.id]
            c.market.providers.append(QuoteProviderConfig(**dataclasses.asdict(updated)))
            cfg_mod.save_config(c)
            res["saved"] = True
            res["savedMap"] = merged
        else:
            res["saved"] = False
            res["saveSkipped"] = f"探测不完整（缺 {det.get('missing')}），未写回"
    return res


# ===========================================================================
# 持仓源（用户自建：MCP / Skill）—— 把数据取回本地库
# ===========================================================================
@app.get("/api/portfolio/sources")
def portfolio_sources() -> dict[str, Any]:
    """持仓来源链全貌：顺序 + 已声明的绑定 + 被跳过的原因 + 本地库盘点。

    ``sources`` 是**可用**来源（真正会去取数的），``bindings`` 是**全部声明**
    （含被跳过/未绑定工具的）—— 前端要两个都显示，否则用户改都没处改。
    """
    from lumavest.adapters.portfolio import collect_portfolio_bindings, portfolio_status

    status = portfolio_status()
    try:
        status["bindings"] = [
            b.to_public() for b in collect_portfolio_bindings(cfg_mod.load())
        ]
    except Exception:  # noqa: BLE001 - 盘点失败不该让整个面板 500
        status["bindings"] = []
    status["store"] = store.portfolio_inventory()
    return status


@app.post("/api/portfolio/sources")
def portfolio_bind(body: dict[str, Any]) -> dict[str, Any]:
    """把一个 MCP 工具绑成持仓数据源（只探测入参名，不发起调用）。"""
    from lumavest.adapters.portfolio import _SELF_REFERENTIAL_TOOLS, collect_portfolio_bindings
    from lumavest.adapters.providers import (
        ProviderError,
        detect_market_arg,
        normalize_tool_id,
        portfolio_binding_from_dict,
    )
    from lumavest.config import PortfolioProviderConfig
    from lumavest.extensions import build_registry

    payload = {**body, "kind": body.get("kind") or "mcp"}
    # 前端传的是 { tool, tradesTool, ... }（camelCase），构造器只认 snakeCase 平铺键
    for camel, snake in (("holdingsTool", "tool"), ("tradesTool", "trades_tool"),
                         ("dividendsTool", "dividends_tool"), ("brokersTool", "brokers_tool"),
                         ("securitiesTool", "securities_tool")):
        if camel in payload and snake not in payload:
            payload[snake] = payload.pop(camel)

    try:
        binding = portfolio_binding_from_dict(payload)
    except ProviderError as e:
        raise HTTPException(status_code=400, detail=e.message) from e

    if binding.kind != "builtin":
        try:
            reg = build_registry(cfg_mod.load())
        except Exception as e:  # noqa: BLE001
            raise HTTPException(status_code=500, detail=f"装配工具注册表失败：{e}") from e

        market_arg = binding.market_arg
        for slot, tool_id in binding.tools.items():
            if tool_id in _SELF_REFERENTIAL_TOOLS:
                raise HTTPException(
                    status_code=400,
                    detail=f"{slot} 不能指向读本地库的内建工具（会读到自己刚写的数据）：{tool_id}",
                )
            spec = reg.get(tool_id)
            if spec is None:
                raise HTTPException(
                    status_code=404,
                    detail=f"工具未注册：{tool_id}（MCP 未启用 / Skill 未安装 / allow_tools 未放行）",
                )
            if spec.permission not in ("read", "network"):
                raise HTTPException(
                    status_code=400,
                    detail=f"{slot} 只能是只读/联网工具，该工具权限为 {spec.permission}",
                )
            if slot == "holdings" and not market_arg:
                market_arg = detect_market_arg(spec.parameters)
        if market_arg and not binding.market_arg:
            import dataclasses

            binding = dataclasses.replace(binding, market_arg=market_arg)

    c = cfg_mod.load(reload=True)
    entry = PortfolioProviderConfig(
        id=binding.id, kind=binding.kind, enabled=binding.enabled, priority=binding.priority,
        label=binding.label, market=binding.market, currency=binding.currency,
        market_arg=binding.market_arg, timeout_sec=binding.timeout_sec,
        extra_args=dict(binding.extra_args),
        tool=binding.tool_for("holdings"), trades_tool=binding.tool_for("trades"),
        dividends_tool=binding.tool_for("dividends"), brokers_tool=binding.tool_for("brokers"),
        securities_tool=binding.tool_for("securities"),
        holdings_map=binding.map_for("holdings"), trades_map=binding.map_for("trades"),
        dividends_map=binding.map_for("dividends"), brokers_map=binding.map_for("brokers"),
        securities_map=binding.map_for("securities"),
    )
    c.portfolio.providers = [p for p in c.portfolio.providers if p.id != entry.id]
    c.portfolio.providers.append(entry)
    cfg_mod.save_config(c)

    return {
        "ok": True, "binding": binding.to_public(),
        "status": portfolio_status(),
        "declared": [b.to_public() for b in collect_portfolio_bindings(c)],
    }


@app.delete("/api/portfolio/sources/{provider_id}")
def portfolio_unbind(provider_id: str) -> dict[str, Any]:
    """解除绑定。由 Skill 声明的绑定需改那个 Skill（这里会明确拒绝）。"""
    c = cfg_mod.load(reload=True)
    kept = [p for p in c.portfolio.providers if p.id != provider_id]
    if len(kept) == len(c.portfolio.providers):
        from lumavest.adapters.portfolio import collect_portfolio_bindings

        owned = [b for b in collect_portfolio_bindings(c) if b.id == provider_id and b.skill_id]
        if owned:
            raise HTTPException(
                status_code=409,
                detail=f"{provider_id} 由 Skill {owned[0].skill_id} 声明，请编辑该 Skill 的 data_sources",
            )
        raise HTTPException(status_code=404, detail=f"没有找到绑定：{provider_id}")
    c.portfolio.providers = kept
    cfg_mod.save_config(c)
    return {"ok": True, "id": provider_id, "note": "本地库已同步的数据不会被删除"}


@app.post("/api/portfolio/sources/probe")
def portfolio_probe(body: dict[str, Any]) -> dict[str, Any]:
    """真实调一次用户的持仓源，返回「原始返回 → 探测映射 → 归一化」全链路。

    带 ``save=true`` 时把探测到的映射写回绑定 —— 这是接自建源的必做一步。
    """
    import dataclasses

    from lumavest.adapters.portfolio import collect_portfolio_bindings, probe_source
    from lumavest.adapters.providers import (
        ALLOWED_PORTFOLIO_MAP_KEYS,
        ProviderError,
        detect_market_arg,
        norm_resource,
        portfolio_binding_from_dict,
    )
    from lumavest.config import PortfolioProviderConfig
    from lumavest.extensions import build_registry

    resource = norm_resource(body.get("resource") or "holdings") or "holdings"
    if resource == "portfolio":
        resource = "holdings"

    c = cfg_mod.load(reload=True)
    target = None
    if body.get("binding"):
        target = next((b for b in collect_portfolio_bindings(c) if b.id == body["binding"]), None)
        if target is None:
            raise HTTPException(status_code=404, detail=f"没有找到绑定：{body['binding']}")
        if not target.tool_for(resource):
            raise HTTPException(
                status_code=400,
                detail=f"绑定 {target.id} 没有配 {resource} 工具（已配：{target.resources()}）",
            )
    elif body.get("tool"):
        tool_id = str(body["tool"])
        spec = build_registry(cfg_mod.load()).get(tool_id)
        if spec is None:
            raise HTTPException(status_code=404, detail=f"工具未注册：{tool_id}")
        try:
            target = portfolio_binding_from_dict({
                "id": "_probe", "kind": "mcp", f"{resource}_tool": tool_id,
                "market_arg": detect_market_arg(spec.parameters),
            })
        except ProviderError as e:
            raise HTTPException(status_code=400, detail=e.message) from e
    else:
        raise HTTPException(status_code=400, detail="需要 binding 或 tool")

    try:
        res = probe_source(target, resource, str(body.get("market") or ""), cfg=c)
    except ProviderError as e:
        raise HTTPException(status_code=400, detail=f"{e.code}: {e.message}") from e

    if body.get("save") and body.get("binding"):
        det = res.get("detected") or {}
        fields = {k: v for k, v in (det.get("fields") or {}).items() if v}
        if not fields:
            res["saved"] = False
            res["saveSkipped"] = f"探测不完整（缺 {det.get('missing')}），未写回"
            return res
        merged = {**target.map_for(resource), **fields}
        manual = body.get("map")
        if isinstance(manual, dict):
            # 自动探测认不出来的键（如源里市值叫 mkt_val）由前端手工补
            allowed = ALLOWED_PORTFOLIO_MAP_KEYS.get(resource) or frozenset()
            bad = [k for k in manual if k not in allowed]
            if bad:
                raise HTTPException(status_code=400, detail=f"{resource}_map 含未知字段：{bad}")
            merged.update({str(k): str(v) for k, v in manual.items()})
        if det.get("rowsPath"):
            merged["rows"] = det["rowsPath"]
        updated = dataclasses.replace(target, maps={**target.maps, resource: merged})
        entry = PortfolioProviderConfig(
            id=updated.id, kind=updated.kind, enabled=updated.enabled, priority=updated.priority,
            label=updated.label, market=updated.market, currency=updated.currency,
            market_arg=updated.market_arg, timeout_sec=updated.timeout_sec,
            extra_args=dict(updated.extra_args),
            tool=updated.tool_for("holdings"), trades_tool=updated.tool_for("trades"),
            dividends_tool=updated.tool_for("dividends"), brokers_tool=updated.tool_for("brokers"),
            securities_tool=updated.tool_for("securities"),
            holdings_map=updated.map_for("holdings"), trades_map=updated.map_for("trades"),
            dividends_map=updated.map_for("dividends"), brokers_map=updated.map_for("brokers"),
            securities_map=updated.map_for("securities"),
        )
        c.portfolio.providers = [p for p in c.portfolio.providers if p.id != entry.id]
        c.portfolio.providers.append(entry)
        cfg_mod.save_config(c)
        res["saved"] = True
        res["savedMap"] = merged
    return res


@app.post("/api/portfolio/sync")
async def portfolio_sync(request: Request) -> dict[str, Any]:
    """按来源链抓取持仓 / 交易 / 股息并写入本地库（幂等）。"""
    from lumavest.adapters.portfolio import sync_all

    try:
        body = await request.json()
    except Exception:  # noqa: BLE001 - 允许空 body
        body = {}

    markets = [str(m) for m in (body.get("markets") or []) if str(m).strip()] or None
    only = str(body.get("source") or "")

    store.auto_backup_if_enabled()
    try:
        return {"ok": True, **sync_all(markets=markets, only=only)}
    except Exception as e:  # noqa: BLE001 - 同步失败要如实回报，而不是 500 一坨堆栈
        raise HTTPException(status_code=502, detail=f"同步失败：{e}") from e


@app.get("/api/portfolio/store")
def portfolio_store() -> dict[str, Any]:
    """本地组合库盘点：条数、来源、新鲜度、最近入库台账。"""
    return {
        "ok": True,
        "inventory": store.portfolio_inventory(),
        "recentIngest": store.ingest_summary(50),
    }


# ===========================================================================
# 本地数据（agent 模式 / 通用）
# ===========================================================================
@app.get("/api/holdings")
def holdings(market: str | None = None) -> dict[str, Any]:
    rows = store.latest_holdings(market)
    return {"rows": [dict(r) for r in rows], "count": len(rows)}


@app.get("/api/runs")
def runs(limit: int = 20) -> dict[str, Any]:
    rows = store.recent_runs(limit)
    return {"rows": [dict(r) for r in rows]}


@app.get("/api/runs/{run_id}/widgets")
def run_widgets(run_id: str) -> dict[str, Any]:
    rows = store.run_widgets(run_id)
    return {"rows": [json.loads(r["spec_json"]) if r["spec_json"] else {} for r in rows]}


# ===========================================================================
# 本地组合 API：字段名沿用既有前端契约，但数据只来自本地 SQLite
# ===========================================================================
@app.get("/api/backend/dashboard/history")
def dashboard_history(market: str = "us", start: str | None = None, end: str | None = None) -> dict[str, Any]:
    rows = [dict(r) for r in store.dashboard_history(market, start, end)]
    series = [{"date": r["snapshot_date"], "assetValue": r["asset_value"],
               "costValue": r["cost_value"], "pnl": r["pnl"], "pnlPct": r["pnl_pct"]} for r in rows]
    return {"market": market, "series": series, "source": "local"}


@app.get("/api/backend/dashboard/history/years")
def dashboard_years(market: str = "us") -> dict[str, Any]:
    rows = store.query_rows("SELECT DISTINCT substr(snapshot_date,1,4) y FROM dashboard_snapshots WHERE market=? ORDER BY y DESC", (market,))
    return {"years": [r["y"] for r in rows], "source": "local"}


@app.get("/api/backend/dashboard/overview")
def dashboard_overview() -> dict[str, Any]:
    out: dict[str, Any] = {}
    for market in ("us", "hk", "cn"):
        rows = [dict(r) for r in store.latest_holdings(market)]
        out[market] = {"market": market, "holdings": rows,
                       "marketValue": sum((r.get("market_value") or 0) for r in rows),
                       "pnl": sum((r.get("pnl") or 0) for r in rows)}
    return out


@app.get("/api/backend/dashboard/assets-history")
def dashboard_assets_history(market: str = "us") -> dict[str, Any]:
    return dashboard_history(market)


@app.get("/api/backend/fx/rate")
def fx_rate(base: str = "USD", quote: str = "CNY") -> dict[str, Any]:
    row = store.latest_fx_rate(base, quote)
    return {"base": base.upper(), "quote": quote.upper(), "rate": row["rate"] if row else None,
            "source": row["source"] if row else "local", "fetchedAt": row["fetched_at"] if row else None}


@app.get("/api/backend/market/quote")
def market_quote(symbols: str, source: str | None = None, refresh: bool = False) -> dict[str, Any]:
    """统一行情入口：按配置顺序自动故障转移，返回前端契约字段。"""
    from lumavest.adapters.market import fetch_quotes, provider_status
    requested = [s.strip() for s in symbols.split(",") if s.strip()]
    quotes = fetch_quotes(requested, force=refresh)
    status = provider_status()
    data = []
    for q in quotes:
        item = dict(q)
        item.update({
            "regularMarketPrice": q.get("price"),
            "regularMarketChange": q.get("change"),
            "regularMarketChangePercent": q.get("changePct"),
            "regularMarketVolume": q.get("volume"),
            "currency": q.get("currency"),
        })
        data.append(item)
    return {
        "data": data,
        "sourceOrder": [item["name"] for item in status.get("order", [])],
        "configuredSources": cfg_mod.load().market.sources,
        "providerIssues": status.get("issues", []),
    }


@app.get("/api/backend/market/chart")
def market_chart(symbol: str, range: str = "3mo", interval: str = "1d") -> dict[str, Any]:
    from lumavest.adapters.market import fetch_chart
    return {"data": fetch_chart(symbol, range, interval), "symbol": symbol}


@app.post("/api/backend/admin/snapshots/daily")
async def create_daily_snapshot(request: Request) -> dict[str, Any]:
    body = await request.json()
    market = body.get("market") or cfg_mod.load().portfolio.default_market
    rows = [dict(r) for r in store.latest_holdings(market)]
    snapshot_date = body.get("date") or store.now_iso()[:10]
    row = {
        "market": market, "snapshot_date": snapshot_date,
        "asset_value": sum((r.get("market_value") or 0) for r in rows),
        "cost_value": sum(((r.get("avg_cost") or 0) * (r.get("quantity") or 0)) for r in rows),
        "pnl": sum((r.get("pnl") or 0) for r in rows),
        "pnl_pct": (
            sum((r.get("pnl") or 0) for r in rows)
            / sum(((r.get("avg_cost") or 0) * (r.get("quantity") or 0)) for r in rows)
            * 100
            if sum(((r.get("avg_cost") or 0) * (r.get("quantity") or 0)) for r in rows)
            else 0
        ), "cash_value": body.get("cashValue"),
        "currency": body.get("currency", "USD"), "source": "local",
    }
    store.save_snapshot(row)
    return {"ok": True, "snapshot": row}


@app.get("/api/backend/dividends")
def dividends(market: str | None = None) -> dict[str, Any]:
    rows = [dict(r) for r in store.crud_rows("dividends", market)]
    return {"dividends": [_dividend_json(r) for r in rows], "source": "local"}


@app.post("/api/backend/dividends")
async def create_dividend(request: Request) -> dict[str, Any]:
    body = await request.json()
    row = {
        "market": (body.get("marketKey") or body.get("market") or "us").lower(),
        "symbol": body["symbol"], "broker_id": body.get("brokerId") or 0,
        "record_date": body.get("recordDate") or body.get("date"),
        "record_time": body.get("recordTime") or body.get("time"),
        "action": body.get("action", "dividend"), "amount": body.get("amount") or 0,
        "gross_amount": body.get("grossAmount"), "tax_amount": body.get("taxAmount"),
        "currency": body.get("currency", "USD"),
        "annual_yield": body.get("annualizedDividendYieldPercent"),
        "note": body.get("note"), "source": "local",
    }
    with store.connect() as conn:
        store.upsert(conn, "dividends", row, pk=["market", "symbol", "record_date", "action", "amount"])
    return {"ok": True, "dividend": _dividend_json(row)}


@app.get("/api/backend/portfolio/{market}/securities")
def securities(market: str) -> dict[str, Any]:
    return {"securities": [dict(r) for r in store.crud_rows("securities", market)], "source": "local"}


@app.get("/api/backend/portfolio/{market}/trades")
def trades(market: str) -> dict[str, Any]:
    return {"trades": [_trade_json(r) for r in store.crud_rows("trades", market)], "source": "local"}


@app.get("/api/backend/portfolio/{market}/brokers")
def brokers(market: str) -> dict[str, Any]:
    return {"brokers": [_broker_json(dict(r)) for r in store.crud_rows("brokers", market)], "source": "local"}


def _holding_json(row: dict[str, Any]) -> dict[str, Any]:
    """本地持仓行(snake_case) → 前端契约(camelCase)。

    前端 computeBackendPortfolioMetrics 读 holding.shares / avgCost /
    brokerId / symbol，本地库列是 quantity / avg_cost / broker_id，故在此统一。
    """
    return {
        **row,
        "symbol": row.get("symbol"),
        "shares": row.get("quantity"),
        "avgCost": row.get("avg_cost"),
        "currentPrice": row.get("current_price"),
        "marketValue": row.get("market_value"),
        "pnl": row.get("pnl"),
        "pnlPct": row.get("pnl_pct"),
        "brokerId": row.get("broker_id"),
        "brokerName": row.get("broker_name"),
        "currency": row.get("currency"),
    }


def _security_json(row: dict[str, Any]) -> dict[str, Any]:
    """本地证券行(snake_case) → 前端契约(camelCase)。"""
    return {
        **row,
        "symbol": row.get("symbol"),
        "shortName": row.get("short_name") or row.get("shortName"),
        "name": row.get("full_name") or row.get("name") or row.get("short_name"),
        "englishName": row.get("english_name") or row.get("full_name") or row.get("name"),
        "apiSymbol": row.get("api_symbol"),
        "currency": row.get("currency"),
        "assetType": row.get("asset_type"),
    }


def _broker_json(row: dict[str, Any]) -> dict[str, Any]:
    """本地券商行统一输出：展示字段与内部关联键分离。"""
    return {
        **row,
        "brokerCode": row.get("code"),
        "brokerName": row.get("name"),
        "accountName": row.get("account_name") or "",
        "internalId": row.get("id"),
    }


@app.get("/api/backend/portfolio/{market}/data")
def portfolio_market_data(market: str) -> dict[str, Any]:
    """数据模式(PortfolioApp)聚合读取本地组合库。

    返回前端 normalizeBackendMarketDataset 期望的结构：portfolio / holdings /
    securities / trades / dividends / brokers，全部来自本地 SQLite。字段名统一
    为 camelCase 以匹配前端契约（本地库是 snake_case）。

    历史缺口：此前只有分散的 /securities /trades /brokers 端点，缺少聚合的
    /data 端点，导致数据模式请求 404 → 整屏空白。
    """
    holdings = [_holding_json(dict(r)) for r in store.latest_holdings(market)]
    securities = [_security_json(dict(r)) for r in store.crud_rows("securities", market)]
    trades = [_trade_json(dict(r)) for r in store.crud_rows("trades", market)]
    dividends = [_dividend_json(dict(r)) for r in store.crud_rows("dividends", market)]
    brokers = [_broker_json(dict(r)) for r in store.crud_rows("brokers", market)]
    total_assets = sum(float(row.get("marketValue") or 0) for row in holdings)
    total_invested = sum(
        float(row.get("avgCost") or 0) * float(row.get("shares") or 0)
        for row in holdings
    )
    total_pnl = sum(float(row.get("pnl") or 0) for row in holdings)
    realized_pnl = sum(float(row.get("realizedPnl") or 0) for row in trades)
    return {
        "portfolio": {"name": market, "createdAt": "", "updatedAt": ""},
        "holdings": holdings,
        "securities": securities,
        "trades": trades,
        "dividends": dividends,
        "brokers": brokers,
        "summary": {
            "totalAssets": total_assets,
            "totalInvested": total_invested,
            "totalPnl": total_pnl,
            "totalPnlPercent": total_pnl / total_invested * 100 if total_invested else 0,
            "realizedPnl": realized_pnl,
            "unrealizedPnl": total_pnl - realized_pnl,
            "todayPnl": 0,
            "tradesCount": len(trades),
            "holdingsCount": sum(1 for row in holdings if float(row.get("shares") or 0) > 0),
        },
        "source": "local",
    }


@app.get("/api/backend/portfolio/{market}/stocks/{symbol}")
def portfolio_stock_detail(market: str, symbol: str, broker: int | None = None) -> dict[str, Any]:
    """返回单只证券详情，供主持仓页的详情面板使用。"""
    normalized_symbol = symbol.strip().upper()
    security_rows = store.crud_rows("securities", market)
    security_row = next((dict(row) for row in security_rows
                         if str(row["symbol"]).upper() == normalized_symbol), None)
    trade_rows = [dict(row) for row in store.crud_rows("trades", market)
                  if str(row["symbol"]).upper() == normalized_symbol
                  and (broker is None or int(row["broker_id"] or 0) == broker)]
    holding_rows = [dict(row) for row in store.latest_holdings(market)
                    if str(row["symbol"]).upper() == normalized_symbol
                    and (broker is None or int(row["broker_id"] or 0) == broker)]
    holding = _holding_json(holding_rows[0]) if holding_rows else None
    if holding:
        quantity = float(holding.get("shares") or 0)
        avg_cost = float(holding.get("avgCost") or 0)
        holding.update({
            "totalCost": quantity * avg_cost,
            "marketValue": holding.get("marketValue"),
            "unrealizedPnl": holding.get("pnl"),
            "pnlPercent": holding.get("pnlPct"),
            "realizedPnl": sum(float(row.get("realized_pnl") or 0) for row in trade_rows),
        })
    return {
        "market": market,
        "symbol": normalized_symbol,
        "brokerId": broker,
        "security": _security_json(security_row) if security_row else {"symbol": normalized_symbol},
        "holding": holding,
        "trades": [_trade_json(row) for row in trade_rows],
        "source": "local",
    }


@app.post("/api/backend/portfolio/{market}/securities")
async def create_security(market: str, request: Request) -> dict[str, Any]:
    body = await request.json(); body["market"] = market
    with store.connect() as conn:
        store.upsert(conn, "securities", body, pk=["market", "symbol"])
    return {"ok": True, "security": body}


@app.post("/api/backend/portfolio/{market}/brokers")
async def create_broker(market: str, request: Request) -> dict[str, Any]:
    body = await request.json()
    name = str(body.get("brokerName") or body.get("name") or "").strip()
    account_name = str(body.get("accountName") or body.get("account_name") or "").strip()
    if not name:
        raise HTTPException(status_code=422, detail="请填写券商名称")
    if not account_name:
        raise HTTPException(status_code=422, detail="请填写账户名称，用于区分同一券商的多个账户")
    body = {
        "market": market,
        "code": str(body.get("code") or body.get("brokerCode") or f"local-{store.new_id()}"),
        "name": name,
        "account_name": account_name,
        "currency": body.get("currency") or ("CNY" if market == "cn" else "HKD" if market == "hk" else "USD"),
        "source": "local",
    }
    with store.connect() as conn:
        store.upsert(conn, "brokers", body, pk=["market", "code"])
        row = conn.execute("SELECT * FROM brokers WHERE market=? AND code=?", (market, body["code"])).fetchone()
    return {"ok": True, "broker": _broker_json(dict(row or body))}


@app.post("/api/backend/portfolio/{market}/trades")
async def create_trade(market: str, request: Request) -> dict[str, Any]:
    body = await request.json(); body["market"] = market
    imported, errors = store.save_trades([body], market=market, source="local")
    if errors:
        raise HTTPException(status_code=422, detail=errors)
    return {"ok": imported == 1, "trade": body}


@app.post("/api/backend/portfolio/{market}/import")
async def import_portfolio_bundle(market: str, request: Request) -> dict[str, Any]:
    """批量导入交易录入页支持的 JSON（完整组合或仅 trades 数组）。"""
    from lumavest.adapters.ingest import import_bundle

    payload = await request.json()
    if isinstance(payload, list):
        payload = {"trades": payload}
    if not isinstance(payload, dict):
        raise HTTPException(status_code=422, detail="JSON 顶层必须是对象或交易数组")

    securities = payload.get("securities") or []
    if isinstance(securities, dict):
        securities = [dict(value, symbol=key) if isinstance(value, dict) else {"symbol": key, "name": value}
                      for key, value in securities.items()]
    if not isinstance(securities, list) or not all(isinstance(row, dict) for row in securities):
        raise HTTPException(status_code=422, detail="securities 必须是对象映射或对象数组")

    # 前端示例使用 camelCase；入库层同时兼容外部来源常见的 snake_case。
    normalized_securities = [{
        **row,
        "symbol": row.get("symbol"),
        "api_symbol": row.get("api_symbol") or row.get("apiSymbol"),
        "short_name": row.get("short_name") or row.get("shortName"),
        "full_name": row.get("full_name") or row.get("englishName") or row.get("name"),
        "currency": row.get("currency") or ("CNY" if market == "cn" else "USD"),
        "market": market,
    } for row in securities]
    trades = payload.get("trades") or []
    if not isinstance(trades, list) or not all(isinstance(row, dict) for row in trades):
        raise HTTPException(status_code=422, detail="trades 必须是对象数组")
    brokers = payload.get("brokers") or []
    if not isinstance(brokers, list) or not all(isinstance(row, dict) for row in brokers):
        raise HTTPException(status_code=422, detail="brokers 必须是对象数组")

    results = import_bundle({
        "securities": normalized_securities,
        "trades": trades,
        "brokers": brokers,
    }, market=market, source="local-json")
    errors = [error for result in results for error in result.errors]
    if errors:
        raise HTTPException(status_code=422, detail=errors)
    counts = {result.resource: result.rows for result in results}
    return {
        "ok": True,
        "securities": counts.get("securities", 0),
        "trades": counts.get("trades", 0),
        "brokers": counts.get("brokers", 0),
        "results": [result.to_public() for result in results],
    }


@app.put("/api/backend/portfolio/{market}/brokers/{broker_id}")
async def update_broker(market: str, broker_id: int, request: Request) -> dict[str, Any]:
    body = await request.json()
    name = str(body.get("brokerName") or body.get("name") or "").strip()
    account_name = str(body.get("accountName") or body.get("account_name") or "").strip()
    if not name:
        raise HTTPException(status_code=422, detail="请填写券商名称")
    if not account_name:
        raise HTTPException(status_code=422, detail="请填写账户名称，用于区分同一券商的多个账户")
    with store.connect() as conn:
        conn.execute("UPDATE brokers SET name=?, account_name=?, currency=?, updated_at=datetime('now') WHERE id=? AND market=?",
                     (name, account_name, body.get("currency", "USD"), broker_id, market))
        row = conn.execute("SELECT * FROM brokers WHERE id=? AND market=?", (broker_id, market)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="没有找到该券商账户")
    return {"ok": True, "broker": _broker_json(dict(row))}


@app.delete("/api/backend/portfolio/{market}/brokers/{broker_id}")
def delete_broker(market: str, broker_id: int) -> dict[str, Any]:
    with store.connect() as conn:
        conn.execute("DELETE FROM brokers WHERE id=? AND market=?", (broker_id, market))
    return {"ok": True}


@app.put("/api/backend/portfolio/{market}/securities/{symbol}")
async def update_security(market: str, symbol: str, request: Request) -> dict[str, Any]:
    body = await request.json()
    fields = {k: body[k] for k in ("api_symbol", "short_name", "full_name", "currency", "asset_type", "note") if k in body}
    if fields:
        assignments = ", ".join(f"{k}=?" for k in fields) + ", updated_at=datetime('now')"
        with store.connect() as conn:
            conn.execute(f"UPDATE securities SET {assignments} WHERE market=? AND symbol=?", (*fields.values(), market, symbol))
    return {"ok": True}


@app.delete("/api/backend/portfolio/{market}/securities/{symbol}")
def delete_security(market: str, symbol: str) -> dict[str, Any]:
    with store.connect() as conn:
        conn.execute("DELETE FROM securities WHERE market=? AND symbol=?", (market, symbol))
    return {"ok": True}


@app.put("/api/backend/portfolio/{market}/trades/{trade_uid}")
async def update_trade(market: str, trade_uid: str, request: Request) -> dict[str, Any]:
    body = await request.json()
    allowed = {"trade_date": "tradeDate", "trade_time": "tradeTime", "action": "action",
               "order_type": "orderType", "quantity": "quantity", "price": "price",
               "amount": "amount", "commission": "commission", "note": "note"}
    fields = [(column, body[key]) for column, key in allowed.items() if key in body]
    if fields:
        with store.connect() as conn:
            conn.execute(f"UPDATE trades SET {', '.join(f'{k}=?' for k, _ in fields)} WHERE trade_uid=? AND market=?",
                         [v for _, v in fields] + [trade_uid, market])
    return {"ok": True}


@app.delete("/api/backend/portfolio/{market}/trades/{trade_uid}")
def delete_trade(market: str, trade_uid: str) -> dict[str, Any]:
    with store.connect() as conn:
        conn.execute("DELETE FROM trades WHERE trade_uid=? AND market=?", (trade_uid, market))
    return {"ok": True}


@app.delete("/api/backend/portfolio/{market}/trades/by-uid/{trade_uid}")
def delete_trade_by_uid(market: str, trade_uid: str) -> dict[str, Any]:
    return delete_trade(market, trade_uid)


# ===========================================================================
# Agent 投研流（SSE）
# ===========================================================================
def _sse(event: str, data: Any) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"

from lumavest.agent_api import router as agent_router, websocket_router as agent_websocket_router
app.include_router(agent_router)
app.include_router(agent_websocket_router)


# ===========================================================================
# 回源代理：本地库没有的，转给用户在配置里指定的自托管后端
# ===========================================================================
def _upstream_headers(cfg: cfg_mod.Config) -> dict[str, str]:
    h = {"Accept": "application/json", "User-Agent": "lumavest/0.1"}
    if cfg.portfolio.token:
        h["Authorization"] = f"Bearer {cfg.portfolio.token.get_secret_value()}"
    return h


@app.api_route(
    "/api/backend/{path:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
)
async def backend_proxy(request: Request, path: str):
    """把前端契约的 REST 请求回源到用户自己的自托管后端。

    读请求优先查本地库；本地没有再回源。写请求一律回源（本地库由同步管线写入）。
    """
    cfg = cfg_mod.load()
    market = request.query_params.get("market") or cfg.portfolio.default_market

    local = _try_local(path, market)
    if local is not None:
        return JSONResponse(local)

    if not cfg.portfolio.base_url:
        raise HTTPException(
            status_code=503,
            detail=(
                "本地库没有这批数据，且未配置远端后端。"
                "先运行 `lumavest sync` 拉数据，或 `lumavest config set-source <URL> --token <TOKEN>`。"
            ),
        )

    import httpx

    upstream = f"{cfg.portfolio.base_url.rstrip('/')}/{path}"
    if request.url.query:
        upstream += f"?{request.url.query}"

    body = await request.body()
    async with httpx.AsyncClient(timeout=cfg.portfolio.timeout_sec, follow_redirects=True) as client:
        try:
            resp = await client.request(
                request.method,
                upstream,
                headers=_upstream_headers(cfg),
                content=body or None,
            )
        except Exception as e:  # noqa: BLE001
            raise HTTPException(status_code=502, detail=f"回源失败：{e}") from e

    content_type = resp.headers.get("content-type", "")
    if "application/json" in content_type:
        return JSONResponse(resp.json(), status_code=resp.status_code)
    return JSONResponse({"raw": resp.text}, status_code=resp.status_code)


def _try_local(path: str, market: str) -> dict[str, Any] | None:
    """本地库能直接回答的只读请求。

    命中返回数据；本地为空但**没配远端**时返回一个带指引的空结构
    （本地库才是事实来源，为空就如实说为空，不去回源一个不存在的后端）。
    只有「本地为空 + 配了远端」才返回 ``None`` 让代理回源。
    """
    cfg = cfg_mod.load()
    has_remote = bool(cfg.portfolio.base_url)
    empty = (not has_remote)
    hint = ("本地库暂无数据。用 lumavest portfolio bind 接一个数据源后 "
            "lumavest portfolio sync，或 lumavest config set-source 配自托管后端。")
    parts = [p for p in path.split("/") if p]

    # /portfolio/{market}/data  → 本地完整数据集，数据模式和 Agent 共用 SQLite
    if len(parts) == 3 and parts[0] == "portfolio" and parts[2] == "data":
        mkt = parts[1]
        return _local_market_dataset(mkt)

    # 基础只读接口；本地没有记录时：没配远端就给空结构 + 指引，配了远端才回源。
    if len(parts) == 3 and parts[0] == "portfolio" and parts[2] == "holdings":
        rows = [dict(r) for r in store.latest_holdings(parts[1])]
        if rows:
            return {"market": parts[1], "rows": [_holding_json(r) for r in rows], "source": "local"}
        return {"market": parts[1], "rows": [], "source": "local", "note": hint} if empty else None

    if len(parts) == 3 and parts[0] == "portfolio" and parts[2] == "trades":
        rows = _local_rows("SELECT * FROM trades WHERE market=? ORDER BY trade_date DESC, trade_time DESC", (parts[1],))
        if rows:
            return {"market": parts[1], "trades": [_trade_json(r) for r in rows], "source": "local"}
        return {"market": parts[1], "trades": [], "source": "local", "note": hint} if empty else None

    if parts == ["dividends"]:
        rows = _local_rows("SELECT * FROM dividends ORDER BY record_date DESC")
        if rows:
            return {"dividends": [_dividend_json(r) for r in rows], "source": "local"}
        return {"dividends": [], "source": "local", "note": hint} if empty else None

    # /portfolio/{market}/brokers
    if len(parts) == 3 and parts[0] == "portfolio" and parts[2] == "brokers":
        rows = [dict(r) for r in store.crud_rows("brokers", parts[1])]
        if rows:
            return {"brokers": [_broker_json(r) for r in rows], "source": "local"}
        return {"brokers": [], "source": "local", "note": hint} if empty else None

    # 来源链是否可用，前端「持仓源」面板要用来判断该提示什么
    return None


def _local_rows(sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
    with store.connect() as conn:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]


def _holding_json(row: dict[str, Any]) -> dict[str, Any]:
    """把本地库的 snake_case 转成前端契约字段。"""
    return {
        **row,
        "marketKey": row.get("market"),
        "brokerId": row.get("broker_id"),
        "quantity": row.get("quantity"),
        "avgCost": row.get("avg_cost"),
        "currentPrice": row.get("current_price"),
        "marketValue": row.get("market_value"),
        "pnlPct": row.get("pnl_pct"),
        "shortName": row.get("short_name") or row.get("symbol"),
        "brokerName": row.get("broker_name"),
    }


def _trade_json(row: dict[str, Any]) -> dict[str, Any]:
    return {
        **row,
        "tradeUid": row.get("trade_uid"),
        "brokerId": row.get("broker_id"),
        "tradeDate": row.get("trade_date"),
        "tradeTime": row.get("trade_time"),
        "orderType": row.get("order_type"),
        "realizedPnl": row.get("realized_pnl"),
    }


def _dividend_json(row: dict[str, Any]) -> dict[str, Any]:
    return {
        **row,
        "marketKey": row.get("market"),
        "brokerId": row.get("broker_id"),
        "recordDate": row.get("record_date"),
        "grossAmount": row.get("gross_amount"),
        "taxAmount": row.get("tax_amount"),
        "annualizedDividendYieldPercent": row.get("annual_yield"),
    }


def _local_market_dataset(market: str) -> dict[str, Any]:
    holdings = [_holding_json(dict(r)) for r in store.latest_holdings(market)]
    trades = [_trade_json(r) for r in _local_rows(
        "SELECT * FROM trades WHERE market=? ORDER BY trade_date DESC, trade_time DESC", (market,)
    )]
    securities = _local_rows("SELECT * FROM securities WHERE market=? ORDER BY symbol", (market,))
    brokers = _local_rows("SELECT * FROM brokers WHERE market=? ORDER BY name", (market,))
    total_assets = sum(float(r.get("marketValue") or 0) for r in holdings)
    total_invested = sum(
        float(r.get("avgCost") or 0) * float(r.get("quantity") or 0) for r in holdings
    )
    total_pnl = sum(float(r.get("pnl") or 0) for r in holdings)
    realized_pnl = sum(float(r.get("realizedPnl") or 0) for r in trades)
    unrealized_pnl = total_pnl - realized_pnl
    total_pnl_percent = (total_pnl / total_invested * 100) if total_invested else 0
    return {
        "market": market,
        "portfolio": {"name": f"{market.upper()} Portfolio", "updatedAt": None},
        "holdings": holdings,
        "trades": trades,
        "securities": securities,
        "brokers": brokers,
        "dividends": [_dividend_json(r) for r in _local_rows(
            "SELECT * FROM dividends WHERE market=? ORDER BY record_date DESC", (market,)
        )],
        "summary": {
            "totalAssets": total_assets,
            "totalInvested": total_invested,
            "totalPnl": total_pnl,
            "totalPnlPercent": total_pnl_percent,
            "realizedPnl": realized_pnl,
            "unrealizedPnl": unrealized_pnl,
            "todayPnl": 0,
            "tradesCount": len(trades),
            "holdingsCount": sum(1 for r in holdings if float(r.get("quantity") or 0) > 0),
        },
        "source": "local",
    }


# ===========================================================================
# 静态前端（桌面打包 / lumavest web）
# ===========================================================================
def mount_static(dist_dir: Path | None) -> bool:
    """挂载构建产物。返回是否挂载成功。"""
    if not dist_dir or not dist_dir.exists():
        return False

    index = dist_dir / "index.html"
    if not index.exists():
        return False

    mimetypes.add_type("application/javascript", ".js")
    mimetypes.add_type("text/css", ".css")

    app.mount("/assets", StaticFiles(directory=dist_dir / "assets"), name="assets")

    @app.get("/{full_path:path}")
    def spa(full_path: str):  # noqa: ANN001 - FastAPI 路由签名
        # Never let the SPA catch-all swallow API/WebSocket paths.  When the
        # websockets package is missing, uvicorn falls back to HTTP and would
        # otherwise return index.html for /api/agent/ws (LASP looks "broken").
        if full_path == "api" or full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail=f"API 路径不存在：/{full_path}")
        candidate = dist_dir / full_path
        if full_path and candidate.exists() and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(index)

    return True


def default_dist_dir() -> Path | None:
    """按常见布局找前端构建产物。"""
    here = Path(__file__).resolve().parent
    for candidate in (
        here.parent / "web" / "dist",
        here / "webapp",
        here.parent.parent / "web" / "dist",
    ):
        if (candidate / "index.html").exists():
            return candidate
    return None


def create_app(dist_dir: Path | None = None):
    """构造完整应用（挂载静态资源 + 确保本地库已建表）。"""
    # 任何请求前先确保表存在（首次运行 / 升级 schema 时自愈）
    try:
        store.init_db()
    except Exception as e:  # noqa: BLE001 - 建表失败也不应让整个进程起不来
        print(f"[warn] 本地库初始化失败：{e}")
    mount_static(dist_dir or default_dist_dir())
    return app
