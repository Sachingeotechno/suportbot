"""External data sources (design §4 'Data source', §7 '<external_query_name>(params)').

postgres: admin-written SELECT with :param placeholders, run as bound parameters inside a
          READ ONLY transaction with a statement timeout and a row cap.
rest:     GET base_url + path with {param} placeholders (URL-encoded), JSON response.
MySQL / SQL Server are not supported yet (DECISIONS 51). Results go to the LLM as tool output.
"""

import asyncio
import json
import logging
from datetime import date, datetime
from decimal import Decimal
from urllib.parse import quote, urljoin, urlparse
from uuid import UUID

import asyncpg
import httpx

from app.config import get_settings
from app.connectors.checks import PARAM_RE, ConnectorError, check_host, check_select, path_params
from app.db import session_scope
from app.models import DataSource, Secret
from app.security import decrypt_secret

log = logging.getLogger("supportbot.connectors")
MAX_RESULT_CHARS = 6000
MAX_REST_BYTES = 1_000_000
KINDS = ("postgres", "rest")


def _jsonable(v):
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, (Decimal, UUID)):
        return str(v)
    if isinstance(v, (bytes, bytearray, memoryview)):
        return "<binary>"
    return v


def coerce_params(params: list[dict], args: dict) -> tuple[dict, list[dict]]:
    out, problems = {}, []
    for p in params:
        name, typ = p["name"], p.get("type", "string")
        v = args.get(name)
        if v in (None, ""):
            if p.get("required", True):
                problems.append({"key": name, "ask": p.get("description") or f"Please tell me the {name}."})
            else:
                out[name] = None
            continue
        try:
            if typ == "integer":
                out[name] = int(v)
            elif typ == "number":
                out[name] = float(v)
            elif typ == "boolean":
                out[name] = v if isinstance(v, bool) else str(v).strip().lower() in ("1", "true", "yes", "haan", "ha")
            elif typ == "date":
                out[name] = date.fromisoformat(str(v)[:10])
            else:
                out[name] = str(v)[:200]
        except ValueError:
            problems.append({"key": name, "ask": f"{p.get('description') or name} (expected {typ})"})
    return out, problems


def _truncate(rows: list) -> tuple[list, bool]:
    out, size = [], 2
    for r in rows:
        size += len(json.dumps(r, ensure_ascii=False, default=str)) + 1
        if size > MAX_RESULT_CHARS:
            return out, True
        out.append(r)
    return out, False


# ---------- postgres ----------

async def _pg_connect(cfg: dict, password: str | None) -> asyncpg.Connection:
    host, port = cfg.get("host") or "", int(cfg.get("port") or 5432)
    if not host:
        raise ConnectorError("host is required")
    await check_host(host, port)
    ssl = cfg.get("sslmode") or "prefer"
    if ssl not in ("disable", "prefer", "require", "verify-ca", "verify-full"):
        raise ConnectorError("sslmode must be disable, prefer, require, verify-ca or verify-full")
    try:
        return await asyncpg.connect(host=host, port=port, user=cfg.get("user"), password=password, database=cfg.get("database"),
                                     timeout=get_settings().datasource_timeout_s, ssl=ssl)
    except (OSError, asyncio.TimeoutError, asyncpg.PostgresError) as e:
        raise ConnectorError(f"cannot connect: {type(e).__name__}: {str(e)[:200]}") from e


async def _pg_query(cfg: dict, password: str | None, sql: str, values: dict, max_rows: int) -> list[dict]:
    check_select(sql)
    order: list[str] = []

    def num(m):
        if m.group(1) not in order:
            order.append(m.group(1))
        return f"${order.index(m.group(1)) + 1}"

    bound = PARAM_RE.sub(num, sql.strip().rstrip(";"))
    timeout_ms = int(get_settings().datasource_timeout_s * 1000)
    conn = await _pg_connect(cfg, password)
    try:
        async with conn.transaction(readonly=True):
            await conn.execute(f"SET LOCAL statement_timeout = {timeout_ms}")
            rows = await conn.fetch(f"SELECT * FROM ({bound}) AS q LIMIT {int(max_rows)}", *[values.get(k) for k in order])
    except asyncpg.PostgresError as e:
        raise ConnectorError(f"query failed: {type(e).__name__}: {str(e)[:200]}") from e
    finally:
        await conn.close()
    return [{k: _jsonable(v) for k, v in dict(r).items()} for r in rows]


# ---------- rest ----------

def _rest_headers(cfg: dict, token: str | None) -> dict:
    headers = {"Accept": "application/json", "User-Agent": "SupportBot-DataSource/1.0"}
    headers.update({str(k): str(v) for k, v in (cfg.get("headers") or {}).items() if str(k).lower() not in ("host", "authorization")})
    if token:
        if cfg.get("auth", "bearer") == "header":
            headers[cfg.get("auth_header") or "X-API-Key"] = token
        else:
            headers["Authorization"] = f"Bearer {token}"
    return headers


