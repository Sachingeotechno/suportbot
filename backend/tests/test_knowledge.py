import io
import os
from pathlib import Path

from sqlalchemy import text

from app.db import session_scope
from tests.conftest import drain_jobs
from tests.pdfgen import brochure_pdf, make_pdf


async def _bot(api, uniq):
    _, h = await api.org_admin("kb", uniq)
    return h, await api.make_bot(h, "asha")


async def test_upload_ingest_chunks_and_search(api, client, uniq):
    h, bot = await _bot(api, uniq)
    src = (await api.upload(h, bot["id"], "brochure.pdf", brochure_pdf(), title="Brochure")).json()
    assert src["mime"] == "application/pdf" and src["size_bytes"] > 0
    await drain_jobs()
    chunks = (await client.get(f"/api/admin/knowledge/{src['id']}/chunks", headers=h)).json()
    assert chunks and all(c["content"].startswith("Brochure") for c in chunks)
    assert {c["metadata"]["page"] for c in chunks} == {1, 2, 3}
    assert all("Patient Brochure" not in c["content"] for c in chunks)  # repeated header dropped

    hits = (await client.post(f"/api/admin/bots/{bot['id']}/knowledge/search", json={"query": "visiting hours"}, headers=h)).json()
    assert hits and "Visiting hours" in hits[0]["content"] and hits[0]["source"] == "Brochure p.2"


async def test_qa_and_text_sources(api, client, uniq):
    h, bot = await _bot(api, uniq)
    r = await client.post(f"/api/admin/bots/{bot['id']}/knowledge", data={"kind": "qa", "question": "Is parking free?", "answer": "Yes, parking is free for patients."}, headers=h)
    assert r.status_code == 201
    r2 = await api.upload(h, bot["id"], "rules.md", "# Visitor rules\nNo smoking anywhere on campus.\n\n# Canteen\nThe canteen opens at 7 AM.".encode())
    assert r2.status_code == 201
    await drain_jobs()
    srcs = (await client.get(f"/api/admin/bots/{bot['id']}/knowledge", headers=h)).json()
    assert {s["status"] for s in srcs} == {"ready"}
    qa = next(s for s in srcs if s["kind"] == "qa")
    [chunk] = (await client.get(f"/api/admin/knowledge/{qa['id']}/chunks", headers=h)).json()
    assert "Q: Is parking free?" in chunk["content"] and "A: Yes" in chunk["content"]
    md = (await client.get(f"/api/admin/knowledge/{r2.json()['id']}/chunks", headers=h)).json()
    assert any(c["content"].startswith("rules.md > Canteen") for c in md)


async def test_docx_and_xlsx_sources(api, client, uniq):
    import docx
    from openpyxl import Workbook

    h, bot = await _bot(api, uniq)
    d = docx.Document()
    d.add_heading("Insurance", level=1)
    d.add_paragraph("Ayushman Bharat cards are accepted at the TPA desk.")
    buf = io.BytesIO()
    d.save(buf)
    wb = Workbook()
    ws = wb.active
    ws.title = "Tests"
    ws.append(["Test", "Price"])
    ws.append(["CBC", "Rs. 250"])
    ws.append(["Lipid profile", "Rs. 600"])
    xbuf = io.BytesIO()
    wb.save(xbuf)
    a = (await api.upload(h, bot["id"], "faq.docx", buf.getvalue())).json()
    b = (await api.upload(h, bot["id"], "tests.xlsx", xbuf.getvalue())).json()
    await drain_jobs()
    da = (await client.get(f"/api/admin/knowledge/{a['id']}/chunks", headers=h)).json()
    db = (await client.get(f"/api/admin/knowledge/{b['id']}/chunks", headers=h)).json()
    assert da[0]["content"].startswith("faq.docx > Insurance") and "Ayushman" in da[0]["content"]
    assert "Test: CBC; Price: Rs. 250" in db[0]["content"] and db[0]["content"].startswith("tests.xlsx > Tests")


async def test_upload_validation(api, client, uniq, monkeypatch):
    h, bot = await _bot(api, uniq)
    r = await api.upload(h, bot["id"], "virus.exe", b"MZ....")
    assert r.status_code == 422 and r.json()["error"]["code"] == "unsupported_file"
    r = await api.upload(h, bot["id"], "fake.pdf", b"this is not a pdf")
    assert r.status_code == 422 and "does not look like" in r.json()["error"]["message"]
    r = await api.upload(h, bot["id"], "empty.txt", b"")
    assert r.status_code == 422
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "max_upload_mb", 0)
    r = await api.upload(h, bot["id"], "big.txt", b"x" * 10)
    assert r.status_code == 413
    # Nothing half-created.
    assert (await client.get(f"/api/admin/bots/{bot['id']}/knowledge", headers=h)).json() == []


