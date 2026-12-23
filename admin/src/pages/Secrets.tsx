import { useState, type FormEvent } from "react";
import { useCreateSecret, useDeleteSecret, useSecrets } from "../api/hooks";
import type { Secret } from "../api/types";
import { Badge, Button, Card, ErrorBox, Field, fieldErr, Input, PageHeader, Select, Table } from "../components/ui";
import { useAuth } from "../lib/auth";

export default function Secrets() {
  const { orgId, can } = useAuth();
  const secrets = useSecrets(orgId);
  const create = useCreateSecret(orgId);
  const del = useDeleteSecret(orgId);
  const [name, setName] = useState("");
  const [kind, setKind] = useState<Secret["kind"]>("llm_api_key");
  const [value, setValue] = useState("");

  async function submit(e: FormEvent) {
    e.preventDefault();
    await create.mutateAsync({ name, kind, value });
    setName("");
    setValue("");
  }

  if (!orgId) return <p className="text-sm text-slate-500">Select an organization first.</p>;

  return (
    <div className="space-y-5">
      <PageHeader title="Secrets" subtitle="LLM API keys, database passwords, webhook secrets and API tokens (e.g. the Twilio Auth Token or WhatsApp access token). Encrypted at rest; values can never be read back." />
      {can("org_admin") && (
        <Card title="Add secret">
          <form onSubmit={submit} className="grid gap-3 sm:grid-cols-[1fr_180px_1.4fr_auto] sm:items-end">
            <Field label="Name" error={fieldErr(create.error, "name")}>
              <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="gemini-prod" required />
            </Field>
            <Field label="Kind">
              <Select value={kind} onChange={(e) => setKind(e.target.value as Secret["kind"])}>
                <option value="llm_api_key">LLM API key</option>
                <option value="db_password">DB password</option>
                <option value="webhook_secret">Webhook secret</option>
                <option value="api_token">API token (Twilio, WhatsApp…)</option>
              </Select>
            </Field>
            <Field label="Value">
              <Input type="password" autoComplete="off" value={value} onChange={(e) => setValue(e.target.value)} required />
            </Field>
            <Button type="submit" disabled={create.isPending}>
              Save
            </Button>
          </form>
        </Card>
      )}
      <Card title="Stored secrets">
        <ErrorBox error={secrets.error || del.error} />
        <Table head={["Name", "Kind", "Created", ""]}>
          {secrets.data?.map((s) => (
            <tr key={s.id}>
              <td className="px-3 py-2 font-medium">{s.name}</td>
              <td className="px-3 py-2">
                <Badge>{s.kind}</Badge>
              </td>
              <td className="px-3 py-2 text-slate-500">{new Date(s.created_at).toLocaleString()}</td>
              <td className="px-3 py-2 text-right">
                {can("org_admin") && (
                  <Button variant="danger" onClick={() => confirm(`Delete secret ${s.name}?`) && del.mutate(s.id)}>
                    Delete
                  </Button>
                )}
              </td>
            </tr>
          ))}
        </Table>
        {secrets.data?.length === 0 && <p className="py-4 text-center text-sm text-slate-500">No secrets yet.</p>}
      </Card>
    </div>
  );
}
