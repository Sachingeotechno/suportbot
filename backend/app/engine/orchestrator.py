"""The per-message loop (design §7). Generic: everything domain-specific comes from the snapshot.

No DB transaction is held while the LLM streams: each step opens a short one.
Yields (event, data) pairs that the API layer turns into SSE.
"""

import asyncio
import json
import re
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select

from app.config import get_settings
from app.db import session_scope
from app.engine.language import detect, is_no, is_short_confirmation, is_yes
from app.engine.prompt_builder import build_system_prompt
from app.engine.tool_executor import (Turn, action_by_name, check_otp, execute_pending, execute_tool, expired, otp_field, reconfirm,
                                      start_otp, token_card)
from app.engine.tool_factory import Binding, build_toolset
from app.services.bots import has_ready_knowledge, with_knowledge
from app.llm import LLMError, LLMProvider, TextDelta, ToolCall, ToolCallEvent, Usage
from app.models import Conversation, Message
from app.rag.retrieve import Hit, search
from app.services.live import publish
from app import metrics
from app.services import usage as usage_svc
from app.services.llm_keys import chat_provider, embedding_provider

HISTORY = 12
UNANSWERED_MIN_WORDS = 3
MAX_TOOL_ITERATIONS = 5
REFERENTIAL = re.compile(r"\b(it|its|it's|that|this|those|these|they|them|their|there|same|uska|iska|unka|woh|wo|ye|yeh|vaha|wahan)\b", re.I)
CITE = re.compile(r"\[(\d{1,2})\]")


class Citations:
    """Numbered context blocks for one turn; [n] in the reply refers to these."""

    def __init__(self) -> None:
        self.hits: list[Hit] = []

    def add(self, hits: list[Hit]) -> list[tuple[int, Hit]]:
        out = []
        for h in hits:
            existing = next((i for i, x in enumerate(self.hits) if x.chunk_id == h.chunk_id), None)
            if existing is None:
                self.hits.append(h)
                existing = len(self.hits) - 1
            out.append((existing + 1, h))
        return out

    def used(self, reply: str) -> list[dict]:
        seen, out = set(), []
        for m in CITE.finditer(reply):
            n = int(m.group(1))
            if 1 <= n <= len(self.hits) and n not in seen:
                seen.add(n)
                h = self.hits[n - 1]
                out.append({"n": n, "title": h.title, "page": h.metadata.get("page"), "source_id": str(h.source_id)})
        return out


async def _stream_llm(provider: LLMProvider, **kwargs) -> AsyncIterator:
    """Call the LLM with the design's 30 s budget and one retry (only if nothing was emitted yet).

    The deadline is enforced per read with wait_for, never across a `yield`, so a timeout can
    only cancel the provider call, not the consumer writing SSE to the client.
    """
    budget = get_settings().llm_timeout_s
    for attempt in (1, 2):
        emitted = False
        it = provider.chat(**kwargs).__aiter__()
        deadline = time.monotonic() + budget
        try:
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError
                try:
                    ev = await asyncio.wait_for(it.__anext__(), remaining)
                except StopAsyncIteration:
                    return
                emitted = True
                yield ev
        except (LLMError, TimeoutError) as e:
            retryable = isinstance(e, TimeoutError) or e.retryable
            if attempt == 2 or emitted or not retryable:
                raise LLMError(str(e) or "LLM timeout") from e
        finally:
            await it.aclose()


async def _rewrite_query(provider: LLMProvider, history: list[dict], text: str) -> str:
    """Make a follow-up ("what about its timing?") standalone for retrieval: one cheap call."""
    convo = "\n".join(f"{m['role']}: {m['content'][:300]}" for m in history[-4:])
    out = ""
    async for ev in _stream_llm(
        provider,
        system="Rewrite the user's last message as a short standalone search query using the conversation. Reply with the query only.",
        messages=[{"role": "user", "content": f"Conversation:\n{convo}\n\nLast message: {text}"}],
        temperature=0,
        max_tokens=60,
    ):
        if isinstance(ev, TextDelta):
            out += ev.text
    return out.strip().strip('"')[:300] or text


