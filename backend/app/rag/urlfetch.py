"""Fetch admin-supplied URLs safely: http(s) only, public addresses only (no SSRF into the
VM, Docker network or cloud metadata), redirects re-checked, size capped."""

import asyncio
import ipaddress
import socket
from urllib.parse import urljoin, urlparse

import httpx

from app.rag.extract import ExtractError

MAX_BYTES = 5 * 1024 * 1024
MAX_REDIRECTS = 3


def _is_public(ip: str) -> bool:
    addr = ipaddress.ip_address(ip)
    return addr.is_global and not addr.is_multicast


async def check_url(url: str) -> None:
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise ExtractError("only http(s) URLs are allowed")
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(p.hostname, p.port or (443 if p.scheme == "https" else 80), type=socket.SOCK_STREAM)
    except socket.gaierror as e:
        raise ExtractError(f"cannot resolve host {p.hostname}") from e
    if not infos or not all(_is_public(i[4][0]) for i in infos):
        raise ExtractError("URL points to a private or local address")


async def fetch_url(url: str, client: httpx.AsyncClient | None = None) -> tuple[str, str]:
    """Return (content_type, text)."""
    own = client is None
    client = client or httpx.AsyncClient(timeout=20, follow_redirects=False, headers={"User-Agent": "SupportBot-Ingest/1.0"})
    try:
        for _ in range(MAX_REDIRECTS + 1):
            await check_url(url)
            async with client.stream("GET", url) as r:
                if r.is_redirect:
                    url = urljoin(url, r.headers.get("location", ""))
                    continue
                if r.status_code != 200:
                    raise ExtractError(f"URL returned HTTP {r.status_code}")
                ctype = r.headers.get("content-type", "").split(";")[0].strip().lower()
                if ctype not in ("text/html", "text/plain", "application/xhtml+xml", ""):
                    raise ExtractError(f"unsupported content type {ctype}")
                buf = bytearray()
                async for part in r.aiter_bytes():
                    buf += part
                    if len(buf) > MAX_BYTES:
                        raise ExtractError("page is larger than 5 MB")
                return ctype or "text/html", buf.decode(r.encoding or "utf-8", errors="replace")
        raise ExtractError("too many redirects")
    except httpx.HTTPError as e:
        raise ExtractError(f"fetch failed: {e}") from e
    finally:
        if own:
            await client.aclose()
