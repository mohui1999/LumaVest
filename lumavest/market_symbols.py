"""用户可读的市场标的别名到行情工具代码的转换。"""

from __future__ import annotations

import re
from typing import Iterable


# Yahoo/Tencent/Sina 的适配器都能处理这些带交易所后缀的指数代码。
_INDEX_ALIASES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("000001.SS", ("上证指数", "上证", "沪指")),
    ("399001.SZ", ("深证成指", "深成指", "深证指数")),
    ("399006.SZ", ("创业板指", "创业板指数", "创业板")),
)
INDEX_SYMBOLS = frozenset(code for code, _aliases in _INDEX_ALIASES)
_BROAD_INDEX_PHRASES = (
    "大盘指数", "a股大盘", "a股指数", "沪深主要指数",
    "a股行情", "a股实时行情", "今天a股", "今日a股", "看看a股", "查看a股",
    "沪深行情", "沪深指数", "a股大盘行情",
)
# 常见中文公司名 → 行情代码（验收与桌面空态芯片会直接用到）。
_STOCK_ALIASES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("NVDA", ("英伟达", "nvidia")),
    ("AAPL", ("苹果公司", "苹果股票", "苹果")),
    ("TSLA", ("特斯拉", "tesla")),
    ("MSFT", ("微软", "microsoft")),
    ("GOOGL", ("谷歌", "google")),
    ("AMZN", ("亚马逊", "amazon")),
    ("META", ("脸书", "meta")),
    ("BABA", ("阿里巴巴", "阿里")),
    ("0700.HK", ("腾讯控股", "腾讯")),
)
_SYMBOL_RE = re.compile(
    r"\b(?:\d{4,5}\.(?:HK|SS|SZ|SH)|[A-Z]{1,6}\.[A-Z]{1,3}|\d{6}|[A-Z]{1,6})\b",
    flags=re.IGNORECASE,
)
_EXCHANGE_CODES = {"HK", "SS", "SZ", "SH"}


def extract_market_symbols(query: str = "", symbols: Iterable[str] | None = None) -> list[str]:
    """合并显式代码、常见代码写法和中文指数别名。"""
    text = query or ""
    compact_text = re.sub(r"\s+", "", text).lower()
    result: list[str] = []

    for item in symbols or ():
        value = str(item).strip().upper()
        if value and value not in result:
            result.append(value)

    for item in re.findall(r"@([A-Za-z0-9._]{1,12})", text):
        value = item.upper()
        if value not in result:
            result.append(value)
    for item in _SYMBOL_RE.findall(text):
        value = item.upper()
        # “A股”中的 A 是市场简称，不是可查询的股票代码。
        if value in _EXCHANGE_CODES:
            continue
        if value == "A" and re.search(r"A\s*股", text, flags=re.IGNORECASE):
            continue
        if value not in result:
            result.append(value)

    if any(phrase in compact_text for phrase in _BROAD_INDEX_PHRASES):
        for value, _aliases in _INDEX_ALIASES:
            if value not in result:
                result.append(value)
    else:
        for value, aliases in _INDEX_ALIASES:
            if any(alias in text for alias in aliases) and value not in result:
                result.append(value)

    for value, aliases in _STOCK_ALIASES:
        if any(alias.lower() in compact_text or alias in text for alias in aliases):
            code = value.upper()
            if code not in result:
                result.append(code)

    return result[:20]


def is_broad_market_query(query: str = "", symbols: Iterable[str] | None = None) -> bool:
    """True when the ask is about major indexes rather than a single stock."""
    text = query or ""
    compact = re.sub(r"\s+", "", text).lower()
    if any(phrase in compact for phrase in _BROAD_INDEX_PHRASES):
        return True
    resolved = [str(item).strip().upper() for item in (symbols or ()) if str(item).strip()]
    if not resolved:
        resolved = extract_market_symbols(text)
    return bool(resolved) and all(item in INDEX_SYMBOLS for item in resolved)


__all__ = ["INDEX_SYMBOLS", "extract_market_symbols", "is_broad_market_query"]
