import { useState, type ChangeEvent } from "react";
import { useNavigate } from "react-router-dom";
import { downloadFile, useBots, useImportBot, useTemplates } from "../api/hooks";
import { Badge, Button, Card, ErrorBox, Field, fieldErr, Input, Notice, PageHeader, Select } from "../components/ui";
import { useAuth } from "../lib/auth";
import { FromTemplate } from "./Bots";

function ImportBot() {
  const imp = useImportBot();
  const nav = useNavigate();
  const [data, setData] = useState<any>(null);
  const [fileErr, setFileErr] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [slug, setSlug] = useState("");
  const [sample, setSample] = useState(true);

  async function pick(e: ChangeEvent<HTMLInputElement>) {
    const f = e.target.files?.[0];
    if (!f) return;
    try {
      const d = JSON.parse(await f.text());
      setData(d);
      setName(`${d?.bot?.name ?? "Imported bot"} (copy)`);
      setSlug(`${d?.bot?.slug ?? "imported"}-copy`.slice(0, 60));
      setFileErr(null);
    } catch {
      setFileErr("That file is not valid JSON");
      setData(null);
    }
  }
  return (
    <Card title="Import a bot (JSON)">
      <div className="grid gap-3 sm:grid-cols-[1fr_1fr_1fr_auto] sm:items-end">
        <Field label="Export file"><input type="file" accept="application/json,.json" onChange={pick} className="text-sm" /></Field>
        <Field label="Name"><Input value={name} onChange={(e) => setName(e.target.value)} disabled={!data} /></Field>
        <Field label="Slug" error={fieldErr(imp.error, "slug")}><Input value={slug} onChange={(e) => setSlug(e.target.value)} disabled={!data} /></Field>
        <Button disabled={!data || imp.isPending} onClick={() => imp.mutate({ data, name: name || undefined, slug: slug || undefined, sample_data: sample })}>Import</Button>
      </div>
      <label className="mt-2 flex items-center gap-2 text-sm"><input type="checkbox" checked={sample} onChange={(e) => setSample(e.target.checked)} /> Import the catalogue records in the file (departments, doctors…)</label>
      {data && <p className="mt-1 text-xs text-slate-500">{data.entities?.length ?? 0} entities, {data.actions?.length ?? 0} actions, {Object.values(data.records ?? {}).flat().length} records, {data.knowledge?.length ?? 0} Q&amp;A/URL sources.</p>}
      {fileErr && <p className="mt-2 text-sm text-red-600">{fileErr}</p>}
      <ErrorBox error={!fieldErr(imp.error, "slug") && imp.error} />
      {imp.data && (
        <Notice>
          Imported <b>{imp.data.bot.name}</b>.{" "}
          {imp.data.notes.map((n) => <span key={n} className="block">• {n}</span>)}
          <button className="mt-1 text-indigo-700 underline" onClick={() => nav(`/bots/${imp.data!.bot.id}`)}>Open in the Bot builder</button>
        </Notice>
      )}
      <p className="mt-2 text-xs text-slate-500">API key secret names are not in exports; choose the model key in the Bot builder after importing. External data source actions are skipped.</p>
    </Card>
  );
}

function ExportBot() {
  const { orgId, can } = useAuth();
  const bots = useBots(orgId).data?.items ?? [];
  const [botId, setBotId] = useState("");
  const [records, setRecords] = useState(false);
  const [err, setErr] = useState<unknown>(null);
  const bot = bots.find((b) => b.id === (botId || bots[0]?.id));
  async function run() {
    if (!bot) return;
    setErr(null);
    try { await downloadFile(`/bots/${bot.id}/export${records ? "?records=true" : ""}`, `${bot.slug}.bot.json`); } catch (e) { setErr(e); }
  }
  return (
    <Card title="Export a bot (JSON)">
      <div className="grid gap-3 sm:grid-cols-[1fr_auto] sm:items-end">
        <Field label="Bot"><Select value={bot?.id ?? ""} onChange={(e) => setBotId(e.target.value)}>{bots.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}</Select></Field>
        <Button onClick={run} disabled={!bot}>Download</Button>
      </div>
      {can("org_admin") && (
        <label className="mt-2 flex items-center gap-2 text-sm"><input type="checkbox" checked={records} onChange={(e) => setRecords(e.target.checked)} /> Include catalogue records (not bookings; personal fields are left out)</label>
      )}
      <p className="mt-2 text-xs text-slate-500">The file has the draft persona, entities, actions and Q&amp;A/URL knowledge. Uploaded documents are not included.</p>
      <ErrorBox error={err} />
    </Card>
  );
}

export default function Templates() {
  const { orgId } = useAuth();
  const templates = useTemplates(orgId);
  if (!orgId) return <p className="text-sm text-slate-500">Select an organization first.</p>;
  return (
    <div className="space-y-4">
      <PageHeader title="Templates" subtitle="Ready-made bots: entities, actions, token formats and sample data. Everything stays editable afterwards." />
      <div className="grid gap-3 md:grid-cols-3">
        {templates.data?.map((t) => (
          <Card key={t.key} title={t.name}>
            <p className="text-sm text-slate-600">{t.description}</p>
            <div className="mt-2 flex flex-wrap gap-1">{t.entities.map((e) => <Badge key={e}>{e}</Badge>)}</div>
            <p className="mt-2 font-mono text-[11px] text-slate-500">{t.actions.join(" · ")}</p>
          </Card>
        ))}
      </div>
      <ErrorBox error={templates.error} />
      <FromTemplate />
      <ImportBot />
      <ExportBot />
    </div>
  );
}
