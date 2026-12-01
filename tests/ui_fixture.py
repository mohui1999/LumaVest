"""Serve the real local app with synthetic model and market responses."""

from __future__ import annotations

import argparse
import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx
import uvicorn
from fastapi import FastAPI
from smoke_environment import isolated_lumavest

from lumavest import config, paths
from lumavest.adapters import market
from lumavest.llm import LLMGateway

PROJECT_ROOT = Path(__file__).resolve().parents[1]
TEST_SYMBOL = "AAPL"
QUOTE_PRICE = 120.5
CHART_CLOSES = [117.0, 118.0, QUOTE_PRICE]


def _model_response(request: httpx.Request) -> httpx.Response:
    if request.method != "POST" or request.url.path != "/v1/chat/completions":
        raise AssertionError(f"Unexpected model request: {request.method} {request.url.path}")
    decision = {
        "capability": "query",
        "symbols": [TEST_SYMBOL],
        "reason": "Read stock data",
        "confidence": 100,
    }
    return httpx.Response(200, json={
        "choices": [{"message": {"role": "assistant", "content": json.dumps(decision)}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 12, "total_tokens": 22},
    })


def _market_response(request: httpx.Request) -> httpx.Response:
    if request.url.path == f"/v8/finance/chart/{TEST_SYMBOL}":
        bars = {
            "timestamp": [1736173800, 1736260200, 1736346600],
            "indicators": {"quote": [{
                "open": [115, 116, 119], "high": [118, 119, 121],
                "low": [114, 115, 118], "close": CHART_CLOSES, "volume": [100, 200, 300],
            }]},
        }
        return httpx.Response(200, json={"chart": {"result": [bars]}})
    if request.url.path == "/v7/finance/quote":
        quote = {
            "symbol": TEST_SYMBOL,
            "regularMarketPrice": QUOTE_PRICE,
            "regularMarketChange": 2.5,
            "regularMarketChangePercent": 2.12,
            "currency": "USD",
        }
        symbols = request.url.params.get("symbols", "").split(",")
        return httpx.Response(200, json={
            "quoteResponse": {"result": [quote] if TEST_SYMBOL in symbols else []},
        })
    raise AssertionError(f"Unexpected market request: {request.method} {request.url.path}")


def _model_client(_gateway: LLMGateway) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(_model_response))


def _market_client(timeout: int = 6) -> httpx.Client:
    return httpx.Client(timeout=timeout, transport=httpx.MockTransport(_market_response))


@contextmanager
def smoke_app(root: Path, *, frontend: Path | None = None) -> Iterator[FastAPI]:
    from lumavest import agent_api
    from lumavest.server import app, create_app

    with (
        isolated_lumavest(root),
        patch.object(LLMGateway, "_client", _model_client),
        patch.object(market, "_client", _market_client),
        patch.object(agent_api, "_LASP_PROTOCOL_SERVER", None),
        patch.object(agent_api, "_LASP_PROTOCOL_RECOVERY_DONE", False),
    ):
        paths.config_path().write_text(
            '[llm]\nbase_url = "http://127.0.0.1:1/v1"\n'
            'model_fast = "smoke-model"\nmodel_deep = "smoke-model"\n'
            'embedding_enabled = false\n[market]\nsources = ["yahoo"]\n',
            encoding="utf-8",
        )
        config.load(reload=True)
        yield create_app(frontend) if frontend is not None else app


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8766)
    args = parser.parse_args()
    frontend = PROJECT_ROOT / "web" / "dist"
    if not (frontend / "index.html").is_file():
        parser.error("Build the frontend first with npm --prefix web run build.")
    with TemporaryDirectory(prefix="lumavest-ui-") as root, smoke_app(Path(root), frontend=frontend) as app:
        uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