async def _confirmation_step(turn: Turn, bindings: dict[str, Binding], text: str, payload: str | None, debug: dict) -> str | None:
    """Confirmation protocol (design §7): handle Confirm/Edit buttons and yes/no replies to a pending
    action BEFORE the LLM runs. Returns a note for the system prompt, or None."""
    p = turn.state.get("pending_action")
    payload = (payload or "").strip()
    kind, _, pid = payload.partition(":")
    if kind == "confirm" and (not p or p["id"] != pid):
        last = turn.state.get("last_executed")
        if last and last["id"] == pid:  # double tap on Confirm: same answer, nothing new is written
            debug["confirmation"] = "replayed"
            return f"The user's {last['action']} was already completed earlier: {json.dumps(last['result'], ensure_ascii=False)}"
        return "That confirmation is no longer valid. Ask the user if they still want to go ahead."
    if not p:
        return None
    awaiting = p.get("status") == "awaiting_confirmation"
    if p.get("status") == "awaiting_otp" and not payload:
        res = check_otp(turn, text)
        debug["confirmation"] = f"otp_{res}" if res else "otp_waiting"
        if res == "ok":
            return await _execute_confirmed(turn, bindings, debug)
        if res == "wrong":
            return "The verification code the user typed is wrong. Ask them to check the SMS and type the 6-digit code again."
        if res == "locked":
            return "The user typed a wrong verification code too many times, so the request was cancelled and nothing was saved."
        action = action_by_name(turn, bindings, p["action"])
        if res == "expired" or re.search(r"\b(resend|again|nahi aaya|nahin aaya|not received)\b", text, re.I):
            r = await start_otp(turn, action) if action else {"status": "failed"}
            return f"A new verification code was sent by SMS to {r.get('to', 'the phone number')}. Ask the user to type it."
        return None
    if (kind == "confirm" and pid == p["id"]) or (not payload and awaiting and is_yes(text)):
        if expired(p):
            debug["confirmation"] = "expired"
            r = await reconfirm(turn, bindings)
            return f"The earlier confirmation expired, so the details were checked again: {json.dumps(r, ensure_ascii=False)}. Show the summary and ask the user to confirm again."
        action = action_by_name(turn, bindings, p["action"])
        if otp_field(action) and not p.get("otp_verified"):
            r = await start_otp(turn, action)
            debug["confirmation"] = "otp_sent"
            if r["status"] != "otp_sent":
                return f"Verification failed: {r['message']}"
            return (f"To protect the user's data, a 6-digit verification code was sent by SMS to {r['to']}. "
                    "Ask the user to type the code here. Nothing is saved until the code is checked.")
        return await _execute_confirmed(turn, bindings, debug)
    if kind == "edit" and pid == p["id"]:
        turn.state["pending_action"] = {**p, "status": "collecting"}
        debug["confirmation"] = "edit"
        return f"The user wants to change something in the pending {p['action']} ({p.get('summary')}). Ask what to change."
    if awaiting and not payload and is_no(text):
        turn.state.pop("pending_action", None)
        debug["confirmation"] = "declined"
        return f"The user declined; the pending {p['action']} was discarded and nothing was saved."
    return None


async def _execute_confirmed(turn: Turn, bindings: dict[str, Binding], debug: dict) -> str:
    p = turn.state["pending_action"]
    r = await execute_pending(turn, bindings)
    debug["confirmation"] = "executed"
    debug["tool_calls"].append({"name": p["action"], "args": p["args"], "result": r, "ms": 0, "via": "confirmation"})
    if r.get("status") == "success":
        return (f"The user confirmed and the server executed {p['action']}. Result: {json.dumps(r, ensure_ascii=False)}. "
                "Tell the user it is done; include the message text and the reference number exactly as given.")
    return f"The user confirmed but {p['action']} failed: {r.get('message')}. Explain this and offer to change the details."


def _mask_pii_args(binding, args: dict) -> dict:
    """Tool arguments as shown in the playground trace and stored on the tool message: PII fields
    of the action's entity masked (design §12). The real values only live in the record."""
    ent = getattr(binding, "entity", None) if binding else None
    if not ent or not isinstance(args, dict):
        return args
    from app.services.fields import mask

    pii = {f["key"] for f in ent.get("fields", []) if f.get("pii")}
    return {k: (mask(v) if k in pii and v not in (None, "") else v) for k, v in args.items()}


