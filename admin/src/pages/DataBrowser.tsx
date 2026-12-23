import { useEffect, useState, type FormEvent } from "react";
import { downloadFile, useDeleteRecord, useEntities, useImportRecords, useRecords, useSaveRecord } from "../api/hooks";
import type { Entity, EntityField, RecordRow } from "../api/types";
import BotPicker from "../components/BotPicker";
import { Button, Card, ErrorBox, Field, fieldErr, Input, PageHeader, Select, Table } from "../components/ui";
import { useAuth } from "../lib/auth";
import { useCurrentBot } from "../lib/currentBot";

function show(f: EntityField, r: RecordRow) {
  const v = f.type === "reference" ? (r.display[f.key] ?? r.data[f.key]) : r.data[f.key];
  if (v === undefined || v === null) return "";
  if (Array.isArray(v)) return v.join(", ");
  if (typeof v === "boolean") return v ? "Yes" : "No";
  return String(v);
}

function RecordForm({ entity, record, onDone }: { entity: Entity; record?: RecordRow; onDone: () => void }) {
  const save = useSaveRecord();
  const [data, setData] = useState<Record<string, unknown>>(() => {
    if (!record) return {};
    // edit references by their label; the server resolves names back to ids
    return Object.fromEntries(Object.entries(record.data).map(([k, v]) => [k, record.display[k] ?? v]));
  });
  const set = (k: string, v: unknown) => setData((d) => ({ ...d, [k]: v }));

  function input(f: EntityField) {
    const v = data[f.key];
    if (f.type === "boolean")
      return <Select value={v === undefined || v === null ? "" : String(v)} onChange={(e) => set(f.key, e.target.value === "" ? null : e.target.value === "true")}>
        <option value="">—</option><option value="true">Yes</option><option value="false">No</option></Select>;
    if (f.type === "enum" && f.validation.multiple)
      return <div className="flex flex-wrap gap-2 pt-1">{(f.options ?? []).map((o) => {
        const cur = Array.isArray(v) ? (v as string[]) : [];
        return <label key={o} className="flex items-center gap-1 text-xs"><input type="checkbox" checked={cur.includes(o)}
          onChange={(e) => set(f.key, e.target.checked ? [...cur, o] : cur.filter((x) => x !== o))} />{o}</label>;
      })}</div>;
    if (f.type === "enum")
      return <Select value={(v as string) ?? ""} onChange={(e) => set(f.key, e.target.value || null)}>
        <option value="">—</option>{(f.options ?? []).map((o) => <option key={o}>{o}</option>)}</Select>;
    if (f.type === "long_text")
      return <textarea className="w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm" rows={2} value={(v as string) ?? ""} onChange={(e) => set(f.key, e.target.value)} />;
    const type = { date: "date", time: "time", number: "number", integer: "number", email: "email", datetime: "datetime-local" }[f.type as string] ?? "text";
    return <Input type={type} value={(v as string) ?? ""} placeholder={f.type === "reference" ? "Name or code" : f.type === "token" ? "auto when booked by the bot" : ""}
      onChange={(e) => set(f.key, e.target.value)} />;
  }

  async function submit(e: FormEvent) {
    e.preventDefault();
    await save.mutateAsync({ entityId: entity.id, id: record?.id, data });
    onDone();
  }
  return (
    <form onSubmit={submit} className="space-y-3 rounded-md border border-slate-200 bg-slate-50 p-3">
      <div className="grid gap-3 sm:grid-cols-3">
        {entity.fields.map((f) => (
          <Field key={f.id} label={f.label.en + (f.required ? " *" : "")} error={fieldErr(save.error, `data.${f.key}`)}>{input(f)}</Field>
        ))}
      </div>
      <div className="flex justify-end gap-2">
        <Button type="button" variant="ghost" onClick={onDone}>Cancel</Button>
        <Button type="submit" disabled={save.isPending}>{record ? "Save" : "Add record"}</Button>
      </div>
      {save.error && Object.keys((save.error as any).fields ?? {}).length === 0 ? <ErrorBox error={save.error} /> : null}
    </form>
  );
}

function ImportPanel({ entity, onClose }: { entity: Entity; onClose: () => void }) {
  const imp = useImportRecords();
  const [file, setFile] = useState<File | null>(null);
  const [mapping, setMapping] = useState("");
  async function run(dry: boolean) {
    if (!file) return;
    const form = new FormData();
    form.append("file", file);
    form.append("dry_run", String(dry));
    if (mapping.trim()) form.append("mapping", mapping);
    await imp.mutateAsync({ entityId: entity.id, form });
  }
  return (
    <div className="space-y-3 rounded-md border border-slate-200 bg-slate-50 p-3 text-sm">
      <p className="text-slate-600">CSV or XLSX, first row = column names. Columns are matched to field keys or English labels automatically, or give a mapping like
        <code className="mx-1 rounded bg-white px-1">{'{"Phone No": "phone"}'}</code>. References can be names (e.g. department code).</p>
      <div className="grid gap-3 sm:grid-cols-2">
        <input type="file" accept=".csv,.xlsx" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
        <Input placeholder='Mapping JSON (optional)' value={mapping} onChange={(e) => setMapping(e.target.value)} />
      </div>
      <div className="flex gap-2">
        <Button variant="secondary" disabled={!file || imp.isPending} onClick={() => run(true)}>Check (dry run)</Button>
        <Button disabled={!file || imp.isPending} onClick={() => run(false)}>Import</Button>
        <Button variant="ghost" onClick={onClose}>Close</Button>
      </div>
      <ErrorBox error={imp.error} />
      {imp.data && (
        <div>
          <p className="font-medium">{imp.data.dry_run ? "Would create" : "Created"} {imp.data.created} records; {imp.data.errors.length} rows with errors.</p>
          {imp.data.errors.slice(0, 20).map((e) => (
            <div key={e.row} className="text-xs text-red-700">Row {e.row}: {Object.entries(e.errors).map(([k, v]) => `${k}: ${v}`).join("; ")}</div>
          ))}
        </div>
      )}
    </div>
  );
}

