"""Phone calls through Twilio (decision 74): webhook signature, call tokens, audio conversion, SMS.

Twilio Media Streams carry 8 kHz mu-law audio. Gemini Live takes 16 kHz PCM16 and speaks 24 kHz
PCM16, so audio is converted both ways here, in pure Python (no audioop: it is gone in Python 3.13).
"""

import array
import base64
import hashlib
import hmac
import logging
import re
import sys
import time
from uuid import UUID

import httpx
import jwt

from app.config import get_settings
from app.services.fields import mask

log = logging.getLogger("supportbot.twilio")
API = "https://api.twilio.com/2010-04-01"


# ---------- mu-law <-> PCM16 ----------
def _ulaw_decode(b: int) -> int:
    b = ~b & 0xFF
    sign, exp, mant = b & 0x80, (b >> 4) & 0x07, b & 0x0F
    v = ((mant << 3) + 0x84) << exp
    v -= 0x84
    return -v if sign else v


_SEG_END = (0x3F, 0x7F, 0xFF, 0x1FF, 0x3FF, 0x7FF, 0xFFF, 0x1FFF)


def _ulaw_encode(x: int) -> int:
    """G.711 mu-law on the 14-bit value (same results as the old audioop.lin2ulaw)."""
    v = x >> 2
    mask = 0xFF
    if v < 0:
        v, mask = -v, 0x7F
    v = min(v, 8159) + 0x21
    for seg, top in enumerate(_SEG_END):
        if v <= top:
            return ((seg << 4) | ((v >> (seg + 1)) & 0x0F)) ^ mask
    return 0x7F ^ mask


DECODE = [_ulaw_decode(i) for i in range(256)]
ENCODE = bytes(_ulaw_encode(i - 32768) for i in range(65536))  # index = sample + 32768
_SWAP = sys.byteorder != "little"


def _pcm(b: bytes) -> array.array:
    a = array.array("h")
    a.frombytes(b[: len(b) - len(b) % 2])
    if _SWAP:
        a.byteswap()
    return a


def _bytes(a: array.array) -> bytes:
    if _SWAP:
        a = array.array("h", a)
        a.byteswap()
    return a.tobytes()


class Inbound:
    """Caller audio: 8 kHz mu-law -> 16 kHz PCM16 (linear interpolation)."""

    def __init__(self):
        self.last = 0

    def convert(self, ulaw: bytes) -> bytes:
        out = array.array("h")
        last = self.last
        for byte in ulaw:
            v = DECODE[byte]
            out.append((last + v) // 2)
            out.append(v)
            last = v
        self.last = last
        return _bytes(out)


class Outbound:
    """Bot audio: 24 kHz PCM16 -> 8 kHz mu-law (average of 3 samples; leftovers carry to the next chunk)."""

    def __init__(self):
        self.rest = array.array("h")

    def convert(self, pcm24: bytes) -> bytes:
        a = self.rest + _pcm(pcm24)
        n = len(a) - len(a) % 3
        self.rest = a[n:]
        return bytes(ENCODE[(a[i] + a[i + 1] + a[i + 2]) // 3 + 32768] for i in range(0, n, 3))


class PcmInbound:
    """Caller audio: 8 kHz PCM16 -> 16 kHz PCM16 (for providers that stream linear audio)."""

    def __init__(self):
        self.last = 0

    def convert(self, pcm8: bytes) -> bytes:
        out = array.array("h")
        last = self.last
        for v in _pcm(pcm8):
            out.append((last + v) // 2)
            out.append(v)
            last = v
        self.last = last
        return _bytes(out)


class PcmOutbound:
    """Bot audio: 24 kHz PCM16 -> 8 kHz PCM16."""

    def __init__(self):
        self.rest = array.array("h")

    def convert(self, pcm24: bytes) -> bytes:
        a = self.rest + _pcm(pcm24)
        n = len(a) - len(a) % 3
        self.rest = a[n:]
        return _bytes(array.array("h", ((a[i] + a[i + 1] + a[i + 2]) // 3 for i in range(0, n, 3))))


# ---------- webhook signature and call token ----------
def signature_ok(auth_token: str, url: str, params: dict[str, str], header: str | None) -> bool:
    """X-Twilio-Signature: base64(HMAC-SHA1(auth token, url + every POST param name+value, sorted by name))."""
    if not header:
        return False
    data = url + "".join(k + params[k] for k in sorted(params))
    want = base64.b64encode(hmac.new(auth_token.encode(), data.encode(), hashlib.sha1).digest()).decode()
    return hmac.compare_digest(want, header)


def call_token(*, channel_id: UUID, conversation_id: UUID, caller: str) -> str:
    """Handed to Twilio inside the TwiML (a <Parameter>, not the URL); the stream must present it within 2 minutes."""
    now = int(time.time())
    return jwt.encode({"typ": "twilio_call", "ch": str(channel_id), "cv": str(conversation_id), "from": caller,
                       "iat": now, "exp": now + 120}, get_settings().jwt_secret, algorithm="HS256")


def read_call_token(token: str) -> dict | None:
    try:
        p = jwt.decode(token, get_settings().jwt_secret, algorithms=["HS256"])
    except jwt.PyJWTError:
        return None
    return p if p.get("typ") == "twilio_call" else None


def local_number(e164: str) -> str:
    """+919876543210 -> 9876543210 (what Indian mobile fields expect); other numbers keep their digits."""
    d = re.sub(r"\D", "", e164 or "")
    return d[2:] if len(d) == 12 and d.startswith("91") else d


# ---------- SMS ----------
class TwilioError(Exception):
    pass


async def send_sms(*, account_sid: str, auth_token: str, from_: str, to: str, body: str) -> str:
    async with httpx.AsyncClient(timeout=15) as c:
        try:
            r = await c.post(f"{API}/Accounts/{account_sid}/Messages.json", auth=(account_sid, auth_token),
                             data={"From": from_, "To": to, "Body": body[:1500]})
        except httpx.HTTPError as e:
            raise TwilioError(f"SMS failed: {type(e).__name__}") from e
    if r.status_code >= 300:
        try:
            msg = r.json().get("message")
        except ValueError:
            msg = r.text[:200]
        raise TwilioError(f"SMS failed: HTTP {r.status_code} {msg}")
    log.info("SMS (twilio) to %s sent", mask(to))
    return r.json().get("sid", "")
