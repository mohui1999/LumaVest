"""数据源适配器抽象层。

为什么要抽象
------------
LumaVest 是开源项目，**不能、也不会**内置任何私有端点或凭据。
所有个人数据源都通过实现 ``PortfolioAdapter`` 接入，地址与令牌来自本机配置。

内置适配器
----------
``rest-openapi``     自托管组合后端（REST / JSON，可选兜底）
``mock``             演示用假数据（不含任何真实持仓，须显式选择）

用户自建来源
------------
**首选方式**是声明式绑定 —— 不需要写代码：
``lumavest portfolio bind`` 把任意 MCP 工具绑成持仓来源
（见 ``lumavest/adapters/providers.py``）。

要写自己的适配器，继承 ``PortfolioAdapter`` 并实现 4 个方法，
然后在 ``lumavest.config`` 里把 ``portfolio.adapter`` 指定为你的类名路径。
"""

from __future__ import annotations

import abc
from datetime import UTC, datetime
from typing import Any


class QuoteAdapter(abc.ABC):
    """行情适配器接口。"""

    #: 数据源名称，写进 traces 便于溯源
    name: str = "abstract"

    @abc.abstractmethod
    def fetch_quotes(self, symbols: list[str]) -> list[dict[str, Any]]:
        """返回标准化 Quote 列表。

        Returns
        -------
        [{"symbol","apiSymbol","price","change","changePct","volume",
          "currency","source","fetchedAt"}, ...]
        """

    @abc.abstractmethod
    def fetch_chart(
        self, symbol: str, range_: str = "3mo", interval: str = "1d"
    ) -> list[dict[str, Any]]:
        """返回 K 线数据。"""


class PortfolioAdapter(abc.ABC):
    """组合数据源适配器接口。"""

    name: str = "abstract"

    @abc.abstractmethod
    def brokers(self, market: str) -> list[dict[str, Any]]: ...

    @abc.abstractmethod
    def holdings(self, market: str) -> list[dict[str, Any]]: ...

    @abc.abstractmethod
    def trades(self, market: str) -> list[dict[str, Any]]: ...

    @abc.abstractmethod
    def dividends(self, market: str, year: str = "all") -> list[dict[str, Any]]: ...

    # ------------------------------------------------------------------
    # 通用工具
    # ------------------------------------------------------------------
    @staticmethod
    def _now() -> str:
        return datetime.now(UTC).isoformat(timespec="seconds")

    @staticmethod
    def _to_symbol(api_symbol: str) -> str:
        """``601288.SS`` → ``601288``，``AAPL`` 保持原样（美股不带后缀）。"""
        stem, _, suffix = api_symbol.rpartition(".")
        return stem if suffix.isalpha() and len(suffix) <= 2 else api_symbol


def normalize_quote(raw: dict[str, Any], *, source: str) -> dict[str, Any]:
    """归一化行情字段。任何数据源都必须先过这一层再入库/展示。"""
    return {
        "symbol": raw["symbol"],
        "apiSymbol": raw.get("apiSymbol", raw["symbol"]),
        "price": float(raw["price"]),
        "change": float(raw.get("change") or 0),
        "changePct": float(raw.get("changePct") or 0),
        "volume": float(raw["volume"]) if raw.get("volume") is not None else None,
        "currency": raw.get("currency", "USD"),
        "source": source,
        "fetchedAt": raw.get("fetchedAt") or datetime.now(UTC).isoformat(timespec="seconds"),
    }
