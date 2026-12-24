"""Channels & keys (design §10): widget settings, API keys, WhatsApp."""

import secrets as pysecrets
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import ValidationError
from sqlalchemy import select

from app.deps import OrgContext, require, tenant_session
from app.errors import AppError
from app.models import ApiKey, Channel, Secret
from app.schemas.channels import (
    ApiKeyCreate,
    ApiKeyCreated,
    ApiKeyOut,
    ApiKeyUpdate,
    WEBHOOKS,
    OutboundCallIn,
    PhoneIn,
    PhoneOut,
    WhatsAppIn,
    WhatsAppOut,
    WidgetSettings,
)
from app.services import audit, bots, channels

router = APIRouter(tags=["channels"])
Viewer = Annotated[OrgContext, Depends(require("viewer"))]
Editor = Annotated[OrgContext, Depends(require("editor"))]
Admin = Annotated[OrgContext, Depends(require("org_admin"))]


@router.get("/bots/{bot_id}/widget", response_model=WidgetSettings)
async def get_widget(bot_id: UUID, ctx: Viewer):
    async with tenant_session(ctx) as s:
        return channels.widget_settings(await bots.get_bot(s, ctx.org_id, bot_id))


@router.patch("/bots/{bot_id}/widget", response_model=WidgetSettings)
async def update_widget(bot_id: UUID, body: dict, ctx: Editor):
    async with tenant_session(ctx) as s:
        bot = await bots.get_bot(s, ctx.org_id, bot_id)
        try:
            new = WidgetSettings.model_validate({**channels.widget_settings(bot), **body}).model_dump()
        except ValidationError as e:
            raise AppError(422, "validation_error", "invalid widget settings",
                           {".".join(map(str, err["loc"])): err["msg"] for err in e.errors()}) from e
        bot.widget = new
        await audit.log(s, action="bot.widget", org_id=ctx.org_id, user_id=ctx.user.id, target_type="bot", target_id=bot.id, diff=body, ip=ctx.ip)
        return new


@router.get("/bots/{bot_id}/api-keys", response_model=list[ApiKeyOut])
async def list_keys(bot_id: UUID, ctx: Editor):
    async with tenant_session(ctx) as s:
        bot = await bots.get_bot(s, ctx.org_id, bot_id)
        return (await s.scalars(select(ApiKey).where(ApiKey.bot_id == bot.id).order_by(ApiKey.created_at.desc()))).all()


@router.post("/bots/{bot_id}/api-keys", response_model=ApiKeyCreated, status_code=201)
async def create_key(bot_id: UUID, body: ApiKeyCreate, ctx: Editor):
    if body.kind == "server" and not ctx.has("org_admin"):
        from app.errors import forbidden

        raise forbidden("server keys require org_admin")
    async with tenant_session(ctx) as s:
        bot = await bots.get_bot(s, ctx.org_id, bot_id)
        k, raw = await channels.create_key(s, bot, kind=body.kind, allowed_origins=body.allowed_origins, actor=ctx.user.id, ip=ctx.ip)
        return {**ApiKeyOut.model_validate(k).model_dump(), "key": raw}


@router.patch("/api-keys/{key_id}", response_model=ApiKeyOut)
async def update_key(key_id: UUID, body: ApiKeyUpdate, ctx: Editor):
    async with tenant_session(ctx) as s:
        k = await channels.get_key(s, ctx.org_id, key_id)
        k.allowed_origins = body.allowed_origins
        await audit.log(s, action="api_key.update", org_id=ctx.org_id, user_id=ctx.user.id, target_type="api_key", target_id=k.id,
                        diff={"allowed_origins": body.allowed_origins}, ip=ctx.ip)
        await s.flush()
        await s.refresh(k)
        return k


@router.delete("/api-keys/{key_id}", status_code=204)
async def revoke_key(key_id: UUID, ctx: Editor):
    async with tenant_session(ctx) as s:
        await channels.revoke(s, await channels.get_key(s, ctx.org_id, key_id), actor=ctx.user.id, ip=ctx.ip)


