"""Server side of every tool call (design §7): permission check, validation, slot filling,
confirmation gating and execution. The LLM proposes; this module decides.

Conversation state used here (conversation.state):
  pending_action = {id, action, args, status: collecting|awaiting_confirmation, summary, expires_at}
  last_executed  = {id, action, result}
"""

import hashlib
import hmac
import re
import secrets as pysecrets
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import func, select

from app.db import session_scope
from app.engine.actions import ActionCtx, find_own, load_refs, public_view, run, summary, validate_args
from app.engine.tool_factory import Binding
from app.llm import LLMError, ToolCall
from app.models import Record
from app.rag.retrieve import search
from app.services.fields import FieldError, ask_of, coerce, display_key, label_of, resolve_reference

PENDING_TTL = timedelta(minutes=10)
OTP_TTL = timedelta(minutes=5)
OTP_MAX_ATTEMPTS = 3
OTP_RE = re.compile(r"(?<!\d)(\d{6})(?!\d)")


@dataclass
class Turn:
    """Everything one user turn needs; also collects UI output (buttons, token card)."""
    org_id: UUID
    bot_id: UUID
    conversation_id: UUID
    snapshot: dict
    state: dict
    lang: str
    embedder: object = None
    cites: object = None
    buttons: list = field(default_factory=list)
    record: dict | None = None
    handoff: str | None = None   # reason, set by handoff_to_human
    channel: str = "widget"

    @property
    def cfg(self) -> dict:
        return self.snapshot["config"]

    @property
    def entities_by_id(self) -> dict:
        return {e["id"]: e for e in self.snapshot.get("entities") or []}

    def action_ctx(self, s, action: dict, *, key: str | None = None) -> ActionCtx:
        return ActionCtx(s=s, org_id=self.org_id, bot_id=self.bot_id, action=action, entities_by_id=self.entities_by_id,
                         tz=self.cfg.get("timezone") or "Asia/Kolkata", lang=self.lang if self.lang in ("en", "hi") else "en",
                         created_via="bot", conversation_id=self.conversation_id, idempotency_key=key)


def new_pending_id() -> str:
    return "pa_" + pysecrets.token_hex(6)


def expired(p: dict) -> bool:
    return datetime.fromisoformat(p["expires_at"]) < datetime.now(UTC)


def confirm_buttons(turn: Turn, pid: str) -> None:
    hi = turn.lang == "hi"
    turn.buttons = [{"label": "पुष्टि करें" if hi else "Confirm", "payload": f"confirm:{pid}"},
                    {"label": "बदलें" if hi else "Edit", "payload": f"edit:{pid}"}]


def token_card(turn: Turn, action: dict, result: dict) -> None:
    if result.get("status") == "success":
        fields = result.get("record") or {}
        entity = turn.entities_by_id.get(str(action.get("entity_id"))) or {}
        # Ordered, labelled lines for the card; jsonb does not keep key order.
        lines = [[label_of(f, turn.lang), str(fields[f["key"]])] for f in entity.get("fields") or []
                 if f["type"] != "token" and fields.get(f["key"]) not in (None, "")]
        turn.record = {"action": action["name"], "ref_code": result.get("ref_code"), "fields": fields,
                       "lines": lines[:6], "message": result.get("message")}


async def execute_tool(call: ToolCall, bindings: dict[str, Binding], turn: Turn) -> dict:
    b = bindings.get(call.name)
    if b is None:
        return {"status": "error", "message": f"tool {call.name} is not available"}
    args = call.args if isinstance(call.args, dict) else {}
    if b.kind == "search":
        return await _search(args, turn)
    if b.kind == "list":
        return await _list(b.entity, args, turn)
    if b.kind == "lookup":
        async with session_scope(org_id=turn.org_id) as s:
            return await run(turn.action_ctx(s, b.action), args, "precheck")
    if b.kind == "check":
        async with session_scope(org_id=turn.org_id) as s:
            r = await run(turn.action_ctx(s, b.action), args, "precheck")
            r.pop("data", None)
            return r
    if b.kind == "status":
        return await _status(b.action, args, turn)
    if b.kind == "handoff":
        return _handoff(args, turn)
    if b.kind == "external":
        from app.connectors.run import run_external

        return await run_external(turn.org_id, turn.bot_id, b.action, args)
    return await _write(b.action, args, turn)


