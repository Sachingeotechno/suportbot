import { useState, type FormEvent } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { ActivityTable } from "../components/Activity";
import { usePlatformUser, usePlatformUsers, useResetUserPassword, useSetUserActive, useUpdateUser } from "../api/hooks";
import type { PlatformUser } from "../api/types";
import { Badge, Button, Card, ErrorBox, Field, fieldErr, Input, Notice, PageHeader, Table } from "../components/ui";
import { useAuth } from "../lib/auth";

const date = (s: string | null) => (s ? new Date(s).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }) : "Never");


// Platform user directory (super admins only): who has an account, which organizations they are in, and when they were last active.
export default function Users() {
  const { me } = useAuth();
  const [q, setQ] = useState("");
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(1);
  const [params] = useSearchParams();
  const [openId, setOpenId] = useState<string | null>(params.get("open"));
  const list = usePlatformUsers(search, page);

  if (!me?.user.is_super_admin) return <ErrorBox error="Only platform super admins can see this page." />;
  const data = list.data;
  const pages = data ? Math.max(1, Math.ceil(data.total / data.size)) : 1;

  return (
    <div className="space-y-4">
      <PageHeader title="All users" subtitle="Everyone with an account on this platform, across all organizations." />
      <Card
        title={data ? `${data.total} ${data.total === 1 ? "user" : "users"}` : "Users"}
        actions={
          <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); setPage(1); setSearch(q.trim()); }}>
            <Input placeholder="Search name, email or organization" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search users" />
            <Button type="submit" variant="secondary">Search</Button>
          </form>
        }
      >
        <ErrorBox error={list.error} />
        <Table head={["User", "Organizations", "Joined", "Last login", "Status", ""]}>
          {data?.items.map((u) => (
            <tr key={u.id} className={openId === u.id ? "bg-indigo-50/50" : ""}>
              <td className="px-3 py-2">
                <div className="font-medium text-slate-900">{u.full_name || "—"}</div>
                <div className="text-slate-500">{u.email}</div>
              </td>
              <td className="px-3 py-2">
                {u.orgs.length ? u.orgs.map((o) => (
                  <div key={o.org_id}>{o.org_name} <span className="text-slate-500">· {o.role.replace("_", " ")} · {o.bots} {o.bots === 1 ? "bot" : "bots"}</span></div>
                )) : <span className="text-slate-400">None</span>}
              </td>
              <td className="px-3 py-2 text-slate-600">
                {new Date(u.created_at).toLocaleDateString()}
                <div className="text-xs text-slate-400">{u.signed_up_self ? "Signed up" : "Added by an admin"}</div>
              </td>
              <td className="px-3 py-2 text-slate-600">{date(u.last_login_at)}</td>
              <td className="px-3 py-2"><StatusBadges u={u} /></td>
              <td className="px-3 py-2 text-right">
                <Button variant="ghost" onClick={() => setOpenId(openId === u.id ? null : u.id)}>{openId === u.id ? "Close" : "Details"}</Button>
              </td>
            </tr>
          ))}
        </Table>
        {data && data.items.length === 0 && <p className="px-3 py-6 text-center text-sm text-slate-500">No users match “{search}”.</p>}
        {pages > 1 && (
          <div className="mt-3 flex items-center justify-end gap-2 text-sm text-slate-600">
            <Button variant="secondary" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</Button>
            <span>Page {page} of {pages}</span>
            <Button variant="secondary" disabled={page >= pages} onClick={() => setPage(page + 1)}>Next</Button>
          </div>
        )}
      </Card>
      {openId && <UserDetail id={openId} selfId={me.user.id} />}
    </div>
  );
}

function StatusBadges({ u }: { u: PlatformUser }) {
  return (
    <div className="flex flex-wrap gap-1">
      {u.is_active ? <Badge>Active</Badge> : <span className="rounded bg-red-50 px-2 py-0.5 text-xs font-medium text-red-700">Blocked</span>}
      {u.is_super_admin && <span className="rounded bg-indigo-50 px-2 py-0.5 text-xs font-medium text-indigo-700">Super admin</span>}
      {u.totp_enabled && <Badge>2FA on</Badge>}
    </div>
  );
}

