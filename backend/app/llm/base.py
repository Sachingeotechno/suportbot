"""Provider-neutral LLM interface (design §3, §14: app/llm/).

Messages use one normalized shape; each adapter translates it to its API:
  {"role": "user", "content": "..."}
  {"role": "assistant", "content": "...", "tool_calls": [ToolCall, ...]}
  {"role": "tool", "tool_call_id": "...", "name": "...", "content": {...}}   # content is a JSON object
"""

import math
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Literal

EMBED_DIMS = 768  # chunks.embedding is vector(768); see DECISIONS.md


class LLMError(Exception):
    """Provider call failed. `retryable` marks timeouts, 429 and 5xx."""

    def __init__(self, message: str, *, retryable: bool = False, status: int | None = None):
        super().__init__(message)
        self.retryable, self.status = retryable, status


@dataclass
class ToolSpec:
    name: str
    description: str
    parameters: dict  # JSON schema (object)


@dataclass
class ToolCall:
    id: str
    name: str
    args: dict
    # Opaque provider data that must be echoed back (e.g. Gemini thought signatures).
    meta: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {"id": self.id, "name": self.name, "args": self.args, "meta": self.meta}

    @staticmethod
    def from_dict(d: dict) -> "ToolCall":
        return ToolCall(id=d["id"], name=d["name"], args=d.get("args") or {}, meta=d.get("meta") or {})


@dataclass
class TextDelta:
    text: str
    type: Literal["text"] = "text"


@dataclass
class ToolCallEvent:
    call: ToolCall
    type: Literal["tool_call"] = "tool_call"


@dataclass
class Usage:
    tokens_in: int = 0
    tokens_out: int = 0
    type: Literal["usage"] = "usage"


ChatEvent = TextDelta | ToolCallEvent | Usage


class LLMProvider:
    name = "base"

    def __init__(self, *, api_key: str | None, model: str, timeout: float = 30.0, client: Any = None):
        self.api_key, self.model, self.timeout, self._client = api_key, model, timeout, client

    async def chat(
        self,
        *,
        system: str,
        messages: list[dict],
        tools: list[ToolSpec] | None = None,
        temperature: float = 0.2,
        max_tokens: int = 1024,
    ) -> AsyncIterator[ChatEvent]:
        raise NotImplementedError
        yield  # pragma: no cover

    async def embed(self, texts: list[str], *, task: Literal["document", "query"] = "document") -> list[list[float]]:
        raise LLMError(f"{self.name} does not provide embeddings")

    async def transcribe(self, data: bytes, mime: str, prompt: str) -> str:
        """OCR: return the text of an image or (scanned) PDF."""
        raise LLMError(f"{self.name} cannot read images or scanned PDFs; use a Gemini model for OCR")


def normalize(vec: list[float]) -> list[float]:
    n = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / n for v in vec]


def http_error(status: int, body: str, provider: str) -> LLMError:
    retryable = status == 429 or status >= 500
    return LLMError(f"{provider} HTTP {status}: {body[:300]}", retryable=retryable, status=status)
