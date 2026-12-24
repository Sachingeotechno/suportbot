"""Phone calls through Smartping VoiceStreaming (decision 81): numbers, audio framing, transfer and the
outbound call API.

Smartping opens our WebSocket itself (no webhook). Its messages follow Twilio Media Streams (connected, start,
media, mark, stop; we send media, mark, clear) plus hangupCall and transfer. Audio is 8 kHz, sent back in
20 ms frames (160 bytes of mu-law).
"""

import base64
import logging
import re
from datetime import UTC, datetime

import httpx

from app.services.fields import mask

log = logging.getLogger("supportbot.smartping")
CALL_PATH = "/agm/at/streaming/campaign/voicebot/call-customer"


def e164(raw: str) -> str:
    """'+912269084581', '912269084581', '02269084581' and '2269084581' all become +912269084581 (India by default)."""
    d = re.sub(r"\D", "", raw or "")
    if not d:
        return ""
    if (raw or "").strip().startswith("+"):
        return "+" + d
    if len(d) == 11 and d.startswith("0"):
        d = d[1:]
    if len(d) == 10:
        d = "91" + d
    return "+" + d


def codec_of(media_format: dict | None) -> str:
    """mulaw unless the start message says linear PCM (the sample in Smartping's guide looks like PCM16)."""
    enc = str((media_format or {}).get("encoding") or "").lower()
    return "pcm16" if any(k in enc for k in ("l16", "pcm", "linear", "raw")) else "mulaw"


def frames(audio: bytes, codec: str, stream_sid: str, buf: bytearray) -> list[dict]:
    """Cuts bot audio into 20 ms media messages; a partial frame waits in buf for the next chunk."""
    size = 320 if codec == "pcm16" else 160
    buf.extend(audio)
    out = []
    while len(buf) >= size:
        chunk, buf[:] = bytes(buf[:size]), buf[size:]
        out.append({"event": "media", "streamSid": stream_sid, "media": {"payload": base64.b64encode(chunk).decode()}})
    return out


def hangup() -> dict:
    return {"event": "hangupCall", "data": {"timestamp": datetime.now(UTC).isoformat()}}


def transfer(cfg: dict, *, conversation_id: str) -> dict | None:
    """The transfer message for a hand-off, if the channel names a queue or a number."""
    kind = cfg.get("transfer_type") or "none"
    other = {"contact_unique_id": conversation_id}
    if kind == "queue" and cfg.get("transfer_queue_id"):
        return {"event": "transfer", "transfer": {"type": "queue", "queue_id": cfg["transfer_queue_id"], "other_data": other}}
    if kind == "external_number" and cfg.get("transfer_number"):
        return {"event": "transfer", "transfer": {"type": "external_number", "number": cfg["transfer_number"].lstrip("+"),
                                                  "other_data": other}}
    return None


class SmartpingError(Exception):
    pass


async def call_customer(*, api_base_url: str, api_token: str, did_number: str, phone_number: str, stream_url: str,
                        custom: dict) -> dict:
    """Asks Smartping to ring a customer; when they answer, Smartping opens stream_url."""
    async with httpx.AsyncClient(timeout=20) as c:
        try:
            r = await c.post(api_base_url.rstrip("/") + CALL_PATH, headers={"x-api-token": api_token},
                             json={"phone_number": phone_number, "did_number": did_number, "url": stream_url,
                                   "channel_vars": {"custom_parameters": custom}})
        except httpx.HTTPError as e:
            raise SmartpingError(f"call failed: {type(e).__name__}") from e
    if r.status_code >= 300:
        raise SmartpingError(f"call failed: HTTP {r.status_code} {r.text[:200]}")
    log.info("smartping outbound call to %s requested", mask(phone_number))
    try:
        return r.json() if r.content else {}
    except ValueError:
        return {"raw": r.text[:200]}
