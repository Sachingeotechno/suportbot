from app.config import get_settings
from app.llm.anthropic import AnthropicProvider
from app.llm.base import LLMError, LLMProvider, TextDelta, ToolCall, ToolCallEvent, ToolSpec, Usage
from app.llm.fake import FakeProvider
from app.llm.gemini import GeminiProvider
from app.llm.openai import OpenAIProvider

PROVIDERS: dict[str, type[LLMProvider]] = {
    "gemini": GeminiProvider,
    "openai": OpenAIProvider,
    "anthropic": AnthropicProvider,
    "fake": FakeProvider,
}
EMBEDDING_PROVIDERS = ("gemini", "openai", "fake")


def platform_default_key(provider: str) -> str | None:
    s = get_settings()
    return {"gemini": s.gemini_api_key, "openai": s.openai_api_key, "anthropic": s.anthropic_api_key}.get(provider)


def get_provider(provider: str, *, model: str, api_key: str | None, client=None) -> LLMProvider:
    if provider not in PROVIDERS:
        raise LLMError(f"unknown LLM provider {provider!r}")
    if provider == "fake" and not get_settings().allow_fake_llm:
        raise LLMError("the fake provider is disabled (ALLOW_FAKE_LLM=false)")
    return PROVIDERS[provider](api_key=api_key, model=model, timeout=get_settings().llm_timeout_s, client=client)


__all__ = [
    "EMBEDDING_PROVIDERS", "LLMError", "LLMProvider", "PROVIDERS", "TextDelta", "ToolCall", "ToolCallEvent",
    "ToolSpec", "Usage", "get_provider", "platform_default_key",
]
