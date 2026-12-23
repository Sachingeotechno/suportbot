import { useState, type FormEvent, type ReactNode } from "react";
import { useAddField, useCreateEntity, useDeleteEntity, useDeleteField, useEntities, useReorderFields, useUpdateEntity, useUpdateField } from "../api/hooks";
import type { Entity, EntityField, FieldType, Validation } from "../api/types";
import BotPicker from "../components/BotPicker";
import { Badge, Button, Card, ErrorBox, Field, fieldErr, Input, PageHeader, Select, Table } from "../components/ui";
import { useAuth } from "../lib/auth";
import { useCurrentBot } from "../lib/currentBot";
import { describeRules, INDIAN_MOBILE, KINDS, kindLabel, suggestAsk, toKey, WEEKDAYS } from "../lib/fieldKinds";

type Kind = "list" | "form";
type Draft = Partial<EntityField> & { key: string; label: { en: string }; type: FieldType; always?: boolean; on?: boolean };

// Starting fields offered when creating a list or a form. `always` ones are ticked and locked.
const f = (label: string, type: FieldType, extra: Partial<Draft> = {}): Draft =>
  ({ key: toKey(label), label: { en: label }, type, ...extra });
const LIST_FIELDS = [
  f("Name", "text", { required: true, always: true, on: true }),
  f("Code", "text", { on: false }),
  f("Description", "long_text", { on: true }),
  f("Price", "number", { on: false }),
  f("Timings", "text", { on: false }),
  f("Working days", "enum", { options: WEEKDAYS, validation: { multiple: true }, on: false }),
  f("Daily limit", "integer", { validation: { min: 0 }, on: false }),
  f("Active", "boolean", { on: false }),
];
const FORM_FIELDS = [
  f("Reference number", "token", { always: true, on: true }),
  f("Full name", "text", { required: true, validation: { min_length: 2, max_length: 100 }, on: true }),
  f("Mobile number", "phone", { required: true, pii: true, validation: { regex: INDIAN_MOBILE }, on: true }),
  f("Email", "email", { pii: true, on: false }),
  f("Date", "date", { required: true, validation: { min_date: "today", max_date: "today+30" }, on: true }),
  f("Time slot", "enum", { options: ["Morning", "Afternoon", "Evening"], on: false }),
  f("Notes", "long_text", { on: false }),
  f("Status", "enum", { options: ["Booked", "Cancelled", "Done"], always: true, on: true }),
];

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

