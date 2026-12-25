import { useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { useAddMember, useMembers, useOrg, useOrgUsage, useOrgs, useRemoveMember, useResetPassword, useResetTotp, useUpdateMember, useUpdateOrgSettings } from "../api/hooks";
import type { Role } from "../api/types";
import { ACCESS, ROLE_INFO, ROLES, roleLabel } from "../routes/modules";
import { Badge, Button, Card, ErrorBox, Field, fieldErr, Input, Notice, PageHeader, Select, Table } from "../components/ui";
import { useAuth } from "../lib/auth";

function OrgList() {
  const orgs = useOrgs();
  const { orgId, setOrgId } = useAuth();
  return (
    <Table head={["Name", "Slug", "Created", ""]}>
      {orgs.data?.items.map((o) => (
        <tr key={o.id} className={o.id === orgId ? "bg-indigo-50/50" : ""}>
          <td className="px-3 py-2 font-medium">{o.name}</td>
          <td className="px-3 py-2 text-slate-500">{o.slug}</td>
          <td className="px-3 py-2 text-slate-500">{new Date(o.created_at).toLocaleDateString()}</td>
          <td className="px-3 py-2 text-right">
            {o.id !== orgId && (
              <Button variant="ghost" onClick={() => setOrgId(o.id)}>
                Switch to
              </Button>
            )}
          </td>
        </tr>
      ))}
    </Table>
  );
}

export function AddMember({ onTempPassword }: { onTempPassword: (email: string, pw: string) => void }) {
  const { orgId } = useAuth();
  const add = useAddMember(orgId);
  const [email, setEmail] = useState("");
  const [fullName, setFullName] = useState("");
  const [role, setRole] = useState<Role>("editor");

  async function submit(e: FormEvent) {
    e.preventDefault();
    const m = await add.mutateAsync({ email, full_name: fullName || undefined, role });
    if (m.temp_password) onTempPassword(m.email, m.temp_password);
    setEmail("");
    setFullName("");
  }

  return (
    <form onSubmit={submit} className="mb-4 grid gap-3 sm:grid-cols-[1.4fr_1fr_160px_auto] sm:items-end">
      <Field label="Email" error={fieldErr(add.error, "email")}>
        <Input type="email" value={email} onChange={(e) => setEmail(e.target.value)} required />
      </Field>
      <Field label="Full name">
        <Input value={fullName} onChange={(e) => setFullName(e.target.value)} />
      </Field>
      <Field label="Role">
        <Select value={role} onChange={(e) => setRole(e.target.value as Role)}>
          {ROLES.map((r) => (
            <option key={r} value={r}>{roleLabel(r)}</option>
          ))}
        </Select>
      </Field>
      <Button type="submit" disabled={add.isPending}>
        Invite
      </Button>
      {add.error && !fieldErr(add.error, "email") ? (
        <div className="sm:col-span-4">
          <ErrorBox error={add.error} />
        </div>
      ) : null}
    </form>
  );
}

function Members() {
  const { orgId, can, me } = useAuth();
  const members = useMembers(orgId);
  const update = useUpdateMember(orgId);
  const remove = useRemoveMember(orgId);
  const reset = useResetPassword(orgId);
  const resetTotp = useResetTotp(orgId);
  const [notice, setNotice] = useState<string | null>(null);
  const admin = can("org_admin");

  return (
    <Card title="Members">
      {notice && <Notice onClose={() => setNotice(null)}>{notice}</Notice>}
      {admin && (
        <AddMember onTempPassword={(email, pw) => setNotice(`Temporary password for ${email}: ${pw} — shown once, share it securely.`)} />
      )}
      <ErrorBox error={update.error || remove.error || reset.error || resetTotp.error || members.error} />
      <Table head={["User", "Role", ""]}>
        {members.data?.map((m) => (
          <tr key={m.user_id}>
            <td className="px-3 py-2">
              <div className="font-medium">{m.full_name || m.email}</div>
              {m.full_name && <div className="text-xs text-slate-500">{m.email}</div>}
            </td>
            <td className="px-3 py-2">
              {admin ? (
                <select
                  aria-label={`Role for ${m.email}`}
                  className="rounded border border-slate-300 px-2 py-1 text-sm"
                  value={m.role}
                  onChange={(e) => update.mutate({ userId: m.user_id, role: e.target.value as Role })}
                >
                  {ROLES.map((r) => (
                    <option key={r} value={r}>{roleLabel(r)}</option>
                  ))}
                </select>
              ) : (
                <Badge>{roleLabel(m.role)}</Badge>
              )}
            </td>
            <td className="space-x-2 px-3 py-2 text-right">
              {admin && m.user_id !== me?.user.id && (
                <>
                  <Button
                    variant="secondary"
                    onClick={async () => {
                      const r = await reset.mutateAsync(m.user_id);
                      setNotice(`Temporary password for ${m.email}: ${r.temp_password} — shown once.`);
                    }}
                  >
                    Reset password
                  </Button>
                  <Button
                    variant="secondary"
                    title="For a member who lost their authenticator phone"
                    onClick={async () => {
                      if (!confirm(`Turn off two-factor login for ${m.email}? They can set it up again after signing in.`)) return;
                      await resetTotp.mutateAsync(m.user_id);
                      setNotice(`Two-factor login reset for ${m.email}.`);
                    }}
                  >
                    Reset 2FA
                  </Button>
                  <Button
                    variant="danger"
                    onClick={() => confirm(`Remove ${m.email} from this organization?`) && remove.mutate(m.user_id)}
                  >
                    Remove
                  </Button>
                </>
              )}
            </td>
          </tr>
        ))}
      </Table>
    </Card>
  );
}

export function RoleAccess() {
  const cols: Role[] = ["viewer", "operator", "editor", "org_admin"];
  const rank = (r: Role) => cols.indexOf(r);
  return (
    <Card title="What each role can do">
      <div className="mb-4 grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
        {cols.slice().reverse().map((r) => (
          <div key={r} className="rounded-md border border-slate-200 p-3">
            <div className="text-sm font-semibold text-slate-800">{ROLE_INFO[r].label}</div>
            <p className="mt-1 text-xs text-slate-500">{ROLE_INFO[r].summary}</p>
          </div>
        ))}
      </div>
      <Table head={["", ...cols.map(roleLabel)]}>
        {ACCESS.map(([what, min]) => (
          <tr key={what}>
            <td className="px-3 py-1.5 text-slate-700">{what}</td>
            {cols.map((c) => (
              <td key={c} className="px-3 py-1.5 text-center">
                {rank(c) >= rank(min) ? <span className="text-green-600" aria-label="yes">✓</span> : <span className="text-slate-300" aria-label="no">—</span>}
              </td>
            ))}
          </tr>
        ))}
      </Table>
      <p className="mt-2 text-xs text-slate-500">Each role can do everything the roles to its left can. {ROLE_INFO.super_admin.label}: {ROLE_INFO.super_admin.summary}</p>
    </Card>
  );
}

const fmt = (n: number) => n.toLocaleString();

function Limits() {
  const { orgId, can, me } = useAuth();
  const org = useOrg(orgId);
  const usage = useOrgUsage(orgId);
  const save = useUpdateOrgSettings(orgId);
  const [retention, setRetention] = useState<string | null>(null);
  const [budget, setBudget] = useState<string | null>(null);
  const s = org.data?.settings ?? {};
  const isSuper = !!me?.user.is_super_admin;
  const admin = can("org_admin");
  const u = usage.data;
  const pct = u?.budget ? Math.min(100, Math.round((u.used / u.budget) * 100)) : null;
  const ret = retention ?? (s.retention_days != null ? String(s.retention_days) : "");
  const bud = budget ?? (s.monthly_token_budget != null ? String(s.monthly_token_budget) : "");
  function submit(e: FormEvent) {
    e.preventDefault();
    const body: Record<string, unknown> = { retention_days: ret ? Number(ret) : null };
    if (isSuper) body.monthly_token_budget = bud ? Number(bud) : null;
    save.mutate(body, { onSuccess: () => { setRetention(null); setBudget(null); } });
  }
  return (
    <Card title="Data retention and cost budget">
      <div className="grid gap-4 lg:grid-cols-2">
        <form onSubmit={submit} className="space-y-3">
          <Field label="Delete conversations after (days, empty = keep)" error={fieldErr(save.error, "settings.retention_days")}>
            <Input type="number" min={7} max={3650} value={ret} disabled={!admin} onChange={(e) => setRetention(e.target.value)} placeholder="e.g. 180" />
          </Field>
          <Field label={`Monthly LLM token budget${isSuper ? "" : " (set by the platform admin)"}`} error={fieldErr(save.error, "settings.monthly_token_budget")}>
            <Input type="number" min={0} value={bud} disabled={!isSuper} onChange={(e) => setBudget(e.target.value)} placeholder="empty = platform default" />
          </Field>
          {admin && <Button type="submit" disabled={save.isPending}>Save</Button>}
          {save.isSuccess && <span className="ml-2 text-xs text-green-700">Saved</span>}
          <ErrorBox error={!fieldErr(save.error, "settings.retention_days") && save.error} />
          <p className="text-xs text-slate-500">A nightly job deletes conversations (and their messages) whose last message is older than this. Bookings and other records are kept.</p>
        </form>
        <div className="space-y-2 text-sm">
          <div className="font-medium text-slate-700">Usage this month{u ? ` (${u.month.slice(0, 7)})` : ""}</div>
          {u && (<>
            <div className="text-2xl font-semibold tabular-nums">{fmt(u.used)} <span className="text-sm font-normal text-slate-500">tokens{u.budget ? ` of ${fmt(u.budget)}` : " (no budget)"}</span></div>
            {pct !== null && (
              <div className="h-2 w-full rounded bg-slate-100"><div className={`h-2 rounded ${u.exceeded ? "bg-red-500" : pct > 80 ? "bg-amber-500" : "bg-indigo-500"}`} style={{ width: `${pct}%` }} /></div>
            )}
            <div className="text-xs text-slate-500">{fmt(u.replies)} replies · in {fmt(u.tokens_in)} / out {fmt(u.tokens_out)}{u.blocked ? ` · ${fmt(u.blocked)} answered with the fallback (budget reached)` : ""}</div>
            {u.exceeded && <p className="rounded bg-red-50 px-2 py-1 text-xs text-red-700">Budget reached: bots answer with their fallback message until next month or a higher budget.</p>}
          </>)}
          <ErrorBox error={usage.error} />
        </div>
      </div>
    </Card>
  );
}

export default function Organizations() {
  const { me, orgId } = useAuth();
  const isSuper = !!me?.user.is_super_admin;
  return (
    <div className="space-y-5">
      <PageHeader title="Team & roles" subtitle="Who works in this organization and what each person is allowed to do." />
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-white px-5 py-4">
        <div>
          <div className="text-[15px] font-semibold text-ink">{me?.memberships.length || isSuper ? "Need another organization?" : "Create your organization"}</div>
          <p className="text-sm text-slate-500">Name it and add its people in one go: {isSuper ? "start with its organization admin." : "you become its admin."}</p>
        </div>
        <Link to="/orgs/new" className="rounded-lg bg-indigo-600 px-3.5 py-2 text-sm font-medium text-white hover:bg-indigo-700">+ New organization</Link>
      </div>
      {isSuper && (
        <Card title="All organizations (super admin)">
          <OrgList />
        </Card>
      )}
      {orgId ? <Members /> : <p className="text-sm text-slate-500">Select an organization to manage its members.</p>}
      <RoleAccess />
      {orgId && <Limits />}
    </div>
  );
}
