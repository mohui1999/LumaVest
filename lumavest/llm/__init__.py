"""LLM Gateway — 统一 OpenAI-compatible 接入，支持任意自定义模型 API。

为什么自己实现而不用 LangChain
------------------------------
1. 依赖少：只靠 ``httpx``，Windows / macOS 装同一套 wheels 不会炸
2. 可控：能精确计费、超时、重试
3. 无锁定：用户可随时换任意 OpenAI 兼容端点（DeepSeek / 通义 / GLM / Grok / Ollama / vLLM）

安全
----
``api_key`` 只在运行时从凭据文件或环境变量读取，**永不写日志、永不进 traceback**。
打印配置走 ``config.redacted()``。
"""

from __future__ import annotations

import json
import base64
import mimetypes
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator

import httpx

from lumavest.config import Config, load


class LLMError(RuntimeError):
    """LLM 调用失败（已脱敏，不含 api_key）。"""


@dataclass
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    def total(self) -> int:
        return self.prompt_tokens + self.completion_tokens


# ---------------------------------------------------------------------------
# 各 provider 的端点默认值（可被 base_url 覆盖）
# ---------------------------------------------------------------------------
DEFAULT_BASE_URL: dict[str, str] = {
    "openai": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com/v1",
    "google": "https://generativelanguage.googleapis.com/v1beta/openai",
    "openai-compatible": "",          # 必须自行提供 base_url
    "ollama": "http://127.0.0.1:11434/v1",
}


