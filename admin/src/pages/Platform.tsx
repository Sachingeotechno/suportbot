import { useState, type ReactNode } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import {
  type ActivityFilter, useDeleteOrg, usePlatformActivity, usePlatformBots, usePlatformOrgs, usePlatformStats, useSetBotStatus, useSetOrgStatus,
} from "../api/hooks";
import type { PlatformBot, PlatformOrg } from "../api/types";
import { ActivityTable } from "../components/Activity";
import { Badge, Button, Card, ErrorBox, Input, PageHeader, Select, Table } from "../components/ui";
import { useAuth } from "../lib/auth";

// Platform console for super admins: overview, every organization and bot, and the full activity log.

const day = (s: string | null) => (s ? new Date(s).toLocaleDateString(undefined, { dateStyle: "medium" }) : "—");
const n = (x: number) => x.toLocaleString();

function SuperOnly({ children }: { children: ReactNode }) {
  const { me } = useAuth();
  if (!me?.user.is_super_admin) return <ErrorBox error="Only platform super admins can see this page." />;
  return <>{children}</>;
}

function Pager({ page, total, size, onPage }: { page: number; total: number; size: number; onPage: (p: number) => void }) {
  const pages = Math.max(1, Math.ceil(total / size));
  if (pages <= 1) return null;
  return (
    <div className="mt-3 flex items-center justify-end gap-2 text-sm text-slate-600">
      <Button variant="secondary" disabled={page <= 1} onClick={() => onPage(page - 1)}>Previous</Button>
      <span>Page {page} of {pages}</span>
      <Button variant="secondary" disabled={page >= pages} onClick={() => onPage(page + 1)}>Next</Button>
    </div>
  );
}

function SearchBox({ value, onSearch, placeholder, children }: { value: string; onSearch: (q: string) => void; placeholder: string; children?: ReactNode }) {
  const [q, setQ] = useState(value);
  return (
    <form className="flex flex-wrap items-center gap-2" onSubmit={(e) => { e.preventDefault(); onSearch(q.trim()); }}>
      <div className="w-72"><Input placeholder={placeholder} value={q} onChange={(e) => setQ(e.target.value)} aria-label={placeholder} /></div>
      {children}
      <Button type="submit" variant="secondary">Search</Button>
    </form>
  );
}

const Pill = ({ tone, children }: { tone: "green" | "amber" | "red" | "slate"; children: ReactNode }) => {
  const c = { green: "bg-green-50 text-green-700", amber: "bg-amber-50 text-amber-800", red: "bg-red-50 text-red-700", slate: "bg-slate-100 text-slate-600" }[tone];
  return <span className={`rounded px-2 py-0.5 text-xs font-medium ${c}`}>{children}</span>;
};

/** Switch the admin into an organization (super admins can open any) and go to a page there. */
function useOpenOrg() {
  const { setOrgId } = useAuth();
  const nav = useNavigate();
  return (orgId: string, path = "/bots") => { setOrgId(orgId); nav(path); };
}

// ---- overview -------------------------------------------------------------------------
function Stat({ label, value, note, to }: { label: string; value: number | undefined; note?: string; to?: string }) {
  const body = (
    <div className="rounded-lg border border-slate-200 bg-white p-4 transition hover:border-indigo-300">
      <div className="text-xs font-medium uppercase tracking-wide text-slate-500">{label}</div>
      <div className="mt-1 text-2xl font-semibold tabular-nums text-slate-900">{value === undefined ? "…" : n(value)}</div>
      {note && <div className="mt-0.5 text-xs text-slate-500">{note}</div>}
    </div>
  );
  return to ? <Link to={to}>{body}</Link> : body;
}

