"""Phase 2 'Done when' (design §15):
- Upload hospital brochure -> ready in < 60 s
- Playground answers "OPD timings?" with a citation
- Playground answers "I don't know" for out-of-scope questions
Runs on the offline fake provider; the same flow with Gemini is checked manually (see PROGRESS.md).
"""

import time

from tests.conftest import drain_jobs
from tests.pdfgen import brochure_pdf


async def _hospital_bot(api, uniq):
    org, h = await api.org_admin("city", uniq)
    bot = await api.make_bot(h, uniq("asha"))
    return org, h, bot


async def test_brochure_ready_in_under_60s(api, client, uniq):
    _, h, bot = await _hospital_bot(api, uniq)
    t0 = time.monotonic()
    r = await api.upload(h, bot["id"], "city-care-brochure.pdf", brochure_pdf(), title="Brochure")
    assert r.status_code == 201 and r.json()["status"] == "queued"
    await drain_jobs()
    src = (await client.get(f"/api/admin/knowledge/{r.json()['id']}", headers=h)).json()
    elapsed = time.monotonic() - t0
    assert src["status"] == "ready", src
    assert src["chunk_count"] >= 2
    assert elapsed < 60, f"ingestion took {elapsed:.1f}s"


async def test_playground_answers_opd_timings_with_citation(api, client, uniq):
    _, h, bot = await _hospital_bot(api, uniq)
    await api.upload(h, bot["id"], "brochure.pdf", brochure_pdf(), title="Brochure")
    await drain_jobs()

    out = await api.chat(h, bot["id"], "OPD timings?")
    msg = out["message"]
    assert "9:00 AM to 2:00 PM" in msg["text"]
    assert "[1]" in msg["text"] or any(f"[{c['n']}]" in msg["text"] for c in msg["citations"])
    assert msg["citations"] and msg["citations"][0]["title"] == "Brochure" and msg["citations"][0]["page"] == 1
    # Streaming: the reply arrived as token events, and the debug trace shows retrieval.
    assert out["tokens"] == msg["text"]
    assert out["debug"]["retrieved"] and out["debug"]["retrieved"][0]["source"] == "Brochure p.1"
    assert out["events"][0][0] == "session" and out["events"][-1][0] == "done"


async def test_playground_says_i_dont_know_out_of_scope(api, client, uniq):
    _, h, bot = await _hospital_bot(api, uniq)
    await api.upload(h, bot["id"], "brochure.pdf", brochure_pdf(), title="Brochure")
    await drain_jobs()

    out = await api.chat(h, bot["id"], "What is the capital of France?")
    assert "don't know" in out["message"]["text"].lower()
    assert out["message"]["citations"] == []
    # Nothing was pre-retrieved, so the model searched once, found nothing, and declined.
    assert out["debug"]["retrieved"] == []
    assert [t["name"] for t in out["debug"]["tool_calls"]] == ["search_knowledge"]
    assert out["debug"]["tool_calls"][0]["result"]["results"] == []
