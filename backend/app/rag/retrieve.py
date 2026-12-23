"""Hybrid retrieval inside Postgres (design §8): vector leg + keyword leg, fused with RRF."""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.llm import LLMProvider
from app.rag.embed import embed_texts, to_pgvector

RRF_K = 60
LEG_LIMIT = 20

VECTOR_SQL = text(
    """SELECT c.id, c.content, c.metadata, c.source_id, s.title, 1 - (c.embedding <=> CAST(:q_vec AS vector)) AS score
    FROM chunks c JOIN knowledge_sources s ON s.id = c.source_id
    WHERE c.bot_id = :bot_id AND s.status = 'ready'
    ORDER BY c.embedding <=> CAST(:q_vec AS vector) LIMIT :lim"""
)
KEYWORD_SQL = text(
    """SELECT c.id, c.content, c.metadata, c.source_id, s.title, ts_rank(c.tsv, plainto_tsquery('simple', :q)) AS score
    FROM chunks c JOIN knowledge_sources s ON s.id = c.source_id
    WHERE c.bot_id = :bot_id AND s.status = 'ready' AND c.tsv @@ plainto_tsquery('simple', :q)
    ORDER BY score DESC LIMIT :lim"""
)


@dataclass
class Hit:
    chunk_id: int
    source_id: UUID
    title: str
    content: str
    metadata: dict
    score: float  # fused RRF score
    vector_score: float | None
    keyword_score: float | None

    @property
    def label(self) -> str:
        page = self.metadata.get("page")
        return f"{self.title} p.{page}" if page else self.title

    def as_debug(self) -> dict:
        return {
            "chunk_id": self.chunk_id, "source": self.label, "score": round(self.score, 4),
            "vector_score": None if self.vector_score is None else round(self.vector_score, 3),
            "keyword_score": None if self.keyword_score is None else round(self.keyword_score, 3),
            "content": self.content[:400],
        }


async def search(s: AsyncSession, *, bot_id: UUID, query: str, provider: LLMProvider, top_k: int = 5, min_score: float = 0.35) -> list[Hit]:
    query = query.strip()[:1000]
    if not query:
        return []
    [q_vec] = await embed_texts(provider, [query], task="query")
    vec_rows = (await s.execute(VECTOR_SQL, {"q_vec": to_pgvector(q_vec), "bot_id": bot_id, "lim": LEG_LIMIT})).all()
    kw_rows = (await s.execute(KEYWORD_SQL, {"q": query, "bot_id": bot_id, "lim": LEG_LIMIT})).all()

    hits: dict[int, Hit] = {}

    def add(row, rank: int, leg: str):
        h = hits.get(row.id)
        if h is None:
            h = hits[row.id] = Hit(row.id, row.source_id, row.title, row.content, row.metadata or {}, 0.0, None, None)
        h.score += 1.0 / (RRF_K + rank)
        if leg == "vector":
            h.vector_score = float(row.score)
        else:
            h.keyword_score = float(row.score)

    # min_score applies to cosine similarity; keyword hits already matched every query term.
    for rank, row in enumerate([r for r in vec_rows if r.score >= min_score], start=1):
        add(row, rank, "vector")
    for rank, row in enumerate(kw_rows, start=1):
        add(row, rank, "keyword")
    return sorted(hits.values(), key=lambda h: h.score, reverse=True)[:top_k]