class LLMGateway:
    """统一网关：一次构造，多处调用，自动累计用量。"""

    def __init__(self, cfg: Config | None = None, *, session_id: str = "", provider_id: str | None = None,
                 model: str | None = None) -> None:
        self.cfg = cfg or load()
        self.total_usage = Usage()
        self.estimated_cost_usd = 0.0
        self.session_id = session_id
        self.selected_provider_id = provider_id
        self.selected_model = model
        self.history = []
        self.max_run_tokens = 100000
        self.on_usage = None
        # 并行 FanOut 时多个线程共享同一网关，累计用量/成本需串行化
        self._usage_lock = threading.Lock()

    def _provider(self, deep: bool = False):
        """按角色选择 provider；无 providerId 时兼容旧的 [llm] 配置。

        若 quick/deep 未指定，自动回落到**第一个**已配置 base_url + api_key 的
        provider，避免「设置里有模型源但对话全空」的静默失败。
        """
        c = self.cfg.llm
        selected = self.selected_provider_id or (c.deep_think_llm if deep else c.quick_think_llm)
        if selected:
            for provider in c.providers:
                if provider.id == selected:
                    return provider
        for provider in c.providers:
            base = str(provider.base_url or "").strip()
            if not base:
                continue
            key = provider.api_key
            has_key = bool(
                key.get_secret_value().strip() if hasattr(key, "get_secret_value") else str(key or "").strip()
            )
            local = any(host in base.lower() for host in ("127.0.0.1", "localhost", "[::1]"))
            if has_key or local:
                return provider
        return None

    def _model_for(self, deep: bool) -> str:
        if self.selected_model:
            return self.selected_model
        p = self._provider(deep)
        return (p.model_deep if deep else p.model_fast) if p else (self.cfg.llm.model_deep if deep else self.cfg.llm.model_fast)

    # ------------------------------------------------------------------
    @property
    def base_url(self) -> str:
        c = self.cfg.llm
        return (c.base_url or DEFAULT_BASE_URL.get(c.provider, "")).rstrip("/")

    def _base_url_for(self, deep: bool) -> str:
        p = self._provider(deep)
        return (p.base_url if p else self.base_url or "").rstrip("/")

    def _secret_value(self, deep: bool = False) -> str:
        p = self._provider(deep)
        key = p.api_key if p else self.cfg.llm.api_key
        if not key:
            return ""
        if hasattr(key, "get_secret_value"):
            return str(key.get_secret_value() or "").strip()
        return str(key).strip()

    def _allows_anonymous(self, deep: bool = False) -> bool:
        """本地 Ollama / 无鉴权兼容端允许不带 Key。"""
        url = (self._base_url_for(deep) or "").lower()
        return any(host in url for host in ("127.0.0.1", "localhost", "[::1]"))

    def _headers(self, deep: bool = False) -> dict[str, str]:
        secret = self._secret_value(deep)
        headers = {"Content-Type": "application/json"}
        if secret:
            headers["Authorization"] = f"Bearer {secret}"
        elif not self._allows_anonymous(deep):
            raise LLMError(
                "未配置 LLM API Key。\n"
                "  lumavest config set-key <KEY> [--base-url https://...]"
            )
        return headers

    def _client(self) -> httpx.Client:
        return httpx.Client(timeout=self.cfg.llm.timeout_sec, follow_redirects=True)

    def _chat_payload(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        deep: bool,
        json_mode: bool = False,
        temperature: float | None = None,
        stream: bool = False,
        tools: list[dict[str, Any]] | None = None,
        max_tokens: int | None = None,
    ) -> dict[str, Any]:
        """组装 Chat Completions 请求体，按模型家族规避不兼容参数。"""
        limit = self.cfg.llm.max_tokens if max_tokens is None else max_tokens
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            **_token_limit_fields(model, limit),
        }
        if stream:
            payload["stream"] = True
        temp = self.cfg.llm.temperature if temperature is None else temperature
        if not _omit_temperature(model):
            payload["temperature"] = temp
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        return payload

    # ------------------------------------------------------------------
    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        model: str | None = None,
        deep: bool = False,
        json_mode: bool = False,
        temperature: float | None = None,
    ) -> str:
        """单轮对话。``deep=True`` 用重量模型，否则用轻量模型（省成本）。"""
        if not self._base_url_for(deep):
            raise LLMError(
                f"provider={self.cfg.llm.provider} 需要显式 base_url。"
                "请在 config.toml 的 [llm] 下设置 base_url。"
            )
        if not messages:
            raise LLMError("messages 不能为空")

        model_name = model or self._model_for(deep)
        payload = self._chat_payload(
            model=model_name,
            messages=self._with_history(messages),
            deep=deep,
            json_mode=json_mode,
            temperature=temperature,
        )

        with self._client() as c:
            r = c.post(f"{self._base_url_for(deep)}/chat/completions",
                       headers=self._headers(deep), json=payload)
            if r.status_code >= 400:
                raise LLMError(_safe_err(r))
            j = r.json()

        try:
            content = _message_text(j["choices"][0]["message"])
        except (KeyError, IndexError) as e:
            raise LLMError(f"响应格式异常：{json.dumps(j, ensure_ascii=False)[:300]}") from e

        u = j.get("usage") or {}
        self._account_tokens(
            payload["model"], deep,
            int(u.get("prompt_tokens", 0) or 0), int(u.get("completion_tokens", 0) or 0),
            request_type="chat",
        )
        return content.strip()

    def stream(self, messages: list[dict[str, str]], *, deep: bool = False) -> Iterator[str]:
        """流式输出（终端逐字打印，观感更好）。"""
        model_name = self._model_for(deep)
        payload = self._chat_payload(
            model=model_name,
            messages=messages,
            deep=deep,
            stream=True,
        )
        with self._client() as c:
            with c.stream("POST", f"{self._base_url_for(deep)}/chat/completions",
                          headers=self._headers(deep), json=payload) as resp:
                if resp.status_code >= 400:
                    raise LLMError(_safe_err(resp))
                for line in resp.iter_lines():
                    if not line.startswith("data: "):
                        continue
                    chunk = line[6:]
                    if chunk == "[DONE]":
                        break
                    try:
                        j = json.loads(chunk)
                        delta = j["choices"][0]["delta"].get("content")
                    except Exception:  # noqa: BLE001, S112 - 忽略心跳/异常分块
                        continue
                    if delta:
                        yield delta

    def chat_json(self, messages: list[dict[str, str]], *, deep: bool = False) -> dict[str, Any]:
        """强制 JSON 输出并解析（Agent 输出 WidgetSpec 时必用）。"""
        raw = self.chat(messages, deep=deep, json_mode=True)
        # 有些兼容端点不支持 response_format，会返回 ```json 代码块
        cleaned = raw.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
        try:
            return json.loads(cleaned)
        except json.JSONDecodeError:
            s, e = cleaned.find("{"), cleaned.rfind("}")
            if s >= 0 and e > s:
                return json.loads(cleaned[s:e + 1])
            raise LLMError(f"模型未返回合法 JSON：{cleaned[:300]}") from None

    def embed(self, text: str, *, model: str | None = None) -> list[float]:
        """Request one vector from an OpenAI-compatible embeddings endpoint."""
        payload = {"model": model or self.cfg.llm.embedding_model, "input": text}
        with self._client() as c:
            r = c.post(f"{self._base_url_for(False)}/embeddings", headers=self._headers(False), json=payload)
            if r.status_code >= 400:
                raise LLMError(_safe_err(r))
            body = r.json()
        try:
            vector = body["data"][0]["embedding"]
            if not isinstance(vector, list) or not vector:
                raise ValueError
            return [float(x) for x in vector]
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise LLMError("Embedding 响应格式异常") from exc

    # ------------------------------------------------------------------
    # 工具调用（原生 function calling）
    # ------------------------------------------------------------------
    def _model_name(self, deep: bool) -> str:
        p = self._provider(deep)
        if p:
            return p.model_deep if deep else p.model_fast
        return self.cfg.llm.model_deep if deep else self.cfg.llm.model_fast

    def _account_tokens(self, model: str, deep: bool, prompt_tokens: int,
                        completion_tokens: int, *, request_type: str = "chat") -> None:
        """累计用量并结算成本。只有配置了价格的 provider 才计入预算。"""
        prompt_tokens = int(prompt_tokens or 0)
        completion_tokens = int(completion_tokens or 0)
        p = self._provider(deep)
        provider_id = p.id if p else self.cfg.llm.provider
        provider = p.provider if p else self.cfg.llm.provider
        in_price = p.price_per_1m_in if p else self.cfg.llm.price_per_1m_in
        out_price = p.price_per_1m_out if p else self.cfg.llm.price_per_1m_out
        cost = _calc_cost(in_price, out_price, prompt_tokens, completion_tokens)
        with self._usage_lock:
            self.total_usage.prompt_tokens += prompt_tokens
            self.total_usage.completion_tokens += completion_tokens
            self.estimated_cost_usd += cost
            if self.on_usage:
                self.on_usage(self.total_usage, self.estimated_cost_usd)
        try:
            from lumavest.db.store import record_llm_usage
            record_llm_usage(
                provider_id, provider, model,
                prompt_tokens, completion_tokens,
                request_type=request_type, cost_usd=cost,
                session_id=self.session_id,
            )
        except Exception:  # noqa: BLE001 - 用量落库失败不应影响推理
            pass

    def _account_usage(self, j: dict[str, Any], model: str, deep: bool) -> None:
        u = j.get("usage") or {}
        self._account_tokens(
            model, deep,
            int(u.get("prompt_tokens", 0) or 0), int(u.get("completion_tokens", 0) or 0),
            request_type="tool_call",
        )

    def _prefer_responses_tools(self, deep: bool, *, has_tools: bool) -> bool:
        """GPT-5/6/o* 在官方 OpenAI 上的 tool calling 走 Responses API。"""
        if not has_tools:
            return False
        model = self._model_name(deep)
        if not _is_openai_reasoning_family(model):
            return False
        url = (self._base_url_for(deep) or "").lower()
        provider = self._provider(deep)
        provider_id = (provider.id if provider else self.cfg.llm.provider or "").lower()
        return "api.openai.com" in url or provider_id in {"openai", "official"}

    def _responses_root(self, deep: bool) -> str:
        """``…/v1/chat/completions`` 同源的 Responses 根：``…/v1/responses``。"""
        base = self._base_url_for(deep).rstrip("/")
        if base.endswith("/v1"):
            return f"{base}/responses"
        return f"{base}/responses"

    def chat_once(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        deep: bool = False,
        json_mode: bool = False,
        temperature: float | None = None,
    ) -> dict[str, Any]:
        """单次补全，返回原始 ``message`` 对象（保留 ``tool_calls``）。

        与 ``chat()`` 的区别：这里不剥掉 tool_calls，供工具循环使用。
        OpenAI 推理族 + tools 时优先打 Responses，再规范成 Chat Completions message。
        """
        if not self._base_url_for(deep):
            raise LLMError(
                f"provider={self.cfg.llm.provider} 需要显式 base_url。"
                "请在 config.toml 的 [llm] 下设置 base_url。"
            )
        if not messages:
            raise LLMError("messages 不能为空")

        model = self._model_name(deep)
        msgs = self._with_history(messages)
        if tools and self._prefer_responses_tools(deep, has_tools=True):
            try:
                return self._responses_once(
                    msgs, tools=tools, deep=deep, model=model, json_mode=json_mode,
                )
            except LLMError as exc:
                # 代理未实现 /responses 时回退 Chat Completions，避免整条链路死掉。
                if "HTTP 404" not in str(exc) and "HTTP 405" not in str(exc):
                    raise

        payload = self._chat_payload(
            model=model,
            messages=msgs,
            deep=deep,
            json_mode=json_mode,
            temperature=temperature,
            tools=tools,
        )

        with self._client() as c:
            r = c.post(f"{self._base_url_for(deep)}/chat/completions",
                       headers=self._headers(deep), json=payload)
            if r.status_code >= 400:
                raise LLMError(_safe_err(r))
            j = r.json()

        self._account_usage(j, model, deep)
        try:
            return dict(j["choices"][0]["message"])
        except (KeyError, IndexError) as e:
            raise LLMError(f"响应格式异常：{json.dumps(j, ensure_ascii=False)[:300]}") from e

    def _responses_once(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]],
        deep: bool,
        model: str,
        json_mode: bool = False,
    ) -> dict[str, Any]:
        """调用 ``POST /v1/responses``，返回与 Chat Completions 兼容的 message 字典。"""
        payload: dict[str, Any] = {
            "model": model,
            "input": _messages_to_responses_input(messages),
            "tools": _chat_tools_to_responses(tools),
            "max_output_tokens": int(self.cfg.llm.max_tokens),
        }
        if json_mode:
            payload["text"] = {"format": {"type": "json_object"}}
        with self._client() as c:
            r = c.post(self._responses_root(deep), headers=self._headers(deep), json=payload)
            if r.status_code >= 400:
                raise LLMError(_safe_err(r))
            body = r.json()
        usage = body.get("usage") or {}
        self._account_tokens(
            model, deep,
            int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0),
            int(usage.get("output_tokens") or usage.get("completion_tokens") or 0),
            request_type="tool_call",
        )
        return _responses_to_chat_message(body)

    def chat_multimodal(
        self, prompt: str, image_paths: list[str], *, deep: bool = False,
    ) -> str:
        """把本地图片编码为 OpenAI-compatible content 数组后发送。"""
        if not image_paths:
            return self.chat([{"role": "user", "content": prompt}], deep=deep)
        content: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
        from lumavest.attachments import data_url
        if len(image_paths) > 4: raise LLMError('最多支持 4 张图片')
        for ref in image_paths:
            content.append({"type": "image_url", "image_url": {"url": data_url(ref)}})
        return self.chat([{"role": "user", "content": content}], deep=deep)  # type: ignore[arg-type]

    def _with_history(self, messages):
        if self.total_usage.total() >= self.max_run_tokens or not self.budget_ok():
            raise LLMError('运行 Token 或每日费用预算已达上限')
        return [*self.history, *messages]

    def chat_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[Any],
        *,
        invoke: Callable[[str, dict[str, Any]], dict[str, Any]],
        max_steps: int = 4,
        deep: bool = False,
        temperature: float | None = None,
        result_max_chars: int = 8000,
        on_event: Callable[[str, dict[str, Any]], None] | None = None,
    ) -> tuple[str, list[dict[str, Any]]]:
        """带工具循环的对话。

        Parameters
        ----------
        tools
            ``ToolSpec`` 列表或已转换好的 OpenAI tools 数组。
        invoke
            ``(openai_name, args) -> result``，由 ``ToolRegistry`` 提供。
        on_event
            可选回调 ``(kind, payload)``，``kind ∈ {"call","result"}``，供编排层发 SSE。

        Returns
        -------
        (最终文本, 工具调用记录)
        """
        if not tools:
            return self.chat(messages, deep=deep, temperature=temperature), []

        tool_payload = [t.to_openai_tool() if hasattr(t, "to_openai_tool") else t for t in tools]
        msgs: list[dict[str, Any]] = list(messages)
        audits: list[dict[str, Any]] = []

        for _step in range(max(1, int(max_steps))):
            msg = self.chat_once(msgs, tools=tool_payload, deep=deep, temperature=temperature)
            calls = msg.get("tool_calls") or []
            if not calls:
                return _message_text(msg).strip(), audits

            msgs.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": calls})
            for c in calls:
                fn = c.get("function") or {}
                name = str(fn.get("name") or "")
                raw_args = fn.get("arguments")
                try:
                    args = json.loads(raw_args) if isinstance(raw_args, str) and raw_args else (raw_args or {})
                except json.JSONDecodeError:
                    args = {}
                if not isinstance(args, dict):
                    args = {}

                if on_event:
                    on_event("call", {"tool": name, "args": _short_args(args)})

                started = time.perf_counter()
                result = invoke(name, args) if name else {"ok": False, "error": "bad_tool_call"}
                elapsed = int((time.perf_counter() - started) * 1000)
                meta = result.get("_meta") or {}
                ms = int(meta.get("ms") or elapsed)
                ok = bool(result.get("ok"))
                status = "ok" if ok else str(result.get("error") or "error")
                audit = {"tool": name, "ok": ok, "ms": ms,
                         "source": str(meta.get("source") or ""), "status": status}
                audits.append(audit)
                if on_event:
                    on_event("result", audit)

                msgs.append({
                    "role": "tool",
                    "tool_call_id": str(c.get("id") or name),
                    "content": _dump(result, result_max_chars),
                })

        # 超步数 → 强制收敛（不再允许调工具）
        msgs.append({"role": "user",
                     "content": "工具调用已达上限。请基于已获得的信息直接给出结论，不要再请求任何工具。"})
        final = self.chat_once(msgs, deep=deep, temperature=temperature)
        return _message_text(final).strip(), audits

    def chat_json_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[Any],
        *,
        invoke: Callable[[str, dict[str, Any]], dict[str, Any]],
        max_steps: int = 4,
        deep: bool = False,
        result_max_chars: int = 8000,
        on_event: Callable[[str, dict[str, Any]], None] | None = None,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """工具循环 + JSON 输出（Agent 产出 WidgetSpec / 研判结论时用）。"""
        text, audits = self.chat_with_tools(
            messages, tools, invoke=invoke, max_steps=max_steps, deep=deep,
            result_max_chars=result_max_chars, on_event=on_event,
        )
        return _extract_json(text), audits

    # ------------------------------------------------------------------
    def test_connection(self) -> tuple[bool, str]:
        """用于 ``lumavest config set-key`` 后的连通性自检。不清零用量。"""
        try:
            selected = self._provider(False)
            name = selected.model_fast if selected else self.cfg.llm.model_fast
            url = self._base_url_for(False)
            payload = self._chat_payload(
                model=name,
                messages=[{"role": "user", "content": "ping"}],
                deep=False,
                max_tokens=16,
            )
            with self._client() as c:
                r = c.post(f"{url}/chat/completions", headers=self._headers(False), json=payload)
            if r.status_code < 400:
                return True, f"连接正常 · model={name}"
            return False, _safe_err(r)
        except Exception as e:  # noqa: BLE001
            return False, f"{type(e).__name__}: {_redact_text(str(e))}"

    def budget_ok(self) -> bool:
        """是否还在每日预算内。超预算应降级到本地规则引擎而非硬失败。

        预算按「今日已落库的累计成本」判定（含此前多次运行），这样每次运行之间
        预算能够延续；``estimated_cost_usd`` 只反映当前实例的累加，不能跨运行。
        """
        try:
            from lumavest.db.store import llm_usage_summary
            today = llm_usage_summary().get("today", {})
            spent = float(today.get("cost") or 0.0)
            tokens = int(today.get("total") or 0)
        except Exception:  # noqa: BLE001 - 预算查询失败不应阻断推理
            spent = 0.0
            tokens = 0
        token_budget = self.cfg.context.daily_token_budget
        return spent < self.cfg.debate.daily_budget_usd and (not token_budget or tokens < token_budget)


