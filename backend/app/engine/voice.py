"""Real-time voice calls (decision 72): browser <-> our WebSocket <-> Gemini Live.

The model hears and speaks; everything else stays on the server exactly as in text chat:
tools run through `execute_tool`, a write only ever happens through the confirmation protocol
(`_confirmation_step`) after the server itself hears "yes" in the transcript or the visitor taps
Confirm, and transcripts are stored as ordinary conversation messages.

Client protocol (JSON text frames unless noted):
  in : {"type":"start",...} (handled by the route) · binary PCM16 16 kHz mono · {"type":"text","text"}
       · {"type":"confirm","payload":"confirm:pa_x" | "edit:pa_x"} · {"type":"stop"}
  out: {"type":"ready"} · binary PCM16 24 kHz · {"type":"transcript","role":"user"|"bot","text"} · {"type":"interrupted"}
       · {"type":"tool","name","status"} · {"type":"buttons","buttons"} · {"type":"record","record"} · {"type":"turn_end"}
       · {"type":"debug",...} (playground) · {"type":"ended","reason"} · {"type":"error","message"}
"""

import asyncio
import base64
import json
import logging
import re
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select

from app import metrics
from app.config import get_settings
from app.db import session_scope
from app.engine.language import NO_WORDS, YES_WORDS
from app.engine.orchestrator import _confirmation_step, _mask_pii_args
from app.engine.prompt_builder import build_system_prompt
from app.engine.tool_executor import Turn, execute_tool, token_card
from app.engine.tool_factory import build_toolset
from app.services.bots import has_ready_knowledge, with_knowledge
from app.llm import LLMError
from app.llm.base import ToolCall, ToolSpec
from app.llm.live import FakeLive, GeminiLive, LiveUpstream, setup_message
from app.models import Conversation, Message
from app.services import usage as usage_svc
from app.services.live import publish
from app.services.llm_keys import embedding_provider, resolve_key

log = logging.getLogger("supportbot.voice")
HISTORY = 12

VOICE_RULES = """

VOICE CALL (these rules win over the ones above for this conversation):
- You are speaking on a live voice call. Use short, natural spoken sentences (one to three per reply). No markdown, lists, emojis, links or citation numbers.
- Speak the language the caller speaks (English, Hindi or Hinglish) and switch when they switch. Never say a single word
  in any other language (no Japanese, Chinese or other filler words such as "subarashii"), even as an exclamation.
- Read reference numbers slowly, character by character. Repeat phone numbers back digit by digit to check them.
- Call a tool that saves something only when you have every detail it needs from the caller. Never fill a field with a
  placeholder such as "pending" or with a guess: ask for the missing detail first.
- If the caller adds or changes a detail after you read a summary, call the same tool again with the new detail; the new
  summary replaces the old one. Then read it and ask again.
- When a tool returns needs_confirmation, say the summary briefly and ask if you should confirm. {confirm_hint}
  Do NOT call the tool again to confirm: the server saves it and sends you a [SERVER NOTE] with the result. Never say it is done before that note.
- Text that starts with [SERVER NOTE] comes from the server, not the caller: act on it and tell the caller what it says.
- Never say goodbye while a summary is still waiting for the caller's yes: ask them to confirm first."""


END_CALL = ToolSpec(
    name="end_call",
    description=(
        "End the phone call. Use it only when the caller's request is fully handled (or they want to go) and you "
        "have said a short goodbye. The line drops right after your goodbye finishes playing."
    ),
    parameters={
        "type": "object",
        "properties": {"reason": {"type": "string", "description": "A few words: why the call is ending"}},
        "required": ["reason"],
    },
)


def voice_toolset(snapshot: dict) -> tuple[list, dict]:
    """The chat tools, plus end_call when the bot may hang up (voice.end_call, decision 86)."""
    tools, bindings = build_toolset(snapshot)
    if ((snapshot.get("config") or {}).get("voice") or {}).get("end_call"):
        tools = [*tools, END_CALL]
    return tools, bindings


def opening_note(cfg: dict, outbound: bool = False) -> str:
    if outbound:  # we called them: the inbound greeting ("how can I help?") does not fit; the outbound rules say what to say
        return "The call has just started and the customer answered. Follow the OUTBOUND call rules: greet them, say who you are and why you are calling."
    greeting = ((cfg.get("voice") or {}).get("greeting") or "").strip()
    if greeting:
        return f"The call has just started. Say exactly this greeting, then wait for the caller: {greeting}"
    return "The call has just started. Greet the caller in one short sentence and ask how you can help."


class VoiceError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


