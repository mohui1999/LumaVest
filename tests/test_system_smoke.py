"""Exercise the local service without a browser or live providers."""

from __future__ import annotations

import json
import socket
from collections.abc import Iterator
from pathlib import Path
from threading import Thread
from time import monotonic, sleep

import httpx
import pytest
import uvicorn
from ui_fixture import CHART_CLOSES, QUOTE_PRICE, smoke_app
from websockets.sync.client import connect

from lumavest.app_server.protocol import Envelope


@pytest.fixture
def smoke_service(tmp_path: Path) -> Iterator[str]:
    with smoke_app(tmp_path) as app, socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning", ws="auto"))
        worker = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        worker.start()
        try:
            deadline = monotonic() + 10
            while not server.started and worker.is_alive() and monotonic() < deadline:
                sleep(0.01)
            assert server.started, "The local ASGI server failed to start"
            yield f"http://127.0.0.1:{listener.getsockname()[1]}"
        finally:
            server.should_exit = True
            worker.join(timeout=10)
            assert not worker.is_alive(), "The smoke server did not shut down"


def test_websocket_query_and_session_replay(smoke_service: str) -> None:
    trend_query = "查看 AAPL 最近一个月的股价走势"
    quote_query = "查看 AAPL 的实时行情"
    with httpx.Client(base_url=smoke_service, timeout=5, trust_env=False) as http:
        health = http.get("/api/health").raise_for_status().json()
        assert health["ok"] and health["llmConfigured"] and health["lasp"]["ok"]
        portfolio = http.get("/api/backend/portfolio/us/data").raise_for_status().json()
        assert portfolio["holdings"] == []

        with connect(smoke_service.replace("http://", "ws://") + "/api/agent/ws", origin=smoke_service,
                     open_timeout=5, close_timeout=2) as ws:
            def receive(deadline: float) -> dict:
                return json.loads(ws.recv(timeout=max(0, deadline - monotonic())))

            def command(name: str, payload: dict, **ids) -> dict:
                message = Envelope.make_command(name, payload, **ids)
                ws.send(json.dumps(message.to_dict()))
                deadline = monotonic() + 5
                while True:
                    reply = receive(deadline)
                    if reply["messageType"] == "ack" and reply["commandId"] == message.command_id:
                        assert not reply.get("error"), reply.get("error")
                        return reply["payload"]

            assert command("initialize", {})["status"] == "ready"
            session_id = command("session.open", {"title": "System smoke"})["session"]["sessionId"]

            def run(query: str) -> dict:
                task = command("task.submit", {"query": query}, session_id=session_id)["task"]
                task_id = task["taskId"]
                command("task.events.subscribe", {"afterSequence": 0},
                        session_id=session_id, task_id=task_id)
                widgets = []
                deadline = monotonic() + 10
                while True:
                    event = receive(deadline)
                    if event.get("taskId") != task_id:
                        continue
                    payload = event["payload"]
                    kind = event.get("eventType")
                    assert kind not in {"run.error", "connection.resync_required"}, event
                    if kind == "widget.emit":
                        widgets.append(payload["widget"])
                    if kind == "run.finalized":
                        assert payload["resultReady"], event
                        break
                assert len(widgets) == 1, widgets
                return widgets[0]

            chart = run(trend_query)
            assert chart["type"] == "TrendChart"
            assert [point["c"] for point in chart["data"]["series"]] == CHART_CLOSES
            quote = run(quote_query)
            assert quote["type"] == "MarketOverview"
            assert quote["data"]["rows"][0]["price"] == QUOTE_PRICE

        replay = http.get(f"/api/agent/sessions/{session_id}/replay").raise_for_status().json()
        assert [turn["query"] for turn in replay["runs"]] == [trend_query, quote_query]
        assert [turn["status"] for turn in replay["runs"]] == ["done", "done"]
        assert [[widget["type"] for widget in turn["widgets"]] for turn in replay["runs"]] == [
            ["TrendChart"], ["MarketOverview"],
        ]


def test_cli_initializes_and_reads_a_quote_against_the_same_fixture(tmp_path: Path) -> None:
    from typer.testing import CliRunner

    from lumavest.cli import app

    with smoke_app(tmp_path):
        runner = CliRunner()
        initialized = runner.invoke(app, ["init"])
        assert initialized.exit_code == 0, initialized.output
        quote = runner.invoke(app, ["quote", "AAPL"])
        assert quote.exit_code == 0, quote.output
        assert "AAPL" in quote.output and str(QUOTE_PRICE) in quote.output
