"""Tiny Prometheus registry (text exposition format 0.0.4), no extra dependency.

Counters and histograms live in this process; `GET /metrics` renders them plus gauges computed
at scrape time (queued jobs, worker heartbeat age). With several uvicorn workers each process
has its own numbers; scrape each, or run one worker per container (the default here).
"""

import threading
from collections import defaultdict

_lock = threading.Lock()
LATENCY_BUCKETS = (0.05, 0.1, 0.25, 0.5, 1, 1.5, 2, 2.5, 3, 4, 6, 10, 30)


def _key(labels: dict[str, str]) -> tuple:
    return tuple(sorted(labels.items()))


def _fmt(labels: tuple, extra: tuple = ()) -> str:
    items = list(labels) + list(extra)
    if not items:
        return ""
    esc = lambda v: str(v).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")  # noqa: E731
    return "{" + ",".join(f'{k}="{esc(v)}"' for k, v in items) + "}"


class Counter:
    def __init__(self, name: str, help: str):
        self.name, self.help, self.values = name, help, defaultdict(float)

    def inc(self, amount: float = 1, **labels: str) -> None:
        with _lock:
            self.values[_key(labels)] += amount

    def render(self) -> list[str]:
        out = [f"# HELP {self.name} {self.help}", f"# TYPE {self.name} counter"]
        out += [f"{self.name}{_fmt(k)} {v:g}" for k, v in sorted(self.values.items())]
        return out


class Histogram:
    def __init__(self, name: str, help: str, buckets: tuple = LATENCY_BUCKETS):
        self.name, self.help, self.buckets = name, help, buckets
        self.counts: dict[tuple, list[int]] = {}
        self.sums: dict[tuple, float] = defaultdict(float)

    def observe(self, value: float, **labels: str) -> None:
        k = _key(labels)
        with _lock:
            c = self.counts.setdefault(k, [0] * (len(self.buckets) + 1))
            for i, b in enumerate(self.buckets):
                if value <= b:
                    c[i] += 1
            c[-1] += 1
            self.sums[k] += value

    def render(self) -> list[str]:
        out = [f"# HELP {self.name} {self.help}", f"# TYPE {self.name} histogram"]
        for k, c in sorted(self.counts.items()):
            for i, b in enumerate(self.buckets):
                out.append(f"{self.name}_bucket{_fmt(k, (('le', f'{b:g}'),))} {c[i]}")
            out.append(f"{self.name}_bucket{_fmt(k, (('le', '+Inf'),))} {c[-1]}")
            out.append(f"{self.name}_sum{_fmt(k)} {self.sums[k]:g}")
            out.append(f"{self.name}_count{_fmt(k)} {c[-1]}")
        return out


HTTP_REQUESTS = Counter("supportbot_http_requests_total", "HTTP requests by method, route template and status")
HTTP_LATENCY = Histogram("supportbot_http_request_duration_seconds", "HTTP request duration (until the response starts)")
CHAT_FIRST_TOKEN = Histogram("supportbot_chat_first_token_seconds", "Time from receiving a chat message to the first streamed text")
CHAT_REPLY = Histogram("supportbot_chat_reply_seconds", "Time from receiving a chat message to the full reply")
CHAT_MESSAGES = Counter("supportbot_chat_messages_total", "Chat messages answered, by channel and outcome")
LLM_TOKENS = Counter("supportbot_llm_tokens_total", "LLM tokens by direction (in/out)")
LLM_ERRORS = Counter("supportbot_llm_errors_total", "LLM call failures")
BUDGET_BLOCKED = Counter("supportbot_budget_blocked_total", "Replies answered with the fallback because the org's monthly token budget was used up")
VOICE_SESSIONS = Counter("supportbot_voice_sessions_total", "Voice calls started and how they ended")
JOBS = Counter("supportbot_jobs_total", "Background jobs by kind and result")

ALL = [HTTP_REQUESTS, HTTP_LATENCY, CHAT_FIRST_TOKEN, CHAT_REPLY, CHAT_MESSAGES, LLM_TOKENS, LLM_ERRORS, BUDGET_BLOCKED, VOICE_SESSIONS, JOBS]


def render(gauges: dict[str, tuple[str, float]] | None = None) -> str:
    lines: list[str] = []
    with _lock:
        for m in ALL:
            lines += m.render()
    for name, (help_, value) in (gauges or {}).items():
        lines += [f"# HELP {name} {help_}", f"# TYPE {name} gauge", f"{name} {value:g}"]
    return "\n".join(lines) + "\n"
