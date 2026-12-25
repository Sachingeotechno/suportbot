import { useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { useAnalyticsSummary, useOrgUsage, useOrgs } from "../api/hooks";
import Icon, { type IconName } from "../components/Icon";
import { useAuth } from "../lib/auth";
import { useCurrentBot } from "../lib/currentBot";

// Home (decision 87): the organization at a glance, then the three steps of the work (build, deploy, monitor).

function CopyButton({ value }: { value: string }) {
  const [done, setDone] = useState(false);
  return (
    <button aria-label="Copy" title={done ? "Copied" : "Copy"} className="rounded-md p-1.5 text-slate-500 hover:bg-slate-100 hover:text-ink"
      onClick={() => { void navigator.clipboard?.writeText(value); setDone(true); setTimeout(() => setDone(false), 1200); }}>
      <Icon name={done ? "check" : "copy"} className="h-4 w-4" />
    </button>
  );
}

function Row({ label, children, action }: { label: string; children: ReactNode; action?: ReactNode }) {
  return (
    <div className="flex min-h-[64px] items-center gap-4 px-6 py-3">
      <span className="sb-label w-[136px] shrink-0">{label}</span>
      <span className="min-w-0 flex-1 truncate font-mono text-[14px] text-ink">{children}</span>
      {action}
    </div>
  );
}

const linkCls = "font-mono text-[13px] font-medium text-indigo-600 hover:text-indigo-700";

function Stat({ label, value, hint }: { label: string; value: ReactNode; hint?: string }) {
  return (
    <div className="rounded-xl border border-slate-200 bg-white px-5 py-4">
      <div className="sb-label">{label}</div>
      <div className="mt-2 text-[28px] font-semibold tracking-tight text-ink">{value}</div>
      {hint && <div className="mt-0.5 text-[13px] text-slate-500">{hint}</div>}
    </div>
  );
}

function StepColumn({ title, text, tile }: { title: string; text: string; tile: { to: string; icon: IconName; title: string; text: string } }) {
  return (
    <div className="flex flex-col">
      <h3 className="text-[20px] font-semibold tracking-tight text-ink">{title}</h3>
      <p className="mb-5 mt-1.5 text-[15px] leading-[22px] text-slate-600">{text}</p>
      <Link to={tile.to} className="group mt-auto flex items-start gap-3 rounded-xl border border-slate-200 bg-white p-4 transition hover:border-slate-300 hover:shadow-sm">
        <span className="mt-0.5 text-indigo-600"><Icon name={tile.icon} /></span>
        <span className="min-w-0 flex-1">
          <span className="block text-[15px] font-semibold text-ink">{tile.title}</span>
          <span className="mt-0.5 block text-[14px] leading-5 text-slate-500">{tile.text}</span>
        </span>
        <span className="mt-1 text-slate-400 transition group-hover:translate-x-0.5 group-hover:text-ink"><Icon name="arrowRight" className="h-4 w-4" /></span>
      </Link>
    </div>
  );
}

const fmt = (n: number | null | undefined) => (n == null ? "—" : n.toLocaleString("en-IN"));

export default function Overview() {
  const { me, orgId, can } = useAuth();
  const orgsQ = useOrgs();
  const { bot, bots } = useCurrentBot();
  const usage = useOrgUsage(orgId).data;
  const stats = useAnalyticsSummary(bot?.id ?? null, "", "").data;
  const [promo, setPromo] = useState(() => localStorage.getItem("sb.promo.phone") !== "hidden");

  const orgName = me?.memberships.find((m) => m.org_id === orgId)?.org_name ?? orgsQ.data?.items.find((o) => o.id === orgId)?.name ?? "your organization";
  const first = (me?.user.full_name || "").split(" ")[0];
  const state = bot ? (bot.status === "paused" ? "Paused" : bot.published_version ? `Live · v${bot.published_version}` : "Draft, not published") : "No bot yet";
  const used = usage ? `${fmt(usage.used)}${usage.budget != null ? ` / ${fmt(usage.budget)}` : ""}` : "—";

  const build = can("editor")
    ? { to: "/knowledge", icon: "book" as const, title: "Knowledge", text: "Add website pages and Q&A the bot answers from" }
    : { to: "/orgs", icon: "users" as const, title: "Team & roles", text: "See who works on the bots and what each role can do" };
  const deploy = can("editor")
    ? { to: "/channels", icon: "plug" as const, title: "Channels", text: "Website chat, WhatsApp and phone numbers" }
    : { to: "/analytics", icon: "chart" as const, title: "Reports", text: "How many chats, bookings and handoffs" };
  const monitor = can("operator")
    ? { to: "/conversations", icon: "inbox" as const, title: "Conversations", text: "Every chat and call; step in when a person is needed" }
    : { to: "/analytics", icon: "chart" as const, title: "Reports", text: "Questions the bot could not answer, and trends" };

  return (
    <div className="mx-auto max-w-[1080px] space-y-6">
      <div>
        <h1 className="text-[28px] font-semibold tracking-tight text-ink">Welcome back{first ? `, ${first}` : ""}</h1>
        <p className="mt-1 text-[15px] text-slate-500">{orgName} at a glance.</p>
      </div>

      <section className="grid overflow-hidden rounded-xl border border-slate-200 bg-white xl:grid-cols-2 xl:divide-x xl:divide-slate-200">
        <div className="divide-y divide-slate-200">
          <Row label="Organization ID" action={orgId ? <CopyButton value={orgId} /> : null}>{orgId}</Row>
          <Row label="Bot address" action={bot ? <CopyButton value={bot.slug} /> : null}>{bot?.slug ?? "—"}</Row>
        </div>
        <div className="divide-y divide-slate-200 border-t border-slate-200 xl:border-t-0">
          <Row label="Tokens this month" action={can("org_admin") ? <Link to="/orgs" className={linkCls}>Limits</Link> : null}>
            {used}{usage?.exceeded && <span className="ml-2 font-sans text-[13px] text-red-600">over budget</span>}
          </Row>
          <Row label="Bot status"
            action={bot && can("editor") ? <Link to={`/bots/${bot.id}`} className={linkCls}>Open builder</Link>
              : !bots.length && can("editor") ? <Link to="/bots/new" className={linkCls}>New bot</Link> : null}>
            <span className="font-sans">{state}</span>
          </Row>
        </div>
      </section>

      {promo && can("editor") && (
        <section className="relative flex flex-col gap-5 overflow-hidden rounded-xl border border-indigo-200 bg-white p-6 md:flex-row md:items-center">
          <div className="sb-dots pointer-events-none absolute inset-y-0 right-0 w-1/2 opacity-60" />
          <span className="relative grid h-16 w-16 shrink-0 place-items-center rounded-full bg-indigo-600 text-white"><Icon name="phone" className="h-7 w-7" /></span>
          <div className="relative min-w-0 flex-1">
            <div className="flex items-center gap-2">
              <span className="rounded bg-indigo-50 px-1.5 py-0.5 font-mono text-[12px] font-medium text-indigo-700">NEW</span>
              <span className="sb-label">Phone calls</span>
            </div>
            <h2 className="mt-1.5 text-[20px] font-semibold tracking-tight text-ink">Let your bot answer phone calls</h2>
            <p className="mt-1 text-[15px] text-slate-600">Connect a phone number and callers talk to your bot in Hindi or English. It saves what they ask for and ends the call politely.</p>
            <div className="mt-3 flex flex-wrap gap-2">
              {["Twilio", "Plivo", "Smartping"].map((p) => (
                <span key={p} className="rounded-full border border-slate-200 bg-white px-3 py-0.5 text-[13px] text-slate-700">{p}</span>
              ))}
            </div>
          </div>
          <Link to="/channels" className="relative flex shrink-0 items-center gap-2 self-start rounded-md bg-ink px-4 py-3 font-mono text-[13px] font-medium uppercase tracking-[0.12em] text-white hover:bg-black md:self-center">
            Set up a number <Icon name="arrowRight" className="h-4 w-4" />
          </Link>
          <button aria-label="Hide" className="absolute right-3 top-3 rounded p-1 text-slate-400 hover:text-ink"
            onClick={() => { localStorage.setItem("sb.promo.phone", "hidden"); setPromo(false); }}>
            <Icon name="x" className="h-4 w-4" />
          </button>
        </section>
      )}

      {bot && (
        <section>
          <div className="mb-3 flex items-baseline justify-between">
            <h2 className="sb-label">{bot.name} · last 30 days</h2>
            <Link to="/analytics" className={linkCls}>All reports</Link>
          </div>
          <div className="grid grid-cols-2 gap-4 md:grid-cols-4">
            <Stat label="Conversations" value={fmt(stats?.conversations)} />
            <Stat label="Saved records" value={fmt(stats?.bookings)} hint="Bookings, queries, leads" />
            <Stat label="Handed to a person" value={fmt(stats?.handoffs)} />
            <Stat label="Resolved" value={stats?.resolution_rate == null ? "—" : `${Math.round(stats.resolution_rate * 100)}%`} />
          </div>
        </section>
      )}

      <section className="overflow-hidden rounded-xl border border-slate-200 bg-white">
        <header className="flex items-center justify-between border-b border-slate-200 px-6 py-4">
          <span className="font-mono text-[15px] text-slate-700">Quick links</span>
        </header>
        <div className="grid gap-8 p-6 md:grid-cols-3">
          <StepColumn title="Build" text="Teach your bot what to say and what it can save for you." tile={build} />
          <StepColumn title="Deploy" text="Put your bot on your website, WhatsApp or a phone number." tile={deploy} />
          <StepColumn title="Monitor" text="Follow every chat and call, and step in when needed." tile={monitor} />
        </div>
      </section>
    </div>
  );
}
