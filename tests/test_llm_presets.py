"""LLM preset and live model-catalog endpoint regression tests."""
import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from lumavest.server import app
from lumavest.db import store


class _Response:
    status_code = 200

    def json(self):
        return {"data": [{"id": "z-model"}, {"id": "a-model"}, {"id": "z-model"}]}


class _AsyncClient:
    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def get(self, url, headers=None):
        self.url = url
        self.headers = headers
        return _Response()


class LlmPresetTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_patch = patch('lumavest.paths.db_path', return_value=Path(self.tmp.name) / 'test.db')
        self.db_patch.start()
        store.init_db()

    def tearDown(self):
        self.db_patch.stop()
        self.tmp.cleanup()

    def test_presets_are_cc_switch_style_and_keyless(self):
        data = TestClient(app).get("/api/llm/presets").json()
        presets = {item["id"]: item for item in data["presets"]}
        self.assertIn("bailian", presets)
        self.assertIn("kimi", presets)
        self.assertEqual(presets["openai"]["modelFast"], "gpt-6.2-sol")
        self.assertEqual(presets["openai"]["modelDeep"], "gpt-6.2-astra")
        self.assertEqual(presets["kimi"]["modelFast"], "kimi-k3")
        self.assertEqual(presets["kimi"]["modelDeep"], "kimi-k3.1-pro")
        self.assertEqual(presets["deepseek"]["baseUrl"], "https://api.deepseek.com")
        self.assertEqual(presets["deepseek"]["modelFast"], "deepseek-flash")
        self.assertEqual(presets["deepseek"]["modelDeep"], "deepseek-flash")
        self.assertEqual(presets["bailian"]["modelFast"], "qwen3.8-flash")
        self.assertEqual(presets["bailian"]["modelDeep"], "qwen4-max")
        self.assertEqual(presets["zhipu"]["modelFast"], "glm-5.2")
        self.assertEqual(presets["zhipu"]["modelDeep"], "glm-5.3")
        self.assertIn("priceIn", presets["openai"])
        self.assertTrue(all("apiKey" not in item and "api_key" not in item for item in data["presets"]))

    def test_models_endpoint_deduplicates_and_sorts_without_persisting_key(self):
        with patch("httpx.AsyncClient", _AsyncClient):
            response = TestClient(app).post("/api/llm/models", json={
                "baseUrl": "https://example.test/v1",
                "apiKey": "test-secret",
            })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["models"], ["a-model", "z-model"])

    def test_models_endpoint_requires_endpoint_and_key(self):
        response = TestClient(app).post("/api/llm/models", json={"baseUrl": "https://example.test/v1"})
        self.assertFalse(response.json()["ok"])

    def test_models_endpoint_allows_local_without_key(self):
        with patch("httpx.AsyncClient", _AsyncClient):
            response = TestClient(app).post("/api/llm/models", json={
                "baseUrl": "http://127.0.0.1:11434/v1",
            })
        self.assertTrue(response.json()["ok"])
        self.assertEqual(response.json()["models"], ["a-model", "z-model"])

    def test_openai_reasoning_payload_omits_temperature(self):
        from lumavest.llm import LLMGateway, _token_limit_fields, _omit_temperature
        self.assertTrue(_omit_temperature("gpt-6.2-sol"))
        self.assertEqual(_token_limit_fields("gpt-6.2-astra", 128), {"max_completion_tokens": 128})
        self.assertEqual(_token_limit_fields("deepseek-flash", 128), {"max_tokens": 128})
        gw = LLMGateway()
        payload = gw._chat_payload(
            model="gpt-6.2-sol",
            messages=[{"role": "user", "content": "hi"}],
            deep=False,
            max_tokens=32,
        )
        self.assertNotIn("temperature", payload)
        self.assertEqual(payload["max_completion_tokens"], 32)
        self.assertNotIn("max_tokens", payload)

    def test_responses_tool_roundtrip_helpers(self):
        from lumavest.llm import (
            _chat_tools_to_responses,
            _messages_to_responses_input,
            _responses_to_chat_message,
        )
        tools = _chat_tools_to_responses([{
            "type": "function",
            "function": {
                "name": "builtin_market_quote",
                "description": "quote",
                "parameters": {"type": "object", "properties": {}},
            },
        }])
        self.assertEqual(tools[0]["name"], "builtin_market_quote")
        items = _messages_to_responses_input([
            {"role": "system", "content": "rules"},
            {"role": "user", "content": "AAPL"},
            {"role": "assistant", "content": "", "tool_calls": [{
                "id": "call_1", "type": "function",
                "function": {"name": "builtin_market_quote", "arguments": "{\"symbols\":[\"AAPL\"]}"},
            }]},
            {"role": "tool", "tool_call_id": "call_1", "content": "{\"ok\":true}"},
        ])
        self.assertEqual(items[0]["role"], "developer")
        self.assertEqual(items[2]["type"], "function_call")
        self.assertEqual(items[3]["type"], "function_call_output")
        message = _responses_to_chat_message({
            "output": [
                {"type": "function_call", "call_id": "call_9", "name": "builtin_market_quote",
                 "arguments": "{\"symbols\":[\"MSFT\"]}"},
                {"type": "message", "content": [{"type": "output_text", "text": "done"}]},
            ],
        })
        self.assertEqual(message["content"], "done")
        self.assertEqual(message["tool_calls"][0]["id"], "call_9")

    def test_session_list_and_create_use_local_store(self):
        client = TestClient(app)
        created = client.post('/api/agent/sessions', json={'title': '多任务测试'})
        self.assertEqual(created.status_code, 200)
        session_id = created.json()['sessionId']
        listed = client.get('/api/agent/sessions').json()['sessions']
        self.assertEqual(listed[0]['id'], session_id)
        self.assertEqual(listed[0]['title'], '多任务测试')
        self.assertFalse(listed[0]['running'])

    def test_main_app_startup_initializes_local_schema(self):
        with TestClient(app) as client:
            response = client.get('/api/health')
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn('stats', response.json())

    def test_metrics_endpoint_exposes_lasp_without_credentials(self):
        response = TestClient(app).get('/api/metrics')
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertTrue(payload['ok'])
        self.assertIn('eventBroker', payload['lasp'])
        self.assertNotIn('redis_url', payload)
        self.assertNotIn('redis_url', payload['lasp'])

    def test_prometheus_metrics_endpoint_uses_text_exposition(self):
        response = TestClient(app).get('/api/metrics/prometheus')
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn('text/plain', response.headers.get('content-type', ''))
        self.assertIn('lumavest_app_server_up 1', response.text)

    def test_run_and_memory_scope_are_explicit(self):
        from lumavest.db import agent_store
        first = store.create_session('一号会话')
        second = store.create_session('二号会话')
        run_id = store.create_run('测试运行', session_id=first)
        self.assertEqual(store.query_rows('SELECT session_id FROM agent_runs WHERE run_id=?', (run_id,))[0]['session_id'], first)
        agent_store.remember('只在一号会话使用', 'session:'+first, session_id=first)
        agent_store.remember('全局偏好', 'user')
        self.assertEqual([r['value'] for r in agent_store.recall('会话', first)], ['只在一号会话使用', '全局偏好'])
        self.assertEqual([r['value'] for r in agent_store.recall('会话', second)], ['全局偏好'])

    def test_session_search_rename_and_archive(self):
        client = TestClient(app)
        created = client.post('/api/agent/sessions', json={'title': '芯片研究'}).json()['sessionId']
        other = client.post('/api/agent/sessions', json={'title': '宏观研究'}).json()['sessionId']
        self.assertEqual([r['id'] for r in client.get('/api/agent/sessions?q=芯片').json()['sessions']], [created])
        renamed = client.put(f'/api/agent/sessions/{created}', json={'title': '半导体深度研究'})
        self.assertEqual(renamed.status_code, 200)
        self.assertEqual(client.post(f'/api/agent/sessions/{created}/close').status_code, 200)
        self.assertEqual(store.get_session(created)['status'], 'closed')
        self.assertEqual(store.get_session(other)['status'], 'active')


if __name__ == "__main__":
    unittest.main()