def _wa_out(ch: Channel | None) -> WhatsAppOut:
    if ch is None:
        return WhatsAppOut(configured=False)
    c = ch.config
    return WhatsAppOut(configured=True, phone_number_id=c.get("phone_number_id"), access_token_secret=c.get("access_token_secret"),
                       app_secret_secret=c.get("app_secret_secret"), verify_token=c.get("verify_token"), enabled=ch.enabled)


@router.get("/bots/{bot_id}/channels/whatsapp", response_model=WhatsAppOut)
async def get_whatsapp(bot_id: UUID, ctx: Editor):
    async with tenant_session(ctx) as s:
        bot = await bots.get_bot(s, ctx.org_id, bot_id)
        return _wa_out(await s.scalar(select(Channel).where(Channel.bot_id == bot.id, Channel.kind == "whatsapp")))


@router.put("/bots/{bot_id}/channels/whatsapp", response_model=WhatsAppOut)
async def put_whatsapp(bot_id: UUID, body: WhatsAppIn, ctx: Admin):
    async with tenant_session(ctx) as s:
        bot = await bots.get_bot(s, ctx.org_id, bot_id)
        for field, kind in (("access_token_secret", "api_token"), ("app_secret_secret", "webhook_secret")):
            name = getattr(body, field)
            sec = await s.scalar(select(Secret).where(Secret.org_id == ctx.org_id, Secret.name == name))
            if sec is None or sec.kind != kind:
                raise AppError(422, "validation_error", "invalid secret", {field: f"needs a {kind} secret named {name!r}"})
        from app.db import session_scope

        async with session_scope(bypass=True) as g:  # phone number ids are unique across all orgs
            taken = await g.scalar(select(Channel.bot_id).where(Channel.kind == "whatsapp",
                                                                Channel.config["phone_number_id"].astext == body.phone_number_id))
        if taken and taken != bot.id:
            raise AppError(409, "conflict", "this WhatsApp number is connected to another bot", {"phone_number_id": "already connected"})
        ch = await s.scalar(select(Channel).where(Channel.bot_id == bot.id, Channel.kind == "whatsapp"))
        cfg = {"phone_number_id": body.phone_number_id, "access_token_secret": body.access_token_secret,
               "app_secret_secret": body.app_secret_secret,
               "verify_token": (ch.config.get("verify_token") if ch else None) or pysecrets.token_urlsafe(24)}
        if ch is None:
            ch = Channel(org_id=ctx.org_id, bot_id=bot.id, kind="whatsapp", config=cfg, enabled=body.enabled)
            s.add(ch)
        else:
            ch.config, ch.enabled = cfg, body.enabled
        await s.flush()
        await audit.log(s, action="channel.whatsapp", org_id=ctx.org_id, user_id=ctx.user.id, target_type="bot", target_id=bot.id,
                        diff={"phone_number_id": body.phone_number_id, "enabled": body.enabled}, ip=ctx.ip)
        return _wa_out(ch)


@router.delete("/bots/{bot_id}/channels/whatsapp", status_code=204)
async def delete_whatsapp(bot_id: UUID, ctx: Admin):
    async with tenant_session(ctx) as s:
        bot = await bots.get_bot(s, ctx.org_id, bot_id)
        ch = await s.scalar(select(Channel).where(Channel.bot_id == bot.id, Channel.kind == "whatsapp"))
        if ch is not None:
            await s.delete(ch)
            await audit.log(s, action="channel.whatsapp.delete", org_id=ctx.org_id, user_id=ctx.user.id, target_type="bot", target_id=bot.id,
                            diff={}, ip=ctx.ip)


