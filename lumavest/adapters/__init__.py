"""数据源适配器：把「用户自己的组合来源」和「公开行情接口」统一成内部格式。

分三层
------
``providers``  用户自建来源（声明式绑定 MCP / Skill 工具）—— 行情与组合各一套
``market``     公开行情源（yahoo / tencent / sina / eastmoney）+ 来源链故障转移
``portfolio``  组合数据来源链（用户源优先、内置兜底）+ 取数
``ingest``     唯一的入库入口 —— 任何来源的数据都从这里写进本地库

所有适配器都不得内置任何私有域名、账户或 Token ——
凭据只允许来自环境变量或 ``~/.config/lumavest/credentials.toml``。
"""

from lumavest.adapters.base import PortfolioAdapter, QuoteAdapter, normalize_quote
from lumavest.adapters.ingest import IngestResult, import_bundle, import_rows
from lumavest.adapters.market import fetch_chart, fetch_quotes
from lumavest.adapters.portfolio import (
    RestPortfolioAdapter,
    get_adapter,
    portfolio_status,
    probe_source,
    resolve_portfolio_sources,
    sync_all,
)
from lumavest.adapters.providers import (
    PortfolioBinding,
    PortfolioProviderAdapter,
    QuoteBinding,
    portfolio_binding_from_dict,
    sorted_portfolio_bindings,
)

__all__ = [
    "IngestResult",
    "PortfolioAdapter",
    "PortfolioBinding",
    "PortfolioProviderAdapter",
    "QuoteAdapter",
    "QuoteBinding",
    "RestPortfolioAdapter",
    "fetch_chart",
    "fetch_quotes",
    "get_adapter",
    "import_bundle",
    "import_rows",
    "normalize_quote",
    "portfolio_binding_from_dict",
    "portfolio_status",
    "probe_source",
    "resolve_portfolio_sources",
    "sorted_portfolio_bindings",
    "sync_all",
]