def _handoff(args: dict, turn: Turn) -> dict:
    h = turn.cfg.get("handoff") or {}
    turn.handoff = str(args.get("reason") or "user asked for a person")[:300]
    if turn.channel == "playground":
        return {"status": "success", "message": "(Playground) In a live chat this hands the conversation to your team."}
    parts = ["A staff member has been notified and will reply here."]
    if h.get("business_hours"):
        parts.append(f"Staff are available {h['business_hours']}.")
    if h.get("contact"):
        parts.append(f"You can also reach us at {h['contact']}.")
    return {"status": "success", "message": " ".join(parts),
            "instructions": "Tell the user a person will continue the chat; do not promise a time."}


async def _search(args: dict, turn: Turn) -> dict:
    query = str(args.get("query") or "").strip()
    if not query or turn.embedder is None:
        return {"status": "ok", "results": [], "note": "no documents to search"}
    rag = turn.cfg["rag"]
    try:
        async with session_scope(org_id=turn.org_id) as s:
            hits = await search(s, bot_id=turn.bot_id, query=query, provider=turn.embedder, top_k=rag["top_k"], min_score=rag["min_score"])
    except LLMError as e:
        return {"status": "error", "message": f"search failed: {e}"}
    numbered = turn.cites.add(hits)
    if not numbered:
        return {"status": "ok", "results": [], "note": "nothing relevant found in the documents"}
    return {"status": "ok", "results": [{"n": n, "source": h.label, "text": h.content} for n, h in numbered]}


async def _list(entity: dict, args: dict, turn: Turn) -> dict:
    by_id = turn.entities_by_id
    tz = turn.cfg.get("timezone") or "Asia/Kolkata"
    try:
        limit = max(1, min(20, int(args.get("limit") or 10)))
    except (TypeError, ValueError):
        limit = 10
    async with session_scope(org_id=turn.org_id) as s:
        stmt = select(Record).where(Record.entity_id == UUID(entity["id"]))
        for f in entity["fields"]:
            v = args.get(f["key"])
            if v in (None, "", []) or not f["visible_to_bot"] or f["pii"]:
                continue
            if f["type"] == "reference":
                rec = await resolve_reference(s, f, v, ref_entity=by_id.get(f["ref_entity_id"]))
                if rec is None:
                    return {"status": "ok", "count": 0, "items": [], "note": f"no {label_of(f)} matches {v!r}"}
                stmt = stmt.where(Record.data[f["key"]].astext == str(rec.id))
            elif f["type"] == "enum" and (f.get("validation") or {}).get("multiple"):
                for x in v if isinstance(v, list) else [v]:
                    stmt = stmt.where(func.lower(Record.data[f["key"]].astext).contains(str(x).lower()))
            else:
                try:
                    val = coerce({**f, "validation": {}}, v, tz)
                except FieldError:
                    continue
                stmt = stmt.where(func.lower(Record.data[f["key"]].astext) == str(val).lower())
        if args.get("q"):
            from sqlalchemy import Text, cast
            stmt = stmt.where(cast(Record.data, Text).ilike(f"%{str(args['q'])[:100]}%"))
        total = await s.scalar(select(func.count()).select_from(stmt.subquery()))
        dk = display_key(entity)
        order = Record.data[dk].astext if dk else Record.created_at
        rows = (await s.scalars(stmt.order_by(order).limit(limit))).all()
        ac = turn.action_ctx(s, {"name": f"list_{entity['key']}", "type": "list", "entity_id": entity["id"], "config": {}})
        items = []
        for r in rows:
            ac.refs = {}
            await load_refs(ac, r.data)
            items.append(public_view(ac, r.data))
    return {"status": "ok", "count": total, "items": items, **({"note": f"showing {len(items)} of {total}"} if total > len(items) else {})}


