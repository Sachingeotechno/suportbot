"""Recursive chunking (design §8): headings -> paragraphs -> sentences, ~500 tokens with
80-token overlap, each chunk prefixed with "{source title} > {heading}"."""

import re
from dataclasses import dataclass, field

from app.rag.extract import Section

SENT_SPLIT = re.compile(r"(?<=[.!?।])\s+")


def est_tokens(text: str) -> int:
    # ~4 chars/token for English; Devanagari runs denser, which only makes chunks smaller.
    return max(1, len(text) // 4)


@dataclass
class Chunk:
    content: str
    metadata: dict = field(default_factory=dict)


def _pieces(text: str, size: int) -> list[str]:
    """Split text into units no larger than `size` tokens: paragraphs, then sentences, then words."""
    out: list[str] = []
    for para in [p.strip() for p in text.split("\n") if p.strip()]:
        if est_tokens(para) <= size:
            out.append(para)
            continue
        for sent in SENT_SPLIT.split(para):
            if est_tokens(sent) <= size:
                out.append(sent)
                continue
            words, cur = sent.split(), []
            for w in words:
                if est_tokens(" ".join(cur + [w])) > size and cur:
                    out.append(" ".join(cur))
                    cur = []
                cur.append(w)
            if cur:
                out.append(" ".join(cur))
    return out


def _tail(text: str, tokens: int) -> str:
    """Last ~`tokens` tokens of text, starting at a word boundary."""
    if tokens <= 0:
        return ""
    cut = text[-tokens * 4 :]
    return cut.split(" ", 1)[1] if " " in cut and len(text) > tokens * 4 else cut


def chunk_sections(title: str, sections: list[Section], size: int = 500, overlap: int = 80) -> list[Chunk]:
    chunks: list[Chunk] = []
    overlap = min(overlap, size // 2)
    for sec in sections:
        prefix = f"{title} > {sec.heading}" if sec.heading else title
        budget = max(50, size - est_tokens(prefix))
        cur: list[str] = []

        def flush():
            body = "\n".join(cur).strip()
            if body:
                meta = {"heading": sec.heading or None, "page": sec.page, "source_title": title}
                chunks.append(Chunk(content=f"{prefix}\n{body}", metadata={k: v for k, v in meta.items() if v is not None}))

        for piece in _pieces(sec.text, budget):
            if cur and est_tokens("\n".join(cur + [piece])) > budget:
                flush()
                carry = _tail("\n".join(cur), overlap)
                cur = [carry] if carry else []
            cur.append(piece)
        flush()
    return chunks