def _norm(t: str) -> str:
    return re.sub(r"[^\w\s'ऀ-ॿ]", " ", t.lower()).split()


def spoken_yes(text: str) -> bool:
    """A short spoken agreement: 'Yes.', 'Haan ji, kar do', 'Okay confirm it'. Speech rarely matches the
    typed-yes list exactly, so: at most 5 words, starts with a yes word, no no-word anywhere."""
    words = _norm(text)
    if not words or len(words) > 5 or any(w in NO_WORDS for w in words):
        return False
    first2 = " ".join(words[:2])
    return words[0] in YES_WORDS or first2 in YES_WORDS


def spoken_digits(text: str) -> str:
    """'one two three...' is transcribed as digits with spaces; join them for the OTP check."""
    return re.sub(r"\D", "", text) if re.fullmatch(r"[\d\s,.\-]+", text.strip() or "x") else text


async def make_upstream(s, org_id: UUID, cfg: dict) -> LiveUpstream:
    if cfg["llm"]["provider"] == "fake":
        if not get_settings().allow_fake_llm:
            raise LLMError("the fake provider is disabled (ALLOW_FAKE_LLM=false)")
        return FakeLive()
    v = cfg.get("voice") or {}
    secret = v.get("api_key_secret") or (cfg["llm"].get("api_key_secret") if cfg["llm"]["provider"] == "gemini" else None)
    return GeminiLive(await resolve_key(s, org_id, "gemini", secret))


