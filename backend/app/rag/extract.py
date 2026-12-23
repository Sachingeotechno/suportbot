"""Text extraction (design §8): every source becomes a list of Sections."""

import csv
import io
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass


class ExtractError(Exception):
    """Permanent failure (bad file, no text layer): do not retry."""


class NeedsOCR(Exception):
    """No text layer (scanned PDF) or an image: the ingest job transcribes it with the LLM."""


@dataclass
class Section:
    heading: str
    text: str
    page: int | None = None


IMAGE_EXT = {"png", "jpg", "jpeg", "webp"}
ALLOWED_EXT = {"pdf", "docx", "xlsx", "csv", "txt", "md"} | IMAGE_EXT
MIME = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "csv": "text/csv",
    "txt": "text/plain",
    "md": "text/markdown",
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "webp": "image/webp",
}


def clean(text: str) -> str:
    """NFC (matters for Hindi), drop control chars, collapse spaces, keep paragraph breaks."""
    text = unicodedata.normalize("NFC", text).replace("\r\n", "\n").replace("\r", "\n")
    text = "".join(c for c in text if c in "\n\t" or unicodedata.category(c)[0] != "C")
    text = re.sub(r"[ \t ]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def check_magic(ext: str, head: bytes) -> bool:
    if ext == "pdf":
        return head.startswith(b"%PDF")
    if ext in ("docx", "xlsx"):
        return head.startswith(b"PK\x03\x04")
    if ext == "png":
        return head.startswith(b"\x89PNG\r\n\x1a\n")
    if ext in ("jpg", "jpeg"):
        return head.startswith(b"\xff\xd8\xff")
    if ext == "webp":
        return head[:4] == b"RIFF" and head[8:12] == b"WEBP"
    try:
        head.decode("utf-8")
        return b"\x00" not in head
    except UnicodeDecodeError:
        # A multi-byte char may be cut at the boundary; accept if the rest decodes.
        try:
            head[:-3].decode("utf-8")
            return b"\x00" not in head
        except UnicodeDecodeError:
            return False


# ---- per-format extractors -------------------------------------------------
def _pdf(data: bytes) -> list[Section]:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(io.BytesIO(data))
        pages = [clean(p.extract_text() or "") for p in reader.pages]
    except (PdfReadError, ValueError, KeyError) as e:
        raise ExtractError(f"cannot read PDF: {e}") from e
    if not pages or sum(len(p) for p in pages) < 20 * len(pages):
        raise NeedsOCR("this PDF has no text layer (scanned)")
    # Drop running headers/footers: lines repeated on most pages.
    if len(pages) >= 3:
        counts = Counter(line for p in pages for line in set(p.split("\n")) if line.strip())
        repeated = {line for line, c in counts.items() if c >= 0.6 * len(pages) and len(line) < 120}
        pages = ["\n".join(l for l in p.split("\n") if l not in repeated) for p in pages]
    return [Section(heading="", text=p, page=i + 1) for i, p in enumerate(pages) if p.strip()]


def _docx(data: bytes) -> list[Section]:
    import docx
    from docx.opc.exceptions import PackageNotFoundError

    try:
        doc = docx.Document(io.BytesIO(data))
    except (PackageNotFoundError, KeyError, ValueError) as e:
        raise ExtractError(f"cannot read DOCX: {e}") from e
    sections, heading, buf = [], "", []
    for p in doc.paragraphs:
        style = (p.style.name or "") if p.style is not None else ""
        if style.lower().startswith(("heading", "title")) and p.text.strip():
            if buf:
                sections.append(Section(heading, "\n".join(buf)))
            heading, buf = p.text.strip(), []
        elif p.text.strip():
            buf.append(p.text)
    if buf:
        sections.append(Section(heading, "\n".join(buf)))
    for t in doc.tables:
        rows = [[c.text.strip() for c in r.cells] for r in t.rows]
        if len(rows) > 1:
            sections.append(Section("Table", "\n".join(_row_lines(rows[0], rows[1:]))))
    return [Section(s.heading, clean(s.text)) for s in sections if s.text.strip()]


def _row_lines(header: list[str], rows: list[list]) -> list[str]:
    out = []
    for r in rows:
        pairs = [f"{h}: {v}" for h, v in zip(header, r) if str(v or "").strip()]
        if pairs:
            out.append("; ".join(pairs))
    return out


def _xlsx(data: bytes) -> list[Section]:
    from openpyxl import load_workbook

    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as e:  # openpyxl raises many types for corrupt files
        raise ExtractError(f"cannot read XLSX: {e}") from e
    sections = []
    for ws in wb.worksheets:
        rows = [["" if v is None else str(v) for v in r] for r in ws.iter_rows(values_only=True)]
        rows = [r for r in rows if any(c.strip() for c in r)]
        if len(rows) > 1:
            sections.append(Section(ws.title, "\n\n".join(_row_lines(rows[0], rows[1:]))))
    return sections


def _csv(text: str) -> list[Section]:
    rows = list(csv.reader(io.StringIO(text)))
    rows = [r for r in rows if any(c.strip() for c in r)]
    return [Section("", "\n\n".join(_row_lines(rows[0], rows[1:])))] if len(rows) > 1 else []


def _markdown(text: str) -> list[Section]:
    sections, heading, buf = [], "", []
    for line in clean(text).split("\n"):
        m = re.match(r"^#{1,6}\s+(.*)", line)
        if m:
            if "\n".join(buf).strip():
                sections.append(Section(heading, "\n".join(buf).strip()))
            heading, buf = m.group(1).strip(), []
        else:
            buf.append(line)
    if "\n".join(buf).strip():
        sections.append(Section(heading, "\n".join(buf).strip()))
    return sections


def html_sections(html: str) -> list[Section]:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "nav", "footer", "header", "aside", "form", "iframe", "svg"]):
        tag.decompose()
    root = soup.find("main") or soup.find("article") or soup.body or soup
    sections, heading, buf = [], (soup.title.string.strip() if soup.title and soup.title.string else ""), []
    for el in root.find_all(["h1", "h2", "h3", "p", "li", "td", "th", "dd", "dt", "pre"]):
        txt = el.get_text(" ", strip=True)
        if not txt:
            continue
        if el.name in ("h1", "h2", "h3"):
            if buf:
                sections.append(Section(heading, "\n".join(buf)))
            heading, buf = txt, []
        else:
            buf.append(txt)
    if buf:
        sections.append(Section(heading, "\n".join(buf)))
    return [Section(s.heading, clean(s.text)) for s in sections if s.text.strip()]


PAGE_MARK = re.compile(r"^-{2,}\s*page\s+(\d+)\s*-{2,}\s*$", re.I | re.M)


def ocr_sections(text: str) -> list[Section]:
    """Split an OCR transcript on '--- page N ---' markers."""
    parts = PAGE_MARK.split(text)
    if len(parts) == 1:
        return [Section("", clean(text))] if clean(text) else []
    out = []
    if clean(parts[0]):
        out.append(Section("", clean(parts[0]), 1))
    for i in range(1, len(parts) - 1, 2):
        body = clean(parts[i + 1])
        if body:
            out.append(Section("", body, int(parts[i])))
    return out


def extract_file(ext: str, data: bytes) -> list[Section]:
    if ext in IMAGE_EXT:
        raise NeedsOCR("image")
    if ext == "pdf":
        return _pdf(data)
    if ext == "docx":
        return _docx(data)
    if ext == "xlsx":
        return _xlsx(data)
    text = data.decode("utf-8-sig", errors="replace")
    if ext == "csv":
        return _csv(text)
    return _markdown(text)  # txt and md
