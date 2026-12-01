"""远程 MCP（http / sse）契约与客户端解析测试。"""

from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from lumavest.extensions.mcp.client import MCPError, MCPSession, _json_from_sse, _parse_sse_blocks
from lumavest.extensions.mcp.manager import resolve_manifest
from lumavest.extensions.mcp.manifest import (
    CAPABILITIES,
    MCPManifest,
    MCPManifestError,
    save_mcp_credentials,
)


class MCPRemoteManifestTests(unittest.TestCase):
    def test_http_and_sse_transports_are_accepted(self):
        http = MCPManifest.from_dict({
            "id": "broker.holdings",
            "name": "持仓桥",
            "transport": "http",
            "url": "https://example.invalid/mcp",
            "capabilities": ["portfolio"],
        })
        self.assertEqual(http.transport, "http")
        self.assertTrue(http.is_remote)
        self.assertIn("network", http.permissions)
        self.assertEqual(http.capabilities, ("portfolio",))

        sse = MCPManifest.from_dict({
            "id": "market.feed",
            "name": "行情",
            "transport": "sse",
            "url": "https://example.invalid/sse",
            "capabilities": ["market", "quant"],
        })
        self.assertEqual(sse.transport, "sse")
        self.assertEqual(sse.capabilities, ("market", "quant"))

    def test_streamable_http_alias(self):
        m = MCPManifest.from_dict({
            "id": "alias",
            "name": "Alias",
            "transport": "streamable-http",
            "url": "https://example.invalid/mcp",
        })
        self.assertEqual(m.transport, "http")

    def test_unknown_capability_rejected(self):
        with self.assertRaises(MCPManifestError):
            MCPManifest.from_dict({
                "id": "bad",
                "name": "Bad",
                "transport": "http",
                "url": "https://example.invalid/mcp",
                "capabilities": ["trading-bot"],
            })

    def test_resolve_plain_remote_url(self):
        m = resolve_manifest("https://mcp.example.invalid/v1")
        self.assertTrue(m.is_remote)
        self.assertEqual(m.transport, "http")
        self.assertTrue(m.id.startswith("remote."))
        self.assertEqual(m.url, "https://mcp.example.invalid/v1")

    def test_capability_catalog_covers_product_types(self):
        for needed in ("portfolio", "market", "research", "quant"):
            self.assertIn(needed, CAPABILITIES)


class MCPSseParseTests(unittest.TestCase):
    def test_parse_sse_blocks(self):
        text = (
            "event: endpoint\n"
            "data: /messages\n"
            "\n"
            "event: message\n"
            "data: {\"jsonrpc\":\"2.0\",\"id\":1,\"result\":{\"ok\":true}}\n"
            "\n"
        )
        blocks = _parse_sse_blocks(text)
        self.assertEqual(blocks[0]["event"], "endpoint")
        self.assertEqual(blocks[0]["data"], "/messages")
        result = _json_from_sse(text)
        self.assertEqual(result, {"ok": True})


class MCPHttpClientTests(unittest.TestCase):
    def test_http_initialize_and_list_tools(self):
        manifest = MCPManifest.from_dict({
            "id": "demo.remote",
            "name": "Demo",
            "transport": "http",
            "url": "https://example.invalid/mcp",
            "capabilities": ["research"],
        })

        responses = []

        def fake_post(url, content=None, headers=None, timeout=None):
            payload = __import__("json").loads(content)
            method = payload.get("method")
            resp = MagicMock()
            resp.status_code = 200
            resp.headers = {"content-type": "application/json"}
            if method == "initialize":
                resp.json.return_value = {
                    "jsonrpc": "2.0", "id": payload["id"],
                    "result": {"protocolVersion": "2025-03-26", "serverInfo": {"name": "demo"}},
                }
                resp.text = __import__("json").dumps(resp.json.return_value)
            elif method == "notifications/initialized":
                resp.status_code = 202
                resp.text = ""
                resp.json.side_effect = ValueError("empty")
            elif method == "tools/list":
                resp.json.return_value = {
                    "jsonrpc": "2.0", "id": payload["id"],
                    "result": {"tools": [{"name": "ping", "description": "pong", "inputSchema": {}}]},
                }
                resp.text = __import__("json").dumps(resp.json.return_value)
            else:
                raise AssertionError(f"unexpected method {method}")
            responses.append(method)
            return resp

        client = MagicMock()
        client.post.side_effect = fake_post
        client.close = MagicMock()

        with patch("lumavest.extensions.mcp.client.httpx.Client", return_value=client):
            session = MCPSession(manifest, network_mode="inherit")
            session.start(timeout=5)
            self.assertTrue(session.alive)
            self.assertEqual(len(session.tools), 1)
            self.assertEqual(session.tools[0]["name"], "ping")
            specs = manifest.to_specs(session.tools)
            self.assertEqual(specs[0].id, "mcp:demo.remote.ping")
            session.close()
            self.assertFalse(session.alive)

    def test_http_error_is_mcp_error(self):
        manifest = MCPManifest.from_dict({
            "id": "demo.fail",
            "name": "Fail",
            "transport": "http",
            "url": "https://example.invalid/mcp",
        })
        resp = MagicMock()
        resp.status_code = 401
        resp.headers = {"content-type": "application/json"}
        resp.text = "unauthorized Bearer sk-secret"
        resp.json.return_value = {"error": "no"}

        client = MagicMock()
        client.post.return_value = resp
        client.close = MagicMock()

        with patch("lumavest.extensions.mcp.client.httpx.Client", return_value=client):
            session = MCPSession(manifest)
            with self.assertRaises(MCPError) as raised:
                session.start(timeout=5)
            self.assertEqual(raised.exception.code, "http_error")
            self.assertNotIn("sk-secret", raised.exception.message)
            self.assertIn("[REDACTED]", raised.exception.message)


class MCPCredentialMergeTests(unittest.TestCase):
    def test_save_mcp_credentials_writes_headers(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch as _patch

        with tempfile.TemporaryDirectory() as tmp:
            cred = Path(tmp) / "credentials.toml"
            cred.write_text('# keep\n[llm]\napi_key = "keep-me"\n', encoding="utf-8")
            with _patch("lumavest.extensions.mcp.manifest.paths.credentials_path", return_value=cred):
                with _patch("lumavest.extensions.mcp.manifest.paths.write_text", side_effect=lambda p, t: Path(p).write_text(t, encoding="utf-8")):
                    with _patch("lumavest.extensions.mcp.manifest.paths.read_text", side_effect=lambda p: Path(p).read_text(encoding="utf-8")):
                        save_mcp_credentials("demo.remote", token="abc123")
            text = cred.read_text(encoding="utf-8")
            self.assertIn('api_key = "keep-me"', text)
            self.assertIn('[extensions.mcp."demo.remote".headers]', text)
            self.assertIn("Bearer abc123", text)


if __name__ == "__main__":
    unittest.main()