function EditUser({ u, onDone }: { u: { id: string; email: string; full_name: string | null }; onDone: () => void }) {
  const update = useUpdateUser();
  const [name, setName] = useState(u.full_name ?? "");
  const [email, setEmail] = useState(u.email);
  async function submit(e: FormEvent) {
    e.preventDefault();
    await update.mutateAsync({
      id: u.id,
      ...(name.trim() !== (u.full_name ?? "") ? { full_name: name.trim() } : {}),
      ...(email.trim().toLowerCase() !== u.email ? { email: email.trim() } : {}),
    });
    onDone();
  }
  return (
    <form onSubmit={submit} className="mb-5 grid gap-3 rounded-lg border border-slate-200 bg-slate-50 p-4 sm:grid-cols-[1fr_1.3fr_auto] sm:items-end">
      <Field label="Full name" error={fieldErr(update.error, "full_name")}>
        <Input value={name} onChange={(e) => setName(e.target.value)} required maxLength={100} />
      </Field>
      <Field label="Email (they sign in with this)" error={fieldErr(update.error, "email")}>
        <Input type="email" value={email} onChange={(e) => setEmail(e.target.value)} required />
      </Field>
      <div className="flex gap-2">
        <Button type="submit" disabled={update.isPending}>Save</Button>
        <Button type="button" variant="ghost" onClick={onDone}>Cancel</Button>
      </div>
      {update.error && !fieldErr(update.error, "email") && !fieldErr(update.error, "full_name") ? <div className="sm:col-span-3"><ErrorBox error={update.error} /></div> : null}
    </form>
  );
}

function UserDetail({ id, selfId }: { id: string; selfId: string }) {
  const q = usePlatformUser(id);
  const setActive = useSetUserActive();
  const reset = useResetUserPassword();
  const [editing, setEditing] = useState(false);
  const [temp, setTemp] = useState<string | null>(null);
  const u = q.data;
  if (!u) return <Card title="User details"><ErrorBox error={q.error} />{q.isLoading && <p className="text-sm text-slate-500">Loading…</p>}</Card>;
  return (
    <Card
      title={u.full_name ? `${u.full_name} · ${u.email}` : u.email}
      actions={
        <>
          {!editing && <Button variant="secondary" onClick={() => setEditing(true)}>Edit details</Button>}
          {!u.is_super_admin && (
            <Button variant="secondary" disabled={reset.isPending}
                    onClick={async () => {
                      if (!confirm(`Give ${u.email} a new temporary password? Their current password stops working and they are signed out everywhere.`)) return;
                      setTemp((await reset.mutateAsync(u.id)).temp_password);
                    }}>
              Reset password
            </Button>
          )}
          {!u.is_super_admin && u.id !== selfId && (
            <Button variant={u.is_active ? "danger" : "secondary"} disabled={setActive.isPending}
                    onClick={() => {
                      if (u.is_active && !confirm(`Block ${u.email}? They will be signed out and cannot log in until you unblock them.`)) return;
                      setActive.mutate({ id: u.id, is_active: !u.is_active });
                    }}>
              {u.is_active ? "Block user" : "Unblock user"}
            </Button>
          )}
        </>
      }
    >
      {temp && (
        <Notice onClose={() => setTemp(null)}>
          New temporary password for {u.email}: <code className="font-mono font-semibold">{temp}</code>. Shown only now; share it privately.
          They can change it under My account after signing in.
        </Notice>
      )}
      {editing && <EditUser u={u} onDone={() => setEditing(false)} />}
      <ErrorBox error={setActive.error || reset.error} />
      <dl className="grid gap-x-6 gap-y-2 text-sm sm:grid-cols-4">
        <div><dt className="text-slate-500">Joined</dt><dd>{date(u.created_at)}</dd></div>
        <div><dt className="text-slate-500">How</dt><dd>{u.signed_up_self ? "Signed up on the website" : "Added by an admin"}</dd></div>
        <div><dt className="text-slate-500">Last login</dt><dd>{date(u.last_login_at)}</dd></div>
        <div><dt className="text-slate-500">Two-step login</dt><dd>{u.totp_enabled ? "On" : "Off"}</dd></div>
      </dl>
      <h3 className="mb-1 mt-5 text-sm font-semibold text-slate-800">Organizations</h3>
      {u.orgs.length ? (
        <ul className="text-sm">
          {u.orgs.map((o) => <li key={o.org_id}>{o.org_name} <span className="text-slate-500">({o.org_slug}) · {o.role.replace("_", " ")} · {o.bots} {o.bots === 1 ? "bot" : "bots"}</span></li>)}
        </ul>
      ) : <p className="text-sm text-slate-500">Not a member of any organization.</p>}
      <div className="mb-1 mt-5 flex items-center justify-between">
        <h3 className="text-sm font-semibold text-slate-800">Recent activity</h3>
        <Link to={`/platform/activity?user_id=${u.id}`} className="text-sm text-indigo-700 hover:underline">Full activity log</Link>
      </div>
      {u.activity.length ? <ActivityTable rows={u.activity} showActor={false} /> : <p className="text-sm text-slate-500">No activity yet.</p>}
    </Card>
  );
}