/** Guided creation: list or form → name → starting fields. */
function NewEntity({ entities, onCreated, onCancel }: { entities: Entity[]; onCreated: (id: string) => void; onCancel: () => void }) {
  const current = useCurrentBot();
  const create = useCreateEntity(current.botId);
  const [kind, setKind] = useState<Kind | null>(null);
  const [label, setLabel] = useState("");
  const [desc, setDesc] = useState("");
  const [picked, setPicked] = useState<Record<string, boolean>>({});
  const [links, setLinks] = useState<Record<string, boolean>>({});
  const preset = kind === "form" ? FORM_FIELDS : LIST_FIELDS;
  const lists = entities.filter((e) => e.bot_can_read);
  const isOn = (d: (typeof preset)[number]) => d.always || (picked[d.key] ?? d.on);

  async function submit(e: FormEvent) {
    e.preventDefault();
    const fields: Partial<EntityField>[] = preset.filter(isOn).map(({ always, on, ...d }) => ({
      ...d, ask_prompt: d.type === "token" || d.label.en === "Status" ? null : { en: suggestAsk(d.label.en, d.type, d.options) },
    }));
    if (kind === "form") {
      const at = fields.findIndex((x) => x.type === "date");
      const refs = lists.filter((l) => links[l.id]).map((l) => ({
        key: toKey(l.label.en || l.key), label: { en: l.label.en || l.key }, type: "reference" as FieldType, ref_entity_id: l.id, required: true,
        ask_prompt: { en: `Which ${(l.label.en || l.key).toLowerCase()}?` },
      }));
      fields.splice(at < 0 ? fields.length : at, 0, ...refs);
    }
    const ent = await create.mutateAsync({
      key: toKey(label), label: { en: label }, description: desc || null,
      bot_can_read: kind === "list", bot_can_create: kind === "form", bot_can_update_own: kind === "form",
      display_field: kind === "form" ? "full_name" : "name", fields,
    });
    onCreated(ent.id);
  }

  return (
    <Card title="New list or form" actions={<Button variant="ghost" onClick={onCancel}>Cancel</Button>}>
      <form onSubmit={submit} className="space-y-5">
        <div>
          <div className="mb-2 text-sm font-medium text-slate-700">1. What is it?</div>
          <div className="grid gap-3 sm:grid-cols-2">
            <Choice active={kind === "list"} onClick={() => setKind("list")} title="A list the bot reads"
              text="Information you keep up to date and the bot answers from exactly." example="Departments, Doctors, Courses, Fees, Products" />
            <Choice active={kind === "form"} onClick={() => setKind("form")} title="A form the bot fills in"
              text="Details the bot collects from visitors and saves, with a reference number." example="Appointment, Campus visit, Complaint, Callback request" />
          </div>
        </div>
        {kind && (<>
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="2. Name (one item, e.g. Doctor or Appointment)" error={fieldErr(create.error, "key")}>
              <Input value={label} required autoFocus placeholder={kind === "form" ? "Appointment" : "Doctor"} onChange={(e) => setLabel(e.target.value)} />
            </Field>
            <Field label="Short description for the bot (optional)">
              <Input value={desc} placeholder={kind === "form" ? "OPD appointments booked by patients" : "Doctors working at the hospital"} onChange={(e) => setDesc(e.target.value)} />
            </Field>
          </div>
          <div>
            <div className="mb-2 text-sm font-medium text-slate-700">3. Starting fields <span className="font-normal text-slate-500">(you can add, change or remove fields later)</span></div>
            <div className="grid gap-2 sm:grid-cols-2">
              {preset.map((d) => (
                <label key={d.key} className={`flex items-start gap-2 rounded-md border px-3 py-2 text-sm ${isOn(d) ? "border-indigo-200 bg-indigo-50/50" : "border-slate-200"}`}>
                  <input type="checkbox" className="mt-0.5" disabled={d.always} checked={isOn(d)} onChange={(e) => setPicked({ ...picked, [d.key]: e.target.checked })} />
                  <span>
                    <span className="font-medium">{d.label.en}</span> <span className="text-xs text-slate-500">· {kindLabel(d.type)}{d.required ? " · bot must ask" : ""}</span>
                    {d.type === "token" && <span className="block text-xs text-slate-500">Given to the visitor after saving, e.g. APT-20261210-001</span>}
                    {d.label.en === "Status" && <span className="block text-xs text-slate-500">Booked, Cancelled, Done: set by the bot and your staff</span>}
                  </span>
                </label>
              ))}
            </div>
            {kind === "form" && lists.length > 0 && (
              <div className="mt-3">
                <div className="mb-1 text-xs font-medium text-slate-600">Link each entry to one of your lists (the bot asks which one)</div>
                <div className="flex flex-wrap gap-3">
                  {lists.map((l) => (
                    <label key={l.id} className="flex items-center gap-2 text-sm">
                      <input type="checkbox" checked={!!links[l.id]} onChange={(e) => setLinks({ ...links, [l.id]: e.target.checked })} /> {l.label.en || l.key}
                    </label>
                  ))}
                </div>
              </div>
            )}
          </div>
          <ErrorBox error={create.error} />
          <div className="flex items-center gap-3">
            <Button type="submit" disabled={create.isPending || !label.trim()}>Create {kind === "form" ? "form" : "list"}</Button>
            {kind === "form" && <span className="text-xs text-slate-500">Next: on <b>Bot actions</b>, create a "Book or register" action so the bot can fill it in.</span>}
            {kind === "list" && <span className="text-xs text-slate-500">Next: add the rows in <b>Data browser</b> (by hand or from Excel).</span>}
          </div>
        </>)}
      </form>
    </Card>
  );
}

const DATE_FROM = [["", "Any date"], ["today", "Today"], ["today+1", "Tomorrow"]];
const DATE_TO = [["", "No limit"], ["today+7", "7 days ahead"], ["today+15", "15 days ahead"], ["today+30", "30 days ahead"], ["today+60", "60 days ahead"], ["today+90", "90 days ahead"]];

