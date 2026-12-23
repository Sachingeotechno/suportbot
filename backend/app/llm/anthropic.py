"""Anthropic Messages API adapter (REST, no SDK). Chat only: Anthropic has no embeddings API."""

import httpx

from app.llm.base import LLMError, LLMProvider, TextDelta, ToolCall, ToolCallEvent, Usage, http_error

URL = "https://api.anthropic.com/v1/messages"


def _messages(messages: list[dict]) -> list[dict]:
    out: list[dict] = []
    for m in messages:
        if m["role"] == "user":
            out.append({"role": "user", "content": m["content"]})
        elif m["role"] == "assistant":
            blocks: list[dict] = []
            if m.get("content"):
                blocks.append({"type": "text", "text": m["content"]})
            for tc in m.get("tool_calls") or []:
                blocks.append({"type": "tool_use", "id": tc["id"], "name": tc["name"], "input": tc.get("args") or {}})
            out.append({"role": "assistant", "content": blocks or [{"type": "text", "text": ""}]})
        elif m["role"] == "tool":
            block = {"type": "tool_result", "tool_use_id": m["tool_call_id"], "content": _json(m["content"])}
            # All results for one assistant turn go in a single user message.
            if out and out[-1]["role"] == "user" and isinstance(out[-1]["content"], list):
                out[-1]["content"].append(block)
            else:
                out.append({"role": "user", "content": [block]})
    return out


def _json(v) -> str:
    import json

    return json.dumps(v, ensure_ascii=False)


class AnthropicProvider(LLMProvider):
    name = "anthropic"

    async def chat(self, *, system, messages, tools=None, temperature=0.2, max_tokens=1024):
        if not self.api_key:
            raise LLMError("Anthropic API key is not configured")
        body: dict = {
            "model": self.model,
            "system": system,
            "messages": _messages(messages),
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        if tools:
            body["tools"] = [{"name": t.name, "description": t.description, "input_schema": t.parameters} for t in tools]
        headers = {"x-api-key": self.api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"}
        client = self._client or httpx.AsyncClient(timeout=self.timeout)
        try:
            r = await client.post(URL, headers=headers, json=body)
        except httpx.TimeoutException as e:
            raise LLMError("anthropic timeout", retryable=True) from e
        except httpx.TransportError as e:
            raise LLMError(f"anthropic network error: {e}", retryable=True) from e
        finally:
            if self._client is None:
                await client.aclose()
        if r.status_code != 200:
            raise http_error(r.status_code, r.text, "anthropic")
        data = r.json()
        for block in data.get("content") or []:
            if block["type"] == "text" and block.get("text"):
                yield TextDelta(block["text"])
            elif block["type"] == "tool_use":
                yield ToolCallEvent(ToolCall(id=block["id"], name=block["name"], args=block.get("input") or {}))
        u = data.get("usage") or {}
        yield Usage(u.get("input_tokens", 0), u.get("output_tokens", 0))