# ---- phone calls through Twilio (decision 74), Plivo (78) or Smartping (81) ----
def _phone_out(ch: Channel | None) -> PhoneOut:
    if ch is None:
        return PhoneOut(configured=False)
    c = ch.config
    provider = c.get("provider") or "twilio"
    return PhoneOut(configured=True, provider=provider, webhook_path=WEBHOOKS[provider], account_sid=c.get("account_sid"),
                    auth_id=c.get("auth_id"), auth_token_secret=c.get("auth_token_secret"),
                    phone_number=c.get("phone_number"), sms_after_booking=c.get("sms_after_booking", True),
                    public_url=c.get("public_url"), api_base_url=c.get("api_base_url"), transfer_type=c.get("transfer_type") or "none",
                    transfer_queue_id=c.get("transfer_queue_id"), transfer_number=c.get("transfer_number"),
                    stream_key=c.get("stream_key"), enabled=ch.enabled)


@router.get("/bots/{bot_id}/channels/phone", response_model=PhoneOut)
async def get_phone(bot_id: UUID, ctx: Editor):
    async with tenant_session(ctx) as s:
        bot = await bots.get_bot(s, ctx.org_id, bot_id)
        return _phone_out(await s.scalar(select(Channel).where(Channel.bot_id == bot.id, Channel.kind == "phone")))


def _check_phone(body: PhoneIn) -> None:
    errs = {}
    if body.provider == "twilio" and not body.account_sid:
        errs["account_sid"] = "the Twilio Account SID is required"
    if body.provider == "plivo" and not body.auth_id:
        errs["auth_id"] = "the Plivo Auth ID is required"
    if body.provider in ("twilio", "plivo") and not body.auth_token_secret:
        errs["auth_token_secret"] = "choose the secret that holds the auth token"
    if body.provider == "smartping":
        if body.transfer_type == "queue" and not body.transfer_queue_id:
            errs["transfer_queue_id"] = "the InTalk queue id is required for a queue transfer"
        if body.transfer_type == "external_number" and not body.transfer_number:
            errs["transfer_number"] = "the number to transfer to is required"
        if body.api_base_url and not body.auth_token_secret:
            errs["auth_token_secret"] = "outbound calls need the Smartping API token (an api_token secret)"
    if errs:
        raise AppError(422, "validation_error", "invalid request", errs)


@router.put("/bots/{bot_id}/channels/phone", response_model=PhoneOut)
async def put_phone(bot_id: UUID, body: PhoneIn, ctx: Admin):
    _check_phone(body)
    async with tenant_session(ctx) as s:
        bot = await bots.get_bot(s, ctx.org_id, bot_id)
        if body.auth_token_secret:
            sec = await s.scalar(select(Secret).where(Secret.org_id == ctx.org_id, Secret.name == body.auth_token_secret))
            if sec is None or sec.kind != "api_token":
                raise AppError(422, "validation_error", "invalid secret",
                               {"auth_token_secret": f"needs an api_token secret named {body.auth_token_secret!r}"})
        from app.db import session_scope

        async with session_scope(bypass=True) as g:  # a number can ring only one bot
            taken = await g.scalar(select(Channel.bot_id).where(Channel.kind == "phone",
                                                                Channel.config["phone_number"].astext == body.phone_number))
        if taken and taken != bot.id:
            raise AppError(409, "conflict", "this phone number is connected to another bot", {"phone_number": "already connected"})
        ch = await s.scalar(select(Channel).where(Channel.bot_id == bot.id, Channel.kind == "phone"))
        keep = {"twilio": {"account_sid"}, "plivo": {"auth_id"}, "smartping": {"api_base_url", "transfer_type", "transfer_queue_id", "transfer_number"}}
        drop = {"account_sid", "auth_id", "api_base_url", "transfer_type", "transfer_queue_id", "transfer_number"} - keep[body.provider]
        cfg = body.model_dump(exclude={"enabled", "rotate_stream_key", *drop})
        cfg["public_url"] = (body.public_url or "").rstrip("/") or None
        if body.provider == "smartping":
            cfg["sms_after_booking"] = False  # Smartping's voice API has no SMS
            old = (ch.config.get("stream_key") if ch is not None and ch.config.get("provider") == "smartping" else None)
            cfg["stream_key"] = pysecrets.token_urlsafe(24) if body.rotate_stream_key or not old else old
        if ch is None:
            ch = Channel(org_id=ctx.org_id, bot_id=bot.id, kind="phone", config=cfg, enabled=body.enabled)
            s.add(ch)
        else:
            ch.config, ch.enabled = cfg, body.enabled
        await s.flush()
        await audit.log(s, action="channel.phone", org_id=ctx.org_id, user_id=ctx.user.id, target_type="bot", target_id=bot.id,
                        diff={"provider": body.provider, "phone_number": body.phone_number, "sms_after_booking": cfg.get("sms_after_booking"),
                              "enabled": body.enabled, **({"stream_key_rotated": True} if body.rotate_stream_key else {})}, ip=ctx.ip)
        return _phone_out(ch)


