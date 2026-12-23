"""Deterministic offline provider for tests and demos without an API key.

- embed(): hashed bag of words (stop words removed), L2-normalised, 768 dims. Texts that
  share content words get high cosine similarity, so hybrid retrieval behaves sensibly.
- chat(): answers with the context sentence that best overlaps the user's question and
  cites it as [n]; with no usable context it calls search_knowledge once, then says it
  does not know. It never invents facts, which is what the acceptance tests check.
"""

import hashlib
import re
from typing import Literal

from app.llm.base import EMBED_DIMS, LLMProvider, TextDelta, ToolCall, ToolCallEvent, Usage, normalize

STOP = set(
    """a an the is are was were be been am i you he she it we they me my your our their this that these those
    of to in on at for from by with and or not no do does did can could will would should what which who whom
    whose when where why how there here have has had about into than then so if as any some please tell
    hai hain ka ki ke ko se mein me kya aur bhi ho""".split()
)
WORD = re.compile(r"\w+", re.UNICODE)
BLOCK = re.compile(r"\[(\d+)\] \(([^)\n]*)\)\n(.*?)(?=\n\n\[\d+\] \(|\n</context>|\Z)", re.S)
SENT = re.compile(r"(?<=[.!?।])\s+|\n+")
DONT_KNOW = "Sorry, I don't know that. I can only answer from this organisation's information."


def content_words(text: str) -> list[str]:
    return [w for w in (t.lower() for t in WORD.findall(text)) if w not in STOP and len(w) > 1]


def _bucket(word: str) -> tuple[int, float]:
    h = int.from_bytes(hashlib.md5(word.encode()).digest()[:4], "big")
    return h % EMBED_DIMS, (1.0 if (h >> 31) & 1 else -1.0)


def fake_embed(text: str) -> list[float]:
    vec = [0.0] * EMBED_DIMS
    for w in content_words(text):
        i, sign = _bucket(w)
        vec[i] += sign
    if not any(vec):
        vec[0] = 1e-6  # zero vectors break cosine distance
    return normalize(vec)


def _best_sentence(question: str, blocks: list[tuple[int, str]]) -> tuple[int, str] | None:
    q = set(content_words(question))
    best, best_score = None, 0
    for n, text in blocks:
        for sent in SENT.split(text):
            sent = sent.strip()
            if not sent or " > " in sent and sent == text.split("\n")[0]:
                continue  # skip the "Title > Heading" prefix line
            score = len(q & set(content_words(sent)))
            if score > best_score:
                best, best_score = (n, sent), score
    return best


class FakeProvider(LLMProvider):
    name = "fake"

    async def embed(self, texts: list[str], *, task: Literal["document", "query"] = "document") -> list[list[float]]:
        return [fake_embed(t) for t in texts]

    async def chat(self, *, system, messages, tools=None, temperature=0.2, max_tokens=1024):
        question = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")
        blocks = [(int(n), body) for n, _src, body in BLOCK.findall(system.split("<context>", 1)[-1])] if "<context>" in system else []
        searched = False
        for m in messages[::-1]:
            if m["role"] == "user":
                break
            if m["role"] == "tool" and m.get("name") == "search_knowledge":
                searched = True
                blocks += [(r["n"], r["text"]) for r in m["content"].get("results", [])]

        hit = _best_sentence(question, blocks)
        if hit is None and not searched and tools and any(t.name == "search_knowledge" for t in tools):
            yield ToolCallEvent(ToolCall(id="call_fake_1", name="search_knowledge", args={"query": question}))
            yield Usage(len(system) // 4, 5)
            return
        reply = f"{hit[1]} [{hit[0]}]" if hit else DONT_KNOW
        for i in range(0, len(reply), 24):  # stream in small pieces like a real model
            yield TextDelta(reply[i : i + 24])
        yield Usage(len(system) // 4, len(reply) // 4)

    async def transcribe(self, data: bytes, mime: str, prompt: str) -> str:
        """Offline OCR stand-in for tests: returns the text after a `FAKE-OCR:` marker in the bytes."""
        marker = data.find(b"FAKE-OCR:")
        if marker < 0:
            return ""
        return data[marker + 9 :].split(b"\x00", 1)[0].decode("utf-8", errors="replace").strip()
