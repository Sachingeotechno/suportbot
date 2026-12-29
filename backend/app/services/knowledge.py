"""Knowledge sources: create (file/url/qa), enqueue ingestion, reindex, delete (design §8)."""

import shutil
import uuid
from pathlib import Path
from uuid import UUID

from fastapi import UploadFile
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.errors import AppError, not_found
from app.models import Job, KnowledgeSource
from app.rag.extract import ALLOWED_EXT, MIME, ExtractError, check_magic
from app.rag.urlfetch import check_url
from app.services import audit


def source_dir(org_id: UUID, source_id: UUID) -> Path:
    return Path(get_settings().upload_dir) / str(org_id) / str(source_id)


async def enqueue_ingest(s: AsyncSession, src: KnowledgeSource) -> None:
    src.status, src.error = "queued", None
    s.add(Job(kind="ingest_source", payload={"org_id": str(src.org_id), "source_id": str(src.id)}))


async def get_source(s: AsyncSession, org_id: UUID, source_id: UUID) -> KnowledgeSource:
    src = await s.scalar(select(KnowledgeSource).where(KnowledgeSource.id == source_id, KnowledgeSource.org_id == org_id))
    if src is None:
        raise not_found("knowledge source")
    return src


async def _save_upload(upload: UploadFile, dest: Path) -> tuple[str, int]:
    """Stream to disk with the size cap and magic-byte check. Returns (ext, size)."""
    name = upload.filename or "file"
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext not in ALLOWED_EXT:
        raise AppError(422, "unsupported_file", f"allowed file types: {', '.join(sorted(ALLOWED_EXT))}", {"file": "unsupported type"})
    limit = get_settings().max_upload_mb * 1024 * 1024
    dest.mkdir(parents=True, exist_ok=True)
    path = dest / f"source.{ext}"  # never use the client's filename on disk
    size, head = 0, b""
    with path.open("wb") as f:
        while chunk := await upload.read(1024 * 1024):
            if not head:
                head = chunk[:2048]
            size += len(chunk)
            if size > limit:
                raise AppError(413, "file_too_large", f"max upload size is {get_settings().max_upload_mb} MB", {"file": "too large"})
            f.write(chunk)
    if size == 0:
        raise AppError(422, "empty_file", "the file is empty", {"file": "empty"})
    if not check_magic(ext, head):
        raise AppError(422, "unsupported_file", f"file content does not look like .{ext}", {"file": "content does not match extension"})
    return ext, size


async def create_source(
    s: AsyncSession, *, org_id: UUID, bot_id: UUID, kind: str, title: str | None, upload: UploadFile | None,
    url: str | None, question: str | None, answer: str | None, actor: UUID, ip: str | None,
) -> KnowledgeSource:
    sid = uuid.uuid4()
    src = KnowledgeSource(id=sid, org_id=org_id, bot_id=bot_id, kind=kind, config={})
    if kind == "file":
        if upload is None:
            raise AppError(422, "validation_error", "file is required", {"file": "required"})
        dest = source_dir(org_id, sid)
        try:
            ext, size = await _save_upload(upload, dest)
        except Exception:
            shutil.rmtree(dest, ignore_errors=True)
            raise
        src.title = (title or upload.filename or f"Document.{ext}").strip()[:200]
        src.file_path, src.mime, src.size_bytes = str(dest / f"source.{ext}"), MIME[ext], size
    elif kind == "url":
        if not url:
            raise AppError(422, "validation_error", "url is required", {"url": "required"})
        try:
            await check_url(url)
        except ExtractError as e:
            raise AppError(422, "invalid_url", str(e), {"url": str(e)}) from e
        src.url, src.title = url, (title or url).strip()[:200]
    elif kind == "qa":
        if not (question and question.strip() and answer and answer.strip()):
            raise AppError(422, "validation_error", "question and answer are required", {"question": "required", "answer": "required"})
        src.config = {"question": question.strip()[:2000], "answer": answer.strip()[:5000]}
        src.title = (title or question).strip()[:200]
    else:
        raise AppError(422, "validation_error", "kind must be file, url or qa", {"kind": "invalid"})
    s.add(src)
    await enqueue_ingest(s, src)
    await s.flush()
    await s.refresh(src)
    await audit.log(s, action="knowledge.create", org_id=org_id, user_id=actor, target_type="knowledge_source", target_id=sid,
                    diff={"bot_id": str(bot_id), "kind": kind, "title": src.title}, ip=ip)
    return src


async def delete_source(s: AsyncSession, src: KnowledgeSource, *, actor: UUID, ip: str | None) -> None:
    await s.delete(src)
    await audit.log(s, action="knowledge.delete", org_id=src.org_id, user_id=actor, target_type="knowledge_source", target_id=src.id, diff={"title": src.title}, ip=ip)
    shutil.rmtree(source_dir(src.org_id, src.id), ignore_errors=True)


async def reindex_bot(s: AsyncSession, org_id: UUID, bot_id: UUID, *, only_failed: bool = False) -> int:
    """Re-ingest every source of a bot (after an embedding or chunking change), or only the failed ones (after a key change)."""
    q = select(KnowledgeSource).where(KnowledgeSource.bot_id == bot_id, KnowledgeSource.org_id == org_id)
    if only_failed:
        q = q.where(KnowledgeSource.status == "failed")
    sources = (await s.scalars(q)).all()
    for src in sources:
        await enqueue_ingest(s, src)
    return len(sources)


async def list_chunks(s: AsyncSession, source_id: UUID, limit: int = 200) -> list[dict]:
    rows = await s.execute(text("SELECT id, ord, content, metadata FROM chunks WHERE source_id = :sid ORDER BY ord LIMIT :lim"), {"sid": source_id, "lim": limit})
    return [{"id": r.id, "ord": r.ord, "content": r.content, "metadata": r.metadata or {}} for r in rows]
