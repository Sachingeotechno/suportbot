import { useState, type ReactNode } from "react";
import { useActions, useCreateAction, useDataSources, useDeleteAction, useEntities, useRetryDelivery, useTestAction, useUpdateAction, useWebhookDeliveries } from "../api/hooks";
import type { Action, ActionType, DataSource, Entity, EntityField } from "../api/types";
import { ApiError } from "../api/client";
import BotPicker from "../components/BotPicker";
import { Badge, Button, Card, ErrorBox, Field, fieldErr, Input, PageHeader, Select } from "../components/ui";
import { useAuth } from "../lib/auth";
import { useCurrentBot } from "../lib/currentBot";
import { build, defaults, fieldsOf, parse, previewToken, statusField, tokenField, type BuilderModel } from "../lib/actionModel";
import { toKey, WEEKDAYS } from "../lib/fieldKinds";

// ---- what the bot can do, in plain words -------------------------------------------------
const KINDS: { type: ActionType; title: string; text: string; example: string; name: (k: string) => string; desc: (l: string) => string }[] = [
  { type: "composite", title: "Book or register", text: "The bot collects details, checks your rules, saves the form and gives a reference number.",
    example: "Book an appointment, register a complaint", name: (k) => `book_${k}`,
    desc: (l) => `Book or register a ${l} for the user. Use when the user wants to book, fix, schedule or register a ${l}.` },
  { type: "lookup_record", title: "Check status", text: "A visitor gives their reference number and mobile number; the bot tells them the status.",
    example: "Is my appointment confirmed?", name: (k) => `check_${k}_status`,
    desc: (l) => `Check the status of the user's own ${l} using the reference number and the mobile number used when booking.` },
  { type: "update_record_status", title: "Cancel or change status", text: "A visitor cancels (or changes) their own entry with their reference number and mobile number.",
    example: "Cancel my visit", name: (k) => `cancel_${k}`,
    desc: (l) => `Cancel the user's own ${l} using the reference number and the mobile number used when booking.` },
  { type: "check_availability", title: "Check availability", text: "Runs your rules (open days, limits) without saving anything.",
    example: "Is Saturday free?", name: (k) => `check_${k}_availability`,
    desc: (l) => `Check whether a ${l} is possible on a date before booking. Use when the user asks if a day or slot is free.` },
  { type: "external_query", title: "Read from another system", text: "Looks something up in another database or API you connected under Data sources.",
    example: "Exam result, bed availability", name: () => "lookup_external", desc: () => "Look up information in the connected system. Use when the user asks for it." },
];
const kindOf = (t: ActionType) => KINDS.find((k) => k.type === t) ?? KINDS[0];
const EXTERNAL_EXAMPLES: Record<DataSource["kind"], object> = {
  postgres: { query: "SELECT ward, free_beds FROM bed_status WHERE ward ILIKE :ward", params: [{ name: "ward", description: "Ward name" }], max_rows: 5 },
  rest: { path: "/beds?ward={ward}", result_path: "data.beds", params: [{ name: "ward", description: "Ward name" }], max_rows: 5 },
};
const EXTERNAL_HELP = "Read-only. PostgreSQL: one SELECT with :param placeholders. REST: GET base_url + path with {param} placeholders; result_path picks the list out of the JSON. params describe what the bot must ask for (type: string, integer, number, boolean, date).";

function initialConfig(type: ActionType, e: Entity, entities: Entity[]): Record<string, any> {
  const st = statusField(e);
  const verify = e.fields.find((f) => f.type === "phone" || f.type === "email")?.key;
  if (type === "lookup_record") return { verify_field: verify };
  if (type === "update_record_status") {
    const opts = st?.options ?? [];
    const cancel = opts.find((o) => /cancel/i.test(o)) ?? opts[opts.length - 1] ?? "Cancelled";
    const tok = tokenField(e)?.key;
    return { verify_field: verify, set_status: cancel, allowed_from: opts.filter((o) => o !== cancel).slice(0, 1),
      success_template: { en: tok ? `Your booking {{${tok}}} is now ${cancel.toLowerCase()}.` : `Done: ${cancel.toLowerCase()}.` } };
  }
  const m = defaults(e);
  return build(m, e, entities, type !== "check_availability");
}

// ---- small building blocks ---------------------------------------------------------------
function Choice({ active, title, text, example, onClick }: { active: boolean; title: string; text: string; example: string; onClick: () => void }) {
  return (
    <button type="button" onClick={onClick}
      className={`rounded-lg border p-3 text-left transition ${active ? "border-indigo-500 bg-indigo-50 ring-2 ring-indigo-100" : "border-slate-200 bg-white hover:border-slate-300"}`}>
      <div className="text-sm font-semibold text-slate-800">{title}</div>
      <div className="mt-1 text-xs text-slate-600">{text}</div>
      <div className="mt-2 text-xs text-slate-400">e.g. {example}</div>
    </button>
  );
}

function Rule({ on, onToggle, title, text, children }: { on: boolean; onToggle?: (v: boolean) => void; title: string; text: string; children?: ReactNode }) {
  return (
    <div className={`rounded-lg border ${on ? "border-indigo-200 bg-white" : "border-slate-200 bg-slate-50"}`}>
      <label className="flex cursor-pointer items-start gap-3 px-4 py-3">
        {onToggle ? <input type="checkbox" className="mt-1" checked={on} onChange={(e) => onToggle(e.target.checked)} /> : <span className="mt-1 w-[13px]" />}
        <span><span className="text-sm font-semibold text-slate-800">{title}</span><span className="block text-xs text-slate-500">{text}</span></span>
      </label>
      {on && children && <div className="space-y-3 border-t border-slate-100 px-4 py-3 pl-10">{children}</div>}
    </div>
  );
}

