"""Batch embedding with retry/backoff (design §8: batches of 64)."""

import asyncio

from app.llm import LLMError, LLMProvider

BATCH = 64


async def embed_texts(provider: LLMProvider, texts: list[str], *, task: str = "document", attempts: int = 3) -> list[list[float]]:
    out: list[list[float]] = []
    for i in range(0, len(texts), BATCH):
        batch = texts[i : i + BATCH]
        for attempt in range(attempts):
            try:
                out.extend(await provider.embed(batch, task=task))
                break
            except LLMError as e:
                if not e.retryable or attempt == attempts - 1:
                    raise
                await asyncio.sleep(2**attempt)
    return out


def to_pgvector(vec: list[float]) -> str:
    return "[" + ",".join(f"{v:.6f}" for v in vec) + "]"