export function PlatformOverview() {
  const st = usePlatformStats().data;
  const recent = usePlatformActivity({}, 1, 15);
  const nav = useNavigate();
  return (
    <SuperOnly>
      <div className="space-y-5">
        <PageHeader title="Platform overview" subtitle="Everything on this SupportBot installation, across all organizations." />
        <div className="grid grid-cols-2 gap-3 lg:grid-cols-5">
          <Stat label="Users" value={st?.users} note={st ? `${st.blocked_users} blocked` : undefined} to="/users" />
          <Stat label="Organizations" value={st?.orgs} note={st ? `${st.suspended_orgs} suspended` : undefined} to="/platform/orgs" />
          <Stat label="Bots" value={st?.bots} note={st ? `${st.live_bots} live` : undefined} to="/platform/bots" />
          <Stat label="Sign-ups (7 days)" value={st?.signups_7d} to="/platform/activity?category=auth" />
          <Stat label="Conversations (30 days)" value={st?.conversations_30d} />
          <Stat label="Logins (24 h)" value={st?.logins_24h} to="/platform/activity?category=auth" />
          <Stat label="Failed logins (24 h)" value={st?.failed_logins_24h} to="/platform/activity?failed=1" />
        </div>
        <Card title="Latest activity" actions={<Link to="/platform/activity" className="text-sm text-indigo-700 hover:underline">Open the full log</Link>}>
          <ErrorBox error={recent.error} />
          <ActivityTable rows={recent.data?.items ?? []} onUser={(id) => nav(`/users?open=${id}`)}
                         onOrg={(id) => nav(`/platform/activity?org_id=${id}`)} />
        </Card>
      </div>
    </SuperOnly>
  );
}

// ---- organizations ---------------------------------------------------------------------
export function PlatformOrgs() {
  const [q, setQ] = useState("");
  const [status, setStatus] = useState("");
  const [page, setPage] = useState(1);
  const list = usePlatformOrgs(q, status, page);
  const setOrgStatus = useSetOrgStatus();
  const del = useDeleteOrg();
  const open = useOpenOrg();
  const nav = useNavigate();
  const data = list.data;

  function suspend(o: PlatformOrg) {
    if (o.status === "active" && !confirm(`Suspend “${o.name}”?\n\nIts ${o.members} member(s) lose access and its ${o.bots} bot(s) stop answering on every channel until you resume it.`)) return;
    setOrgStatus.mutate({ id: o.id, status: o.status === "active" ? "suspended" : "active" });
  }
  function remove(o: PlatformOrg) {
    const typed = prompt(`Delete “${o.name}” permanently?\n\nThis removes its ${o.bots} bot(s), knowledge, records and conversations. It cannot be undone. User accounts are kept.\n\nType the slug “${o.slug}” to confirm:`);
    if (typed === null) return;
    del.mutate({ id: o.id, confirm: typed.trim() });
  }

  return (
    <SuperOnly>
      <div className="space-y-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <PageHeader title="All organizations" subtitle="Every organization, who owns it and how much it is used. Suspend stops its members and bots." />
          <Button onClick={() => nav("/orgs/new")}>+ New organization</Button>
        </div>
        <Card
          title={data ? `${data.total} ${data.total === 1 ? "organization" : "organizations"}` : "Organizations"}
          actions={
            <SearchBox value={q} placeholder="Search name, slug or owner email" onSearch={(v) => { setPage(1); setQ(v); }}>
              <div className="w-36"><Select aria-label="Status" value={status} onChange={(e) => { setPage(1); setStatus(e.target.value); }}>
                <option value="">Any status</option><option value="active">Active</option><option value="suspended">Suspended</option>
              </Select></div>
            </SearchBox>
          }
        >
          <ErrorBox error={list.error || setOrgStatus.error || del.error} />
          <Table head={["Organization", "Owner", "Members", "Bots", "Conversations (30 d)", "Tokens this month", "Created", "Status", ""]}>
            {data?.items.map((o) => (
              <tr key={o.id}>
                <td className="px-3 py-2"><div className="font-medium text-slate-900">{o.name}</div><div className="text-xs text-slate-500">{o.slug}</div></td>
                <td className="px-3 py-2 text-slate-600">{o.owners.length ? o.owners.map((e) => <div key={e}>{e}</div>) : <span className="text-slate-400">No admin</span>}</td>
                <td className="px-3 py-2 tabular-nums">{o.members}</td>
                <td className="px-3 py-2 tabular-nums">{o.bots}<span className="text-xs text-slate-500"> · {o.live_bots} live</span></td>
                <td className="px-3 py-2 tabular-nums">{n(o.conversations_30d)}</td>
                <td className="px-3 py-2 tabular-nums">{n(o.tokens_month)}</td>
                <td className="whitespace-nowrap px-3 py-2 text-slate-600">{day(o.created_at)}</td>
                <td className="px-3 py-2">{o.status === "active" ? <Pill tone="green">Active</Pill> : <Pill tone="red">Suspended</Pill>}</td>
                <td className="whitespace-nowrap px-3 py-2 text-right">
                  <Button variant="ghost" onClick={() => open(o.id)}>Open</Button>
                  <Button variant="ghost" onClick={() => nav(`/platform/activity?org_id=${o.id}`)}>Log</Button>
                  <Button variant={o.status === "active" ? "secondary" : "primary"} disabled={setOrgStatus.isPending} onClick={() => suspend(o)}>
                    {o.status === "active" ? "Suspend" : "Resume"}
                  </Button>
                  <Button variant="danger" className="ml-1" disabled={del.isPending} onClick={() => remove(o)}>Delete</Button>
                </td>
              </tr>
            ))}
          </Table>
          {data && data.items.length === 0 && <p className="px-3 py-6 text-center text-sm text-slate-500">No organizations match.</p>}
          {data && <Pager page={page} total={data.total} size={data.size} onPage={setPage} />}
        </Card>
      </div>
    </SuperOnly>
  );
}

