// Turns a booking/form action's config into plain choices for the visual builder and back.
// Anything the builder cannot show (unknown steps, unusual conditions) makes parse() return null,
// and the page falls back to the JSON editor, so no setting is ever lost.
import type { Entity, EntityField } from "../api/types";

export interface RefChoice { match_on: string; optional: boolean }
export interface BuilderModel {
  inputs: string[];
  refs: Record<string, RefChoice>;
  days: { on: boolean; field: string; mode: "fixed" | "linked"; fixed: string[]; source: string; message: string };
  capacity: { on: boolean; field: string; also: string[]; mode: "fixed" | "linked"; max: number; maxFrom: string; statuses: string[]; message: string };
  duplicate: { on: boolean; fields: string[]; statuses: string[]; message: string };
  token: { on: boolean; field: string; format: string; scope: string; reset: "never" | "daily" | "monthly" };
  status: { on: boolean; value: string };
  notify: { on: boolean; channel: "webhook" | "sms"; url: string; secret: string; to_field: string; template: string; templateHi: string; optional: boolean };
  success: { en: string; hi: string };
  rate: { on: boolean; per: string; max: number; window: "1h" | "1d" | "7d" | "30d" };
  extra: Record<string, unknown>; // top-level keys the builder does not edit (kept as they are)
}

const KNOWN_TOP = new Set(["input_fields", "steps", "success_template", "rate_limit"]);
const ORDER = ["validate", "resolve_reference", "check_rule", "check_capacity", "check_duplicate", "generate_token", "insert_record", "notify"];

export const fieldsOf = (e: Entity) => Object.fromEntries(e.fields.map((f) => [f.key, f])) as Record<string, EntityField>;
export const statusField = (e: Entity) => e.fields.find((f) => f.key === "status" && f.type === "enum");
export const tokenField = (e: Entity) => e.fields.find((f) => f.type === "token");
const firstOf = (e: Entity, ...types: string[]) => e.fields.find((f) => types.includes(f.type))?.key ?? "";