function DateLimit({ label, value, presets, onChange }: { label: string; value?: string; presets: string[][]; onChange: (v?: string) => void }) {
  const known = presets.some(([v]) => v === (value ?? ""));
  const [custom, setCustom] = useState(!known);
  return (
    <Field label={label}>
      <div className="flex gap-2">
        <Select value={custom ? "custom" : value ?? ""} onChange={(e) => { if (e.target.value === "custom") { setCustom(true); } else { setCustom(false); onChange(e.target.value || undefined); } }}>
          {presets.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          <option value="custom">Other…</option>
        </Select>
        {custom && <Input value={value ?? ""} placeholder="today+45 or 2027-03-31" onChange={(e) => onChange(e.target.value || undefined)} />}
      </div>
    </Field>
  );
}

function FieldForm({ entities, initial, onSave, onCancel, error, busy }: {
  entities: Entity[]; initial?: EntityField; onSave: (f: Partial<EntityField>) => void; onCancel?: () => void; error: unknown; busy: boolean;
}) {
  const editing = !!initial;
  const [label, setLabel] = useState(initial?.label.en ?? "");
  const [labelHi, setLabelHi] = useState(initial?.label.hi ?? "");
  const [key, setKey] = useState(initial?.key ?? "");
  const [keyTouched, setKeyTouched] = useState(editing);
  const [type, setType] = useState<FieldType>(initial?.type ?? "text");
  const [required, setRequired] = useState(initial?.required ?? true);
  const [ask, setAsk] = useState(initial?.ask_prompt?.en ?? "");
  const [options, setOptions] = useState((initial?.options ?? []).join(", "));
  const [ref, setRef] = useState(initial?.ref_entity_id ?? "");
  const [v, setV] = useState<Validation>(initial?.validation ?? {});
  const [pii, setPii] = useState(initial?.pii ?? false);
  const [visible, setVisible] = useState(initial?.visible_to_bot ?? true);
  const opts = options.split(",").map((o) => o.trim()).filter(Boolean);
  const suggestion = suggestAsk(label, type, opts);
  const shownAsk = ask || suggestion;

  function pickType(t: FieldType) {
    setType(t);
    if (editing) return;
    setPii(t === "phone" || t === "email");
    setV(t === "phone" ? { regex: INDIAN_MOBILE } : t === "date" ? { min_date: "today" } : {});
    if (t === "token") setRequired(false);
  }
  function submit(e: FormEvent) {
    e.preventDefault();
    const clean: Validation = Object.fromEntries(Object.entries(v).filter(([, x]) => x !== "" && x !== undefined && x !== null && x !== false));
    onSave({
      ...(editing ? {} : { key: key || toKey(label), type }),
      label: { en: label, ...(labelHi ? { hi: labelHi } : {}) },
      required: type === "token" ? false : required,
      ask_prompt: type === "token" ? null : shownAsk ? { en: shownAsk } : null,
      validation: clean,
      options: type === "enum" ? opts : null,
      ref_entity_id: type === "reference" ? ref || null : null,
      pii, visible_to_bot: visible,
    });
  }
  const num = (k: keyof Validation, placeholder: string) => (
    <Input type="number" placeholder={placeholder} value={(v[k] as number | undefined) ?? ""} onChange={(e) => setV({ ...v, [k]: e.target.value === "" ? undefined : Number(e.target.value) })} />
  );

  return (
    <form onSubmit={submit} className="space-y-4 rounded-md border border-slate-200 bg-slate-50 p-4">
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Field name" error={fieldErr(error, "label") || fieldErr(error, "key")}>
          <Input value={label} required autoFocus placeholder="e.g. Patient name, Age, Visit date"
            onChange={(e) => { setLabel(e.target.value); if (!keyTouched) setKey(toKey(e.target.value)); }} />
        </Field>
        {type !== "token" && (
          <Field label="Question the bot asks">
            <Input value={ask} placeholder={suggestion || "e.g. Patient's age?"} onChange={(e) => setAsk(e.target.value)} />
          </Field>
        )}
      </div>

      <div>
        <div className="mb-1 text-sm font-medium text-slate-700">Kind of information {editing && <span className="text-xs font-normal text-slate-500">(cannot change after creating; add a new field instead)</span>}</div>
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-4 lg:grid-cols-7">
          {KINDS.map((k) => (
            <button type="button" key={k.type} disabled={editing && k.type !== type} onClick={() => pickType(k.type)} aria-pressed={type === k.type}
              className={`rounded-md border px-2 py-1.5 text-left text-xs ${type === k.type ? "border-indigo-500 bg-white font-semibold text-indigo-800 ring-2 ring-indigo-100" : "border-slate-200 bg-white text-slate-700 hover:border-slate-300"} disabled:opacity-40`}>
              {k.label}
            </button>
          ))}
        </div>
        <p className="mt-1 text-xs text-slate-500">{KINDS.find((k) => k.type === type)?.hint}</p>
      </div>

      <div className="grid gap-3 sm:grid-cols-3">
        {type === "enum" && (<>
          <Field label="Options (separate with commas)" error={fieldErr(error, "options")}>
            <Input value={options} required placeholder="Booked, Cancelled, Done" onChange={(e) => setOptions(e.target.value)} />
          </Field>
          <label className="mt-6 flex items-center gap-2 text-sm"><input type="checkbox" checked={!!v.multiple} onChange={(e) => setV({ ...v, multiple: e.target.checked })} /> Visitor may pick several</label>
        </>)}
        {type === "reference" && (
          <Field label="Which list does it link to?" error={fieldErr(error, "ref_entity_id")}>
            <Select value={ref} required onChange={(e) => setRef(e.target.value)}>
              <option value="">Choose a list…</option>
              {entities.map((x) => <option key={x.id} value={x.id}>{x.label.en || x.key}</option>)}
            </Select>
          </Field>
        )}
        {type === "phone" && (
          <label className="mt-1 flex items-center gap-2 text-sm sm:col-span-2">
            <input type="checkbox" checked={v.regex === INDIAN_MOBILE} onChange={(e) => setV({ ...v, regex: e.target.checked ? INDIAN_MOBILE : undefined })} />
            Must be an Indian 10-digit mobile number (starts with 6 to 9)
          </label>
        )}
        {(type === "integer" || type === "number") && (<><Field label="Smallest allowed">{num("min", "e.g. 0")}</Field><Field label="Largest allowed">{num("max", "e.g. 120")}</Field></>)}
        {(type === "text" || type === "long_text") && <Field label="Longest allowed (characters)">{num("max_length", type === "text" ? "e.g. 100" : "e.g. 1000")}</Field>}
        {type === "date" && (<>
          <DateLimit label="Earliest date allowed" value={v.min_date} presets={DATE_FROM} onChange={(x) => setV({ ...v, min_date: x })} />
          <DateLimit label="Latest date allowed" value={v.max_date} presets={DATE_TO} onChange={(x) => setV({ ...v, max_date: x })} />
        </>)}
        {type === "token" && <p className="text-sm text-slate-600 sm:col-span-3">The number's format (e.g. <code>APT-20261210-001</code>) is set in the bot action that saves this form.</p>}
      </div>

      <div className="flex flex-wrap items-center gap-5 text-sm">
        {type !== "token" && <label className="flex items-center gap-2"><input type="checkbox" checked={required} onChange={(e) => setRequired(e.target.checked)} /> The bot must ask for this</label>}
        <label className="flex items-center gap-2"><input type="checkbox" checked={pii} onChange={(e) => setPii(e.target.checked)} /> Private information (hidden in exports and logs)</label>
      </div>

      {type !== "token" && shownAsk && (
        <div className="text-xs text-slate-500">Preview: <span className="ml-1 inline-block rounded-lg bg-white px-2 py-1 text-slate-800 ring-1 ring-slate-200">🤖 {shownAsk}</span></div>
      )}

      <details className="text-sm">
        <summary className="cursor-pointer text-slate-600">More options</summary>
        <div className="mt-2 grid gap-3 sm:grid-cols-3">
          <Field label="Name in Hindi (optional)"><Input value={labelHi} onChange={(e) => setLabelHi(e.target.value)} /></Field>
          <Field label="Internal key (used in actions)" error={fieldErr(error, "key")}>
            <Input value={key} disabled={editing} onChange={(e) => { setKey(e.target.value); setKeyTouched(true); }} />
          </Field>
          {["text", "long_text", "phone", "email"].includes(type) && (
            <Field label="Exact pattern (regular expression)" error={fieldErr(error, "validation.regex")}>
              <Input value={v.regex ?? ""} placeholder="^[6-9]\d{9}$" onChange={(e) => setV({ ...v, regex: e.target.value || undefined })} />
            </Field>
          )}
          <label className="flex items-center gap-2"><input type="checkbox" checked={!visible} onChange={(e) => setVisible(!e.target.checked)} /> Hide from the bot (staff-only field)</label>
        </div>
      </details>

      <div className="flex items-center gap-2">
        <Button type="submit" disabled={busy}>{editing ? "Save field" : "Add field"}</Button>
        {onCancel && <Button type="button" variant="ghost" onClick={onCancel}>Cancel</Button>}
      </div>
      <ErrorBox error={!fieldErr(error, "label") && !fieldErr(error, "key") && error} />
    </form>
  );
}

function Toggle({ checked, disabled, onChange, title, text }: { checked: boolean; disabled: boolean; onChange: (v: boolean) => void; title: string; text: ReactNode }) {
  return (
    <label className={`flex items-start gap-2 rounded-md border px-3 py-2 text-sm ${checked ? "border-indigo-200 bg-indigo-50/50" : "border-slate-200"}`}>
      <input type="checkbox" className="mt-0.5" disabled={disabled} checked={checked} onChange={(e) => onChange(e.target.checked)} />
      <span><span className="font-medium text-slate-800">{title}</span><span className="block text-xs text-slate-500">{text}</span></span>
    </label>
  );
}

function EntityEditor({ entity, entities }: { entity: Entity; entities: Entity[] }) {
  const { can } = useAuth();
  const editor = can("editor");
  const update = useUpdateEntity();
  const del = useDeleteEntity();
  const addField = useAddField();
  const updField = useUpdateField();
  const delField = useDeleteField();
  const reorder = useReorderFields();
  const [editing, setEditing] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const byId = Object.fromEntries(entities.map((e) => [e.id, e]));
  const isForm = entity.bot_can_create;

  function move(i: number, d: -1 | 1) {
    const ids = entity.fields.map((x) => x.id);
    const j = i + d;
    if (j < 0 || j >= ids.length) return;
    [ids[i], ids[j]] = [ids[j], ids[i]];
    reorder.mutate({ entityId: entity.id, field_ids: ids });
  }
  const set = (k: "bot_can_read" | "bot_can_create" | "bot_can_update_own") => (val: boolean) => update.mutate({ id: entity.id, [k]: val });

  return (
    <Card
      title={`${entity.label.en || entity.key} · ${isForm ? "form" : "list"} · ${entity.record_count} ${entity.record_count === 1 ? "entry" : "entries"}`}
      actions={editor && <Button variant="danger" onClick={() => confirm(`Delete "${entity.label.en || entity.key}" and all its ${entity.record_count} entries?`) && del.mutate(entity.id)}>Delete</Button>}
    >
      {entity.description && <p className="mb-3 text-sm text-slate-600">{entity.description}</p>}
      <div className="mb-4 grid gap-2 lg:grid-cols-3">
        <Toggle checked={entity.bot_can_read} disabled={!editor} onChange={set("bot_can_read")} title="The bot can read and list it"
          text="For lists: the bot answers from these entries, e.g. which doctors are available." />
        <Toggle checked={entity.bot_can_create} disabled={!editor} onChange={set("bot_can_create")} title="The bot can fill it in"
          text={<>For forms: needs a "Book or register" action on <b>Bot actions</b>.</>} />
        <Toggle checked={entity.bot_can_update_own} disabled={!editor} onChange={set("bot_can_update_own")} title="Visitors can check or cancel their own"
          text="With their reference number and mobile number." />
      </div>
      <div className="mb-3 flex items-center gap-2 text-sm">
        <span className="text-slate-600">Each entry is shown by its</span>
        <select className="rounded border border-slate-300 px-2 py-1" disabled={!editor} value={entity.display_field ?? ""}
          onChange={(e) => update.mutate({ id: entity.id, display_field: e.target.value || null })}>
          {entity.fields.map((x) => <option key={x.id} value={x.key}>{x.label.en || x.key}</option>)}
        </select>
      </div>
      <ErrorBox error={update.error || del.error || reorder.error || delField.error} />
      <Table head={["", "Field", "Kind", "The bot asks", "Rules", ""]}>
        {entity.fields.map((x, i) => (
          editing === x.id ? (
            <tr key={x.id}><td colSpan={6} className="py-2">
              <FieldForm entities={entities} initial={x} busy={updField.isPending} error={updField.error}
                onCancel={() => setEditing(null)}
                onSave={(b) => updField.mutate({ id: x.id, ...b }, { onSuccess: () => setEditing(null) })} />
            </td></tr>
          ) : (
            <tr key={x.id}>
              <td className="px-2 py-2 text-slate-400">
                {editor && (<><button onClick={() => move(i, -1)} aria-label="Move up">▲</button><button onClick={() => move(i, 1)} aria-label="Move down">▼</button></>)}
              </td>
              <td className="px-3 py-2">
                <span className="font-medium">{x.label.en}</span>{x.required && <span className="text-red-500" title="The bot must ask for this"> *</span>}
                {x.pii && <span className="ml-1 rounded bg-amber-100 px-1.5 text-[11px] text-amber-800">private</span>}
                {!x.visible_to_bot && <span className="ml-1 rounded bg-slate-100 px-1.5 text-[11px] text-slate-600">staff only</span>}
              </td>
              <td className="px-3 py-2"><Badge>{kindLabel(x.type)}</Badge></td>
              <td className="px-3 py-2 text-xs text-slate-600">{x.type === "token" ? <i>filled in automatically</i> : x.ask_prompt?.en ?? <span className="text-slate-400">not asked</span>}</td>
              <td className="px-3 py-2 text-xs text-slate-500">{describeRules(x, byId)}</td>
              <td className="px-3 py-2 text-right">
                {editor && (<>
                  <Button variant="ghost" onClick={() => setEditing(x.id)}>Edit</Button>
                  <Button variant="ghost" aria-label="Delete field" onClick={() => confirm(`Delete the field "${x.label.en}"? Values already saved in old entries stay.`) && delField.mutate(x.id)}>✕</Button>
                </>)}
              </td>
            </tr>
          )
        ))}
      </Table>
      {editor && (
        <div className="mt-3">
          {adding ? (
            <FieldForm entities={entities.filter((e) => e.id !== entity.id)} busy={addField.isPending} error={addField.error} onCancel={() => setAdding(false)}
              onSave={(b) => addField.mutate({ entityId: entity.id, ...b }, { onSuccess: () => setAdding(false) })} />
          ) : <Button variant="secondary" onClick={() => setAdding(true)}>+ Add field</Button>}
        </div>
      )}
      <p className="mt-4 text-xs text-slate-500">Changes to fields reach visitors when you publish the bot. Entries themselves (in Data browser) are used straight away.</p>
    </Card>
  );
}

export default function Entities() {
  const current = useCurrentBot();
  const { can } = useAuth();
  const entities = useEntities(current.botId);
  const [selected, setSelected] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const list = entities.data ?? [];
  // A just-created item may not be in the list until it refreshes, so fall back without overwriting the choice.
  const entity = list.find((e) => e.id === selected) ?? list[0];
  const lists = list.filter((e) => !e.bot_can_create);
  const forms = list.filter((e) => e.bot_can_create);
  const item = (e: Entity) => (
    <button key={e.id} onClick={() => { setSelected(e.id); setCreating(false); }}
      className={`block w-full rounded-md px-3 py-2 text-left text-sm ${e.id === entity?.id && !creating ? "bg-indigo-50 font-medium text-indigo-800" : "hover:bg-slate-100"}`}>
      {e.label.en || e.key}<span className="ml-1 text-xs text-slate-400">{e.record_count}</span>
    </button>
  );

  return (
    <div className="space-y-4">
      <div className="flex items-start justify-between">
        <PageHeader title="Lists & forms" subtitle="Lists hold information the bot answers from (doctors, courses, fees). Forms hold what the bot collects from visitors (appointments, complaints)." />
        <BotPicker current={current} />
      </div>
      <ErrorBox error={entities.error} />
      {current.bot && (
        <div className="grid gap-4 lg:grid-cols-[220px_1fr]">
          <div className="space-y-3">
            {can("editor") && <Button className="w-full" onClick={() => setCreating(true)}>+ New list or form</Button>}
            {lists.length > 0 && <div><div className="px-3 pb-1 text-xs font-semibold uppercase tracking-wide text-slate-400">Lists</div>{lists.map(item)}</div>}
            {forms.length > 0 && <div><div className="px-3 pb-1 text-xs font-semibold uppercase tracking-wide text-slate-400">Forms</div>{forms.map(item)}</div>}
          </div>
          <div>
            {creating ? <NewEntity entities={list} onCancel={() => setCreating(false)} onCreated={(id) => { setSelected(id); setCreating(false); }} />
              : entity ? <EntityEditor key={entity.id} entity={entity} entities={list} />
              : <Card><p className="text-sm text-slate-600">Nothing here yet. Click <b>+ New list or form</b>, or start a bot from a template (hospital, school, government office), which comes with ready-made lists and forms.</p></Card>}
          </div>
        </div>
      )}
    </div>
  );
}
