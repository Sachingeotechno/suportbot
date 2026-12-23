"""Phone calls through Plivo Audio Streaming (decision 78): webhook signature, numbers, SMS.

Plivo streams 8 kHz mu-law, the same as Twilio, so the audio converters in app.channels.twilio are reused.
"""

import base64
import hashlib
import hmac
import logging
import re

import httpx

from app.services.fields import mask

log = logging.getLogger("supportbot.plivo")
API = "https://api.plivo.com/v1"


def e164(raw: str) -> str:
    """Plivo sends numbers without the plus sign (14155550123); we store +E.164."""
    d = re.sub(r"\D", "", raw or "")
    return f"+{d}" if d else ""


def signature_ok(auth_token: str, url: str, params: dict[str, str], nonce: str | None, header: str | None) -> bool:
    """X-Plivo-Signature-V3: base64(HMAC-SHA256(auth token, url + POST params name+value sorted by name + "." + nonce)).

    The header may list several signatures (one per active auth token), comma-separated; any match is enough.
    """
    if not header or not nonce:
        return False
    data = url + "".join(k + params[k] for k in sorted(params)) + "." + nonce
    want = base64.b64encode(hmac.new(auth_token.encode(), data.encode(), hashlib.sha256).digest()).decode()
    return any(hmac.compare_digest(want, s.strip()) for s in header.split(","))


class PlivoError(Exception):
    pass


async def send_sms(*, auth_id: str, auth_token: str, from_: str, to: str, body: str) -> str:
    async with httpx.AsyncClient(timeout=15) as c:
        try:
            r = await c.post(f"{API}/Account/{auth_id}/Message/", auth=(auth_id, auth_token),
                             json={"src": from_.lstrip("+"), "dst": to.lstrip("+"), "text": body[:1500]})
        except httpx.HTTPError as e:
            raise PlivoError(f"SMS failed: {type(e).__name__}") from e
    if r.status_code >= 300:
        try:
            msg = r.json().get("error")
        except ValueError:
            msg = r.text[:200]
        raise PlivoError(f"SMS failed: HTTP {r.status_code} {msg}")
    log.info("SMS (plivo) to %s sent", mask(to))
    return ((r.json().get("message_uuid") or [""])[0]) if isinstance(r.json().get("message_uuid"), list) else ""
