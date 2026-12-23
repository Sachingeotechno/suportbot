"""Request logging + metrics middleware, /health and /metrics, production config checks."""

import logging
import secrets
import time
import uuid

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from sqlalchemy import text

from app import metrics
from app.config import Settings, get_settings
from app.db import get_engine
from app.logs import request_id

log = logging.getLogger("supportbot.http")
DEFAULT_JWT_SECRET = "change-me-in-production-please-32b"


def _template(scope) -> str:
    """Route template for metric labels (bounded cardinality): the request path with each path
    parameter value put back as {name}. Included routers report only their own part of the path."""
    if scope.get("route") is None:
        return "unmatched"
    path = scope.get("path", "")
    for k, v in sorted((scope.get("path_params") or {}).items(), key=lambda kv: -len(str(kv[1]))):
        if v not in (None, ""):
            path = path.replace(f"/{v}", f"/{{{k}}}", 1)
    return path


class RequestMiddleware:
    """Pure ASGI (does not buffer streaming responses). Adds X-Request-Id, logs one line per
    request and records counts and time-to-response-start per route template."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        hdrs = dict(scope.get("headers") or [])
        rid = (hdrs.get(b"x-request-id") or b"").decode()[:64] or uuid.uuid4().hex[:16]
        token = request_id.set(rid)
        t0 = time.perf_counter()
        status = {"code": 500, "started": None}

        async def _send(msg):
            if msg["type"] == "http.response.start":
                status["code"], status["started"] = msg["status"], time.perf_counter()
                msg = {**msg, "headers": [*msg.get("headers", []), (b"x-request-id", rid.encode())]}
            await send(msg)

        try:
            await self.app(scope, receive, _send)
        finally:
            path = _template(scope)
            method = scope.get("method", "")
            took = (status["started"] or time.perf_counter()) - t0
            if path not in ("/health", "/metrics"):
                metrics.HTTP_REQUESTS.inc(method=method, route=path, status=str(status["code"]))
                metrics.HTTP_LATENCY.observe(took, method=method, route=path)
                log.info("%s %s %s", method, path, status["code"],
                         extra={"status": status["code"], "ms": round(took * 1000, 1), "route": path, "method": method})
            request_id.reset(token)


async def health_info() -> tuple[int, dict]:
    out: dict = {"status": "ok"}
    try:
        async with get_engine().connect() as c:
            await c.execute(text("SELECT set_config('app.bypass_rls', 'on', true)"))
            out["db"] = "ok"
            out["migration"] = await c.scalar(text("SELECT version_num FROM alembic_version"))
            row = (await c.execute(text("SELECT count(*) FILTER (WHERE status = 'queued') AS queued,"
                                        " count(*) FILTER (WHERE status = 'failed' AND created_at > now() - interval '1 day') AS failed_24h FROM jobs"))).first()
            out["jobs"] = {"queued": row.queued, "failed_24h": row.failed_24h}
            age = await c.scalar(text("SELECT extract(epoch FROM now() - max(seen_at)) FROM worker_heartbeats"))
            out["worker"] = {"last_seen_s": round(age) if age is not None else None}
            if age is None or age > 120:
                out["status"] = "degraded"
                out["worker"]["ok"] = False
            else:
                out["worker"]["ok"] = True
    except Exception as e:  # noqa: BLE001
        return 503, {"status": "down", "db": f"error: {type(e).__name__}"}
    return 200, out


async def gauges() -> dict[str, tuple[str, float]]:
    _, h = await health_info()
    g = {"supportbot_up": ("1 when the database answers", 1.0 if h.get("db") == "ok" else 0.0)}
    if "jobs" in h:
        g["supportbot_jobs_queued"] = ("Background jobs waiting", float(h["jobs"]["queued"]))
        g["supportbot_jobs_failed_24h"] = ("Background jobs failed in the last 24 h", float(h["jobs"]["failed_24h"]))
    if h.get("worker", {}).get("last_seen_s") is not None:
        g["supportbot_worker_heartbeat_age_seconds"] = ("Seconds since a worker last reported", float(h["worker"]["last_seen_s"]))
    return g


def install(app: FastAPI) -> None:
    app.add_middleware(RequestMiddleware)

    @app.get("/health", tags=["ops"])
    async def health():
        """Liveness + readiness: 200 while the database answers (status 'degraded' when no worker
        has reported for 2 minutes), 503 when it does not."""
        code, body = await health_info()
        return JSONResponse(body, status_code=code)

    @app.get("/metrics", tags=["ops"], include_in_schema=False)
    async def prometheus(request: Request):
        tok = get_settings().metrics_token
        if tok:
            got = request.headers.get("authorization", "")
            if not secrets.compare_digest(got.encode(), f"Bearer {tok}".encode()):
                return PlainTextResponse("unauthorized\n", status_code=401)
        return PlainTextResponse(metrics.render(await gauges()), media_type="text/plain; version=0.0.4")


def production_problems(s: Settings) -> list[str]:
    """Settings that must not reach production (APP_ENV=production refuses to start)."""
    p = []
    if s.jwt_secret == DEFAULT_JWT_SECRET or len(s.jwt_secret) < 32:
        p.append("JWT_SECRET is the default or shorter than 32 characters")
    if not s.app_master_key:
        p.append("APP_MASTER_KEY is not set")
    if s.allow_fake_llm:
        p.append("ALLOW_FAKE_LLM must be false")
    if s.datasource_allow_private:
        log.warning("DATASOURCE_ALLOW_PRIVATE is on: data sources may reach private addresses")
    if not s.metrics_token:
        log.warning("METRICS_TOKEN is not set: /metrics is open to anyone who can reach the API port")
    return p