const label = (f?: EntityField) => f?.label.en || f?.key || "";
function FieldPick({ value, onChange, fields, empty }: { value: string; onChange: (v: string) => void; fields: EntityField[]; empty?: string }) {
  return (
    <Select value={value} onChange={(e) => onChange(e.target.value)}>
      {empty !== undefined && <option value="">{empty}</option>}
      {fields.map((f) => <option key={f.key} value={f.key}>{label(f)}</option>)}
    </Select>
  );
}
function Checks({ options, value, onChange }: { options: { value: string; label: string }[]; value: string[]; onChange: (v: string[]) => void }) {
  return (
    <div className="flex flex-wrap gap-x-4 gap-y-1">
      {options.map((o) => (
        <label key={o.value} className="flex items-center gap-1.5 text-sm">
          <input type="checkbox" checked={value.includes(o.value)} onChange={(e) => onChange(e.target.checked ? [...value, o.value] : value.filter((x) => x !== o.value))} /> {o.label}
        </label>
      ))}
    </div>
  );
}
function Chips({ items, onPick }: { items: { text: string; label: string }[]; onPick: (t: string) => void }) {
  return (
    <div className="flex flex-wrap gap-1">
      {items.map((i) => (
        <button key={i.text} type="button" onClick={() => onPick(i.text)} className="rounded bg-slate-100 px-1.5 py-0.5 text-[11px] text-slate-700 hover:bg-indigo-100" title={i.text}>+ {i.label}</button>
      ))}
    </div>
  );
}
function Message({ label: l, value, onChange, chips }: { label: string; value: string; onChange: (v: string) => void; chips: { text: string; label: string }[] }) {
  return (
    <Field label={l}>
      <textarea className="w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm" rows={2} value={value} onChange={(e) => onChange(e.target.value)} />
      <div className="mt-1"><Chips items={chips} onPick={(t) => onChange(`${value}${value && !value.endsWith(" ") ? " " : ""}${t}`)} /></div>
    </Field>
  );
}