@router.post("/bots/{bot_id}/channels/phone/call")
async def outbound_call(bot_id: UUID, body: OutboundCallIn, ctx: Editor):
    """Smartping only: ring a customer; when they answer, the bot talks to them (decision 81)."""
    from app.channels.smartping import SmartpingError, call_customer, e164
    from app.channels.whatsapp import _secret
    from app.config import get_settings
    from app.services.fields import mask

    async with tenant_session(ctx) as s:
        bot = await bots.get_bot(s, ctx.org_id, bot_id)
        ch = await s.scalar(select(Channel).where(Channel.bot_id == bot.id, Channel.kind == "phone"))
        if ch is None or ch.config.get("provider") != "smartping" or not ch.enabled:
            raise AppError(409, "conflict", "outbound calls need an enabled Smartping phone connection")
        if bot.status != "live" or bot.published_version_id is None:
            raise AppError(409, "conflict", "publish the bot and set it live first")
        c = ch.config
        base = (c.get("public_url") or get_settings().public_base_url or "").rstrip("/")
        if not c.get("api_base_url") or not c.get("auth_token_secret"):
            raise AppError(422, "validation_error", "invalid request", {"api_base_url": "add the Smartping API host and token on the phone card"})
        if not base.startswith("https://"):
            raise AppError(422, "validation_error", "invalid request", {"public_url": "set the public https address of this server on the phone card"})
        token = await _secret(ctx.org_id, c["auth_token_secret"])
        number = e164(body.phone_number)
        custom = {"customer_number": number, "First_Name": (body.name or "").split(" ")[0], "Last_Name": " ".join((body.name or "").split(" ")[1:]),
                  "purpose": body.purpose or ""}
        stream = base.replace("https://", "wss://") + WEBHOOKS["smartping"] + c["stream_key"]
        try:
            res = await call_customer(api_base_url=c["api_base_url"], api_token=token or "", did_number=c["phone_number"],
                                      phone_number=number.lstrip("+").removeprefix("91") if number.startswith("+91") else number.lstrip("+"),
                                      stream_url=stream, custom={k: v for k, v in custom.items() if v})
        except SmartpingError as e:
            raise AppError(502, "provider_error", str(e)) from e
        await audit.log(s, action="channel.phone.call", org_id=ctx.org_id, user_id=ctx.user.id, target_type="bot", target_id=bot.id,
                        diff={"to": mask(number), "purpose": body.purpose or ""}, ip=ctx.ip)
        return {"status": "requested", "to": number, "provider_response": res}


@router.delete("/bots/{bot_id}/channels/phone", status_code=204)
async def delete_phone(bot_id: UUID, ctx: Admin):
    async with tenant_session(ctx) as s:
        bot = await bots.get_bot(s, ctx.org_id, bot_id)
        ch = await s.scalar(select(Channel).where(Channel.bot_id == bot.id, Channel.kind == "phone"))
        if ch is not None:
            await s.delete(ch)
            await audit.log(s, action="channel.phone.delete", org_id=ctx.org_id, user_id=ctx.user.id, target_type="bot", target_id=bot.id,
                            diff={}, ip=ctx.ip)
