import unicodedata

import pytest

from app.engine.language import detect, is_short_confirmation
from app.rag.chunk import chunk_sections, est_tokens
from app.rag.extract import ExtractError, Section, check_magic, clean, html_sections
from app.rag.urlfetch import check_url


def test_chunks_respect_size_overlap_and_prefix():
    para = " ".join(f"Sentence number {i} talks about the hospital services." for i in range(200))
    chunks = chunk_sections("Brochure", [Section("Services", para, page=2)], size=120, overlap=20)
    assert len(chunks) > 5
    for c in chunks:
        assert c.content.startswith("Brochure > Services\n")
        assert est_tokens(c.content) <= 130
        assert c.metadata == {"heading": "Services", "page": 2, "source_title": "Brochure"}
    # Consecutive chunks overlap.
    tail = chunks[0].content.split("\n", 1)[1][-40:]
    assert tail.split(" ", 1)[1][:20] in chunks[1].content


def test_clean_normalises_unicode_and_whitespace():
    decomposed = unicodedata.normalize("NFD", "café   नमस्ते\r\n\r\n\r\n\r\nnext")
    out = clean(decomposed)
    assert out == unicodedata.normalize("NFC", "café नमस्ते\n\nnext")


def test_magic_bytes():
    assert check_magic("pdf", b"%PDF-1.4 ...")
    assert not check_magic("pdf", b"<html>")
    assert check_magic("docx", b"PK\x03\x04rest")
    assert check_magic("txt", "नमस्ते".encode())
    assert not check_magic("txt", b"\x00\x01\x02binary")


def test_html_strips_navigation():
    html = "<html><head><title>T</title></head><body><nav>Menu Home</nav><main><h2>Timings</h2><p>OPD 9 to 2.</p></main><footer>(c)</footer></body></html>"
    secs = html_sections(html)
    assert [(s.heading, s.text) for s in secs] == [("Timings", "OPD 9 to 2.")]


@pytest.mark.parametrize("url", ["http://127.0.0.1/", "http://[::1]/", "ftp://example.com/x", "http://192.168.1.10/"])
async def test_url_guard_rejects(url):
    with pytest.raises(ExtractError):
        await check_url(url)


def test_language_detection():
    assert detect("OPD timings?") == "en"
    assert detect("ओपीडी का समय क्या है?") == "hi"
    assert detect("kal OPD appointment book kar do, kya timing hai") == "auto"
    assert is_short_confirmation("Haan ji") and is_short_confirmation("yes!") and not is_short_confirmation("yes book OPD")