// ---- the booking / form builder ----------------------------------------------------------
function BookingBuilder({ m, set, entity, entities, saves }: { m: BuilderModel; set: (m: BuilderModel) => void; entity: Entity; entities: Entity[]; saves: boolean }) {
  const byId = Object.fromEntries(entities.map((x) => [x.id, x]));
  const all = entity.fields;
  const askable = all.filter((f) => f.type !== "token" && f.key !== "status");
  const dates = all.filter((f) => f.type === "date");
  const contacts = all.filter((f) => f.type === "phone" || f.type === "email");
  const refs = all.filter((f) => f.type === "reference" && f.ref_entity_id);
  const statusOpts = statusField(entity)?.options ?? [];
  const tokens = all.filter((f) => f.type === "token");
  // Values that can come from a linked entry, e.g. "department.daily_capacity"
  const linked = (pred: (f: EntityField) => boolean) => refs.flatMap((r) => (byId[r.ref_entity_id!]?.fields ?? []).filter(pred)
    .map((t) => ({ value: `${r.key}.${t.key}`, label: `${label(r)} → ${label(t)}` })));
  const daySources = linked((t) => t.type === "enum" && (t.options ?? []).length > 0 && (t.options ?? []).every((o) => WEEKDAYS.includes(o.slice(0, 3))));
  const limitSources = linked((t) => t.type === "integer" || t.type === "number");
  const codeSources = linked((t) => t.type === "text");
  const chips = [
    ...askable.filter((f) => m.inputs.includes(f.key)).flatMap((f) => f.type === "date"
      ? [{ text: `{{${f.key}:DD MMM YYYY}}`, label: label(f) }]
      : f.type === "reference" ? [{ text: `{{${f.key}.name}}`, label: `${label(f)} name` }] : [{ text: `{{${f.key}}}`, label: label(f) }]),
    ...tokens.map((t) => ({ text: `{{${t.key}}}`, label: label(t) })),
  ];
  const checkChips = chips.filter((c) => !tokens.some((t) => c.text.includes(t.key)));
  const dupChips = [...checkChips, { text: "{{existing.ref_code}}", label: "existing reference no." }];
  const upd = <K extends keyof BuilderModel>(k: K, v: Partial<BuilderModel[K]>) => set({ ...m, [k]: { ...(m[k] as object), ...v } });
  const scopes = [
    { value: "never|", label: "Never: one running number" },
    { value: "daily|", label: "Every day (from 001 again)" },
    { value: "monthly|", label: "Every month" },
    { value: "never|{YYYY}", label: "Every year" },
    ...dates.map((d) => ({ value: `never|{${d.key}}`, label: `Separately for each ${label(d).toLowerCase()}` })),
    ...dates.flatMap((d) => codeSources.map((c) => ({ value: `never|{${c.value}}:{${d.key}}`, label: `Separately for each ${c.label} and ${label(d).toLowerCase()}` }))),
  ];
  const scopeVal = `${m.token.reset}|${m.token.scope}`;
  const tokenParts = [
    { text: "{seq:03}", label: "Counter 001" }, { text: "{seq:04}", label: "Counter 0001" },
    { text: "{YYYYMMDD}", label: "Today's date" },
    ...dates.map((d) => ({ text: `{${d.key}:YYYYMMDD}`, label: label(d) })),
    ...codeSources.map((c) => ({ text: `{${c.value}}`, label: c.label })),
    { text: "{rand:6}", label: "6 random letters" },
  ];

  return (
    <div className="space-y-3">
      <Rule on title="1. Details the bot collects" text="Ticked fields are asked in this order. Fields marked * on Lists & forms are compulsory.">
        <div className="grid gap-2 sm:grid-cols-2">
          {askable.map((f) => (
            <div key={f.key} className="flex flex-wrap items-center gap-2 text-sm">
              <label className="flex items-center gap-2">
                <input type="checkbox" checked={m.inputs.includes(f.key)}
                  onChange={(e) => set({ ...m, inputs: e.target.checked ? askable.filter((x) => m.inputs.includes(x.key) || x.key === f.key).map((x) => x.key) : m.inputs.filter((x) => x !== f.key) })} />
                {label(f)}{f.required && <span className="text-red-500">*</span>}
              </label>
              {f.type === "reference" && m.inputs.includes(f.key) && (
                <span className="flex items-center gap-1 text-xs text-slate-500">
                  find the {byId[f.ref_entity_id!]?.label.en ?? "entry"} by its
                  <select className="rounded border border-slate-300 px-1 py-0.5" value={m.refs[f.key]?.match_on ?? "name"}
                    onChange={(e) => set({ ...m, refs: { ...m.refs, [f.key]: { match_on: e.target.value, optional: m.refs[f.key]?.optional ?? !f.required } } })}>
                    {(byId[f.ref_entity_id!]?.fields ?? []).filter((t) => t.type === "text").map((t) => <option key={t.key} value={t.key}>{label(t).toLowerCase()}</option>)}
                  </select>
                </span>
              )}
            </div>
          ))}
        </div>
      </Rule>

      {dates.length > 0 && (
        <Rule on={m.days.on} onToggle={(v) => upd("days", { on: v })} title="2. Only on open days" text="Refuse dates when you are closed.">
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Which date?"><FieldPick value={m.days.field} onChange={(v) => upd("days", { field: v })} fields={dates} /></Field>
            <Field label="Open days come from">
              <Select value={m.days.mode} onChange={(e) => upd("days", { mode: e.target.value as "fixed" | "linked", source: m.days.source || daySources[0]?.value || "" })}>
                <option value="fixed">The days I tick here</option>
                {daySources.length > 0 && <option value="linked">The linked entry (e.g. each department's working days)</option>}
              </Select>
            </Field>
          </div>
          {m.days.mode === "fixed"
            ? <Checks options={WEEKDAYS.map((d) => ({ value: d, label: d }))} value={m.days.fixed} onChange={(v) => upd("days", { fixed: v })} />
            : <Field label="Days listed in"><Select value={m.days.source} onChange={(e) => upd("days", { source: e.target.value })}>{daySources.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}</Select></Field>}
          <Message label="Message when closed" value={m.days.message} onChange={(v) => upd("days", { message: v })} chips={checkChips} />
        </Rule>
      )}

      <Rule on={m.capacity.on} onToggle={(v) => upd("capacity", { on: v })} title={`${dates.length ? "3" : "2"}. Limit how many`} text="Stop taking bookings when a day (or a slot, or a doctor's day) is full.">
        <div className="grid gap-3 sm:grid-cols-3">
          <Field label="Count bookings with the same"><FieldPick value={m.capacity.field} onChange={(v) => upd("capacity", { field: v })} fields={askable} /></Field>
          <Field label="Most allowed">
            <Select value={m.capacity.mode} onChange={(e) => upd("capacity", { mode: e.target.value as "fixed" | "linked", maxFrom: m.capacity.maxFrom || limitSources[0]?.value || "" })}>
              <option value="fixed">A fixed number</option>
              {limitSources.length > 0 && <option value="linked">A number from the linked entry</option>}
            </Select>
          </Field>
          {m.capacity.mode === "fixed"
            ? <Field label="Number"><Input type="number" min={0} value={m.capacity.max} onChange={(e) => upd("capacity", { max: Number(e.target.value) })} /></Field>
            : <Field label="Number from"><Select value={m.capacity.maxFrom} onChange={(e) => upd("capacity", { maxFrom: e.target.value })}>{limitSources.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}</Select></Field>}
        </div>
        <div className="text-xs text-slate-600">…and also the same (optional):</div>
        <Checks options={askable.filter((f) => f.key !== m.capacity.field).map((f) => ({ value: f.key, label: label(f) }))} value={m.capacity.also} onChange={(v) => upd("capacity", { also: v })} />
        {statusOpts.length > 0 && (<><div className="text-xs text-slate-600">Only count entries whose status is:</div>
          <Checks options={statusOpts.map((o) => ({ value: o, label: o }))} value={m.capacity.statuses} onChange={(v) => upd("capacity", { statuses: v })} /></>)}
        <Message label="Message when full" value={m.capacity.message} onChange={(v) => upd("capacity", { message: v })} chips={checkChips} />
      </Rule>

      <Rule on={m.duplicate.on} onToggle={(v) => upd("duplicate", { on: v })} title={`${dates.length ? "4" : "3"}. Stop double bookings`} text="Refuse a second booking with the same details, e.g. the same mobile number on the same day.">
        <div className="text-xs text-slate-600">It is a double booking when these are all the same:</div>
        <Checks options={askable.map((f) => ({ value: f.key, label: label(f) }))} value={m.duplicate.fields} onChange={(v) => upd("duplicate", { fields: v })} />
        {statusOpts.length > 0 && (<><div className="text-xs text-slate-600">…and the earlier entry's status is:</div>
          <Checks options={statusOpts.map((o) => ({ value: o, label: o }))} value={m.duplicate.statuses} onChange={(v) => upd("duplicate", { statuses: v })} /></>)}
        <Message label="Message for a double booking" value={m.duplicate.message} onChange={(v) => upd("duplicate", { message: v })} chips={dupChips} />
      </Rule>

      {saves && (<>
        <Rule on={m.token.on} onToggle={tokens.length ? (v) => upd("token", { on: v, field: m.token.field || tokens[0].key }) : undefined}
          title="Give a reference number" text={tokens.length ? "The visitor gets it after saving and uses it to check or cancel." : "Add a \"Reference number\" field to this form on Lists & forms first."}>
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Number format">
              <Input value={m.token.format} onChange={(e) => upd("token", { format: e.target.value })} />
              <div className="mt-1"><Chips items={tokenParts} onPick={(t) => upd("token", { format: m.token.format + t })} /></div>
            </Field>
            <div>
              <div className="mb-1 text-sm font-medium text-slate-700">Example</div>
              <div className="rounded-md bg-indigo-50 px-3 py-2 font-mono text-base text-indigo-900">{previewToken(m.token.format, entity, entities) || "…"}</div>
              <div className="mt-1 text-xs text-slate-500">Type fixed letters such as <code>APT-</code> and add parts with the buttons.</div>
            </div>
          </div>
          <Field label="Start the counter again">
            <Select value={scopes.some((s) => s.value === scopeVal) ? scopeVal : "custom"} onChange={(e) => { if (e.target.value !== "custom") { const [reset, scope] = e.target.value.split("|"); upd("token", { reset: reset as "never", scope }); } }}>
              {scopes.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}
              {!scopes.some((s) => s.value === scopeVal) && <option value="custom">Custom ({m.token.scope || m.token.reset})</option>}
            </Select>
          </Field>
          {tokens.length > 1 && <Field label="Save it in"><FieldPick value={m.token.field} onChange={(v) => upd("token", { field: v })} fields={tokens} /></Field>}
        </Rule>

        {statusOpts.length > 0 && (
          <Rule on={m.status.on} onToggle={(v) => upd("status", { on: v })} title="Save with status" text="The status a new entry starts with.">
            <div className="max-w-xs"><Select value={m.status.value} onChange={(e) => upd("status", { value: e.target.value })}>{statusOpts.map((o) => <option key={o}>{o}</option>)}</Select></div>
          </Rule>
        )}

        <Rule on title="Message after saving" text="What the bot says when it is done. Add details with the buttons.">
          <Message label="English" value={m.success.en} onChange={(v) => set({ ...m, success: { ...m.success, en: v } })} chips={chips} />
          <Message label="Hindi (optional)" value={m.success.hi} onChange={(v) => set({ ...m, success: { ...m.success, hi: v } })} chips={chips} />
        </Rule>
      </>)}

      {contacts.length > 0 && (
        <Rule on={m.rate.on} onToggle={(v) => upd("rate", { on: v, per: m.rate.per || contacts[0].key })} title="Limit per person" text="Stops one person from booking too many times.">
          <div className="flex flex-wrap items-center gap-2 text-sm">
            At most <div className="w-24"><Input type="number" min={1} value={m.rate.max} onChange={(e) => upd("rate", { max: Number(e.target.value) })} /></div>
            per <div className="w-48"><FieldPick value={m.rate.per} onChange={(v) => upd("rate", { per: v })} fields={contacts} /></div>
            in <div className="w-36"><Select value={m.rate.window} onChange={(e) => upd("rate", { window: e.target.value as "1d" })}>
              <option value="1h">1 hour</option><option value="1d">1 day</option><option value="7d">7 days</option><option value="30d">30 days</option></Select></div>
          </div>
        </Rule>
      )}

      {saves && (
        <Rule on={m.notify.on} onToggle={(v) => upd("notify", { on: v })} title="Send a notification" text="After saving, send an SMS to the visitor or the details to another system (webhook).">
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Send"><Select value={m.notify.channel} onChange={(e) => upd("notify", { channel: e.target.value as "sms" })}>
              <option value="webhook">To another system (web address)</option>{contacts.some((c) => c.type === "phone") && <option value="sms">An SMS to the visitor</option>}</Select></Field>
            {m.notify.channel === "webhook"
              ? <Field label="Web address (https://…)"><Input value={m.notify.url} placeholder="https://hms.example.in/hooks/booking" onChange={(e) => upd("notify", { url: e.target.value })} /></Field>
              : <Field label="Mobile number field"><FieldPick value={m.notify.to_field} onChange={(v) => upd("notify", { to_field: v })} fields={contacts.filter((c) => c.type === "phone")} /></Field>}
          </div>
          {m.notify.channel === "webhook"
            ? <Field label="Signing secret name (optional, from Secrets)"><Input value={m.notify.secret} onChange={(e) => upd("notify", { secret: e.target.value })} /></Field>
            : <><Message label="SMS text" value={m.notify.template} onChange={(v) => upd("notify", { template: v })} chips={chips} /><Message label="SMS text in Hindi (optional)" value={m.notify.templateHi} onChange={(v) => upd("notify", { templateHi: v })} chips={chips} /></>}
          <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={!m.notify.optional} onChange={(e) => upd("notify", { optional: !e.target.checked })} /> If sending fails, do not save the booking</label>
        </Rule>
      )}
    </div>
  );
}

function StatusBuilder({ type, cfg, set, entity }: { type: ActionType; cfg: Record<string, any>; set: (c: Record<string, any>) => void; entity: Entity }) {
  const contacts = entity.fields.filter((f) => f.type === "phone" || f.type === "email");
  const statusOpts = statusField(entity)?.options ?? [];
  const tok = tokenField(entity);
  const chips = [...(tok ? [{ text: `{{${tok.key}}}`, label: label(tok) }] : []), ...entity.fields.filter((f) => f.type === "text").slice(0, 3).map((f) => ({ text: `{{${f.key}}}`, label: label(f) }))];
  return (
    <div className="space-y-3">
      {!tok && <div className="rounded-md bg-amber-50 px-3 py-2 text-sm text-amber-900">This form has no "Reference number" field. Add one on Lists & forms: visitors need it to find their entry.</div>}
      <Rule on title="How the visitor proves it is theirs" text="They give their reference number and this detail, which must match what they gave when booking.">
        <div className="max-w-xs"><Select value={cfg.verify_field ?? ""} onChange={(e) => set({ ...cfg, verify_field: e.target.value })}>
          {contacts.map((f) => <option key={f.key} value={f.key}>{label(f)}</option>)}</Select></div>
      </Rule>
      {type === "update_record_status" && (<>
        <Rule on title="Change the status to" text="E.g. Cancelled.">
          <div className="max-w-xs"><Select value={cfg.set_status ?? ""} onChange={(e) => set({ ...cfg, set_status: e.target.value })}>
            {statusOpts.map((o) => <option key={o}>{o}</option>)}</Select></div>
        </Rule>
        <Rule on title="Only when the current status is" text="E.g. only Booked entries can be cancelled; leave all unticked to allow any.">
          <Checks options={statusOpts.map((o) => ({ value: o, label: o }))} value={cfg.allowed_from ?? []} onChange={(v) => set({ ...cfg, allowed_from: v })} />
        </Rule>
        <Rule on title="Message after the change" text="What the bot says when it is done.">
          <Message label="English" value={cfg.success_template?.en ?? ""} onChange={(v) => set({ ...cfg, success_template: { ...cfg.success_template, en: v } })} chips={chips} />
        </Rule>
      </>)}
    </div>
  );
}

const DELIVERY_STYLE: Record<string, string> = {
  delivered: "bg-green-100 text-green-800", failed: "bg-red-100 text-red-700", retrying: "bg-amber-100 text-amber-800", pending: "bg-slate-100 text-slate-700",
};

function WebhookLog({ botId }: { botId: string }) {
  const { can } = useAuth();
  const [status, setStatus] = useState("");
  const [page, setPage] = useState(1);
  const [open, setOpen] = useState<string | null>(null);
  const q = useWebhookDeliveries(botId, status, page);
  const retry = useRetryDelivery();
  const pages = q.data ? Math.max(1, Math.ceil(q.data.total / q.data.size)) : 1;
  if (q.data && q.data.total === 0 && !status) return null; // no notify steps with a URL yet
  return (
    <Card title="Webhook deliveries" actions={
      <div className="w-36"><Select value={status} onChange={(e) => { setStatus(e.target.value); setPage(1); }}>
        <option value="">All</option><option value="failed">Failed</option><option value="retrying">Retrying</option><option value="delivered">Delivered</option>
      </Select></div>
    }>
      <p className="mb-2 text-xs text-slate-500">Notify steps with a URL. Each POST carries X-SupportBot-Event, -Delivery, -Timestamp and, with a secret, X-SupportBot-Signature (HMAC-SHA256 of "timestamp.body"). Up to 5 tries.</p>
      <ErrorBox error={q.error || retry.error} />
      <ul className="divide-y divide-slate-100 text-sm">
        {q.data?.items.map((d) => (
          <li key={d.id} className="py-2">
            <div className="flex items-center justify-between gap-3">
              <button className="min-w-0 text-left" onClick={() => setOpen(open === d.id ? null : d.id)}>
                <span className={`mr-2 rounded px-2 py-0.5 text-xs font-medium ${DELIVERY_STYLE[d.status]}`}>{d.status}</span>
                <span className="font-mono text-xs">{d.event}</span>
                <span className="ml-2 truncate text-xs text-slate-500">{d.url}</span>
              </button>
              <div className="flex shrink-0 items-center gap-2 text-xs text-slate-500">
                <span>{d.attempts} {d.attempts === 1 ? "try" : "tries"}{d.response_code ? ` · HTTP ${d.response_code}` : ""}</span>
                <span>{new Date(d.created_at).toLocaleString()}</span>
                {can("editor") && d.status !== "delivered" && d.status !== "pending" && (
                  <Button variant="secondary" onClick={() => retry.mutate(d.id)} disabled={retry.isPending}>Resend</Button>
                )}
              </div>
            </div>
            {d.last_error && d.status !== "delivered" && <div className="mt-1 text-xs text-red-600">{d.last_error}</div>}
            {open === d.id && <pre className="mt-2 max-h-56 overflow-auto rounded bg-slate-50 p-2 text-xs">{JSON.stringify(d.body, null, 2)}</pre>}
          </li>
        ))}
      </ul>
      {q.data?.items.length === 0 && <p className="py-3 text-center text-sm text-slate-500">Nothing here.</p>}
      {pages > 1 && (
        <div className="mt-2 flex items-center justify-end gap-2 text-xs">
          <Button variant="ghost" disabled={page <= 1} onClick={() => setPage(page - 1)}>‹ Prev</Button><span>{page} / {pages}</span>
          <Button variant="ghost" disabled={page >= pages} onClick={() => setPage(page + 1)}>Next ›</Button>
        </div>
      )}
    </Card>
  );
}


// ---- test form ---------------------------------------------------------------------------
function testFields(a: Action, e?: Entity): { key: string; label: string; field?: EntityField }[] {
  if (a.type === "external_query") return (a.config.params ?? []).map((p: { name: string; description?: string }) => ({ key: p.name, label: p.description || p.name }));
  if (!e) return [];
  const F = fieldsOf(e);
  if (a.type === "lookup_record" || a.type === "update_record_status") {
    const vf = a.config.verify_field ?? "phone";
    return [{ key: "ref_code", label: "Reference number" }, { key: vf, label: label(F[vf]) || vf, field: F[vf] }];
  }
  const keys: string[] = a.config.input_fields ?? e.fields.filter((f) => f.type !== "token" && f.key !== "status").map((f) => f.key);
  return keys.map((k) => ({ key: k, label: label(F[k]) || k, field: F[k] }));
}

function TestPanel({ action, entity, entities }: { action: Action; entity?: Entity; entities: Entity[] }) {
  const test = useTestAction();
  const fields = testFields(action, entity);
  const [vals, setVals] = useState<Record<string, string>>({});
  const [dry, setDry] = useState(true);
  const byId = Object.fromEntries(entities.map((x) => [x.id, x]));
  function run() {
    const args = Object.fromEntries(Object.entries(vals).filter(([, v]) => v !== "").map(([k, v]) => {
      const f = fields.find((x) => x.key === k)?.field;
      if (f?.type === "integer" || f?.type === "number") return [k, Number(v)];
      if (f?.type === "boolean") return [k, v === "true"];
      return [k, v];
    }));
    test.mutate({ id: action.id, args, dry_run: dry });
  }
  const ok = test.data && ["success", "found", "available", "ok"].includes(test.data.status);
  return (
    <Card title="Try it">
      <p className="mb-3 text-sm text-slate-600">Fill in example details the way a visitor would and click <b>Try</b>. With "practice run" on, nothing is saved.</p>
      <div className="grid gap-4 lg:grid-cols-2">
        <div className="space-y-2">
          {fields.map(({ key, label: l, field }) => (
            <Field key={key} label={l}>
              {field?.type === "enum" ? (
                <Select value={vals[key] ?? ""} onChange={(e) => setVals({ ...vals, [key]: e.target.value })}>
                  <option value="">—</option>{(field.options ?? []).map((o) => <option key={o}>{o}</option>)}
                </Select>
              ) : field?.type === "boolean" ? (
                <Select value={vals[key] ?? ""} onChange={(e) => setVals({ ...vals, [key]: e.target.value })}><option value="">—</option><option value="true">Yes</option><option value="false">No</option></Select>
              ) : (
                <Input type={field?.type === "date" ? "date" : field?.type === "time" ? "time" : "text"} value={vals[key] ?? ""}
                  placeholder={field?.type === "reference" ? `name of a ${byId[field.ref_entity_id ?? ""]?.label.en?.toLowerCase() ?? "linked entry"}` : field?.type === "phone" ? "9876543210" : ""}
                  onChange={(e) => setVals({ ...vals, [key]: e.target.value })} />
              )}
            </Field>
          ))}
          <div className="flex items-center gap-3 pt-1">
            <label className="flex items-center gap-1 text-sm"><input type="checkbox" checked={dry} onChange={(e) => setDry(e.target.checked)} />Practice run (save nothing)</label>
            <Button onClick={run} disabled={test.isPending}>Try</Button>
          </div>
          {!dry && <p className="text-xs text-amber-700">Not a practice run: this really saves or changes an entry and uses up a reference number.</p>}
        </div>
        <div>
          <ErrorBox error={test.error} />
          {test.data && (
            <div className="space-y-2">
              <div className={`rounded-md px-3 py-2 text-sm ${ok ? "bg-green-50 text-green-800" : "bg-amber-50 text-amber-900"}`}>
                <div className="font-semibold">{ok ? "It works" : "The bot would refuse"}{test.data.ref_code && <> · reference number <span className="font-mono">{test.data.ref_code}</span></>}</div>
                {test.data.message && <div className="mt-1">🤖 {test.data.message}</div>}
              </div>
              <details className="text-xs"><summary className="cursor-pointer text-slate-500">Technical details</summary>
                <pre className="mt-1 max-h-64 overflow-auto rounded bg-slate-50 p-2">{JSON.stringify(test.data, null, 2)}</pre></details>
            </div>
          )}
        </div>
      </div>
    </Card>
  );
}

// ---- editor ------------------------------------------------------------------------------
function friendlyErrors(err: unknown, cfg: Record<string, any>, entity?: Entity): string[] {
  if (!(err instanceof ApiError)) return [];
  return Object.entries(err.fields).map(([k, v]) => {
    const m = k.match(/^config\.steps\.(\d+)/);
    const step = m ? cfg.steps?.[Number(m[1])]?.type : null;
    const where = step ? ({ resolve_reference: "Details the bot collects", check_rule: "Only on open days", check_capacity: "Limit how many",
      check_duplicate: "Stop double bookings", generate_token: "Reference number", insert_record: "Save with status", notify: "Send a notification" } as Record<string, string>)[step] ?? step
      : k.startsWith("config.rate_limit") ? "Limit per person" : k === "description" ? "When to use it" : k === "entity_id" ? (entity?.label.en ?? "Form") : k.replace(/^config\./, "");
    return `${where}: ${v}`;
  });
}

function ActionEditor({ action, entities, sources }: { action: Action; entities: Entity[]; sources: DataSource[] }) {
  const { can } = useAuth();
  const update = useUpdateAction();
  const del = useDeleteAction();
  const entity = entities.find((e) => e.id === action.entity_id);
  const visual = action.type !== "external_query" && !!entity;
  const booking = ["composite", "create_record", "check_availability"].includes(action.type);
  const parsed = visual && booking ? parse(action.config, entity!) : null;
  const [model, setModel] = useState<BuilderModel | null>(parsed);
  const [cfg, setCfg] = useState<Record<string, any>>(action.config);
  const [desc, setDesc] = useState(action.description);
  const [json, setJson] = useState(!visual || (booking && !parsed));
  const [text, setText] = useState(JSON.stringify(action.config, null, 2));
  const [jsonErr, setJsonErr] = useState<string | null>(null);
  const k = kindOf(action.type);

  // Pure (safe to call while rendering); current() also reports bad JSON.
  function peek(): Record<string, any> | null {
    if (json) { try { return JSON.parse(text); } catch { return null; } }
    return booking && model ? build(model, entity!, entities, action.type !== "check_availability") : cfg;
  }
  function current(): Record<string, any> | null {
    const c = peek();
    setJsonErr(c ? null : "The JSON is not valid. Check for a missing comma or bracket.");
    return c;
  }
  function switchMode(toJson: boolean) {
    if (toJson) { const c = current(); if (c) setText(JSON.stringify(c, null, 2)); setJson(true); return; }
    try {
      const c = JSON.parse(text);
      if (booking) { const p = parse(c, entity!); if (!p) { setJsonErr("These settings use options the simple editor cannot show. Keep editing as JSON."); return; } setModel(p); }
      else setCfg(c);
      setJson(false); setJsonErr(null);
    } catch { setJsonErr("The JSON is not valid."); }
  }
  function save() {
    const c = current();
    if (c) update.mutate({ id: action.id, description: desc, config: c as Action["config"] });
  }
  const errs = friendlyErrors(update.error, peek() ?? {}, entity);

  return (
    <div className="space-y-4">
      <Card title={k.title} actions={<>
        <Badge>{action.type === "external_query" ? `from ${sources.find((s) => s.id === action.data_source_id)?.name ?? "data source"}` : `form: ${entity?.label.en ?? "?"}`}</Badge>
        {can("editor") && <Button variant="danger" onClick={() => confirm(`Delete the action "${action.name}"?`) && del.mutate(action.id)}>Delete</Button>}
      </>}>
        <div className="space-y-4">
          <div className="flex flex-wrap gap-5 text-sm">
            <label className="flex items-center gap-2"><input type="checkbox" disabled={!can("editor")} checked={action.enabled} onChange={(e) => update.mutate({ id: action.id, enabled: e.target.checked })} /> Active (the bot can use it)</label>
            {action.type !== "lookup_record" && action.type !== "check_availability" && action.type !== "external_query" && (
              <label className="flex items-center gap-2"><input type="checkbox" disabled={!can("editor")} checked={action.requires_confirmation} onChange={(e) => update.mutate({ id: action.id, requires_confirmation: e.target.checked })} /> Show a summary and ask the visitor to confirm first (recommended)</label>
            )}
          </div>
          <Field label="When should the bot use this? (the bot reads this sentence to decide)" error={fieldErr(update.error, "description")}>
            <textarea className="w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm" rows={2} value={desc} onChange={(e) => setDesc(e.target.value)} />
          </Field>
          <div className="flex items-center justify-between">
            <div className="text-xs text-slate-500">Internal name: <code>{action.name}</code></div>
            {visual && <button type="button" className="text-xs text-indigo-700 underline" onClick={() => switchMode(!json)}>{json ? "Back to the simple editor" : "Edit as JSON (advanced)"}</button>}
          </div>
          {json ? (
            <div className="space-y-2">
              {visual && booking && !parsed && <div className="rounded-md bg-amber-50 px-3 py-2 text-sm text-amber-900">This action uses advanced settings, so it is shown as JSON.</div>}
              <textarea className="h-80 w-full rounded-md border border-slate-300 px-3 py-2 font-mono text-xs" spellCheck={false} value={text} onChange={(e) => setText(e.target.value)} />
              {action.type === "external_query" && <p className="text-xs text-slate-500">{EXTERNAL_HELP}</p>}
            </div>
          ) : booking && model ? (
            <BookingBuilder m={model} set={setModel} entity={entity!} entities={entities} saves={action.type !== "check_availability"} />
          ) : entity ? <StatusBuilder type={action.type} cfg={cfg} set={setCfg} entity={entity} /> : null}
          {jsonErr && <div className="text-sm text-red-600">{jsonErr}</div>}
          {errs.length > 0 && <div className="rounded-md bg-red-50 p-3 text-sm text-red-700"><div className="font-medium">Please fix:</div>{errs.map((x) => <div key={x}>• {x}</div>)}</div>}
          <ErrorBox error={!errs.length && update.error} />
          {update.isSuccess && !update.isPending && <div className="text-sm text-green-700">Saved. Publish the bot to make it live.</div>}
          {can("editor") && <Button onClick={save} disabled={update.isPending}>Save</Button>}
        </div>
      </Card>
      <TestPanel action={action} entity={entity} entities={entities} />
    </div>
  );
}

// ---- new action --------------------------------------------------------------------------
function NewAction({ entities, sources, taken, onCreated, onCancel }: { entities: Entity[]; sources: DataSource[]; taken: string[]; onCreated: (id: string) => void; onCancel: () => void }) {
  const current = useCurrentBot();
  const create = useCreateAction(current.botId);
  const [type, setType] = useState<ActionType | null>(null);
  const forms = entities.filter((e) => e.bot_can_create || e.fields.some((f) => f.type === "token"));
  const pool = type === "check_availability" ? entities : forms;
  const [entityId, setEntityId] = useState("");
  const [sourceId, setSourceId] = useState("");
  const ent = pool.find((e) => e.id === entityId) ?? pool[0];
  const kind = type ? kindOf(type) : null;
  const unique = (n: string) => { let x = n.slice(0, 40), i = 2; while (taken.includes(x)) x = `${n.slice(0, 37)}_${i++}`; return x; };

  async function go() {
    if (!kind || !type) return;
    if (type === "external_query") {
      const src = sources.find((s) => s.id === sourceId) ?? sources[0];
      const a = await create.mutateAsync({ name: unique(toKey(`lookup_${src.name}`) || "lookup_external"), type, data_source_id: src.id, description: kind.desc(""), config: EXTERNAL_EXAMPLES[src.kind] as Action["config"] });
      return onCreated(a.id);
    }
    const l = (ent.label.en || ent.key).toLowerCase();
    const a = await create.mutateAsync({ name: unique(kind.name(ent.key)), type, entity_id: ent.id, description: kind.desc(l), config: initialConfig(type, ent, entities) as Action["config"] });
    onCreated(a.id);
  }

  return (
    <Card title="New bot action" actions={<Button variant="ghost" onClick={onCancel}>Cancel</Button>}>
      <div className="space-y-5">
        <div>
          <div className="mb-2 text-sm font-medium text-slate-700">1. What should the bot do?</div>
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {KINDS.filter((x) => x.type !== "external_query" || sources.length > 0).map((x) => (
              <Choice key={x.type} active={type === x.type} title={x.title} text={x.text} example={x.example} onClick={() => setType(x.type)} />
            ))}
          </div>
        </div>
        {type && type !== "external_query" && (
          <div className="max-w-sm">
            <Field label={`2. With which ${type === "check_availability" ? "list or form" : "form"}?`}>
              {pool.length ? (
                <Select value={ent?.id ?? ""} onChange={(e) => setEntityId(e.target.value)}>{pool.map((e) => <option key={e.id} value={e.id}>{e.label.en || e.key}</option>)}</Select>
              ) : <p className="text-sm text-amber-800">No forms yet. Create one on <b>Lists & forms</b> ("A form the bot fills in") first.</p>}
            </Field>
          </div>
        )}
        {type === "external_query" && (
          <div className="max-w-sm"><Field label="2. From which data source?"><Select value={sourceId} onChange={(e) => setSourceId(e.target.value)}>{sources.map((x) => <option key={x.id} value={x.id}>{x.name} ({x.kind})</option>)}</Select></Field></div>
        )}
        <ErrorBox error={create.error} />
        {type && (type === "external_query" || ent) && (
          <div className="flex items-center gap-3">
            <Button onClick={go} disabled={create.isPending}>Create</Button>
            <span className="text-xs text-slate-500">It starts with sensible settings; adjust them on the next screen.</span>
          </div>
        )}
      </div>
    </Card>
  );
}

export default function Actions() {
  const current = useCurrentBot();
  const { can } = useAuth();
  const actions = useActions(current.botId);
  const entities = useEntities(current.botId);
  const sourcesQ = useDataSources(current.botId);
  const sources = sourcesQ.data ?? [];
  const [selected, setSelected] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const list = actions.data ?? [];
  const ents = entities.data ?? [];
  // A just-created item may not be in the list until it refreshes, so fall back without overwriting the choice.
  const action = list.find((a) => a.id === selected) ?? list[0];
  const entLabel = (a: Action) => ents.find((e) => e.id === a.entity_id)?.label.en ?? sources.find((s) => s.id === a.data_source_id)?.name ?? "";

  return (
    <div className="space-y-4">
      <div className="flex items-start justify-between">
        <PageHeader title="Bot actions" subtitle="What the bot can do with your forms: book, check status, cancel. The bot only collects the details; your rules here decide what is allowed." />
        <BotPicker current={current} />
      </div>
      <ErrorBox error={actions.error} />
      {current.bot && (
        <div className="grid gap-4 lg:grid-cols-[240px_1fr]">
          <div className="space-y-1">
            {can("editor") && (ents.length > 0 || sources.length > 0) && <Button className="mb-2 w-full" onClick={() => setCreating(true)}>+ New bot action</Button>}
            {list.map((a) => (
              <button key={a.id} onClick={() => { setSelected(a.id); setCreating(false); }}
                className={`block w-full rounded-md px-3 py-2 text-left text-sm ${a.id === action?.id && !creating ? "bg-indigo-50 font-medium text-indigo-800" : "hover:bg-slate-100"} ${a.enabled ? "" : "opacity-50"}`}>
                {kindOf(a.type).title}<span className="text-slate-500">{entLabel(a) ? ` · ${entLabel(a)}` : ""}</span>
                <div className="font-mono text-[11px] text-slate-400">{a.name}</div>
              </button>
            ))}
          </div>
          <div>
            {creating ? <NewAction entities={ents} sources={sources} taken={list.map((a) => a.name)} onCancel={() => setCreating(false)} onCreated={(id) => { setSelected(id); setCreating(false); }} />
              : action ? <ActionEditor key={action.id} action={action} entities={ents} sources={sources} />
              : <Card><p className="text-sm text-slate-600">{ents.length ? <>No actions yet. Click <b>+ New bot action</b>.</> : <>First create a form on <b>Lists & forms</b> ("A form the bot fills in"), then come back to let the bot fill it in.</>}</p></Card>}
          </div>
        </div>
      )}
      {current.bot && <WebhookLog botId={current.bot.id} />}
    </div>
  );
}
