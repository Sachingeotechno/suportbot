"""notify_sms job: outbox for the notify step (channel sms) and OTP codes."""

from app.channels.sms import send_sms


async def notify_sms(payload: dict, attempt: int) -> None:
    await send_sms(payload["to"], payload["text"][:640])