def _calc_cost(in_price: float | None, out_price: float | None,
               prompt_tokens: int, completion_tokens: int) -> float:
    """按每百万 token 价计算成本；未定价返回 0（不参与预算累计）。"""
    total = 0.0
    if in_price:
        total += prompt_tokens / 1_000_000.0 * in_price
    if out_price:
        total += completion_tokens / 1_000_000.0 * out_price
    return total


def _short_args(args: dict[str, Any], max_len: int = 240) -> str:
    """工具参数摘要（仅用于事件/Audit 展示，不进日志原文）。"""
    try:
        s = json.dumps(args, ensure_ascii=False, default=str)
    except Exception:  # noqa: BLE001
        s = repr(args)
    return s if len(s) <= max_len else s[:max_len] + "…"


def _dump(obj: Any, max_chars: int) -> str:
    """回填给模型的工具结果字符串，超长截断（防止把整段历史塞回上下文烧 token）。"""
    try:
        s = json.dumps(obj, ensure_ascii=False, default=str)
    except Exception:  # noqa: BLE001
        s = str(obj)
    return s if len(s) <= max_chars else s[:max_chars] + "…[truncated]"


def _extract_json(raw: str) -> dict[str, Any]:
    """从模型输出里抠出 JSON —— 兼容 ```json 代码块与前后夹带文字的情况。"""
    cleaned = (raw or "").strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        s, e = cleaned.find("{"), cleaned.rfind("}")
        if s >= 0 and e > s:
            return json.loads(cleaned[s:e + 1])
        raise LLMError(f"模型未返回合法 JSON：{cleaned[:300]}") from None


