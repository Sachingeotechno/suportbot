"""SMS adapter (design §9 OTP, §15 'notifications (webhook/SMS)').

Only the `console` provider exists for now (DECISIONS 50): it logs the message with the number
masked and keeps the last messages in memory (the worker process), so dev and tests can read
them. A real provider (e.g. MSG91 with DLT templates) plugs in behind send_sms().
"""

import logging
from collections import deque

from app.config import get_settings
from app.services.fields import mask

log = logging.getLogger("supportbot.sms")
OUTBOX: deque[dict] = deque(maxlen=200)


class SMSError(Exception):
    pass


async def send_sms(to: str, text: str) -> None:
    provider = get_settings().sms_provider
    if provider == "console":
        OUTBOX.append({"to": to, "text": text})
        log.info("SMS (console) to %s: %s", mask(to), text)
        return
    raise SMSError(f"unknown SMS provider {provider!r}")
