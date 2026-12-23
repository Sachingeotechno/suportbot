"""Generate the LLM tool list from a bot snapshot (design §7 "Tool generation").

  search_knowledge(query)        bot has ready knowledge sources
  list_<entity>(filters, limit)  entity.bot_can_read
  create_<entity>(...)           entity.bot_can_create, unless a named write action covers the entity
  lookup_<entity>(ref_code, ..)  entity.bot_can_update_own + token field + phone/email verifier,
                                 unless a named lookup action covers the entity
  <action name>(...)             every enabled named action (external_query: admin-declared params)
  handoff_to_human(reason)       config.handoff.enabled

Every tool name maps to a Binding the executor uses; the LLM only ever sees names and schemas.
"""

from dataclasses import dataclass

from app.engine.actions import input_fields, ref_example, ref_format, verify_field
from app.llm import ToolSpec
from app.services.fields import ask_of, label_of

SEARCH_KNOWLEDGE = ToolSpec(
    name="search_knowledge",
    description=(
        "Search the organisation's documents (brochures, rules, FAQs, price lists). Use it when CONTEXT "
        "does not already answer the user's question. Pass a short standalone search query."
    ),
    parameters={
        "type": "object",
        "properties": {"query": {"type": "string", "description": "Standalone search query"}},
        "required": ["query"],
    },
)
FILTER_TYPES = {"enum", "reference", "date", "boolean", "integer", "text"}
CREATE_TYPES = {"composite", "create_record"}
MAX_TOOLS = 40


HANDOFF = ToolSpec(
    name="handoff_to_human",
    description=(
        "Hand the conversation to a human staff member. Use it when the user asks for a person, is upset, "
        "or needs help you cannot give from the information and tools you have."
    ),
    parameters={
        "type": "object",
        "properties": {"reason": {"type": "string", "description": "One short sentence: why a person is needed"}},
        "required": ["reason"],
    },
)
PARAM_TYPES = {"string": "string", "integer": "integer", "number": "number", "boolean": "boolean", "date": "string"}


@dataclass
class Binding:
    kind: str           # search | list | write | lookup | status | check | external | handoff
    entity: dict | None = None
    action: dict | None = None


def field_schema(f: dict, entities_by_id: dict) -> dict:
    t, desc = f["type"], ask_of(f)
    if t == "integer":
        return {"type": "integer", "description": desc}
    if t == "number":
        return {"type": "number", "description": desc}
    if t == "boolean":
        return {"type": "boolean", "description": desc}
    if t == "enum":
        item = {"type": "string", "enum": [str(o) for o in f.get("options") or []]}
        if (f.get("validation") or {}).get("multiple"):
            return {"type": "array", "items": item, "description": desc}
        return {**item, "description": desc}
    if t == "date":
        return {"type": "string", "description": f"{desc} Format YYYY-MM-DD (convert words like 'tomorrow' using today's date)."}
    if t == "time":
        return {"type": "string", "description": f"{desc} Format HH:MM (24h)."}
    if t == "reference":
        ref = entities_by_id.get(f.get("ref_entity_id") or "") or {}
        return {"type": "string", "description": f"{desc} The {label_of(ref) if ref else 'record'} name as the user said it; the server resolves it."}
    return {"type": "string", "description": desc}


def _obj(props: dict, required: list[str] | None = None) -> dict:
    out = {"type": "object", "properties": props}
    if required:
        out["required"] = required
    return out


def _list_tool(e: dict, by_id: dict) -> ToolSpec:
    props = {f["key"]: field_schema(f, by_id) for f in e["fields"]
             if f["visible_to_bot"] and not f["pii"] and f["type"] in FILTER_TYPES and f["type"] != "text"}
    props["q"] = {"type": "string", "description": "Optional free-text search"}
    props["limit"] = {"type": "integer", "description": "Max rows, 1-20 (default 10)"}
    desc = e.get("description") or f"List {label_of(e)} records."
    return ToolSpec(name=f"list_{e['key']}", description=f"{desc} Read-only. All filters are optional.", parameters=_obj(props))


def _write_tool(name: str, description: str, action: dict, e: dict, by_id: dict) -> ToolSpec:
    keys = input_fields(action, e)
    fields = {f["key"]: f for f in e["fields"]}
    props = {k: field_schema(fields[k], by_id) for k in keys if k in fields}
    return ToolSpec(name=name, description=description + " Call it as soon as the user wants this, even with partial details: "
                    "the server says what is still missing, and asks for confirmation before saving.", parameters=_obj(props))


