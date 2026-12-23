import { useState, type FormEvent } from "react";
import { useCreateDataSource, useDataSources, useDeleteDataSource, useSecrets, useTestDataSource, useUpdateDataSource } from "../api/hooks";
import type { DataSource } from "../api/types";
import BotPicker from "../components/BotPicker";
import { Badge, Button, Card, ErrorBox, Field, fieldErr, Input, PageHeader, Select } from "../components/ui";
import { useAuth } from "../lib/auth";
import { useCurrentBot } from "../lib/currentBot";

const EXAMPLES: Record<DataSource["kind"], object> = {
  postgres: { host: "db.example.org", port: 5432, database: "hmis", user: "readonly_bot", sslmode: "require" },
  rest: { base_url: "https://api.example.org/v1", auth: "bearer", headers: {} },
};
const SECRET_KIND: Record<DataSource["kind"], string> = { postgres: "db_password", rest: "api_token" };

function SecretSelect({ kind, value, onChange }: { kind: DataSource["kind"]; value: string; onChange: (v: string) => void }) {
  const { orgId } = useAuth();
  const secrets = (useSecrets(orgId).data ?? []).filter((s) => s.kind === SECRET_KIND[kind]);
  return (
    <Select value={value} onChange={(e) => onChange(e.target.value)}>
      <option value="">{secrets.length ? "No secret" : `No ${SECRET_KIND[kind]} secrets (add one in Secrets)`}</option>
      {secrets.map((s) => <option key={s.id} value={s.name}>{s.name}</option>)}
    </Select>
  );
}

function SourceCard({ ds }: { ds: DataSource }) {
  const { can } = useAuth();
  const update = useUpdateDataSource();
  const del = useDeleteDataSource();
  const test = useTestDataSource();
  const [config, setConfig] = useState(JSON.stringify(ds.config, null, 2));
  const [desc, setDesc] = useState(ds.description ?? "");
  const [secret, setSecret] = useState(ds.secret ?? "");
  const [jsonErr, setJsonErr] = useState<string | null>(null);
  const admin = can("org_admin");

  function save() {
    try {
      update.mutate({ id: ds.id, description: desc || null, config: JSON.parse(config), secret: secret || null });
      setJsonErr(null);
    } catch {
      setJsonErr("Config is not valid JSON");
    }
  }
  return (
    <Card title={ds.name} actions={<>
      <Badge>{ds.kind}</Badge>
      <Button variant="secondary" onClick={() => test.mutate(ds.id)} disabled={test.isPending}>{test.isPending ? "Testing…" : "Test connection"}</Button>
      {admin && <Button variant="danger" onClick={() => confirm(`Delete data source ${ds.name}?`) && del.mutate(ds.id)}>Delete</Button>}
    </>}>
      <div className="grid gap-3 lg:grid-cols-2">
        <div className="space-y-3">
          <Field label="Description"><Input value={desc} disabled={!admin} onChange={(e) => setDesc(e.target.value)} /></Field>
          <Field label={`Secret (${SECRET_KIND[ds.kind]})`}>{admin ? <SecretSelect kind={ds.kind} value={secret} onChange={setSecret} /> : <Input value={ds.secret ?? "—"} disabled />}</Field>
          {test.data && (
            <div className={`rounded-md px-3 py-2 text-sm ${test.data.ok ? "bg-green-50 text-green-800" : "bg-red-50 text-red-700"}`}>{test.data.message}</div>
          )}
          <ErrorBox error={test.error || del.error} />
        </div>
        <Field label="Connection (JSON)" error={fieldErr(update.error, "config")}>
          <textarea className="h-40 w-full rounded-md border border-slate-300 px-3 py-2 font-mono text-xs" spellCheck={false} disabled={!admin} value={config} onChange={(e) => setConfig(e.target.value)} />
        </Field>
      </div>
      {jsonErr && <p className="text-sm text-red-600">{jsonErr}</p>}
      <ErrorBox error={!fieldErr(update.error, "config") && update.error} />
      {admin && <div className="mt-3"><Button onClick={save} disabled={update.isPending}>Save</Button>{update.isSuccess && <span className="ml-2 text-xs text-green-700">Saved</span>}</div>}
    </Card>
  );
}

export default function DataSources() {
  const current = useCurrentBot();
  const { can } = useAuth();
  const sources = useDataSources(current.botId);
  const create = useCreateDataSource(current.botId);
  const [name, setName] = useState("");
  const [kind, setKind] = useState<DataSource["kind"]>("postgres");
  const [config, setConfig] = useState(JSON.stringify(EXAMPLES.postgres, null, 2));
  const [secret, setSecret] = useState("");
  const [desc, setDesc] = useState("");
  const [jsonErr, setJsonErr] = useState<string | null>(null);

  async function submit(e: FormEvent) {
    e.preventDefault();
    let cfg: object;
    try { cfg = JSON.parse(config); setJsonErr(null); } catch { setJsonErr("Config is not valid JSON"); return; }
    await create.mutateAsync({ name, kind, config: cfg, secret: secret || null, description: desc || null });
    setName(""); setDesc("");
  }

  return (
    <div className="space-y-4">
      <div className="flex items-start justify-between">
        <PageHeader title="Data sources" subtitle="Read-only connections to your existing systems (PostgreSQL or a REST API). Use them in an action of type External data source." />
        <BotPicker current={current} />
      </div>
      <ErrorBox error={sources.error} />
      {current.bot && can("org_admin") && (
        <Card title="New data source">
          <form onSubmit={submit} className="grid gap-3 lg:grid-cols-2">
            <div className="space-y-3">
              <Field label="Name (lowercase, e.g. hmis_db)" error={fieldErr(create.error, "name")}><Input value={name} required onChange={(e) => setName(e.target.value)} /></Field>
              <Field label="Kind">
                <Select value={kind} onChange={(e) => { const k = e.target.value as DataSource["kind"]; setKind(k); setSecret(""); setConfig(JSON.stringify(EXAMPLES[k], null, 2)); }}>
                  <option value="postgres">PostgreSQL</option><option value="rest">REST API (GET)</option>
                </Select>
              </Field>
              <Field label={kind === "postgres" ? "Password secret (db_password)" : "Token secret (api_token)"}><SecretSelect kind={kind} value={secret} onChange={setSecret} /></Field>
              <Field label="Description"><Input value={desc} onChange={(e) => setDesc(e.target.value)} /></Field>
            </div>
            <div className="space-y-3">
              <Field label="Connection (JSON)" error={fieldErr(create.error, "config")}>
                <textarea className="h-44 w-full rounded-md border border-slate-300 px-3 py-2 font-mono text-xs" spellCheck={false} value={config} onChange={(e) => setConfig(e.target.value)} />
              </Field>
              <p className="text-xs text-slate-500">
                Use a database user that can only read. Private and local addresses are blocked unless the server sets DATASOURCE_ALLOW_PRIVATE=true.
              </p>
              {jsonErr && <p className="text-sm text-red-600">{jsonErr}</p>}
              <ErrorBox error={!fieldErr(create.error, "name") && !fieldErr(create.error, "config") && create.error} />
              <Button type="submit" disabled={create.isPending}>Add data source</Button>
            </div>
          </form>
        </Card>
      )}
      {sources.data?.map((ds) => <SourceCard key={ds.id + ds.secret + JSON.stringify(ds.config)} ds={ds} />)}
      {sources.data?.length === 0 && <p className="text-sm text-slate-500">No data sources for this bot.{!can("org_admin") && " An org admin can add one."}</p>}
    </div>
  );
}
