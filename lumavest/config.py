"""配置管理。

安全策略
--------
配置分两层，权限隔离：

=================  ======================  ====================  ==========
文件               放什么                  权限                  是否入 git
=================  ======================  ====================  ==========
``config.toml``    非敏感偏好              0600                  否
``credentials.toml`` API Key / Token       0600 (最严)           否
环境变量            CI / 临时覆盖          —                     否
=================  ======================  ====================  ==========

**仓库里只有 ``.env.example``，只有键名没有值。**

优先级：环境变量 > credentials.toml > config.toml > 默认值
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, SecretStr

from lumavest import paths

try:  # tomllib 在 3.11+ 内置
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - py3.10
    import tomli as tomllib  # type: ignore[no-redef]


_ENV_PREFIX = "LUMAVEST_"


# ---------------------------------------------------------------------------
# 配置模型
# ---------------------------------------------------------------------------
class LLMConfig(BaseModel):
    """大模型接入。完全 OpenAI-compatible 优先，任何自定义 API 都能挂。"""

    provider: str = Field(default="openai-compatible", description="openai | anthropic | google | openai-compatible | ollama")
    base_url: str | None = Field(default=None, description="自定义端点，例 https://api.deepseek.com/v1")
    model_fast: str = Field(default="gpt-6.2-sol", description="轻量模型：意图路由 / 查证 / 数据清洗")
    model_deep: str = Field(default="gpt-6.2-astra", description="重量模型：估值 / 风控 / 交易决策")
    api_key: SecretStr | None = Field(default=None, repr=False)
    temperature: float = 0.2
    max_tokens: int = 4096
    timeout_sec: int = 90
    providers: list["LLMProviderConfig"] = Field(default_factory=list)
    quick_think_llm: str | None = None
    deep_think_llm: str | None = None
    # 成本模型（每百万 token 美元）。未配置则为 None，预算检查对该模型放行（不误伤）。
    price_per_1m_in: float | None = Field(default=None, ge=0, description="每百万输入 token 美元")
    price_per_1m_out: float | None = Field(default=None, ge=0, description="每百万输出 token 美元")
    embedding_model: str = Field(default="text-embedding-3-small", description="记忆向量模型")
    embedding_enabled: bool = Field(default=True, description="启用远程 Embedding；失败时使用本地向量")


class LLMProviderConfig(BaseModel):
    """一个可由用户管理的 OpenAI-compatible 服务端配置。"""

    id: str = Field(min_length=1, pattern=r"^[A-Za-z0-9_-]+$")
    name: str = "自定义模型"
    provider: str = "openai-compatible"
    base_url: str | None = None
    model_fast: str = "gpt-6.2-sol"
    model_deep: str = "gpt-6.2-astra"
    api_key: SecretStr | None = Field(default=None, repr=False)
    timeout_sec: int | None = None
    # 成本模型（每百万 token 美元）。未配置时为 None，预算检查对该 provider 放行。
    price_per_1m_in: float | None = Field(default=None, ge=0, description="每百万输入 token 美元")
    price_per_1m_out: float | None = Field(default=None, ge=0, description="每百万输出 token 美元")


class DebateConfig(BaseModel):
    """辩论 / 控成本。"""

    max_rounds: int = Field(default=2, ge=1, le=3, description="硬上限 3 轮防烧钱")
    early_stop_score: float = Field(default=25.0, description="分歧度低于此值提前收敛")
    extend_threshold: float = Field(default=55.0, description="分歧度高于此值触发加赛")
    max_parallel_agents: int = Field(default=4, ge=1, le=8)
    daily_budget_usd: float = Field(default=5.0, description="每日预算，超出后降级到本地规则引擎")


class PortfolioProviderConfig(BaseModel):
    """用户自建**组合数据源**的一条绑定 —— 把 MCP / Skill 接成自己的持仓来源。

    与 ``QuoteProviderConfig`` 同构，只是按「资源」分槽：持仓 / 交易 / 股息 / 券商 / 标的。
    只有 ``tool``（持仓）是必需的，其余可选。

    .. code-block:: toml

        [[portfolio.providers]]
        id = "my-broker"
        kind = "mcp"                        # mcp | skill
        tool = "mcp:my-broker.holdings"     # 持仓工具（必填）
        trades_tool = "mcp:my-broker.trades"
        dividends_tool = "mcp:my-broker.dividends"
        priority = 10                       # 越大越优先
        market_arg = "market"               # 留空则按 schema 自动探测（探测不到就不传）
        [portfolio.providers.holdings_map]  # 留空则按常见键名自动探测
        rows = "data.list"
        symbol = "code"
        quantity = "qty"
        avgCost = "cost_price"
    """

    id: str = Field(min_length=1, pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
    kind: str = Field(default="mcp", description="mcp | skill | builtin")
    enabled: bool = True
    priority: int = Field(default=0, description="越大越优先")
    label: str = ""
    market: str = Field(default="", description="默认市场 us|cn|hk；留空=按请求")
    currency: str = ""
    market_arg: str = Field(default="", description="市场入参名；留空自动探测")
    timeout_sec: int = Field(default=30, ge=1, le=180)
    extra_args: dict[str, Any] = Field(default_factory=dict, description="透传给工具的固定附加参数")
    tool: str = Field(default="", description="持仓工具 id")
    trades_tool: str = ""
    dividends_tool: str = ""
    brokers_tool: str = ""
    securities_tool: str = ""
    holdings_map: dict[str, str] = Field(default_factory=dict)
    trades_map: dict[str, str] = Field(default_factory=dict)
    dividends_map: dict[str, str] = Field(default_factory=dict)
    brokers_map: dict[str, str] = Field(default_factory=dict)
    securities_map: dict[str, str] = Field(default_factory=dict)
    skill_id: str = Field(default="", description="kind=skill 时由 Skill 声明填入")


class PortfolioConfig(BaseModel):
    """组合数据源与本地库的取数顺序。

    ``providers`` 是用户自建源（MCP / Skill）；
    ``adapter`` + ``base_url`` 是可选的自托管 REST 后端，作为兜底。

    **本地库才是 Agent 的持仓事实来源** —— 所有来源都只是「把数据取回来写进本地库」，
    Agent 读的永远是本地库。所以不配任何来源也能跑（库里有什么就读什么）。
    红线：这里绝不写死任何私有域名或 Token，全部来自本机配置。
    """

    adapter: str = Field(default="rest-openapi",
                         description="rest-openapi | csv | json | mock（兜底来源；旧写法 usstock-openapi 仍兼容）")
    base_url: str | None = Field(default=None, description="你的自托管组合后端地址，例 https://example.com/api/backend")
    token: SecretStr | None = Field(default=None, repr=False)
    default_market: str = Field(default="us", description="us | cn | hk")
    timeout_sec: int = 30
    providers: list[PortfolioProviderConfig] = Field(default_factory=list)
    prefer_user_sources: bool = Field(default=True, description="用户自建源排在兜底来源之前")
    fallback_to_builtin: bool = Field(default=True, description="自建源全失败后回落随包内置的兜底适配器")


class QuoteProviderConfig(BaseModel):
    """用户自建行情源的一条绑定。

    绑定只描述「用哪个工具、字段怎么对」，**不含任何密钥** ——
    MCP 的 Token 一律走 ``credentials.toml`` 的 ``[extensions.mcp.{id}.env]``。

    .. code-block:: toml

        [[market.providers]]
        id = "my-feed"
        kind = "mcp"                      # mcp | skill | builtin
        tool = "mcp:my-market-server.quote"
        priority = 10                     # 越大越优先
        symbols_arg = "symbols"           # 留空则按 schema 自动探测
        currency = "CNY"
        [market.providers.quote_map]      # 留空则按常见键名自动探测
        rows = "data.list"
        symbol = "code"
        price = "last"
        changePct = "pct"
    """

    id: str = Field(min_length=1, pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
    kind: str = Field(default="mcp", description="mcp | skill | builtin")
    tool: str = Field(default="", description="mcp:{server}.{tool}；kind=builtin 时填适配器名")
    enabled: bool = True
    priority: int = Field(default=0, description="越大越优先")
    label: str = ""
    symbols_arg: str = Field(default="", description="标的入参名；留空自动探测")
    currency: str = ""
    timeout_sec: int = Field(default=20, ge=1, le=120)
    extra_args: dict[str, Any] = Field(default_factory=dict, description="透传给工具的固定附加参数")
    quote_map: dict[str, str] = Field(default_factory=dict)
    chart_tool: str = ""
    chart_symbol_arg: str = ""
    chart_range_arg: str = "range"
    chart_interval_arg: str = "interval"
    chart_map: dict[str, str] = Field(default_factory=dict)
    skill_id: str = Field(default="", description="kind=skill 时由 Skill 声明填入")


class MarketConfig(BaseModel):
    """行情源与故障转移顺序。

    ``sources`` 是**内建**公开源；``providers`` 是用户自建源。
    默认「用户源优先、内建兜底」—— 用户既然明确配了自己的源，就说明他更信这个，
    但内建兜底保证自建源挂了行情不会整个断掉。
    """

    sources: list[str] = Field(default_factory=lambda: ["yahoo", "tencent", "sina", "eastmoney"])
    providers: list[QuoteProviderConfig] = Field(default_factory=list)
    prefer_user_sources: bool = Field(default=True, description="用户自建源排在内建源之前")
    fallback_to_builtin: bool = Field(default=True, description="自建源全失败后回落内建源")
    quote_ttl_sec: int = 60
    fundamental_ttl_sec: int = 43200
    cache_enabled: bool = True


class RiskConfig(BaseModel):
    """风控阈值 —— 用户可调，进 VerdictCard 的红条。"""

    max_single_position_pct: float = 25.0
    min_cash_reserve_pct: float = 10.0
    max_drawdown_alert_pct: float = 20.0
    max_sector_pct: float = 40.0


class StorageConfig(BaseModel):
    db_backend: str = Field(default="duckdb", description="duckdb | sqlite")
    retention_days: int = 0  # 0 = 永久保留
    auto_backup: bool = True


class TraceConfig(BaseModel):
    """可选的 OTLP/HTTP trace 与 metrics collector 配置。"""

    endpoint: str | None = Field(default=None, description="OTLP/HTTP traces endpoint")
    metrics_endpoint: str | None = Field(
        default=None,
        description="OTLP/HTTP metrics endpoint；为空时由 /v1/traces 自动推导 /v1/metrics",
    )
    bearer_token: SecretStr | None = Field(default=None, repr=False)
    headers: dict[str, str] = Field(default_factory=dict)
    timeout_sec: float = Field(default=2.0, ge=0.1, le=30.0)
    max_attempts: int = Field(default=1, ge=1, le=5)
    retry_backoff_sec: float = Field(default=0.05, ge=0.0, le=5.0)
    batch_size: int = Field(default=20, ge=1, le=200)
    metrics_interval_sec: float = Field(
        default=15.0,
        ge=1.0,
        le=3600.0,
        description="OTLP metrics 周期上报间隔；显式 metrics endpoint 请求仍会立即 flush",
    )
    service_name: str = Field(default="lumavest-agent", min_length=1)


class ObservabilityConfig(BaseModel):
    """Optional external Prometheus remote-write and Alertmanager delivery."""

    remote_write_endpoint: str | None = None
    remote_write_bearer_token: SecretStr | None = Field(default=None, repr=False)
    remote_write_headers: dict[str, str] = Field(default_factory=dict)
    remote_write_timeout_sec: float = Field(default=5.0, ge=0.1, le=30.0)
    remote_write_max_attempts: int = Field(default=2, ge=1, le=5)
    remote_write_retry_backoff_sec: float = Field(default=0.2, ge=0.0, le=5.0)
    alertmanager_endpoint: str | None = None
    alertmanager_bearer_token: SecretStr | None = Field(default=None, repr=False)
    alertmanager_headers: dict[str, str] = Field(default_factory=dict)
    alertmanager_timeout_sec: float = Field(default=5.0, ge=0.1, le=30.0)
    alertmanager_max_attempts: int = Field(default=2, ge=1, le=5)
    alertmanager_retry_backoff_sec: float = Field(default=0.2, ge=0.0, le=5.0)
    service_name: str = Field(default="lumavest-agent", min_length=1)


class WorkerConfig(BaseModel):
    """Remote durable-worker control-plane settings."""

    model_config = ConfigDict(validate_assignment=True)
    api_token: SecretStr | None = Field(default=None, repr=False)
    request_timeout_sec: float = Field(default=10.0, ge=0.1, le=120.0)
    websocket_max_messages_per_minute: int = Field(default=120, ge=1, le=10000)
    websocket_max_subscriptions: int = Field(default=32, ge=1, le=1024)


class AppServerConfig(BaseModel):
    """LASP App Server transport and cross-process event fanout settings."""

    event_broker: str = Field(
        default="memory",
        pattern=r"^(memory|redis|nats)$",
        description="memory | redis | nats",
    )
    redis_url: SecretStr | None = Field(default=None, repr=False)
    redis_channel_prefix: str = Field(
        default="lumavest:lasp:events",
        min_length=1,
        max_length=200,
    )
    redis_max_queue: int = Field(default=1024, ge=1, le=100000)
    redis_max_pump_messages: int = Field(default=4096, ge=1, le=100000)
    redis_reconnect_initial_sec: float = Field(default=0.25, ge=0.0, le=60.0)
    redis_reconnect_max_sec: float = Field(default=30.0, ge=0.0, le=300.0)
    nats_url: SecretStr | None = Field(default=None, repr=False)
    nats_subject_prefix: str = Field(
        default="lumavest.lasp.events",
        min_length=1,
        max_length=200,
    )
    nats_max_queue: int = Field(default=1024, ge=1, le=100000)
    nats_operation_timeout_sec: float = Field(default=2.0, ge=0.1, le=30.0)
    nats_reconnect_wait_sec: float = Field(default=1.0, ge=0.1, le=60.0)
    tenant_channel_isolation: bool = Field(
        default=True,
        description="按 workspace/session scope 派生不可逆 Redis channel",
    )
    slo_window_size: int = Field(default=1000, ge=10, le=100000)
    slo_latency_target_ms: float = Field(default=1000.0, gt=0, le=600000)
    slo_availability_target: float = Field(default=0.995, gt=0, le=1)
    slo_default_alert_route: str = Field(default="default", min_length=1, max_length=120)
    slo_tenant_alert_routes: dict[str, str] = Field(default_factory=dict)
    authorization_mode: str = Field(
        default="disabled",
        pattern=r"^(disabled|enforce)$",
        description="disabled | enforce；生产多租户必须使用 enforce",
    )
    authorization_principals: dict[str, dict[str, Any]] = Field(
        default_factory=dict,
        description="principal -> tenants/roles/scopes grant",
    )
    authorization_audit_retention_days: int = Field(
        default=0,
        ge=0,
        le=3650,
        description="审计保留天数；0 表示不自动清理",
    )
    authorization_audit_archive_path: str | None = Field(
        default=None,
        max_length=1000,
        description="清理前追加写入的 JSONL 审计归档路径",
    )
    authorization_audit_archive_backend: str = Field(
        default="local_jsonl",
        pattern=r"^(local_jsonl|http_worm)$",
        description="local_jsonl | http_worm；外部 WORM 由归档网关实现",
    )
    authorization_audit_archive_endpoint: str = Field(
        default="",
        max_length=1000,
        description="http_worm 归档网关 POST endpoint",
    )
    authorization_audit_archive_bearer_token: SecretStr | None = Field(default=None, repr=False)
    authorization_audit_archive_headers: dict[str, str] = Field(default_factory=dict)
    authorization_audit_archive_timeout_sec: float = Field(default=5.0, ge=0.1, le=60.0)
    authorization_audit_archive_max_attempts: int = Field(default=2, ge=1, le=5)
    authorization_audit_archive_retry_backoff_sec: float = Field(default=0.2, ge=0.0, le=10.0)
    authorization_identity_mode: str = Field(
        default="local",
        pattern=r"^(local|oidc)$",
        description="local | oidc",
    )
    oidc_issuer: str = Field(default="", max_length=500)
    oidc_audience: str = Field(default="", max_length=300)
    oidc_jwks_url: str = Field(default="", max_length=1000)
    oidc_algorithms: list[str] = Field(default_factory=lambda: ["RS256"])
    oidc_leeway_sec: int = Field(default=30, ge=0, le=300)
    oidc_jwks_cache_ttl_sec: int = Field(default=300, ge=30, le=3600)
    oidc_jwks_timeout_sec: int = Field(default=5, ge=1, le=30)


class NodeRuntimePolicyConfig(BaseModel):
    """单节点生命周期策略，可用 ``workflow.node`` 或 node id 作为 key。"""

    timeout_sec: float = Field(default=60, ge=0.01, le=3600)
    max_attempts: int = Field(default=1, ge=1, le=10)
    retryable_errors: list[str] = Field(default_factory=list)
    retry_backoff_sec: float = Field(default=0.0, ge=0.0, le=60.0)
    idempotent: bool = True
    cancellable: bool = True
    permission_ceiling: str | None = None
    requires_hard_timeout: bool = False
    requires_hard_cancel: bool = False
    execution_environment: str | None = None
    heartbeat_interval_sec: float = Field(default=5.0, ge=0.0, le=60.0)


class ContextConfig(BaseModel):
    """会话上下文管理 —— 控制多轮对话的窗口、压缩与预算。"""

    max_context_tokens: int = Field(default=12000, ge=2000, description="单次拼进 prompt 的会话上下文 token 上限")
    compress_threshold: float = Field(default=0.7, ge=0.1, le=0.95, description="达到窗口多少比例时触发旧轮压缩")
    recent_message_rounds: int = Field(default=4, ge=1, le=20, description="保留原文的最近消息轮数")
    max_turns: int = Field(default=20, ge=1, le=100, description="单会话最多轮数，防无限对话烧钱")
    run_timeout_sec: int = Field(default=300, ge=5, le=3600)
    max_run_tokens: int = Field(default=100000, ge=1000)
    daily_token_budget: int = Field(default=0, ge=0, description="0 表示不限制每日 Token")
    max_tool_result_chars: int = Field(default=8000, ge=500, description="单次工具结果回填上下文的最大字符数")
    max_holdings_rows: int = Field(default=40, ge=1, description="持仓上下文最多注入的行数")
    node_timeout_sec: int = Field(default=60, ge=1, le=600, description="单个 runtime 节点默认超时")
    node_max_attempts: int = Field(default=1, ge=1, le=5, description="节点默认最大执行次数")
    node_policies: dict[str, NodeRuntimePolicyConfig] = Field(default_factory=dict,
                                                               description="按节点覆盖生命周期策略")
    execution_environment: str = Field(default="local",
                                        description="local | isolated-process")
    async_execution_environment: str = Field(default="local", pattern=r"^(local|durable-queue)$",
                                              description="local | durable-queue")
    async_nodes: list[str] = Field(default_factory=list,
                                   description="以 workflow.node 标识的异步节点；durable-queue 仅投递这些节点")
    execution_sandbox: str = Field(default="policy",
                                   description="policy | native")
    execution_network: str = Field(default="inherit",
                                    description="inherit | allow | deny")
    execution_memory_mb: int | None = Field(default=1024, ge=64, le=16384,
                                             description="shell/Python 子进程内存上限；null 表示不限制")
    execution_cpu_sec: int | None = Field(default=300, ge=1, le=3600,
                                           description="shell/Python 子进程 CPU 时间上限；null 表示不限制")


class ExtensionsConfig(BaseModel):
    """工具调用 / MCP / Skill。

    安全默认值：``max_permission="network"``（只读 + 联网行情），
    ``write`` 与 ``trade`` 永不在内联白名单内 —— trade 由工具内核硬拒绝。
    """

    enabled: bool = Field(default=True, description="总开关；关掉则 Agent 退化为纯 prompt 推理")
    enabled_mcp: list[str] = Field(default_factory=list, description="允许启用的 MCP server id")
    enabled_skills: list[str] = Field(default_factory=list, description="允许启用的 Skill id")
    max_permission: str = Field(default="network", description="read | network（write/trade 恒被拒绝）")
    approval_timeout_sec: float = Field(default=900.0, ge=1.0, le=86400.0,
                                        description="工具审批请求有效期（秒）")
    deny_trade: bool = Field(default=True, description="是否永久拒绝 trade 权限")
    max_tool_steps: int = Field(default=4, ge=1, le=8, description="单个 Agent 最多几轮工具调用")
    tool_timeout_sec: int = Field(default=20, ge=1, le=120)
    result_max_chars: int = Field(default=8000, ge=500, description="工具结果回填上下文的截断长度")
    prompt_fallback: bool = Field(default=True, description="端点不支持 tools 参数时回退到 prompt ReAct")
    allowlist: list[str] = Field(default_factory=list, description="非空时严格只放行这些工具 id")


class RuntimeConfig(BaseModel):
    """Cross-cutting runtime migration / compatibility gates."""

    allow_legacy_worker_resume: bool = Field(
        default=True,
        description=(
            "Allow drain-only control.resume_async_run for execution tasks with no LASP mapping. "
            "Default True for compatibility (each use is logged). Set False after "
            "`python -m lumavest.app_server.legacy_drain` census clears to fail closed."
        ),
    )


class Config(BaseModel):
    llm: LLMConfig = Field(default_factory=LLMConfig)
    debate: DebateConfig = Field(default_factory=DebateConfig)
    portfolio: PortfolioConfig = Field(default_factory=PortfolioConfig)
    market: MarketConfig = Field(default_factory=MarketConfig)
    risk: RiskConfig = Field(default_factory=RiskConfig)
    storage: StorageConfig = Field(default_factory=StorageConfig)
    trace: TraceConfig = Field(default_factory=TraceConfig)
    observability: ObservabilityConfig = Field(default_factory=ObservabilityConfig)
    worker: WorkerConfig = Field(default_factory=WorkerConfig)
    app_server: AppServerConfig = Field(default_factory=AppServerConfig)
    context: ContextConfig = Field(default_factory=ContextConfig)
    extensions: ExtensionsConfig = Field(default_factory=ExtensionsConfig)
    runtime: RuntimeConfig = Field(default_factory=RuntimeConfig)
    output_language: str = "zh-CN"
    telemetry: bool = Field(default=False, description="默认关闭任何遥测")


def validate_runtime_config(cfg: Config) -> Config:
    """Fail fast on enabled OTLP configuration before accepting runs."""
    if cfg.app_server.authorization_mode == "enforce":
        if not cfg.app_server.authorization_principals:
            raise ValueError(
                "authorization_mode=enforce requires explicit authorization_principals"
            )
        if cfg.app_server.authorization_identity_mode == "oidc":
            if not (
                cfg.app_server.oidc_issuer
                and cfg.app_server.oidc_audience
                and cfg.app_server.oidc_jwks_url
            ):
                raise ValueError(
                    "OIDC authorization mode requires issuer, audience and jwks_url"
                )
    if cfg.app_server.authorization_audit_retention_days > 0:
        archive_backend = cfg.app_server.authorization_audit_archive_backend
        archive_path = str(cfg.app_server.authorization_audit_archive_path or "").strip()
        archive_endpoint = str(cfg.app_server.authorization_audit_archive_endpoint or "").strip()
        if archive_backend == "local_jsonl" and not archive_path:
            raise ValueError(
                "local authorization audit retention requires authorization_audit_archive_path"
            )
        if archive_backend == "http_worm":
            if not archive_endpoint:
                raise ValueError(
                    "http_worm authorization audit retention requires authorization_audit_archive_endpoint"
                )
            parsed_archive_endpoint = urlparse(archive_endpoint)
            if parsed_archive_endpoint.scheme not in {"http", "https"} or not parsed_archive_endpoint.netloc:
                raise ValueError("authorization_audit_archive_endpoint must be an http(s) URL")
    if not cfg.telemetry:
        return cfg
    trace_endpoint = str(cfg.trace.endpoint or "").strip()
    if trace_endpoint:
        parsed = urlparse(trace_endpoint)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("trace.endpoint must be an http(s) URL")
    metrics_endpoint = str(cfg.trace.metrics_endpoint or "").strip()
    if metrics_endpoint:
        metrics_parsed = urlparse(metrics_endpoint)
        if metrics_parsed.scheme not in {"http", "https"} or not metrics_parsed.netloc:
            raise ValueError("trace.metrics_endpoint must be an http(s) URL")
    observability = cfg.observability
    for name in ("remote_write_endpoint", "alertmanager_endpoint"):
        external_endpoint = str(getattr(observability, name) or "").strip()
        if external_endpoint:
            parsed_endpoint = urlparse(external_endpoint)
            if parsed_endpoint.scheme not in {"http", "https"} or not parsed_endpoint.netloc:
                raise ValueError(f"observability.{name} must be an http(s) URL")
    if not trace_endpoint and not metrics_endpoint and not any(
        str(getattr(observability, name) or "").strip()
        for name in ("remote_write_endpoint", "alertmanager_endpoint")
    ):
        raise ValueError(
            "telemetry=true requires a trace, metrics, remote-write or Alertmanager endpoint"
        )
    return cfg


# ---------------------------------------------------------------------------
# 加载
# ---------------------------------------------------------------------------
def _load_toml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        with path.open("rb") as f:
            return tomllib.load(f)
    except Exception as e:  # noqa: BLE001 - 配置损坏不应 crash，回退默认值即可
        raise RuntimeError(f"配置文件解析失败：{path}\n{e}") from e


def _apply_env(data: dict[str, Any]) -> dict[str, Any]:
    """环境变量覆盖，支持 ``LUMAVEST_LLM__API_KEY`` 这种双下划线嵌套语法。"""
    for key, value in os.environ.items():
        if not key.startswith(_ENV_PREFIX):
            continue
        parts = key[len(_ENV_PREFIX):].lower().split("__")
        node = data
        for p in parts[:-1]:
            node = node.setdefault(p, {})
        node[parts[-1]] = value
    return data


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


@lru_cache(maxsize=1)
def _load_cached() -> Config:
    """真正读盘并构造 ``Config`` —— 只该通过 ``load()`` 访问。"""
    merged: dict[str, Any] = {}
    merged = _deep_merge(merged, _load_toml(paths.config_path()))
    merged = _deep_merge(merged, _load_toml(paths.credentials_path()))
    merged = _apply_env(merged)
    _normalize_empty_optional_values(merged)
    # 凭据文件将 provider key 存在独立表中，合并回运行时配置。
    llm_data = merged.get("llm")
    keys = llm_data.pop("provider_keys", {}) if isinstance(llm_data, dict) else {}
    if isinstance(keys, dict):
        for provider in merged.get("llm", {}).get("providers", []):
            key = keys.get(provider.get("id"), {}).get("api_key") if isinstance(keys.get(provider.get("id")), dict) else None
            if key:
                provider["api_key"] = key
    return Config(**merged)


def _normalize_empty_optional_values(data: dict[str, Any]) -> None:
    """兼容旧版本把可选数字写成空字符串的配置文件。"""
    numeric_optional_keys = {"timeout_sec", "price_per_1m_in", "price_per_1m_out"}

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            for key, child in list(value.items()):
                if key in numeric_optional_keys and child == "":
                    value[key] = None
                else:
                    walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)

    walk(data)


def load(reload: bool = False) -> Config:
    """加载配置。``reload=True`` 保证重新读盘。

    ⚠️ 失效缓存必须发生在**被缓存函数之外**：
    ``lru_cache`` 命中时压根不会执行函数体，所以把 ``cache_clear()`` 写在体内
    只能生效一次 —— 之后每次 ``load(reload=True)`` 都是命中缓存、
    静默返回**旧配置**。这会让「刚绑的行情源不出现」甚至
    「用旧快照覆盖刚写好的 providers」这类问题变得极难排查。
    """
    if reload:
        _load_cached.cache_clear()
    return _load_cached()


def save_config(cfg: Config, *, credentials: bool = False) -> Path:
    """写回配置。

    credentials=True 时把 api_key / token 写入独立的高权限文件，
    普通 config.toml 里永远不会出现密钥。
    """
    target = paths.credentials_path() if credentials else paths.config_path()
    lines = []

    if credentials:
        lines.append("# LumaVest 凭据文件 — 权限 0600，切勿提交到 git\n")
        lines.append(f'[llm]\napi_key = {_fmt(_s(cfg.llm.api_key))}\n')
        for p in cfg.llm.providers:
            if _s(p.api_key):
                lines.append(f'\n[llm.provider_keys.{p.id}]\napi_key = {_fmt(_s(p.api_key))}\n')
        lines.append(f'\n[portfolio]\ntoken = {_fmt(_s(cfg.portfolio.token))}\n')
        lines.append(f'\n[worker]\napi_token = {_fmt(_s(cfg.worker.api_token))}\n')
    else:
        data = cfg.model_dump(mode="json")
        # 抹掉所有密钥后再写
        data["llm"]["api_key"] = None
        for provider in data["llm"].get("providers", []):
            provider["api_key"] = None
        data["portfolio"]["token"] = None
        data["worker"]["api_token"] = None
        lines.append("# LumaVest 主配置 — 不含任何密钥\n")
        lines.append(_dump(data))

    paths.write_text(target, "".join(lines))
    # 写盘即失效缓存：否则长驻进程（本地 server）在保存后仍读到旧配置，
    # 表现为「刚绑的行情源不出现 / 刚改的开关没反应」。
    # 当前调用方都习惯先 load(reload=True)，但正确性不该依赖这个巧合。
    _load_cached.cache_clear()
    return target


def _s(v: SecretStr | str | None) -> str:
    return v.get_secret_value() if hasattr(v, "get_secret_value") else str(v or "")


def _dump(data: dict[str, Any], prefix: str = "", *, emit_header: bool = True) -> str:
    """极简 TOML 序列化（避免引入 toml-w 依赖）。

    支持标量、嵌套表，以及**数组表**（``list[dict]`` → ``[[a.b]]``）。
    数组表是必须支持的 —— ``llm.providers`` 和 ``market.providers`` 都是这个形状，
    早期版本会把它们写成 Python repr 字符串，回读时直接解析失败。
    """
    out: list[str] = []
    scalars: list[tuple[str, Any]] = []
    tables: list[tuple[str, dict[str, Any]]] = []
    aots: list[tuple[str, list[dict[str, Any]]]] = []

    for k, v in data.items():
        if v is None:
            continue
        if isinstance(v, dict):
            tables.append((k, v))
        elif isinstance(v, list) and v and all(isinstance(x, dict) for x in v):
            aots.append((k, [x for x in v if isinstance(x, dict)]))
        else:
            scalars.append((k, v))

    # 只有确实要写标量（或没有任何子结构）时才开表头，避免写出空的 [a.b] 块
    if emit_header and prefix and (scalars or (not tables and not aots)):
        out.append(f"\n[{prefix}]\n")

    for k, v in scalars:
        out.append(f"{k} = {_fmt(v)}\n")
    for k, v in tables:
        out.append(_dump(v, f"{prefix}.{k}" if prefix else k))
    for k, items in aots:
        sub = f"{prefix}.{k}" if prefix else k
        for item in items:
            out.append(f"\n[[{sub}]]\n")
            # 元素自身的标量直接写在 [[sub]] 之下，无需再开表头；
            # 但它内部的嵌套表仍需带上完整前缀，否则会写成 [quote_map] 这种错位表。
            out.append(_dump(item, sub, emit_header=False))
    return "".join(out)


def _fmt(v: Any) -> str:
    if v is None:
        return '""'
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, list):
        return "[" + ", ".join(_fmt(x) for x in v) + "]"
    return '"' + str(v).replace("\\", "\\\\").replace('"', '\\"') + '"'


def redacted(cfg: Config | None = None) -> dict[str, Any]:
    """返回可安全打印/日志的配置（密钥打码）。"""
    cfg = cfg or load()
    data = cfg.model_dump(mode="json")
    data["llm"]["api_key"] = "***" if cfg.llm.api_key else None
    for provider in data["llm"].get("providers", []):
        provider["api_key"] = "***" if provider.get("api_key") else None
    data["portfolio"]["token"] = "***" if cfg.portfolio.token else None
    data["worker"]["api_token"] = "***" if cfg.worker.api_token else None
    return data
