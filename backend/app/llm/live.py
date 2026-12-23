"""Real-time voice upstream: Gemini Live (BidiGenerateContent over WebSocket) and an offline fake.

The engine (app/engine/voice.py) speaks the Gemini Live message format to both, so the fake
is a faithful stand-in for tests and the load test (ALLOW_FAKE_LLM).
"""

import asyncio
import base64
import json
import re

from app.llm.base import LLMError, ToolSpec

LIVE_URL = "wss://generativelanguage.googleapis.com/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"


def setup_message(*, model: str, system: str, tools: list[ToolSpec], voice_name: str | None) -> dict:
    gen: dict = {"responseModalities": ["AUDIO"]}
    if voice_name:
        gen["speechConfig"] = {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice_name}}}
    setup: dict = {
        "model": model if model.startswith("models/") else f"models/{model}",
        "generationConfig": gen,
        "systemInstruction": {"parts": [{"text": system}]},
        "inputAudioTranscription": {},
        "outputAudioTranscription": {},
        "contextWindowCompression": {"slidingWindow": {}},
    }
    if tools:
        setup["tools"] = [{"functionDeclarations": [{"name": t.name, "description": t.description, "parameters": t.parameters} for t in tools]}]
    return {"setup": setup}


class LiveUpstream:
    async def connect(self, setup: dict) -> None: ...
    async def send(self, msg: dict) -> None: ...
    async def recv(self) -> dict | None: ...  # None = closed
    async def close(self) -> None: ...


class GeminiLive(LiveUpstream):
    def __init__(self, api_key: str | None):
        if not api_key:
            raise LLMError("Gemini API key is not configured for voice")
        self.api_key = api_key
        self.ws = None

    async def connect(self, setup: dict) -> None:
        import websockets

        try:
            # The key goes in a header, not the URL, so it never lands in proxy logs.
            self.ws = await websockets.connect(LIVE_URL, additional_headers={"x-goog-api-key": self.api_key},
                                               max_size=16 * 1024 * 1024, open_timeout=15)
            await self.ws.send(json.dumps(setup))
            first = json.loads(await asyncio.wait_for(self.ws.recv(), 15))
        except LLMError:
            raise
        except Exception as e:  # handshake refused, bad model, network
            reason = getattr(e, "reason", "") or str(e)
            raise LLMError(f"Gemini Live connection failed: {type(e).__name__} {reason}"[:300]) from e
        if "setupComplete" not in first:
            raise LLMError(f"Gemini Live setup failed: {str(first)[:200]}")

    async def send(self, msg: dict) -> None:
        await self.ws.send(json.dumps(msg))

    async def recv(self) -> dict | None:
        import websockets

        try:
            raw = await self.ws.recv()
        except websockets.ConnectionClosed:
            return None
        return json.loads(raw)

    async def close(self) -> None:
        if self.ws is not None:
            await self.ws.close()


SILENCE = base64.b64encode(b"\x00\x00" * 2400).decode()  # 100 ms of 24 kHz PCM16


class FakeLive(LiveUpstream):
    """Offline stand-in. Speech is simulated with `realtimeInput.text` (audio frames are counted, not
    understood). A user line `call <tool> {json}` makes it call that tool; otherwise it echoes."""

    def __init__(self):
        self.q: asyncio.Queue = asyncio.Queue()
        self.audio_frames = 0
        self.setup: dict | None = None

    async def connect(self, setup: dict) -> None:
        self.setup = setup["setup"]
        await self.q.put({"setupComplete": {}})

    def _say(self, text: str) -> list[dict]:
        return [{"serverContent": {"outputTranscription": {"text": text}}},
                {"serverContent": {"modelTurn": {"parts": [{"inlineData": {"mimeType": "audio/pcm;rate=24000", "data": SILENCE}}]}}},
                {"serverContent": {"generationComplete": True}},
                {"serverContent": {"turnComplete": True}},
                {"usageMetadata": {"promptTokenCount": 40, "responseTokenCount": 10, "totalTokenCount": 50}}]

    async def send(self, msg: dict) -> None:
        out: list[dict] = []
        ri = msg.get("realtimeInput") or {}
        if "audio" in ri:
            self.audio_frames += 1
            return
        if "text" in ri:
            text = ri["text"]
            out.append({"serverContent": {"inputTranscription": {"text": text}}})
            m = re.match(r"^call (\w+)\s*(\{.*\})?\s*$", text.strip(), re.S)
            if m:
                out.append({"toolCall": {"functionCalls": [{"id": f"fc_{m.group(1)}", "name": m.group(1), "args": json.loads(m.group(2) or "{}")}]}})
            else:
                out += self._say(f"You said: {text}")
        elif "toolResponse" in msg:
            r = msg["toolResponse"]["functionResponses"][0]
            res = r["response"].get("result", r["response"])
            out += self._say(f"{r['name']}: {res.get('status')} {res.get('summary') or res.get('message') or ''}".strip())
        elif "clientContent" in msg:
            turns = msg["clientContent"].get("turns") or []
            text = " ".join(p.get("text", "") for t in turns for p in t.get("parts", []))
            if msg["clientContent"].get("turnComplete"):
                out += self._say(f"Noted: {text[:200]}")
        for o in out:
            await self.q.put(o)

    async def recv(self) -> dict | None:
        return await self.q.get()

    async def close(self) -> None:
        await self.q.put(None)