// ---- bots --------------------------------------------------------------------------------
const BOT_STATUS: Record<PlatformBot["status"], ReactNode> = {
  live: <Pill tone="green">Live</Pill>, draft: <Pill tone="slate">Draft</Pill>, paused: <Pill tone="amber">Paused</Pill>,
};

export function PlatformBots() {
  const [q, setQ] = useState("");
  const [status, setStatus] = useState("");
  const [page, setPage] = useState(1);
  const list = usePlatformBots(q, status, page);
  const setBotStatus = useSetBotStatus();
  const open = useOpenOrg();
  const data = list.data;

  function toggle(b: PlatformBot) {
    if (b.status === "live" && !confirm(`Pause “${b.name}” (${b.org_name})? It stops answering on the website, WhatsApp and phone until set live again.`)) return;
    setBotStatus.mutate({ id: b.id, status: b.status === "live" ? "paused" : "live" });
  }

  return (
    <SuperOnly>
      <div className="space-y-4">
        <PageHeader title="All bots" subtitle="Every bot on the platform. Pause one to stop it answering; open it to see its setup." />
        <Card
          title={data ? `${data.total} ${data.total === 1 ? "bot" : "bots"}` : "Bots"}
          actions={
            <SearchBox value={q} placeholder="Search bot or organization" onSearch={(v) => { setPage(1); setQ(v); }}>
              <div className="w-36"><Select aria-label="Status" value={status} onChange={(e) => { setPage(1); setStatus(e.target.value); }}>
                <option value="">Any status</option><option value="live">Live</option><option value="draft">Draft</option><option value="paused">Paused</option>
              </Select></div>
            </SearchBox>
          }
        >
          <ErrorBox error={list.error || setBotStatus.error} />
          <Table head={["Bot", "Organization", "Status", "Conversations (30 d)", "Last conversation", "Created", ""]}>
            {data?.items.map((b) => (
              <tr key={b.id}>
                <td className="px-3 py-2"><div className="font-medium text-slate-900">{b.name}</div><div className="text-xs text-slate-500">{b.slug}</div></td>
                <td className="px-3 py-2 text-slate-600">{b.org_name}{b.org_status === "suspended" && <div><Pill tone="red">Org suspended</Pill></div>}</td>
                <td className="px-3 py-2">{BOT_STATUS[b.status]}{!b.published && <div className="text-xs text-slate-400">Never published</div>}</td>
                <td className="px-3 py-2 tabular-nums">{n(b.conversations_30d)}</td>
                <td className="whitespace-nowrap px-3 py-2 text-slate-600">{day(b.last_conversation_at)}</td>
                <td className="whitespace-nowrap px-3 py-2 text-slate-600">{day(b.created_at)}</td>
                <td className="whitespace-nowrap px-3 py-2 text-right">
                  <Button variant="ghost" onClick={() => open(b.org_id, `/bots/${b.id}`)}>Open</Button>
                  {b.status !== "draft" && (
                    <Button variant={b.status === "live" ? "secondary" : "primary"} disabled={setBotStatus.isPending} onClick={() => toggle(b)}>
                      {b.status === "live" ? "Pause" : "Set live"}
                    </Button>
                  )}
                </td>
              </tr>
            ))}
          </Table>
          {data && data.items.length === 0 && <p className="px-3 py-6 text-center text-sm text-slate-500">No bots match.</p>}
          {data && <Pager page={page} total={data.total} size={data.size} onPage={setPage} />}
        </Card>
      </div>
    </SuperOnly>
  );
}