export default function DataBrowser() {
  const current = useCurrentBot();
  const { can } = useAuth();
  const entities = useEntities(current.botId);
  const [entityId, setEntityId] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const [status, setStatus] = useState("");
  const [page, setPage] = useState(1);
  const [editing, setEditing] = useState<RecordRow | "new" | null>(null);
  const [importing, setImporting] = useState(false);
  const [exportErr, setExportErr] = useState<unknown>(null);
  const list = entities.data ?? [];
  useEffect(() => {
    if (list.length && !list.some((e) => e.id === entityId)) setEntityId(list[0].id);
  }, [list, entityId]);
  useEffect(() => { setPage(1); setEditing(null); }, [entityId, q, status]);
  const entity = list.find((e) => e.id === entityId);
  const records = useRecords(entityId, { q, status }, page);
  const del = useDeleteRecord();
  const statusField = entity?.fields.find((f) => f.key === "status" && f.type === "enum");
  const cols = (entity?.fields ?? []).filter((f) => f.type !== "token" && f.type !== "long_text").slice(0, 7);

  async function exportAs(format: "csv" | "xlsx", pii = false) {
    setExportErr(null);
    try {
      await downloadFile(`/entities/${entityId}/export?format=${format}${pii ? "&include_pii=true" : ""}${status ? `&status=${status}` : ""}`, `${entity?.key}.${format}`);
    } catch (e) { setExportErr(e); }
  }

  return (
    <div className="space-y-4">
      <div className="flex items-start justify-between">
        <PageHeader title="Data browser" subtitle="Records of each entity: bookings, enquiries, master data. PII is masked in exports unless an org admin asks for it." />
        <BotPicker current={current} />
      </div>
      {current.bot && entity && (
        <Card
          title={`${entity.label.en} · ${records.data?.total ?? "…"} records`}
          actions={<>
            <Select value={entityId ?? ""} onChange={(e) => setEntityId(e.target.value)}>
              {list.map((e) => <option key={e.id} value={e.id}>{e.label.en || e.key}</option>)}
            </Select>
            {can("operator") && <Button onClick={() => setEditing("new")}>+ Record</Button>}
            {can("editor") && <Button variant="secondary" onClick={() => setImporting(!importing)}>Import</Button>}
            <Button variant="secondary" onClick={() => exportAs("csv")}>CSV</Button>
            <Button variant="secondary" onClick={() => exportAs("xlsx")}>XLSX</Button>
            {can("org_admin") && entity.fields.some((f) => f.pii) && <Button variant="ghost" onClick={() => exportAs("csv", true)}>CSV with PII</Button>}
          </>}
        >
          <div className="mb-3 flex gap-2">
            <Input placeholder="Search…" value={q} onChange={(e) => setQ(e.target.value)} />
            {statusField && (
              <Select value={status} onChange={(e) => setStatus(e.target.value)}>
                <option value="">All statuses</option>{statusField.options?.map((o) => <option key={o}>{o}</option>)}
              </Select>
            )}
          </div>
          <ErrorBox error={records.error || del.error || exportErr} />
          {importing && <div className="mb-3"><ImportPanel entity={entity} onClose={() => setImporting(false)} /></div>}
          {editing === "new" && <div className="mb-3"><RecordForm entity={entity} onDone={() => setEditing(null)} /></div>}
          <Table head={[...(entity.fields.some((f) => f.type === "token") ? ["Ref"] : []), ...cols.map((f) => f.label.en), "Via", ""]}>
            {records.data?.items.map((r) => (
              editing !== "new" && editing?.id === r.id ? (
                <tr key={r.id}><td colSpan={cols.length + 3} className="py-2"><RecordForm entity={entity} record={r} onDone={() => setEditing(null)} /></td></tr>
              ) : (
                <tr key={r.id}>
                  {entity.fields.some((f) => f.type === "token") && <td className="px-3 py-2 font-mono text-xs">{r.ref_code}</td>}
                  {cols.map((f) => <td key={f.id} className="max-w-[220px] truncate px-3 py-2">{show(f, r)}</td>)}
                  <td className="px-3 py-2 text-xs text-slate-500">{r.created_via}</td>
                  <td className="whitespace-nowrap px-3 py-2 text-right">
                    {can("operator") && <Button variant="ghost" onClick={() => setEditing(r)}>Edit</Button>}
                    {can("editor") && <Button variant="ghost" onClick={() => confirm("Delete this record?") && del.mutate(r.id)}>✕</Button>}
                  </td>
                </tr>
              )
            ))}
          </Table>
          {records.data && records.data.total > 50 && (
            <div className="mt-3 flex items-center justify-end gap-2 text-sm">
              <Button variant="secondary" disabled={page === 1} onClick={() => setPage(page - 1)}>Prev</Button>
              <span>Page {page} of {Math.ceil(records.data.total / 50)}</span>
              <Button variant="secondary" disabled={page * 50 >= records.data.total} onClick={() => setPage(page + 1)}>Next</Button>
            </div>
          )}
        </Card>
      )}
      {current.bot && !entities.isLoading && list.length === 0 && <p className="text-sm text-slate-500">This bot has no entities yet.</p>}
    </div>
  );
}
