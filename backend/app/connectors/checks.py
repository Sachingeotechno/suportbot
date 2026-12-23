"""Static checks for admin-written external queries and connection targets."""

import asyncio
import ipaddress
import re
import socket

from app.config import get_settings

PARAM_RE = re.compile(r"(?<!:):([a-z][a-z0-9_]*)\b")
PATH_PARAM_RE = re.compile(r"\{([a-z][a-z0-9_]*)\}")
FORBIDDEN = re.compile(
    r"\b(insert|update|delete|merge|drop|alter|create|truncate|grant|revoke|copy|execute|vacuum|"
    r"pg_sleep|dblink\w*|lo_import|lo_export|pg_read_\w+|pg_ls_dir|set_config|pg_terminate_backend|pg_cancel_backend)\b", re.I)


class ConnectorError(Exception):
    """A user-presentable connector failure (bad config, unreachable, query error)."""


def _strip_literals(sql: str) -> str:
    sql = re.sub(r"'(?:[^']|'')*'", "''", sql)
    sql = re.sub(r"--[^\n]*", " ", sql)
    return re.sub(r"/\*.*?\*/", " ", sql, flags=re.S)


# Functions that read files, sleep, change settings or reach other servers.
DANGEROUS_FUNCS = re.compile(r"^(pg_sleep\w*|pg_read_\w+|pg_ls_dir|pg_stat_file|lo_\w+|dblink\w*|set_config|pg_terminate_backend|"
                             r"pg_cancel_backend|pg_reload_conf|pg_rotate_logfile|current_setting|query_to_xml\w*|"
                             r"pg_advisory\w*|txid_\w+|pg_logical\w*|copy\w*)$", re.I)


def _parse_check(sql: str) -> None:
    """sqlglot parse (design §12): exactly one SELECT (UNION/CTE allowed), no INTO, no DML or DDL
    anywhere in the tree, no dangerous functions."""
    import sqlglot
    from sqlglot import exp

    try:
        trees = [t for t in sqlglot.parse(sql, read="postgres") if t is not None]
    except sqlglot.errors.ParseError as e:
        raise ConnectorError(f"the query could not be parsed: {str(e).splitlines()[0][:200]}") from None
    if len(trees) != 1:
        raise ConnectorError("only one statement is allowed")
    tree = trees[0]
    if not isinstance(tree, (exp.Select, exp.Union, exp.Intersect, exp.Except)):
        raise ConnectorError("the query must be a single SELECT")
    banned = (exp.Insert, exp.Update, exp.Delete, exp.Merge, exp.Create, exp.Drop, exp.Alter, exp.Command, exp.Into, exp.Copy,
              exp.Lock, exp.Set)
    for node in tree.walk():
        if isinstance(node, banned):
            raise ConnectorError(f"{type(node).__name__.upper()} is not allowed in a read-only query")
        if isinstance(node, (exp.Anonymous, exp.Func)):
            name = node.name if isinstance(node, exp.Anonymous) else node.sql_name()
            if name and DANGEROUS_FUNCS.match(name):
                raise ConnectorError(f"the function {name} is not allowed")


def check_select(sql: str) -> list[str]:
    """One read-only SELECT/WITH statement. Returns the :param names it uses.

    Belt and braces: a regex pre-check, the sqlglot parse check, and at run time a READ ONLY
    transaction with a statement timeout and a row cap.
    """
    body = _strip_literals(sql).strip().rstrip(";").strip()
    if not re.match(r"^(select|with)\b", body, re.I):
        raise ConnectorError("the query must start with SELECT or WITH")
    if ";" in body:
        raise ConnectorError("only one statement is allowed")
    bad = FORBIDDEN.search(body)
    if bad:
        raise ConnectorError(f"{bad.group(1).upper()} is not allowed in a read-only query")
    _parse_check(sql.strip().rstrip(";"))
    return sorted(set(PARAM_RE.findall(body)))


def path_params(path: str) -> list[str]:
    return sorted(set(PATH_PARAM_RE.findall(path)))


async def check_host(host: str, port: int) -> None:
    """Refuse private/loopback/link-local targets unless DATASOURCE_ALLOW_PRIVATE is set."""
    if get_settings().datasource_allow_private:
        return
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as e:
        raise ConnectorError(f"cannot resolve host {host}") from e
    for info in infos:
        addr = ipaddress.ip_address(info[4][0])
        if not addr.is_global or addr.is_multicast:
            raise ConnectorError("the host is a private or local address (set DATASOURCE_ALLOW_PRIVATE=true on a dedicated server)")