def estimate_tokens(text: Any) -> int:
    """无依赖的 token 估算（仅用于上下文预算，不用于计费）。

    * ASCII / 数字：约 4 字符 = 1 token
    * CJK：约 1 字 = 1 token（保守，中文 token 化后通常略多于 1 字 1 token）
    """
    if text is None:
        return 0
    s = text if isinstance(text, str) else json.dumps(text, ensure_ascii=False, default=str)
    cjk = sum(1 for ch in s if "一" <= ch <= "鿿")
    other = len(s) - cjk
    return int(cjk + other / 4) + 1


def _is_openai_reasoning_family(model: str) -> bool:
    """OpenAI 推理族：Chat Completions 对 temperature / max_tokens 更挑剔。"""
    name = (model or "").strip().lower()
    return name.startswith(("o1", "o3", "o4", "gpt-5", "gpt-6"))


def _omit_temperature(model: str) -> bool:
    return _is_openai_reasoning_family(model)


def _token_limit_fields(model: str, limit: int) -> dict[str, int]:
    if _is_openai_reasoning_family(model):
        return {"max_completion_tokens": int(limit)}
    return {"max_tokens": int(limit)}


def _chat_tools_to_responses(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Chat Completions tools → Responses tools（扁平 function）。"""
    converted: list[dict[str, Any]] = []
    for tool in tools:
        if not isinstance(tool, dict):
            continue
        if tool.get("type") == "function" and isinstance(tool.get("function"), dict):
            fn = tool["function"]
            converted.append({
                "type": "function",
                "name": str(fn.get("name") or ""),
                "description": str(fn.get("description") or ""),
                "parameters": fn.get("parameters") or {"type": "object", "properties": {}},
            })
        elif tool.get("type") == "function" and tool.get("name"):
            converted.append(dict(tool))
    return converted


def _messages_to_responses_input(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """把 Chat messages（含 tool / tool_calls）转成 Responses ``input`` items。"""
    items: list[dict[str, Any]] = []
    for message in messages:
        if not isinstance(message, dict):
            continue
        role = str(message.get("role") or "")
        if role == "tool":
            items.append({
                "type": "function_call_output",
                "call_id": str(message.get("tool_call_id") or ""),
                "output": str(message.get("content") or ""),
            })
            continue
        tool_calls = message.get("tool_calls") or []
        if role == "assistant" and tool_calls:
            text = _message_text(message)
            if text:
                items.append({"role": "assistant", "content": text})
            for call in tool_calls:
                if not isinstance(call, dict):
                    continue
                fn = call.get("function") or {}
                args = fn.get("arguments")
                if not isinstance(args, str):
                    args = json.dumps(args or {}, ensure_ascii=False)
                items.append({
                    "type": "function_call",
                    "call_id": str(call.get("id") or fn.get("name") or ""),
                    "name": str(fn.get("name") or ""),
                    "arguments": args,
                })
            continue
        if role in {"system", "developer", "user", "assistant"}:
            content = message.get("content")
            if isinstance(content, list):
                content = json.dumps(content, ensure_ascii=False)
            items.append({"role": role if role != "system" else "developer", "content": content or ""})
    return items


def _responses_to_chat_message(body: dict[str, Any]) -> dict[str, Any]:
    """Responses 输出 → Chat Completions assistant message（含 tool_calls）。"""
    output = body.get("output") if isinstance(body, dict) else None
    texts: list[str] = []
    tool_calls: list[dict[str, Any]] = []
    if isinstance(body, dict) and isinstance(body.get("output_text"), str) and body["output_text"].strip():
        texts.append(body["output_text"])
    if isinstance(output, list):
        for item in output:
            if not isinstance(item, dict):
                continue
            kind = str(item.get("type") or "")
            if kind in {"message", "output_message"}:
                content = item.get("content")
                if isinstance(content, str) and content.strip():
                    texts.append(content)
                elif isinstance(content, list):
                    for part in content:
                        if isinstance(part, dict) and part.get("type") in {"output_text", "text"}:
                            texts.append(str(part.get("text") or ""))
            elif kind == "function_call":
                name = str(item.get("name") or "")
                call_id = str(item.get("call_id") or item.get("id") or name)
                args = item.get("arguments")
                if not isinstance(args, str):
                    args = json.dumps(args or {}, ensure_ascii=False)
                tool_calls.append({
                    "id": call_id,
                    "type": "function",
                    "function": {"name": name, "arguments": args},
                })
    message: dict[str, Any] = {"role": "assistant", "content": "".join(texts).strip() or None}
    if tool_calls:
        message["tool_calls"] = tool_calls
    return message


def _message_text(message: dict[str, Any] | None) -> str:
    """从 assistant message 取可见文本；兼容部分厂商把正文放在其它字段。"""
    if not isinstance(message, dict):
        return ""
    content = message.get("content")
    if isinstance(content, str) and content.strip():
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict) and item.get("type") in {"text", "output_text"}:
                parts.append(str(item.get("text") or ""))
            elif isinstance(item, str):
                parts.append(item)
        joined = "".join(parts).strip()
        if joined:
            return joined
    for key in ("output_text", "reasoning_content", "refusal"):
        value = message.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return content if isinstance(content, str) else ""


def _redact_text(text: str) -> str:
    body = (text or "")[:400].replace("\n", " ")
    for pat in ("Bearer ", "sk-", "api_key=", "api-key="):
        if pat in body:
            body = body.split(pat)[0] + "[REDACTED]"
    return body


def _safe_err(resp: httpx.Response) -> str:
    """脱敏错误信息 —— 绝不能把请求头里的 Key 带出来。"""
    return f"HTTP {resp.status_code} · {_redact_text(resp.text)}"


__all__ = ["DEFAULT_BASE_URL", "LLMError", "LLMGateway", "Usage", "estimate_tokens"]