def _pending_for(turn: Turn, name: str) -> dict | None:
    p = turn.state.get("pending_action")
    return p if p and p.get("action") == name else None


async def _write(action: dict, args: dict, turn: Turn) -> dict:
    """Slot filling -> pre-check -> needs_confirmation (or execute when no confirmation is required)."""
    prev = _pending_for(turn, action["name"])
    merged = {**(prev["args"] if prev else {}), **{k: v for k, v in args.items() if v not in (None, "", [])}}
    pid = prev["id"] if prev else new_pending_id()
    async with session_scope(org_id=turn.org_id) as s:
        ac = turn.action_ctx(s, action)
        clean, errors, missing = await validate_args(ac, merged, require_all=False)
        await load_refs(ac, clean)
        shown = summary(ac, clean)
        fields = {f["key"]: f for f in ac.entity["fields"]}
        invalid = {k: v for k, v in errors.items() if k not in missing}
        base = {"id": pid, "action": action["name"], "args": clean, "summary": shown,
                "expires_at": (datetime.now(UTC) + PENDING_TTL).isoformat()}
        if missing or invalid:
            turn.state["pending_action"] = {**base, "status": "collecting"}
            return {"status": "incomplete",
                    "missing": [{"key": k, "ask": ask_of(fields[k], ac.lang)} for k in missing],
                    "invalid": [{"key": k, "error": v, "ask": ask_of(fields[k], ac.lang)} for k, v in invalid.items()],
                    "collected": shown}
        if not action.get("requires_confirmation", True):
            ac.idempotency_key = pid
            result = await run(ac, clean, "execute")
            return _after_execute(turn, action, pid, result)
        pre = await run(ac, clean, "precheck")
    if pre["status"] != "ok":
        turn.state["pending_action"] = {**base, "status": "collecting"}
        pre.pop("data", None)
        return pre
    turn.state["pending_action"] = {**base, "status": "awaiting_confirmation", "summary": pre["summary"]}
    confirm_buttons(turn, pid)
    return {"status": "needs_confirmation", "summary": pre["summary"],
            "instructions": "Show this summary to the user and ask them to confirm (they can tap Confirm or say yes). Do not say it is booked yet."}


async def _status(action: dict, args: dict, turn: Turn) -> dict:
    async with session_scope(org_id=turn.org_id) as s:
        ac = turn.action_ctx(s, action)
        pre = await run(ac, args, "precheck")
        if pre["status"] != "ok":
            return pre
        rec = await find_own(ac, args)
        if not action.get("requires_confirmation", True):
            ac.idempotency_key = new_pending_id()
            return _after_execute(turn, action, ac.idempotency_key, await run(ac, args, "execute"))
    pid = new_pending_id()
    shown = f"{action['name'].replace('_', ' ').capitalize()}: {rec.ref_code}"
    view = pre.get("record") or {}
    if view:
        shown += " (" + ", ".join(f"{v}" for v in list(view.values())[:4]) + ")"
    turn.state["pending_action"] = {"id": pid, "action": action["name"], "args": args, "status": "awaiting_confirmation",
                                    "summary": shown, "expires_at": (datetime.now(UTC) + PENDING_TTL).isoformat()}
    confirm_buttons(turn, pid)
    return {"status": "needs_confirmation", "summary": shown,
            "instructions": "Show this to the user and ask them to confirm. Do not say it is done yet."}


def _after_execute(turn: Turn, action: dict, pid: str, result: dict) -> dict:
    result.pop("data", None)
    if result.get("status") == "success":
        turn.state.pop("pending_action", None)
        turn.state["last_executed"] = {"id": pid, "action": action["name"], "result": result}
        token_card(turn, action, result)
    return result


def action_by_name(turn: Turn, bindings: dict[str, Binding], name: str) -> dict | None:
    b = bindings.get(name)
    return b.action if b else None