// ---- activity log ------------------------------------------------------------------------
const CATEGORIES: [string, string][] = [
  ["", "Everything"], ["auth", "Sign-ups, logins and passwords"], ["org", "Organizations"], ["bot", "Bots"], ["member", "Members and roles"],
  ["user", "Blocked / unblocked users"], ["knowledge", "Knowledge base"], ["entity", "Lists and forms"], ["record", "Records"],
  ["action", "Bot actions"], ["channel", "Channels"], ["secret", "Secrets"], ["api_key", "API keys"], ["conversation", "Conversations"],
];

export function PlatformActivity() {
  const [params, setParams] = useSearchParams();
  const f: ActivityFilter = {
    q: params.get("q") ?? "", category: params.get("category") ?? "", failed: params.get("failed") === "1",
    days: params.get("days") ? Number(params.get("days")) : null, user_id: params.get("user_id") ?? "", org_id: params.get("org_id") ?? "",
  };
  const page = Number(params.get("page") ?? 1);
  const log = usePlatformActivity(f, page);
  const nav = useNavigate();
  const set = (k: string, v: string) => {
    const p = new URLSearchParams(params);
    if (v) p.set(k, v); else p.delete(k);
    if (k !== "page") p.delete("page");
    setParams(p);
  };
  const data = log.data;
  const scoped = f.user_id || f.org_id;

  return (
    <SuperOnly>
      <div className="space-y-4">
        <PageHeader title="Activity log" subtitle="Every sign-up, login, change and admin action on the platform: who, what, where and when. Click a row for the full record." />
        <Card>
          <div className="flex flex-wrap items-center gap-2">
            <SearchBox key={f.q} value={f.q ?? ""} placeholder="Search person, organization, action or IP" onSearch={(v) => set("q", v)} />
            <div className="w-64"><Select aria-label="Kind of activity" value={f.category} onChange={(e) => set("category", e.target.value)}>
              {CATEGORIES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            </Select></div>
            <div className="w-40"><Select aria-label="Time range" value={f.days ? String(f.days) : ""} onChange={(e) => set("days", e.target.value)}>
              <option value="">Any time</option><option value="1">Last 24 hours</option><option value="7">Last 7 days</option><option value="30">Last 30 days</option>
            </Select></div>
            <label className="flex items-center gap-1.5 text-sm text-slate-700">
              <input type="checkbox" checked={!!f.failed} onChange={(e) => set("failed", e.target.checked ? "1" : "")} /> Only failures
            </label>
          </div>
          {scoped && (
            <div className="mt-3 flex items-center gap-2 text-sm">
              <Badge>{f.user_id ? "One user" : "One organization"}{data?.items[0] ? `: ${f.user_id ? data.items[0].actor_email ?? "" : data.items[0].org_name ?? ""}` : ""}</Badge>
              <button className="text-indigo-700 hover:underline" onClick={() => { const p = new URLSearchParams(params); p.delete("user_id"); p.delete("org_id"); p.delete("page"); setParams(p); }}>
                Show everyone
              </button>
            </div>
          )}
        </Card>
        <Card title={data ? `${n(data.total)} ${data.total === 1 ? "event" : "events"}` : "Events"}>
          <ErrorBox error={log.error} />
          <ActivityTable rows={data?.items ?? []} onUser={(id) => set("user_id", id)} onOrg={(id) => set("org_id", id)} />
          {data && <Pager page={page} total={data.total} size={data.size} onPage={(p) => set("page", String(p))} />}
          <p className="mt-3 text-xs text-slate-500">Passwords, secrets and tokens are never written to this log.
            {" "}<button className="text-indigo-700 hover:underline" onClick={() => nav("/users")}>Manage users</button></p>
        </Card>
      </div>
    </SuperOnly>
  );
}
