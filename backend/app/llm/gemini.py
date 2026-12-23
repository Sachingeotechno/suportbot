"""Google Gemini adapter (REST, no SDK). Default provider (design §3)."""

import base64
import json
import uuid
from typing import Literal

import httpx

from app.llm.base import EMBED_DIMS, LLMError, LLMProvider, TextDelta, ToolCall, ToolCallEvent, ToolSpec, Usage, http_error, normalize

BASE = "https://generativelanguage.googleapis.com/v1beta"


def _contents(messages: list[dict]) -> list[dict]:
    out: list[dict] = []
    for m in messages:
        if m["role"] == "user":
            out.append({"role": "user", "parts": [{"text": m["content"]}]})
        elif m["role"] == "assistant":
            parts: list[dict] = []
            if m.get("content"):
                parts.append({"text": m["content"]})
            for tc in m.get("tool_calls") or []:
                part: dict = {"functionCall": {"name": tc["name"], "args": tc.get("args") or {}}}
                if (tc.get("meta") or {}).get("thought_signature"):
                    part["thoughtSignature"] = tc["meta"]["thought_signature"]
                parts.append(part)
            out.append({"role": "model", "parts": parts or [{"text": ""}]})
        elif m["role"] == "tool":
            part = {"functionResponse": {"name": m["name"], "response": m["content"]}}
            # Consecutive tool results go in one user turn, matching the model turn's calls.
            if out and out[-1]["role"] == "user" and "functionResponse" in out[-1]["parts"][0]:
                out[-1]["parts"].append(part)
            else:
                out.append({"role": "user", "parts": [part]})
    return out


class GeminiProvider(LLMProvider):
    name = "gemini"

    def _http(self) -> httpx.AsyncClient:
        return self._client or httpx.AsyncClient(timeout=self.timeout)

    def _headers(self) -> dict:
        if not self.api_key:
            raise LLMError("Gemini API key is not configured")
        return {"x-goog-api-key": self.api_key, "Content-Type": "application/json"}

    async def chat(self, *, system, messages, tools=None, temperature=0.2, max_tokens=1024):
        body: dict = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": _contents(messages),
            "generationConfig": {"temperature": temperature, "maxOutputTokens": max_tokens},
        }
        if tools:
            body["tools"] = [
                {"functionDeclarations": [{"name": t.name, "description": t.description, "parameters": t.parameters} for t in tools]}
            ]
        url = f"{BASE}/models/{self.model}:streamGenerateContent?alt=sse"
        client = self._http()
        usage = Usage()
        try:
            async with client.stream("POST", url, headers=self._headers(), json=body) as r:
                if r.status_code != 200:
                    raise http_error(r.status_code, (await r.aread()).decode(errors="replace"), "gemini")
                async for line in r.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = json.loads(line[5:].strip() or "{}")
                    if "error" in data:
                        raise LLMError(f"gemini: {data['error'].get('message')}", retryable=True)
                    for cand in data.get("candidates") or []:
                        for part in (cand.get("content") or {}).get("parts") or []:
                            if part.get("thought"):
                                continue  # internal reasoning summary, never shown
                            if "text" in part and part["text"]:
                                yield TextDelta(part["text"])
                            elif "functionCall" in part:
                                fc = part["functionCall"]
                                meta = {"thought_signature": part["thoughtSignature"]} if part.get("thoughtSignature") else {}
                                yield ToolCallEvent(
                                    ToolCall(id=fc.get("id") or f"call_{uuid.uuid4().hex[:8]}", name=fc["name"], args=fc.get("args") or {}, meta=meta)
                                )
                    um = data.get("usageMetadata")
                    if um:
                        usage = Usage(um.get("promptTokenCount", 0), um.get("candidatesTokenCount", 0) + um.get("thoughtsTokenCount", 0))
        except httpx.TimeoutException as e:
            raise LLMError("gemini timeout", retryable=True) from e
        except httpx.TransportError as e:
            raise LLMError(f"gemini network error: {e}", retryable=True) from e
        finally:
            if self._client is None:
                await client.aclose()
        yield usage

    async def embed(self, texts: list[str], *, task: Literal["document", "query"] = "document") -> list[list[float]]:
        task_type = "RETRIEVAL_DOCUMENT" if task == "document" else "RETRIEVAL_QUERY"
        body = {
            "requests": [
                {"model": f"models/{self.model}", "content": {"parts": [{"text": t}]}, "taskType": task_type, "outputDimensionality": EMBED_DIMS}
                for t in texts
            ]
        }
        client = self._http()
        try:
            r = await client.post(f"{BASE}/models/{self.model}:batchEmbedContents", headers=self._headers(), json=body)
        except httpx.TimeoutException as e:
            raise LLMError("gemini embed timeout", retryable=True) from e
        except httpx.TransportError as e:
            raise LLMError(f"gemini network error: {e}", retryable=True) from e
        finally:
            if self._client is None:
                await client.aclose()
        if r.status_code != 200:
            raise http_error(r.status_code, r.text, "gemini")
        # Reduced-dimension Gemini embeddings must be re-normalized before cosine search.
        return [normalize(e["values"]) for e in r.json()["embeddings"]]

    async def transcribe(self, data: bytes, mime: str, prompt: str) -> str:
        body = {
            "contents": [{"role": "user", "parts": [{"inlineData": {"mimeType": mime, "data": base64.b64encode(data).decode()}}, {"text": prompt}]}],
            "generationConfig": {"temperature": 0, "maxOutputTokens": 8192},
        }
        client = self._http()
        try:
            r = await client.post(f"{BASE}/models/{self.model}:generateContent", headers=self._headers(), json=body, timeout=max(self.timeout, 120))
        except httpx.TimeoutException as e:
            raise LLMError("gemini OCR timeout", retryable=True) from e
        except httpx.TransportError as e:
            raise LLMError(f"gemini network error: {e}", retryable=True) from e
        finally:
            if self._client is None:
                await client.aclose()
        if r.status_code != 200:
            raise http_error(r.status_code, r.text, "gemini")
        parts = ((r.json().get("candidates") or [{}])[0].get("content") or {}).get("parts") or []
        return "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