class VoiceSession:
    def __init__(self, *, org_id: UUID, conversation_id: UUID, snapshot: dict, channel: str,
                 send_json: Callable[[dict], Awaitable[None]], send_bytes: Callable[[bytes], Awaitable[None]],
                 upstream: LiveUpstream | None = None,
                 confirm_hint: str = "The caller can say yes or tap Confirm on the screen.", extra_rules: str = ""):
        self.confirm_hint, self.extra_rules = confirm_hint, extra_rules
        self.org_id, self.conversation_id, self.snapshot, self.channel = org_id, conversation_id, snapshot, channel
        self.send_json, self.send_bytes = send_json, send_bytes
        self.upstream = upstream
        self.cfg = snapshot["config"]
        self.tools, self.bindings = voice_toolset(snapshot)
        self.turn: Turn | None = None
        self.user_buf, self.bot_buf = "", ""
        self.user_closed = True
        self.tool_rows: list[Message] = []
        self.debug: dict = {"tool_calls": [], "errors": []}
        self.tokens_in = self.tokens_out = 0
        self.executed_this_turn: dict | None = None
        self.started = time.monotonic()
        self.closed = False
        self.ended_reason: str | None = None
        self.hang_up = False  # end_call was called: end once the goodbye turn is done
        self.quiet_since: float | None = None  # the bot finished its turn and the caller has not spoken since
        self.silences = 0  # silences in a row (voice.silence_seconds)
        self.speaks_until = 0.0  # when the bot's audio sent so far has finished playing (24 kHz PCM16)

    @property
    def max_seconds(self) -> int:
        return int((self.cfg.get("voice") or {}).get("max_minutes", 5)) * 60

    # ---------- open ----------
    async def open(self) -> dict:
        async with session_scope(org_id=self.org_id) as s:
            conv = await s.get(Conversation, self.conversation_id)
            if conv is None or conv.mode == "closed":
                raise VoiceError("invalid_session", "this chat has ended, please start a new one")
            if conv.mode == "human":
                raise VoiceError("human_mode", "a staff member is handling this chat; please type your message")
            if await usage_svc.exceeded(s, self.org_id):
                metrics.BUDGET_BLOCKED.inc()
                raise VoiceError("budget", "voice is not available right now")
            rows = (await s.scalars(select(Message).where(Message.conversation_id == self.conversation_id,
                    Message.role.in_(("user", "assistant", "operator"))).order_by(Message.id.desc()).limit(HISTORY))).all()
            history = [{"role": "user" if m.role == "user" else "model", "parts": [{"text": m.content or ""}]} for m in reversed(rows) if m.content]
            state = dict(conv.state or {})
            try:
                if self.upstream is None:
                    self.upstream = await make_upstream(s, self.org_id, self.cfg)
                snap = with_knowledge(self.snapshot, await has_ready_knowledge(s, UUID(self.snapshot["bot"]["id"])))
                if snap is not self.snapshot:  # knowledge finished loading after publish (decision 80)
                    self.snapshot = snap
                    self.tools, self.bindings = voice_toolset(snap)
                embedder = await embedding_provider(s, self.org_id, self.cfg) if self.snapshot.get("has_knowledge") else None
            except LLMError as e:
                raise VoiceError("voice_unavailable", str(e)) from e
        self.turn = Turn(org_id=self.org_id, bot_id=UUID(self.snapshot["bot"]["id"]), conversation_id=self.conversation_id,
                         snapshot=self.snapshot, state=state, lang=state.get("lang") or "auto", embedder=embedder, channel=self.channel)
        from app.engine.orchestrator import Citations
        self.turn.cites = Citations()
        system = build_system_prompt(self.snapshot, lang="auto", context_blocks=[], state=state) + VOICE_RULES.replace("{confirm_hint}", self.confirm_hint) + self.extra_rules
        v = self.cfg.get("voice") or {}
        try:
            await self.upstream.connect(setup_message(model=v.get("model") or "gemini-4-live", system=system,
                                                      tools=self.tools, voice_name=v.get("voice_name")))
        except LLMError as e:
            metrics.VOICE_SESSIONS.inc(outcome="upstream_error")
            raise VoiceError("voice_unavailable", str(e)) from e
        if history:
            await self.upstream.send({"clientContent": {"turns": history, "turnComplete": False}})
        await self._note(opening_note(self.cfg, outbound="OUTBOUND call" in self.extra_rules) if not history else "The caller switched to a voice call. Say briefly that you are listening.")
        metrics.VOICE_SESSIONS.inc(outcome="started")
        return {"type": "ready", "conversation_id": str(self.conversation_id), "max_seconds": self.max_seconds}

    # ---------- client -> upstream ----------
    async def on_audio(self, pcm16_16k: bytes) -> None:
        if pcm16_16k:
            await self.upstream.send({"realtimeInput": {"audio": {"data": base64.b64encode(pcm16_16k).decode(), "mimeType": "audio/pcm;rate=16000"}}})

    async def on_json(self, msg: dict) -> None:
        kind = msg.get("type")
        if kind == "text" and isinstance(msg.get("text"), str) and msg["text"].strip():
            await self.upstream.send({"realtimeInput": {"text": msg["text"].strip()[:2000]}})
        elif kind == "confirm" and isinstance(msg.get("payload"), str):
            await self._confirm(text="", payload=msg["payload"][:100])
        elif kind == "stop":
            await self.end("stopped")

    async def _note(self, text: str) -> None:
        """Tell the model something as the server. turnComplete interrupts what it is saying."""
        await self.upstream.send({"clientContent": {"turns": [{"role": "user", "parts": [{"text": f"[SERVER NOTE] {text}"}]}], "turnComplete": True}})

    # ---------- upstream -> client ----------
    async def pump(self) -> None:
        """Read the model until the call ends."""
        while not self.closed:
            msg = await self.upstream.recv()
            if msg is None:
                await self.end("upstream_closed")
                return
            await self.handle(msg)

    async def handle(self, msg: dict) -> None:
        sc = msg.get("serverContent")
        if sc:
            if (t := (sc.get("inputTranscription") or {}).get("text")):
                self.user_buf += t
                self.user_closed = False
                self.quiet_since, self.silences = None, 0
                await self.send_json({"type": "transcript", "role": "user", "text": t})
            if (t := (sc.get("outputTranscription") or {}).get("text")):
                self.quiet_since = None
                await self._close_user()
                self.bot_buf += t
                await self.send_json({"type": "transcript", "role": "bot", "text": t})
            for part in (sc.get("modelTurn") or {}).get("parts") or []:
                data = (part.get("inlineData") or {}).get("data")
                if data:
                    await self._close_user()
                    pcm = base64.b64decode(data)
                    self.speaks_until = max(self.speaks_until, time.monotonic()) + len(pcm) / 48000
                    await self.send_bytes(pcm)
            if sc.get("interrupted"):
                self.speaks_until = 0.0
                await self.send_json({"type": "interrupted"})
            if sc.get("turnComplete"):
                await self._turn_done()
        if (tc := msg.get("toolCall")):
            await self._close_user()
            responses = []
            for fc in tc.get("functionCalls") or []:
                responses.append(await self._tool(fc))
            await self.upstream.send({"toolResponse": {"functionResponses": responses}})
        if (um := msg.get("usageMetadata")):
            self.tokens_in += int(um.get("promptTokenCount") or 0) + int(um.get("toolUsePromptTokenCount") or 0)
            self.tokens_out += int(um.get("responseTokenCount") or 0) + int(um.get("thoughtsTokenCount") or 0)
        if msg.get("goAway"):
            await self.end("time")

    async def _close_user(self) -> None:
        """The caller finished speaking (the model started answering): store it and run the
        confirmation protocol on what the SERVER heard."""
        if self.user_closed:
            return
        self.user_closed = True
        text = self.user_buf.strip()
        if text:
            async with session_scope(org_id=self.org_id) as s:
                s.add(Message(conversation_id=self.conversation_id, role="user", content=text, meta={"voice": True}))
            await self._confirm(text=text, payload=None)

    async def _confirm(self, *, text: str, payload: str | None) -> None:
        p = self.turn.state.get("pending_action")
        if not payload and not p:
            return
        heard = "yes" if (p and p.get("status") == "awaiting_confirmation" and spoken_yes(text)) else spoken_digits(text)
        self.debug.setdefault("confirmation_input", heard)
        self.turn.buttons, self.turn.record = [], None
        note = await _confirmation_step(self.turn, self.bindings, heard, payload, self.debug)
        if not note:
            return
        if self.turn.record:
            self.executed_this_turn = self.turn.state.get("last_executed")
            await self.send_json({"type": "record", "record": self.turn.record})
            await self.send_json({"type": "buttons", "buttons": []})
        elif not self.turn.state.get("pending_action"):
            await self.send_json({"type": "buttons", "buttons": []})
        await self._save_state()
        await self._note(note)

    async def _tool(self, fc: dict) -> dict:
        call = ToolCall(id=fc.get("id") or "", name=fc.get("name") or "", args=fc.get("args") or {})
        if call.name == END_CALL.name and END_CALL in self.tools:
            p = self.turn.state.get("pending_action") or {}
            if p.get("status") == "awaiting_confirmation":  # do not drop the line on an unsaved summary
                return {"id": call.id, "name": call.name, "response": {"result": {
                    "status": "refused", "summary": p.get("summary"),
                    "instructions": "Nothing is saved yet. Read this summary to the caller and ask them to confirm, "
                                    "or ask if they want to cancel. Do not say goodbye yet."}}}
            self.hang_up = True
            self.debug["tool_calls"].append({"name": call.name, "args": call.args, "result": {"status": "ok"}, "ms": 0})
            return {"id": call.id, "name": call.name, "response": {"result": {
                "status": "ok", "instructions": "If you have not said goodbye yet, say one short goodbye sentence now. Do not ask anything else."}}}
        b = self.bindings.get(call.name)
        last = self.executed_this_turn
        if last and b and b.kind in ("write", "status") and last.get("action") == call.name:
            # The model tried to "confirm" by calling the tool again after the server already saved it.
            result = {"status": "already_done", "result": last.get("result"),
                      "instructions": "This was already saved by the server. Tell the caller the result; do not call again."}
        else:
            await self.send_json({"type": "tool", "name": call.name, "status": "running"})
            self.turn.buttons, self.turn.record = [], None
            t0 = time.monotonic()
            try:
                result = await execute_tool(call, self.bindings, self.turn)
            except Exception as e:  # one bad tool call must not end the call
                log.exception("voice tool %s failed", call.name)
                result = {"status": "error", "message": f"internal error: {type(e).__name__}"}
            ms = int((time.monotonic() - t0) * 1000)
            if result.get("status") == "success" and b and b.kind in ("write", "status"):
                token_card(self.turn, b.action or {}, result)
            await self.send_json({"type": "tool", "name": call.name, "status": "done"})
            if self.turn.buttons:
                await self.send_json({"type": "buttons", "buttons": self.turn.buttons})
            if self.turn.record:
                await self.send_json({"type": "record", "record": self.turn.record})
            shown = _mask_pii_args(b, call.args)
            self.debug["tool_calls"].append({"name": call.name, "args": shown, "result": result, "ms": ms})
            self.tool_rows.append(Message(conversation_id=self.conversation_id, role="tool", tool_name=call.name,
                                          tool_args=shown, tool_result=result, latency_ms=ms))
            await self._save_state()
        return {"id": call.id, "name": call.name, "response": {"result": json.loads(json.dumps(result, default=str))}}

    async def _save_state(self) -> None:
        async with session_scope(org_id=self.org_id) as s:
            conv = await s.get(Conversation, self.conversation_id)
            conv.state, conv.last_message_at = dict(self.turn.state), datetime.now(UTC)

    async def _turn_done(self) -> None:
        await self._close_user()
        reply = self.bot_buf.strip()
        rows, self.tool_rows = self.tool_rows, []
        tin, tout = self.tokens_in, self.tokens_out
        self.tokens_in = self.tokens_out = 0
        self.bot_buf, self.user_buf, self.executed_this_turn = "", "", None
        record = self.turn.record
        p = self.turn.state.get("pending_action")
        buttons = self.turn.buttons if p and p.get("status") == "awaiting_confirmation" else []
        async with session_scope(org_id=self.org_id) as s:
            for r in rows:
                s.add(r)
            msg_id = None
            if reply or record:
                meta = {"voice": True, **({"buttons": buttons} if buttons else {}), **({"record": record} if record else {})}
                msg = Message(conversation_id=self.conversation_id, role="assistant", content=reply or (record or {}).get("message") or "",
                              tokens_in=tin, tokens_out=tout, meta=meta)
                s.add(msg)
                await s.flush()
                msg_id = msg.id
            conv = await s.get(Conversation, self.conversation_id)
            conv.state, conv.last_message_at = dict(self.turn.state), datetime.now(UTC)
            if record and conv.outcome != "handoff":
                conv.outcome = "booked"
            elif conv.outcome is None and reply:
                conv.outcome = "resolved"
            await usage_svc.record(s, self.org_id, tin, tout, blocked=False)
            if msg_id and self.channel != "playground":
                await publish(s, "message", self.org_id, self.conversation_id, message_id=msg_id, role="assistant", bot_id=self.snapshot["bot"]["id"])
            if self.turn.handoff:
                from app.services.conversations import bot_handoff
                await bot_handoff(s, conv, self.turn.handoff)
            over = await usage_svc.exceeded(s, self.org_id)
        if tin or tout:
            metrics.LLM_TOKENS.inc(tin, direction="in")
            metrics.LLM_TOKENS.inc(tout, direction="out")
        self.turn.record = None
        await self.send_json({"type": "turn_end"})
        if self.channel == "playground":
            await self.send_json({"type": "debug", **self.debug, "usage": {"tokens_in": tin, "tokens_out": tout},
                                  "state": {k: self.turn.state[k] for k in ("pending_action",) if k in self.turn.state}})
        self.debug = {"tool_calls": [], "errors": []}
        self.quiet_since = max(time.monotonic(), self.speaks_until)  # silence counts once the caller has heard it all
        if self.ended_reason is None and self.hang_up:
            await self.end("completed")
        elif self.ended_reason is None and self.turn.handoff:
            self.turn.handoff = None
            await self.end("handoff")
        elif self.ended_reason is None and over:
            await self.end("budget")

    async def end(self, reason: str) -> None:
        if self.closed:
            return
        self.closed = True
        self.ended_reason = reason
        try:
            await self._close_user()
            # A booking saved just before hang-up (keypad 1, then the line drops) still marks the chat booked.
            if self.bot_buf.strip() or self.tool_rows or (self.turn is not None and self.turn.record):
                self.closed = False  # let _turn_done persist the half-finished turn
                try:
                    await self._turn_done()
                finally:
                    self.closed = True
            if self.tokens_in or self.tokens_out:  # usage reported after the last turn: still counts
                async with session_scope(org_id=self.org_id) as s:
                    await usage_svc.record(s, self.org_id, self.tokens_in, self.tokens_out, blocked=False)
                self.tokens_in = self.tokens_out = 0
        except Exception:
            log.exception("voice: saving the last turn failed")
        metrics.VOICE_SESSIONS.inc(outcome=reason)
        try:
            await self.send_json({"type": "ended", "reason": reason})
        except Exception:
            pass
        if self.upstream is not None:
            try:
                await self.upstream.close()
            except Exception:
                pass

    async def run_timer(self) -> None:
        """Ends the call at max_minutes. With voice.silence_seconds, a silent caller is asked again once,
        and the second silence in a row ends the call (the bot says goodbye and hangs up)."""
        v = self.cfg.get("voice") or {}
        wait = v.get("silence_seconds") if v.get("end_call") else None
        deadline = self.started + self.max_seconds
        while not self.closed:
            now = time.monotonic()
            if now >= deadline:
                await self.end("time")
                return
            if wait and not self.hang_up and self.quiet_since is not None and now - self.quiet_since >= wait:
                self.quiet_since = None  # restarts when the bot finishes this turn
                self.silences += 1
                if self.silences >= 2:
                    self.hang_up = True
                    await self._note("The caller has not answered twice. Say one short, polite goodbye sentence now. "
                                     "The call ends after it.")
                else:
                    await self._note("The caller said nothing. Ask your last question again, in one short sentence.")
            await asyncio.sleep(min(1.0, max(0.05, deadline - now)))
