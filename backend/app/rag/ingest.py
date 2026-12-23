"""`ingest_source` job (design §8): extract -> clean -> chunk -> embed -> replace chunks."""

import hashlib
import json
import logging
from pathlib import Path
from uuid import UUID

from sqlalchemy import text

from app.db import session_scope
from app.engine.language import devanagari_ratio
from app.models import Bot, KnowledgeSource
from app.rag.chunk import chunk_sections
from app.rag.embed import embed_texts, to_pgvector
from app.rag.extract import MIME, ExtractError, NeedsOCR, Section, clean, extract_file, html_sections, ocr_sections
from app.llm import LLMError
from app.rag.urlfetch import fetch_url
from app.services.llm_keys import chat_provider, embedding_provider

log = logging.getLogger("supportbot.ingest")
MAX_ATTEMPTS = 3
MAX_OCR_BYTES = 14 * 1024 * 1024  # inline request limit is 20 MB after base64
OCR_PROMPT = (
    "Transcribe all text in this document exactly as written, in its original language (Hindi stays in Devanagari). "
    "Keep headings, lists and table rows (one row per line, cells separated by ' | '). "
    "For a multi-page document, start each page with a line '--- page N ---'. Output only the transcription."
)


async def _set(org_id: UUID, source_id: UUID, **values) -> None:
    async with session_scope(org_id=org_id) as s:
        src = await s.get(KnowledgeSource, source_id)
        if src is not None:
            for k, v in values.items():
                setattr(src, k, v)


async def _ocr(org_id: UUID, cfg: dict, ext: str, data: bytes) -> list[Section]:
    """Scanned PDFs and images: transcribed by the bot's chat model (Gemini; DECISIONS 52)."""
    if len(data) > MAX_OCR_BYTES:
        raise ExtractError("this scanned file is too large for OCR (max 14 MB); split it or upload a text PDF")
    try:
        async with session_scope(org_id=org_id) as s:
            provider = await chat_provider(s, org_id, cfg)
        text_out = await provider.transcribe(data, MIME[ext], OCR_PROMPT)
    except LLMError as e:
        if e.retryable:
            raise
        raise ExtractError(f"OCR failed: {e}") from e
    sections = ocr_sections(text_out)
    if not sections:
        raise ExtractError("OCR found no readable text in this file")
    log.info("OCR: %d sections from %s file", len(sections), ext)
    return sections


async def _extract(src: KnowledgeSource, cfg: dict) -> list[Section]:
    if src.kind == "file":
        path = Path(src.file_path or "")
        if not path.is_file():
            raise ExtractError("uploaded file is missing on disk")
        ext, data = path.suffix.lstrip(".").lower(), path.read_bytes()
        try:
            return extract_file(ext, data)
        except NeedsOCR:
            return await _ocr(src.org_id, cfg, ext, data)
    if src.kind == "url":
        ctype, body = await fetch_url(src.url or "")
        return html_sections(body) if "html" in ctype else [Section("", clean(body))]
    if src.kind == "qa":
        q, a = src.config.get("question", ""), src.config.get("answer", "")
        return [Section("", clean(f"Q: {q}\nA: {a}"))]
    raise ExtractError(f"unknown source kind {src.kind}")


async def ingest_source(payload: dict, attempt: int = 1) -> None:
    org_id, source_id = UUID(payload["org_id"]), UUID(payload["source_id"])
    try:
        # 1. Load the source and the bot's embedding settings.
        async with session_scope(org_id=org_id) as s:
            src = await s.get(KnowledgeSource, source_id)
            if src is None:
                return  # deleted while queued
            bot = await s.get(Bot, src.bot_id)
            cfg = bot.draft_config
            provider = await embedding_provider(s, org_id, cfg)
            # Chunks and content_hash are written in one transaction, so together they mean "indexed".
            prev_hash, prev_ready = src.content_hash, src.chunk_count > 0 and src.content_hash is not None
            src.status, src.error = "processing", None
            s.expunge(src)

        # 2. Extract and chunk (no DB transaction held during I/O).
        sections = [sec for sec in await _extract(src, cfg) if sec.text.strip()]
        if not sections:
            raise ExtractError("no text found in this source")
        rag = cfg["rag"]
        fingerprint = json.dumps(
            {"t": src.title, "s": [(x.heading, x.text, x.page) for x in sections], "rag": [rag["chunk_size"], rag["chunk_overlap"]],
             "emb": [cfg["embedding"]["provider"], cfg["embedding"]["model"]]},
            ensure_ascii=False,
        )
        content_hash = hashlib.sha256(fingerprint.encode()).hexdigest()
        if prev_ready and content_hash == prev_hash:
            await _set(org_id, source_id, status="ready", error=None)
            log.info("source %s unchanged; skipped re-embedding", source_id)
            return
        chunks = chunk_sections(src.title, sections, rag["chunk_size"], rag["chunk_overlap"])

        # 3. Embed in batches (retries inside), then 4. replace chunks atomically.
        vectors = await embed_texts(provider, [c.content for c in chunks], task="document")
        rows = [
            {
                "org_id": org_id, "bot_id": src.bot_id, "source_id": source_id, "ord": i, "content": c.content,
                "metadata": json.dumps({**c.metadata, "lang": "hi" if devanagari_ratio(c.content) >= 0.3 else "en"}),
                "embedding": to_pgvector(v),
            }
            for i, (c, v) in enumerate(zip(chunks, vectors))
        ]
        async with session_scope(org_id=org_id) as s:
            src = await s.get(KnowledgeSource, source_id)
            if src is None:
                return
            await s.execute(text("DELETE FROM chunks WHERE source_id = :sid"), {"sid": source_id})
            await s.execute(
                text(
                    "INSERT INTO chunks (org_id, bot_id, source_id, ord, content, metadata, embedding)"
                    " VALUES (:org_id, :bot_id, :source_id, :ord, :content, CAST(:metadata AS jsonb), CAST(:embedding AS vector))"
                ),
                rows,
            )
            src.status, src.chunk_count, src.content_hash, src.error = "ready", len(rows), content_hash, None
        log.info("source %s ready: %d chunks", source_id, len(rows))
    except ExtractError as e:
        # Permanent: wrong file, scanned PDF, blocked URL. Do not retry.
        await _set(org_id, source_id, status="failed", error=str(e)[:1000])
    except LLMError as e:
        if e.retryable and attempt < MAX_ATTEMPTS:
            await _set(org_id, source_id, status="queued", error=f"retrying: {e}"[:1000])
            raise
        # Missing/invalid key, unknown model, quota exhausted: a config problem, retrying won't help.
        await _set(org_id, source_id, status="failed", error=f"{e}. Fix the bot's embedding settings, then click Re-index."[:1000])
    except Exception as e:
        final = attempt >= MAX_ATTEMPTS
        await _set(org_id, source_id, status="failed" if final else "queued", error=f"{'' if final else 'retrying: '}{e}"[:1000])
        raise