def _lookup_tool(name: str, description: str, action: dict, e: dict, by_id: dict) -> ToolSpec | None:
    vf = verify_field(action, e)
    tok = next((f for f in e["fields"] if f["type"] == "token"), None)
    if not vf or tok is None:
        return None
    vfield = next(f for f in e["fields"] if f["key"] == vf)
    fmt = action.get("_ref_format")
    looks = f" (looks like {ref_example(fmt)})" if fmt else ""
    props = {"ref_code": {"type": "string", "description": f"The {label_of(tok)} the user was given{looks}. Never a phone number."},
             vf: field_schema(vfield, by_id)}
    guide = (f" Only for {label_of(e)} records{looks}. Needs BOTH the {label_of(tok)} and the {label_of(vfield)}; "
             f"if the user does not give the {label_of(tok)}, ask for it before calling.")
    return ToolSpec(name=name, description=(description + guide).strip(), parameters=_obj(props, ["ref_code", vf]))


def _external_tool(a: dict) -> ToolSpec:
    props, required = {}, []
    for p in (a.get("config") or {}).get("params") or []:
        desc = p.get("description") or p["name"]
        if p.get("type") == "date":
            desc += " Format YYYY-MM-DD."
        props[p["name"]] = {"type": PARAM_TYPES.get(p.get("type", "string"), "string"), "description": desc}
        if p.get("required", True):
            required.append(p["name"])
    return ToolSpec(name=a["name"], description=a["description"] + " Read-only lookup in the organisation's system.",
                    parameters=_obj(props, required))


def build_toolset(snapshot: dict) -> tuple[list[ToolSpec], dict[str, Binding]]:
    tools: list[ToolSpec] = []
    bindings: dict[str, Binding] = {}
    by_id = {e["id"]: e for e in snapshot.get("entities") or []}

    def add(spec: ToolSpec | None, b: Binding):
        if spec is not None and spec.name not in bindings and len(tools) < MAX_TOOLS:
            tools.append(spec)
            bindings[spec.name] = b

    if snapshot.get("has_knowledge"):
        add(SEARCH_KNOWLEDGE, Binding("search"))

    all_actions = [a for a in snapshot.get("actions") or [] if a.get("enabled", True)]
    actions = [a for a in all_actions if a.get("entity_id") in by_id]
    covered_create = {a["entity_id"] for a in actions if a["type"] in CREATE_TYPES}
    covered_lookup = {a["entity_id"] for a in actions if a["type"] == "lookup_record"}

    for e in by_id.values():
        if e["bot_can_read"]:
            add(_list_tool(e, by_id), Binding("list", e))
    for a in actions:
        e = by_id[a["entity_id"]]
        if a["type"] in ("lookup_record", "update_record_status"):
            a = {**a, "_ref_format": ref_format(all_actions, a["entity_id"])}
        if a["type"] in CREATE_TYPES:
            add(_write_tool(a["name"], a["description"], a, e, by_id), Binding("write", e, a))
        elif a["type"] == "check_availability":
            add(_write_tool(a["name"], a["description"], a, e, by_id), Binding("check", e, a))
        elif a["type"] == "lookup_record":
            add(_lookup_tool(a["name"], a["description"], a, e, by_id), Binding("lookup", e, a))
        elif a["type"] == "update_record_status":
            add(_lookup_tool(a["name"], a["description"], a, e, by_id), Binding("status", e, a))
    for e in by_id.values():
        if e["bot_can_create"] and e["id"] not in covered_create:
            a = {"id": None, "name": f"create_{e['key']}", "type": "create_record", "entity_id": e["id"], "config": {},
                 "requires_confirmation": True, "description": e.get("description") or ""}
            add(_write_tool(a["name"], f"Save a new {label_of(e)}. {e.get('description') or ''}".strip(), a, e, by_id), Binding("write", e, a))
        if e["bot_can_update_own"] and e["id"] not in covered_lookup:
            a = {"id": None, "name": f"lookup_{e['key']}", "type": "lookup_record", "entity_id": e["id"], "config": {},
                 "requires_confirmation": False, "description": "", "_ref_format": ref_format(all_actions, e["id"])}
            add(_lookup_tool(a["name"], f"Look up the user's own {label_of(e)} by reference number and verification detail.", a, e, by_id),
                Binding("lookup", e, a))
    for a in all_actions:
        if a["type"] == "external_query" and a.get("data_source_id"):
            add(_external_tool(a), Binding("external", None, a))
    if ((snapshot.get("config") or {}).get("handoff") or {}).get("enabled"):
        add(HANDOFF, Binding("handoff"))
    return tools, bindings


def build_tools(snapshot: dict) -> list[ToolSpec]:
    return build_toolset(snapshot)[0]