/** A starting model for a new booking/form action on this entity. */
export function defaults(e: Entity): BuilderModel {
  const st = statusField(e);
  const tok = tokenField(e);
  const date = firstOf(e, "date");
  const phone = firstOf(e, "phone", "email");
  const refs = e.fields.filter((f) => f.type === "reference");
  const prefix = (e.key.replace(/[^a-z]/g, "").slice(0, 3) || "REF").toUpperCase();
  const firstStatus = st?.options?.[0] ?? "";
  return {
    inputs: e.fields.filter((f) => f.type !== "token" && f.key !== "status").map((f) => f.key),
    refs: Object.fromEntries(refs.map((f) => [f.key, { match_on: "name", optional: !f.required }])),
    days: { on: false, field: date, mode: "fixed", fixed: ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat"], source: "", message: "We are closed on that day. Please choose another date." },
    capacity: { on: false, field: date, also: [], mode: "fixed", max: 20, maxFrom: "", statuses: firstStatus ? [firstStatus] : [],
      message: date ? `Sorry, {{${date}:DD MMM YYYY}} is fully booked. Please choose another date.` : "Sorry, we are fully booked." },
    duplicate: { on: !!(phone && date), fields: [phone, date].filter(Boolean), statuses: firstStatus ? [firstStatus] : [],
      message: "You already have a booking for this: {{existing.ref_code}}" },
    token: { on: !!tok, field: tok?.key ?? "", format: date ? `${prefix}-{${date}:YYYYMMDD}-{seq:03}` : `${prefix}-{YYYYMMDD}-{seq:03}`,
      scope: date ? `{${date}}` : "", reset: date ? "never" : "daily" },
    status: { on: !!firstStatus, value: firstStatus },
    notify: { on: false, channel: "webhook", url: "", secret: "", to_field: phone, template: "", templateHi: "", optional: true },
    success: { en: tok ? `Done. Your reference number is {{${tok.key}}}.` : "Done, your details are saved.", hi: "" },
    rate: { on: !!phone, per: phone, max: 3, window: "1d" },
    extra: {},
  };
}

/** "$key" for every field, plus an optional status list. Returns null if the condition has anything else. */
function readWhere(w: Record<string, unknown>): { fields: string[]; statuses: string[] } | null {
  const fields: string[] = [];
  let statuses: string[] = [];
  for (const [k, v] of Object.entries(w)) {
    if (v === `$${k}`) fields.push(k);
    else if (k === "status" && Array.isArray(v) && v.every((x) => typeof x === "string")) statuses = v as string[];
    else return null;
  }
  return { fields, statuses };
}

export function parse(cfg: Record<string, any>, e: Entity): BuilderModel | null {
  const m = defaults(e);
  m.days.on = m.capacity.on = m.duplicate.on = m.token.on = m.status.on = m.notify.on = m.rate.on = false;
  m.refs = {};
  m.extra = Object.fromEntries(Object.entries(cfg).filter(([k]) => !KNOWN_TOP.has(k)));
  if (cfg.input_fields) m.inputs = cfg.input_fields;
  const steps: any[] = cfg.steps ?? [];
  let last = -1;
  const seen = new Set<string>();
  for (const st of steps) {
    const at = ORDER.indexOf(st.type);
    if (at < 0 || at < last) return null;
    if (st.type !== "resolve_reference" && seen.has(st.type)) return null;
    last = at; seen.add(st.type);
    switch (st.type) {
      case "validate": break;
      case "resolve_reference": m.refs[st.field] = { match_on: st.match_on ?? "name", optional: !!st.optional }; break;
      case "check_rule":
        if (st.rule !== "weekday_allowed") return null;
        m.days = { on: true, field: st.field, mode: st.days ? "fixed" : "linked", fixed: st.days ?? m.days.fixed, source: st.source ?? "", message: st.message ?? "" };
        break;
      case "check_capacity": {
        const w = readWhere(st.count_where ?? {});
        if (!w) return null;
        const date = w.fields.find((k) => fieldsOf(e)[k]?.type === "date") ?? w.fields[0] ?? "";
        m.capacity = { on: true, field: date, also: w.fields.filter((k) => k !== date), statuses: w.statuses,
          mode: st.max_from ? "linked" : "fixed", max: st.max ?? 20, maxFrom: st.max_from ?? "", message: st.message ?? "" };
        break;
      }
      case "check_duplicate": {
        const w = readWhere(st.where ?? {});
        if (!w) return null;
        m.duplicate = { on: true, fields: w.fields, statuses: w.statuses, message: st.message ?? "" };
        break;
      }
      case "generate_token": m.token = { on: true, field: st.target_field, format: st.format, scope: st.scope ?? "", reset: st.reset ?? "never" }; break;
      case "insert_record": {
        const keys = Object.keys(st.set ?? {});
        if (keys.some((k) => k !== "status")) return null;
        m.status = { on: keys.length > 0, value: st.set?.status ?? m.status.value };
        break;
      }
      case "notify":
        m.notify = { on: true, channel: st.channel ?? "webhook", url: st.url ?? "", secret: st.secret ?? "", to_field: st.to_field ?? m.notify.to_field,
          template: st.template?.en ?? "", templateHi: st.template?.hi ?? "", optional: st.optional ?? true };
        break;
    }
  }
  if (!seen.has("insert_record") && steps.length) m.status.on = false;
  m.success = { en: cfg.success_template?.en ?? "", hi: cfg.success_template?.hi ?? "" };
  if (cfg.rate_limit) m.rate = { on: true, per: cfg.rate_limit.per, max: cfg.rate_limit.max, window: cfg.rate_limit.window ?? "1d" };
  return m;
}

/** saves = false for "check availability" (checks only, nothing saved). */
export function build(m: BuilderModel, e: Entity, entities: Entity[], saves = true): Record<string, any> {
  const f = fieldsOf(e);
  const byId = Object.fromEntries(entities.map((x) => [x.id, x]));
  const steps: any[] = [{ type: "validate" }];
  for (const k of m.inputs) {
    const fld = f[k];
    if (fld?.type !== "reference" || !fld.ref_entity_id) continue;
    const r = m.refs[k] ?? { match_on: "name", optional: !fld.required };
    steps.push({ type: "resolve_reference", field: k, entity: byId[fld.ref_entity_id]?.key ?? "", match_on: r.match_on, ...(r.optional ? { optional: true } : {}) });
  }
  if (m.days.on) steps.push({ type: "check_rule", rule: "weekday_allowed", field: m.days.field,
    ...(m.days.mode === "fixed" ? { days: m.days.fixed } : { source: m.days.source }), ...(m.days.message ? { message: m.days.message } : {}) });
  const where = (keys: string[], statuses: string[]) => ({
    ...Object.fromEntries(keys.filter(Boolean).map((k) => [k, `$${k}`])), ...(statuses.length ? { status: statuses } : {}) });
  if (m.capacity.on) steps.push({ type: "check_capacity", count_where: where([m.capacity.field, ...m.capacity.also], m.capacity.statuses),
    ...(m.capacity.mode === "linked" ? { max_from: m.capacity.maxFrom } : { max: m.capacity.max }), ...(m.capacity.message ? { message: m.capacity.message } : {}) });
  if (m.duplicate.on) steps.push({ type: "check_duplicate", where: where(m.duplicate.fields, m.duplicate.statuses), ...(m.duplicate.message ? { message: m.duplicate.message } : {}) });
  if (saves) {
    if (m.token.on) steps.push({ type: "generate_token", format: m.token.format, target_field: m.token.field,
      ...(m.token.scope ? { scope: m.token.scope } : {}), ...(m.token.reset !== "never" ? { reset: m.token.reset } : {}) });
    steps.push({ type: "insert_record", ...(m.status.on && m.status.value ? { set: { status: m.status.value } } : {}) });
    if (m.notify.on) steps.push(m.notify.channel === "sms"
      ? { type: "notify", channel: "sms", to_field: m.notify.to_field, template: { en: m.notify.template, ...(m.notify.templateHi.trim() ? { hi: m.notify.templateHi } : {}) }, optional: m.notify.optional }
      : { type: "notify", channel: "webhook", ...(m.notify.url ? { url: m.notify.url } : {}), ...(m.notify.secret ? { secret: m.notify.secret } : {}), optional: m.notify.optional });
  }
  const success = Object.fromEntries(Object.entries(m.success).filter(([, v]) => v.trim()));
  return {
    ...m.extra,
    input_fields: m.inputs,
    steps,
    ...(Object.keys(success).length ? { success_template: success } : {}),
    ...(m.rate.on && m.rate.per ? { rate_limit: { per: m.rate.per, max: m.rate.max, window: m.rate.window } } : {}),
  };
}

/** Example of what a token format produces, for the live preview. */
export function previewToken(format: string, e: Entity, entities: Entity[]): string {
  const f = fieldsOf(e);
  const byId = Object.fromEntries(entities.map((x) => [x.id, x]));
  const d = new Date(Date.now() + 86400000);
  const p = (n: number) => String(n).padStart(2, "0");
  const ymd = `${d.getFullYear()}${p(d.getMonth() + 1)}${p(d.getDate())}`;
  return format.replace(/\{([^{}]+)\}/g, (_, inner: string) => {
    const [name, spec] = inner.split(":");
    if (name === "seq") return "1".padStart(Number(spec ?? 0) || 1, "0");
    if (name === "rand") return "K7Q2MX".slice(0, Number(spec ?? 6));
    const today: Record<string, string> = { YYYYMMDD: ymd, YYMMDD: ymd.slice(2), YYYYMM: ymd.slice(0, 6), YYYY: ymd.slice(0, 4), MM: ymd.slice(4, 6), DD: ymd.slice(6) };
    if (today[name]) return today[name];
    if (spec && f[name]?.type === "date") return spec === "YYYYMMDD" ? ymd : spec === "YYMMDD" ? ymd.slice(2) : ymd;
    const [ref, sub] = name.split(".");
    if (sub && f[ref]?.ref_entity_id) return (byId[f[ref].ref_entity_id!]?.key.slice(0, 4) ?? "REF").toUpperCase();
    return name.toUpperCase();
  });
}
