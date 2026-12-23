"""A scripted LLM for engine tests: decides tool calls from the user's text and phrases tool
results deterministically, so tests exercise the server side (validation, confirmation,
tokens) exactly as a real model would drive it."""

import json
import re

from app.llm import TextDelta, ToolCall, ToolCallEvent, Usage
from app.llm.base import LLMProvider


class ScriptedProvider(LLMProvider):
    name = "scripted"

    def __init__(self, plan):
        super().__init__(api_key=None, model="scripted")
        self.plan = plan  # plan(user_text, system) -> (tool_name, args) | str
        self.calls = 0

    async def chat(self, *, system, messages, tools=None, temperature=0.2, max_tokens=1024):
        self.calls += 1
        last = messages[-1]
        if last["role"] == "tool":
            yield TextDelta(phrase(last["name"], last["content"]))
            yield Usage(10, 10)
            return
        if not tools:  # side calls such as the retrieval query rewrite
            yield TextDelta(last["content"][-200:])
            return
        step = self.plan(last["content"], system)
        if isinstance(step, tuple):
            name, args = step
            assert tools and name in {t.name for t in tools}, f"{name} not offered; tools={[t.name for t in tools or []]}"
            yield ToolCallEvent(ToolCall(id=f"c{self.calls}", name=name, args=args))
        else:
            yield TextDelta(step)
        yield Usage(10, 10)


def phrase(tool: str, r: dict) -> str:
    st = r.get("status")
    if tool == "search_knowledge":
        return (r["results"][0]["text"].split("\n", 1)[-1][:200] + " [1]") if r.get("results") else "I don't know."
    if tool.startswith("list_"):
        return "We have: " + ", ".join(str(i.get("name")) for i in r.get("items", [])) + "."
    if st == "incomplete":
        asks = [m["ask"] for m in r["missing"]] + [f"{i['error']}. {i['ask']}" for i in r["invalid"]]
        return "Please tell me: " + " ".join(asks)
    if st == "needs_confirmation":
        return "Please confirm: " + r["summary"]
    if st == "success":
        return r.get("message") or f"Done: {r.get('ref_code')}"
    if st == "found":
        return f"Appointment {r['ref_code']} is {r['record'].get('status')}."
    return r.get("message") or json.dumps(r)


def server_update(system: str) -> str | None:
    m = re.search(r"SERVER UPDATE FOR THIS TURN \(facts from the server; tell the user\): (.*)", system)
    return m.group(1) if m else None