async def _rest_get(cfg: dict, token: str | None, url: str, *, want_json: bool = True) -> object:
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise ConnectorError("base_url must be an http(s) URL")
    await check_host(p.hostname, p.port or (443 if p.scheme == "https" else 80))
    try:
        async with rest_client() as c:
            r = await c.get(url, headers=_rest_headers(cfg, token))
    except httpx.HTTPError as e:
        raise ConnectorError(f"request failed: {type(e).__name__}") from e
    if r.status_code >= 400:
        raise ConnectorError(f"the service returned HTTP {r.status_code}")
    if len(r.content) > MAX_REST_BYTES:
        raise ConnectorError("the response is larger than 1 MB")
    if not want_json:
        return None
    try:
        return r.json()
    except ValueError as e:
        raise ConnectorError("the response is not JSON") from e


def rest_client() -> httpx.AsyncClient:
    """Factory (tests replace it with a MockTransport client)."""
    return httpx.AsyncClient(timeout=get_settings().datasource_timeout_s, follow_redirects=False)


def _pick(data: object, path: str | None) -> object:
    for part in (path or "").split("."):
        if not part:
            continue
        if isinstance(data, dict):
            data = data.get(part)
        elif isinstance(data, list) and part.isdigit() and int(part) < len(data):
            data = data[int(part)]
        else:
            return None
    return data


async def _rest_query(cfg: dict, token: str | None, action_cfg: dict, values: dict) -> list:
    path = action_cfg.get("path") or ""
    for name in path_params(path):
        v = values.get(name)
        path = path.replace("{" + name + "}", quote("" if v is None else str(v), safe=""))
    base = (cfg.get("base_url") or "").rstrip("/") + "/"
    url = urljoin(base, path.lstrip("/"))
    if urlparse(url).netloc != urlparse(base).netloc:
        raise ConnectorError("the path must stay on the data source's host")
    data = _pick(await _rest_get(cfg, token, url), action_cfg.get("result_path"))
    rows = data if isinstance(data, list) else ([] if data is None else [data])
    return rows[: int(action_cfg.get("max_rows") or 20)]


# ---------- entry points ----------

async def _load(org_id: UUID, data_source_id: UUID) -> tuple[DataSource, str | None]:
    async with session_scope(org_id=org_id) as s:
        ds = await s.get(DataSource, data_source_id)
        if ds is None:
            raise ConnectorError("data source not found")
        secret = None
        if ds.secret_id:
            sec = await s.get(Secret, ds.secret_id)
            secret = decrypt_secret(sec.ciphertext) if sec else None
        s.expunge(ds)
    return ds, secret


async def query(ds: DataSource, secret: str | None, action_cfg: dict, values: dict) -> list:
    if ds.kind == "postgres":
        return await _pg_query(ds.config, secret, action_cfg.get("query") or "", values, int(action_cfg.get("max_rows") or 20))
    if ds.kind == "rest":
        return await _rest_query(ds.config, secret, action_cfg, values)
    raise ConnectorError(f"unsupported data source kind {ds.kind}")


async def run_external(org_id: UUID, bot_id: UUID, action: dict, args: dict) -> dict:
    cfg = action.get("config") or {}
    values, problems = coerce_params(cfg.get("params") or [], args if isinstance(args, dict) else {})
    if problems:
        return {"status": "incomplete", "missing": problems}
    try:
        ds, secret = await _load(org_id, UUID(action["data_source_id"]))
        if ds.bot_id is not None and ds.bot_id != bot_id:
            raise ConnectorError("data source belongs to another bot")
        rows, cut = _truncate(await query(ds, secret, cfg, values))
    except ConnectorError as e:
        log.warning("external query %s failed: %s", action.get("name"), e)
        return {"status": "failed", "message": "That system is not reachable right now. Please try again later.", "error": str(e)}
    out = {"status": "ok", "count": len(rows), "rows": rows}
    if cut:
        out["note"] = "results were cut to fit; ask the user to narrow the question"
    return out


async def test_connection(ds: DataSource, secret: str | None) -> dict:
    try:
        if ds.kind == "postgres":
            conn = await _pg_connect(ds.config, secret)
            try:
                version = await conn.fetchval("SHOW server_version")
            finally:
                await conn.close()
            return {"ok": True, "message": f"Connected (PostgreSQL {version})"}
        if ds.kind == "rest":
            await _rest_get(ds.config, secret, ds.config.get("test_url") or ds.config.get("base_url") or "", want_json=False)
            return {"ok": True, "message": "The service answered"}
        raise ConnectorError(f"unsupported kind {ds.kind}")
    except ConnectorError as e:
        return {"ok": False, "message": str(e)}
