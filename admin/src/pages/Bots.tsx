import { useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useBots, useCreateBot, useCreateFromTemplate, useSecrets, useTemplates } from "../api/hooks";
import { Badge, Button, Card, ErrorBox, Field, fieldErr, Input, PageHeader, Table } from "../components/ui";
import { useAuth } from "../lib/auth";

export function StatusBadge({ status }: { status: string }) {
  const cls = { live: "bg-green-100 text-green-800", paused: "bg-amber-100 text-amber-800", draft: "bg-slate-100 text-slate-700" }[status];
  return <span className={`rounded px-2 py-0.5 text-xs font-medium ${cls}`}>{status}</span>;
}

export function FromTemplate() {
  const { orgId } = useAuth();
  const templates = useTemplates(orgId);
  const secrets = useSecrets(orgId);
  const create = useCreateFromTemplate();
  const nav = useNavigate();
  const [key, setKey] = useState("hospital");
  const [slug, setSlug] = useState("");
  const [provider, setProvider] = useState("gemini");
  const [secret, setSecret] = useState("");
  const llmSecrets = (secrets.data ?? []).filter((s) => s.kind === "llm_api_key");

  async function submit(e: FormEvent) {
    e.preventDefault();
    const fake = provider === "fake";
    const config = {
      llm: { provider, ...(fake ? { model: "fake" } : {}), ...(secret ? { api_key_secret: secret } : {}) },
      embedding: { provider, ...(fake ? { model: "fake" } : {}), ...(secret ? { api_key_secret: secret } : {}) },
    };
    const bot = await create.mutateAsync({ key, slug: slug || undefined, config, sample_data: true });
    nav(`/bots/${bot.id}`);
  }
  const t = templates.data?.find((x) => x.key === key);
  return (
    <Card title="Start from a template">
      <form onSubmit={submit} className="grid gap-3 sm:grid-cols-[1fr_1fr_1fr_1fr_auto] sm:items-end">
        <Field label="Template">
          <select className="w-full rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm" value={key} onChange={(e) => setKey(e.target.value)}>
            {templates.data?.map((x) => <option key={x.key} value={x.key}>{x.name}</option>)}
          </select>
        </Field>
        <Field label="Slug (optional)" error={fieldErr(create.error, "slug")}><Input value={slug} placeholder="help-desk" onChange={(e) => setSlug(e.target.value)} /></Field>
        <Field label="Model provider">
          <select className="w-full rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm" value={provider} onChange={(e) => setProvider(e.target.value)}>
            <option value="gemini">Gemini</option><option value="openai">OpenAI</option><option value="fake">Offline demo (no key)</option>
          </select>
        </Field>
        <Field label="API key secret">
          <select className="w-full rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm" value={secret} disabled={provider === "fake"} onChange={(e) => setSecret(e.target.value)}>
            <option value="">{llmSecrets.length ? "Choose…" : "No llm_api_key secrets"}</option>
            {llmSecrets.map((s) => <option key={s.id} value={s.name}>{s.name}</option>)}
          </select>
        </Field>
        <Button type="submit" disabled={create.isPending}>Create</Button>
      </form>
      {t && <p className="mt-2 text-xs text-slate-500">{t.description} Entities: {t.entities.join(", ")}. Actions: {t.actions.join(", ")}.</p>}
      {create.error && !fieldErr(create.error, "slug") ? <div className="mt-2"><ErrorBox error={create.error} /></div> : null}
    </Card>
  );
}

export default function Bots() {
  const { orgId, can } = useAuth();
  const bots = useBots(orgId);
  const create = useCreateBot();
  const nav = useNavigate();
  const [name, setName] = useState("");
  const [slug, setSlug] = useState("");

  async function submit(e: FormEvent) {
    e.preventDefault();
    const bot = await create.mutateAsync({ name, slug });
    nav(`/bots/${bot.id}`);
  }

  if (!orgId)
    return (
      <p className="text-sm text-slate-500">
        Select an organization at the top, or <Link to="/orgs" className="text-indigo-700 hover:underline">create one</Link>.
      </p>
    );
  return (
    <div className="space-y-5">
      <PageHeader title="Bots" subtitle="Each bot has its own persona, knowledge, data and channels." />
      {can("editor") && (
        <Card title="New bot">
          <form onSubmit={submit} className="grid gap-3 sm:grid-cols-[1fr_1fr_auto] sm:items-end">
            <Field label="Name" error={fieldErr(create.error, "name")}>
              <Input
                value={name}
                placeholder="Asha – City Care Help Desk"
                onChange={(e) => {
                  setName(e.target.value);
                  setSlug(e.target.value.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 60));
                }}
                required
              />
            </Field>
            <Field label="Slug (used in the widget URL)" error={fieldErr(create.error, "slug")}>
              <Input value={slug} onChange={(e) => setSlug(e.target.value)} required />
            </Field>
            <Button type="submit" disabled={create.isPending}>Create bot</Button>
          </form>
          {create.error && !fieldErr(create.error, "slug") && !fieldErr(create.error, "name") ? <ErrorBox error={create.error} /> : null}
        </Card>
      )}
      {can("editor") && <FromTemplate />}
      <Card title="All bots">
        <ErrorBox error={bots.error} />
        <Table head={["Name", "Slug", "Status", "Live version", "Model"]}>
          {bots.data?.items.map((b) => (
            <tr key={b.id}>
              <td className="px-3 py-2 font-medium">
                <Link className="text-indigo-700 hover:underline" to={`/bots/${b.id}`}>{b.name}</Link>
              </td>
              <td className="px-3 py-2 text-slate-500">{b.slug}</td>
              <td className="px-3 py-2"><StatusBadge status={b.status} /></td>
              <td className="px-3 py-2">
                {b.published_version ? `v${b.published_version}` : "—"}
                {b.has_unpublished_changes && b.published_version && <span className="ml-2 text-xs text-amber-700">unpublished changes</span>}
              </td>
              <td className="px-3 py-2"><Badge>{b.draft_config.llm.provider}/{b.draft_config.llm.model}</Badge></td>
            </tr>
          ))}
        </Table>
        {bots.data?.items.length === 0 && <p className="py-4 text-center text-sm text-slate-500">No bots yet.</p>}
      </Card>
    </div>
  );
}