async def execute_pending(turn: Turn, bindings: dict[str, Binding]) -> dict:
    """The user confirmed: run the stored action with the stored args (no LLM involved)."""
    p = turn.state["pending_action"]
    action = action_by_name(turn, bindings, p["action"])
    if action is None:
        turn.state.pop("pending_action", None)
        return {"status": "failed", "message": "This action is no longer available."}
    async with session_scope(org_id=turn.org_id) as s:
        ac = turn.action_ctx(s, action, key=p["id"])
        result = await run(ac, p["args"], "execute")
    if result.get("status") != "success":
        # Keep what was collected so the user can change e.g. the date and try again.
        turn.state["pending_action"] = {**p, "status": "collecting"}
        result.pop("data", None)
        return result
    return _after_execute(turn, action, p["id"], result)


# ---------- OTP (verify_otp in the action config; design §9 'Lookup and cancel') ----------

def _otp_hash(pid: str, code: str) -> str:
    from app.config import get_settings

    return hmac.new(get_settings().jwt_secret.encode(), f"{pid}:{code}".encode(), hashlib.sha256).hexdigest()


def otp_field(action: dict | None) -> str | None:
    return (((action or {}).get("config") or {}).get("verify_otp") or {}).get("field")


async def start_otp(turn: Turn, action: dict) -> dict:
    """Send a one-time code by SMS to the action's phone field; the pending action waits for it."""
    from app.models import Job
    from app.services.fields import mask

    p = turn.state["pending_action"]
    phone = str(p["args"].get(otp_field(action)) or "").strip()
    if not phone:
        return {"status": "failed", "message": "There is no phone number to send the verification code to."}
    code = f"{pysecrets.randbelow(10**6):06d}"
    turn.state["pending_action"] = {**p, "status": "awaiting_otp",
                                    "otp": {"hash": _otp_hash(p["id"], code), "attempts": 0,
                                            "expires_at": (datetime.now(UTC) + OTP_TTL).isoformat()}}
    name = turn.snapshot["bot"].get("name") or "SupportBot"
    async with session_scope(org_id=turn.org_id) as s:
        s.add(Job(kind="notify_sms", payload={"org_id": str(turn.org_id), "to": phone,
                                              "text": f"{code} is your verification code for {name}. It is valid for 5 minutes."}))
    return {"status": "otp_sent", "to": mask(phone)}


def check_otp(turn: Turn, text: str) -> str | None:
    """'ok' | 'wrong' | 'locked' | 'expired', or None when the text holds no 6-digit code."""
    p = turn.state["pending_action"]
    m = OTP_RE.search(text or "")
    if not m:
        return None
    otp = dict(p.get("otp") or {})
    if datetime.fromisoformat(otp["expires_at"]) < datetime.now(UTC):
        return "expired"
    if hmac.compare_digest(otp["hash"], _otp_hash(p["id"], m.group(1))):
        turn.state["pending_action"] = {**{k: v for k, v in p.items() if k != "otp"}, "status": "awaiting_confirmation", "otp_verified": True}
        return "ok"
    otp["attempts"] = otp.get("attempts", 0) + 1
    if otp["attempts"] >= OTP_MAX_ATTEMPTS:
        turn.state.pop("pending_action", None)
        return "locked"
    turn.state["pending_action"] = {**p, "otp": otp}
    return "wrong"


async def reconfirm(turn: Turn, bindings: dict[str, Binding]) -> dict:
    """An expired confirmation: re-check with fresh data and ask again."""
    p = turn.state["pending_action"]
    action = action_by_name(turn, bindings, p["action"])
    if action is None:
        turn.state.pop("pending_action", None)
        return {"status": "failed", "message": "This action is no longer available."}
    turn.state["pending_action"] = {**p, "status": "collecting"}
    if bindings[p["action"]].kind == "status":
        return await _status(action, p["args"], turn)
    return await _write(action, {}, turn)