async def handle_message(*, org_id: UUID, conversation_id: UUID, snapshot: dict, text: str,
                         payload: str | None = None, lang: str | None = None,
                         external_id: str | None = None) -> AsyncIterator[tuple[str, dict]]:
    """`lang` is an explicit choice from the client (widget EN/हिंदी toggle); it wins over detection."""
    started = time.monotonic()
    cfg = snapshot["config"]
    bot_id = UUID(snapshot["bot"]["id"])
    debug: dict = {"model": f"{cfg['llm']['provider']}/{cfg['llm']['model']}", "retrieved": [], "tool_calls": [], "errors": []}
    usage = Usage()
    cites = Citations()

    # 1. Conversation, history, user message.
    async with session_scope(org_id=org_id) as s:
        conv = await s.get(Conversation, conversation_id)
        rows = (
            await s.scalars(
                select(Message)
                .where(Message.conversation_id == conversation_id, Message.role.in_(("user", "assistant", "operator")))
                .order_by(Message.id.desc())
                .limit(HISTORY)
            )
        ).all()
        history = [{"role": "user" if m.role == "user" else "assistant", "content": m.content or ""} for m in reversed(rows)]
        s.add(Message(conversation_id=conversation_id, role="user", content=text, external_id=external_id))
        channel = conv.channel
        state = dict(conv.state or {})
        if lang in ("en", "hi"):
            state["lang"] = state["lang_pref"] = lang
        elif state.get("lang_pref"):
            state["lang"] = "hi" if detect(text) == "hi" else state["lang_pref"]
        else:
            detected = detect(text)
            if detected != "auto" or "lang" not in state:
                state["lang"] = detected
        conv.state, conv.last_message_at = state, datetime.now(UTC)
        over_budget = await usage_svc.exceeded(s, org_id)
        # a source may have finished loading after the version was published (decision 80)
        snapshot = with_knowledge(snapshot, await has_ready_knowledge(s, bot_id))
        try:
            provider = await chat_provider(s, org_id, cfg)
            embedder = await embedding_provider(s, org_id, cfg) if snapshot.get("has_knowledge") else None
        except LLMError as e:
            provider = embedder = None
            debug["errors"].append(str(e))
        if over_budget:  # cost guard: no LLM calls until next month or a higher budget
            provider = embedder = None
            debug["errors"].append("monthly token budget used up: fallback reply")
            metrics.BUDGET_BLOCKED.inc()
    debug["lang"] = state["lang"]
    first_token: float | None = None

    reply, tool_rows = "", []
    tools, bindings = build_toolset(snapshot)
    turn = Turn(org_id=org_id, bot_id=bot_id, conversation_id=conversation_id, snapshot=snapshot, state=state,
                lang=state["lang"], embedder=embedder, cites=cites, channel=channel)
    knowledge_hits, used_tools = 0, False
    server_note = await _confirmation_step(turn, bindings, text, payload, debug)
    if provider is None:
        reply = cfg["fallback_message"]
    else:
        # 2. Pre-retrieve (skipped for short confirmations like "yes"/"haan").
        context_blocks: list[tuple[int, str, str]] = []
        # Skip for "yes"/"haan", button taps and messages without words (a phone number, a date).
        if embedder is not None and not is_short_confirmation(text) and not payload and re.search(r"[^\W\d_]{2}", text):
            query = text
            if history and (REFERENTIAL.search(text) or len(text.split()) <= 3):
                try:
                    query = await _rewrite_query(provider, history, text)
                    debug["query_rewrite"] = query
                except LLMError as e:
                    debug["errors"].append(f"query rewrite failed: {e}")
            try:
                async with session_scope(org_id=org_id) as s:
                    hits = await search(s, bot_id=bot_id, query=query, provider=embedder, top_k=cfg["rag"]["top_k"], min_score=cfg["rag"]["min_score"])
                knowledge_hits += len(hits)
                for n, h in cites.add(hits):
                    context_blocks.append((n, h.label, h.content))
                    debug["retrieved"].append({"n": n, **h.as_debug()})
            except LLMError as e:
                debug["errors"].append(f"retrieval failed: {e}")

        system = build_system_prompt(snapshot, lang=state["lang"], context_blocks=context_blocks, state=state, server_note=server_note)
        messages = history + [{"role": "user", "content": text}]

        # 3. Tool loop.
        try:
            for _ in range(MAX_TOOL_ITERATIONS):
                calls: list[ToolCall] = []
                turn_text = ""
                async for ev in _stream_llm(provider, system=system, messages=messages, tools=tools or None,
                                            temperature=cfg["llm"]["temperature"], max_tokens=cfg["llm"]["max_tokens"]):
                    if isinstance(ev, TextDelta):
                        turn_text += ev.text
                        if first_token is None and ev.text:
                            first_token = time.monotonic() - started
                        yield "token", {"t": ev.text}
                    elif isinstance(ev, ToolCallEvent):
                        calls.append(ev.call)
                    elif isinstance(ev, Usage):
                        usage = Usage(usage.tokens_in + ev.tokens_in, usage.tokens_out + ev.tokens_out)
                if not calls:
                    reply = turn_text
                    break
                messages.append({"role": "assistant", "content": turn_text, "tool_calls": [c.to_dict() for c in calls]})
                for call in calls:
                    yield "tool", {"name": call.name, "status": "running"}
                    # Only the last needs_confirmation of a turn keeps its buttons.
                    turn.buttons = []
                    t0 = time.monotonic()
                    result = await execute_tool(call, bindings, turn)
                    if call.name == "search_knowledge":
                        knowledge_hits += len(result.get("results") or [])
                    else:
                        used_tools = True
                    if result.get("status") == "success" and call.name in bindings and bindings[call.name].kind in ("write", "status"):
                        token_card(turn, bindings[call.name].action or {}, result)
                    ms = int((time.monotonic() - t0) * 1000)
                    yield "tool", {"name": call.name, "status": "done"}
                    shown_args = _mask_pii_args(bindings.get(call.name), call.args)
                    debug["tool_calls"].append({"name": call.name, "args": shown_args, "result": result, "ms": ms})
                    tool_rows.append(Message(conversation_id=conversation_id, role="tool", tool_name=call.name, tool_args=shown_args,
                                             tool_result=result, latency_ms=ms))
                    messages.append({"role": "tool", "tool_call_id": call.id, "name": call.name, "content": result})
            else:
                debug["errors"].append("tool loop limit reached")
                reply = cfg["fallback_message"]
        except LLMError as e:
            debug["errors"].append(str(e))
            metrics.LLM_ERRORS.inc()
            reply = cfg["fallback_message"]
        if not reply.strip():
            reply = cfg["fallback_message"]
    if turn.record and turn.record.get("ref_code") and turn.record["ref_code"] not in reply:
        # The token is the one thing the user must not miss: never rely on the model to copy it.
        reply = (reply.rstrip() + "\n\n" + (turn.record.get("message") or f"Reference: {turn.record['ref_code']}")).strip()
    p = state.get("pending_action")
    if turn.buttons and not (p and p.get("status") == "awaiting_confirmation" and turn.buttons[0]["payload"] == f"confirm:{p['id']}"):
        turn.buttons = []
    if not turn.buttons and p and p.get("status") == "awaiting_confirmation" and not server_note:
        from app.engine.tool_executor import confirm_buttons
        confirm_buttons(turn, p["id"])  # still waiting: keep offering the buttons
    debug["state"] = {k: state[k] for k in ("pending_action",) if k in state}

    # Unanswered (design §8 'Quality loop'): a real question, knowledge exists but nothing matched,
    # no tool answered it, and no confirmation flow was in progress.
    unanswered = bool(snapshot.get("has_knowledge") and provider is not None and knowledge_hits == 0 and not used_tools
                      and not server_note and not payload and not turn.handoff
                      and len(re.findall(r"[^\W\d_]{2,}", text)) >= UNANSWERED_MIN_WORDS)

    # 4. Persist and finish.
    citations = cites.used(reply)
    latency = int((time.monotonic() - started) * 1000)
    async with session_scope(org_id=org_id) as s:
        for r in tool_rows:
            s.add(r)
        meta = {k: v for k, v in (("buttons", turn.buttons), ("record", turn.record)) if v}
        msg = Message(conversation_id=conversation_id, role="assistant", content=reply, citations=citations or None,
                      tokens_in=usage.tokens_in, tokens_out=usage.tokens_out, latency_ms=latency, meta=meta or None,
                      unanswered=unanswered)
        s.add(msg)
        await s.flush()
        conv = await s.get(Conversation, conversation_id)
        conv.state, conv.last_message_at = state, datetime.now(UTC)
        if turn.record and conv.outcome != "handoff":
            conv.outcome = "booked"
        elif conv.outcome is None:
            conv.outcome = "resolved"
        msg_id = msg.id
        await usage_svc.record(s, org_id, usage.tokens_in, usage.tokens_out, blocked=over_budget)
        if channel != "playground":
            await publish(s, "message", org_id, conversation_id, message_id=msg_id, role="assistant", bot_id=str(bot_id))
            if turn.handoff:
                from app.services.conversations import bot_handoff

                await bot_handoff(s, conv, turn.handoff)
        mode = conv.mode
    debug["usage"] = {"tokens_in": usage.tokens_in, "tokens_out": usage.tokens_out}
    debug["latency_ms"] = latency
    if over_budget:
        debug["budget_exceeded"] = True
    metrics.CHAT_FIRST_TOKEN.observe(first_token if first_token is not None else latency / 1000, channel=channel)
    metrics.CHAT_REPLY.observe(latency / 1000, channel=channel)
    metrics.CHAT_MESSAGES.inc(channel=channel, outcome="fallback" if provider is None else "answered")
    if usage.tokens_in or usage.tokens_out:
        metrics.LLM_TOKENS.inc(usage.tokens_in, direction="in")
        metrics.LLM_TOKENS.inc(usage.tokens_out, direction="out")
    out = {"id": msg_id, "text": reply, "citations": citations, "buttons": turn.buttons, "mode": mode}
    if turn.record:
        out["record"] = turn.record
    yield "message", out
    yield "debug", debug
