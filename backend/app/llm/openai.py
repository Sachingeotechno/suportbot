"""OpenAI adapter (REST, no SDK). Replies arrive whole and are emitted as one delta."""

import json
from typing import Literal

import httpx

from app.llm.base import EMBED_DIMS, LLMError, LLMProvider, TextDelta, ToolCall, ToolCallEvent, Usage, http_error, normalize

BASE = "https://api.openai.com/v1"


def _messages(system: str, messages: list[dict]) -> list[dict]:
    out: list[dict] = [{"role": "system", "content": system}]
    for m in messages:
        if m["role"] == "user":
            out.append({"role": "user", "content": m["content"]})
        elif m["role"] == "assistant":
            msg: dict = {"role": "assistant", "content": m.get("content") or None}
            if m.get("tool_calls"):
                msg["tool_calls"] = [
                    {"id": tc["id"], "type": "function", "function": {"name": tc["name"], "arguments": json.dumps(tc.get("args") or {})}}
                    for tc in m["tool_calls"]
                ]
            out.append(msg)
        elif m["role"] == "tool":
            out.append({"role": "tool", "tool_call_id": m["tool_call_id"], "content": json.dumps(m["content"], ensure_ascii=False)})
    return out


class OpenAIProvider(LLMProvider):
    name = "openai"

    async def _post(self, path: str, body: dict) -> dict:
        if not self.api_key:
            raise LLMError("OpenAI API key is not configured")
        client = self._client or httpx.AsyncClient(timeout=self.timeout)
        try:
            r = await client.post(f"{BASE}{path}", headers={"Authorization": f"Bearer {self.api_key}"}, json=body)
        except httpx.TimeoutException as e:
            raise LLMError("openai timeout", retryable=True) from e
        except httpx.TransportError as e:
            raise LLMError(f"openai network error: {e}", retryable=True) from e
        finally:
            if self._client is None:
                await client.aclose()
        if r.status_code != 200:
            raise http_error(r.status_code, r.text, "openai")
        return r.json()

    async def chat(self, *, system, messages, tools=None, temperature=0.2, max_tokens=1024):
        body: dict = {
            "model": self.model,
            "messages": _messages(system, messages),
            "temperature": temperature,
            "max_completion_tokens": max_tokens,
        }
        if tools:
            body["tools"] = [
                {"type": "function", "function": {"name": t.name, "description": t.description, "parameters": t.parameters}} for t in tools
            ]
        data = await self._post("/chat/completions", body)
        msg = data["choices"][0]["message"]
        if msg.get("content"):
            yield TextDelta(msg["content"])
        for tc in msg.get("tool_calls") or []:
            try:
                args = json.loads(tc["function"].get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {}
            yield ToolCallEvent(ToolCall(id=tc["id"], name=tc["function"]["name"], args=args))
        u = data.get("usage") or {}
        yield Usage(u.get("prompt_tokens", 0), u.get("completion_tokens", 0))

    async def embed(self, texts: list[str], *, task: Literal["document", "query"] = "document") -> list[list[float]]:
        data = await self._post("/embeddings", {"model": self.model, "input": texts, "dimensions": EMBED_DIMS})
        return [normalize(d["embedding"]) for d in sorted(data["data"], key=lambda d: d["index"])]