async def test_url_source_blocks_private_addresses(api, client, uniq):
    h, bot = await _bot(api, uniq)
    for url in ("http://localhost:8000/health", "http://169.254.169.254/latest/meta-data", "http://10.0.0.5/", "file:///etc/passwd"):
        r = await client.post(f"/api/admin/bots/{bot['id']}/knowledge", data={"kind": "url", "url": url}, headers=h)
        assert r.status_code == 422, url


async def test_scanned_pdf_fails_without_retry(api, client, uniq):
    h, bot = await _bot(api, uniq)
    src = (await api.upload(h, bot["id"], "scan.pdf", make_pdf([[], []]))).json()
    assert await drain_jobs() == 1  # one attempt, no retries
    s = (await client.get(f"/api/admin/knowledge/{src['id']}", headers=h)).json()
    assert s["status"] == "failed" and "OCR found no readable text" in s["error"]


async def test_reindex_skips_unchanged_content_and_delete_cleans_up(api, client, uniq):
    h, bot = await _bot(api, uniq)
    src = (await api.upload(h, bot["id"], "b.pdf", brochure_pdf())).json()
    await drain_jobs()
    before = [c["id"] for c in (await client.get(f"/api/admin/knowledge/{src['id']}/chunks", headers=h)).json()]
    r = await client.post(f"/api/admin/knowledge/{src['id']}/reindex", headers=h)
    assert r.status_code == 200 and r.json()["status"] == "queued"
    await drain_jobs()
    after = [c["id"] for c in (await client.get(f"/api/admin/knowledge/{src['id']}/chunks", headers=h)).json()]
    assert before == after  # content_hash unchanged -> no re-embedding

    # Changing chunk settings re-queues every source and re-chunks.
    r = await client.patch(f"/api/admin/bots/{bot['id']}", json={"config": {"rag": {"chunk_size": 150}}}, headers=h)
    assert r.status_code == 200
    assert (await client.get(f"/api/admin/knowledge/{src['id']}", headers=h)).json()["status"] == "queued"
    await drain_jobs()
    rechunked = [c["id"] for c in (await client.get(f"/api/admin/knowledge/{src['id']}/chunks", headers=h)).json()]
    assert rechunked and set(rechunked).isdisjoint(before)

    from app.config import get_settings

    files = [p for p in Path(get_settings().upload_dir).rglob("source.pdf") if src["id"] in str(p)]
    assert files
    assert (await client.delete(f"/api/admin/knowledge/{src['id']}", headers=h)).status_code == 204
    assert not any(os.path.exists(p) for p in files)
    async with session_scope(bypass=True) as s:
        assert (await s.execute(text("SELECT count(*) FROM chunks WHERE source_id = :s"), {"s": src["id"]})).scalar() == 0


async def test_missing_embedding_key_fails_once_with_clear_message(api, client, uniq):
    org, h = await api.org_admin("nokeykb", uniq)
    bot = await api.make_bot(h, "asha", config={"llm": {"provider": "gemini", "model": "gemini-2.5-flash"}, "embedding": {"provider": "gemini", "model": "gemini-embedding-001"}})
    src = (await api.upload(h, bot["id"], "b.pdf", brochure_pdf())).json()
    assert await drain_jobs() == 1  # no pointless retries
    s = (await client.get(f"/api/admin/knowledge/{src['id']}", headers=h)).json()
    assert s["status"] == "failed" and "no API key configured for gemini" in s["error"] and "Re-index" in s["error"]

    # Choosing a key later re-queues only the failed sources (decision 97); a good source is not read again.
    qa = (await client.post(f"/api/admin/bots/{bot['id']}/knowledge", data={"kind": "qa", "question": "Parking?", "answer": "Free."}, headers=h)).json()
    async with session_scope(bypass=True) as ss:
        await ss.execute(text("UPDATE knowledge_sources SET status = 'ready' WHERE id = :i"), {"i": qa["id"]})
        await ss.execute(text("DELETE FROM jobs WHERE kind = 'ingest_source'"))
    email = f"{uniq('adm')}@nokeykb.test"
    await api.add_member(org, email, "org_admin")
    ha = {**(await api.token(email, "Passw0rd!x")), "X-Org-Id": org}
    r = await client.post("/api/admin/secrets", json={"name": "gem", "kind": "llm_api_key", "value": "test-not-real"}, headers=ha)
    assert r.status_code == 201
    r = await client.patch(f"/api/admin/bots/{bot['id']}", json={"config": {"embedding": {"api_key_secret": "gem"}, "llm": {"api_key_secret": "gem"}}}, headers=h)
    assert r.status_code == 200
    by_id = {x["id"]: x["status"] for x in (await client.get(f"/api/admin/bots/{bot['id']}/knowledge", headers=h)).json()}
    assert by_id == {src["id"]: "queued", qa["id"]: "ready"}
