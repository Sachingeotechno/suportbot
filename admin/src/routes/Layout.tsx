import { useEffect, useRef, useState, type ReactNode } from "react";
import { Link, NavLink, Outlet, useNavigate } from "react-router-dom";
import { useOrgs, useWaiting } from "../api/hooks";
import Icon from "../components/Icon";
import { useAuth } from "../lib/auth";
import { useCurrentBot } from "../lib/currentBot";
import { NAV, roleLabel } from "./modules";

// Console layout (decision 87): left menu with a bot switcher and grouped items, top bar with the
// organization switcher, the user's role and an account menu.

/** Closes a dropdown on an outside click or Escape. */
function useDropdown() {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => { if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false); };
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => { document.removeEventListener("mousedown", onDown); document.removeEventListener("keydown", onKey); };
  }, [open]);
  return { open, setOpen, ref };
}

const TINTS = ["bg-orange-100 text-orange-700", "bg-emerald-100 text-emerald-700", "bg-sky-100 text-sky-700", "bg-violet-100 text-violet-700", "bg-rose-100 text-rose-700"];
function Mark({ name, className = "h-7 w-7 text-xs" }: { name: string; className?: string }) {
  const tint = TINTS[[...name].reduce((a, c) => a + c.charCodeAt(0), 0) % TINTS.length];
  return <span className={`grid shrink-0 place-items-center rounded-full font-semibold ${tint} ${className}`}>{name.trim().charAt(0).toUpperCase() || "?"}</span>;
}

function Menu({ children, className = "" }: { children: ReactNode; className?: string }) {
  return <div className={`absolute z-30 mt-2 overflow-hidden rounded-xl border border-slate-200 bg-white shadow-[0_12px_32px_-8px_rgba(15,23,42,0.18)] ${className}`}>{children}</div>;
}

function OrgSwitcher() {
  const { me, orgId, setOrgId } = useAuth();
  const orgsQ = useOrgs();
  const nav = useNavigate();
  const dd = useDropdown();
  const options = me?.user.is_super_admin
    ? (orgsQ.data?.items ?? []).map((o) => ({ id: o.id, name: o.name, note: o.status === "suspended" ? "Suspended" : null }))
    : (me?.memberships ?? []).map((m) => ({ id: m.org_id, name: m.org_name, note: m.org_status === "suspended" ? "Suspended" : roleLabel(m.role) }));
  const current = options.find((o) => o.id === orgId);
  return (
    <div className="relative" ref={dd.ref}>
      <button onClick={() => dd.setOpen(!dd.open)} aria-haspopup="menu" aria-expanded={dd.open}
        className="flex items-center gap-2.5 rounded-lg px-2 py-1.5 text-[15px] font-medium text-ink outline-none hover:bg-slate-100 focus-visible:ring-2 focus-visible:ring-indigo-200">
        {current ? <Mark name={current.name} /> : <span className="grid h-7 w-7 place-items-center rounded-full bg-slate-100 text-slate-500"><Icon name="layers" className="h-4 w-4" /></span>}
        <span className="max-w-[240px] truncate">{current?.name ?? (options.length ? "Choose organization" : "No organization yet")}</span>
        <Icon name="chevronDown" className="h-4 w-4 text-slate-500" />
      </button>
      {dd.open && (
        <Menu className="left-0 w-[340px]">
          <div className="flex items-center justify-between border-b border-slate-100 px-4 py-3 text-sm text-slate-600">
            <span className="flex items-center gap-2.5"><Icon name="layers" className="h-4 w-4" /> Switch organization</span>
            <span className="text-slate-500">{options.length}</span>
          </div>
          <div className="max-h-[320px] overflow-y-auto py-1">
            {options.map((o) => (
              <button key={o.id} onClick={() => { setOrgId(o.id); dd.setOpen(false); }}
                className="flex w-full items-center gap-3 px-4 py-2.5 text-left hover:bg-slate-50">
                <Mark name={o.name} className="h-8 w-8 text-sm" />
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-[15px] text-ink">{o.name}</span>
                  {o.note && <span className="block text-[13px] text-slate-500">{o.note}</span>}
                </span>
                {o.id === orgId && <Icon name="check" className="h-[18px] w-[18px] text-indigo-600" />}
              </button>
            ))}
            {!options.length && <p className="px-4 py-3 text-sm text-slate-500">You are not in any organization yet.</p>}
          </div>
          <button onClick={() => { dd.setOpen(false); nav("/orgs/new"); }}
            className="flex w-full items-center gap-2.5 border-t border-slate-100 px-4 py-3 text-[15px] text-ink hover:bg-slate-50">
            <Icon name="plus" className="h-4 w-4" /> Create new organization
          </button>
        </Menu>
      )}
    </div>
  );
}

function BotSwitcher({ collapsed }: { collapsed: boolean }) {
  const { botId, setBotId, bots, bot, loading } = useCurrentBot();
  const { can } = useAuth();
  const nav = useNavigate();
  const dd = useDropdown();
  if (loading) return <div className="mx-3 h-[58px] rounded-xl border border-slate-200" />;
  const state = bot ? (bot.status === "paused" ? "Paused" : bot.published_version ? `Live · v${bot.published_version}` : "Draft") : null;
  return (
    <div className="relative mx-3" ref={dd.ref}>
      <button onClick={() => dd.setOpen(!dd.open)} title={bot?.name ?? "Bots"}
        className={`flex w-full items-center gap-3 rounded-xl border border-slate-200 bg-white text-left hover:border-slate-300 ${collapsed ? "justify-center p-2" : "px-3 py-2.5"}`}>
        <span className="grid h-9 w-9 shrink-0 place-items-center rounded-lg bg-indigo-50 text-indigo-600"><Icon name="bot" className="h-5 w-5" /></span>
        {!collapsed && (
          <>
            <span className="min-w-0 flex-1">
              <span className="block truncate text-[15px] font-semibold text-ink">{bot?.name ?? "No bot yet"}</span>
              <span className="block text-[12px] text-slate-500">{state ?? "Create your first bot"}</span>
            </span>
            <Icon name="chevronUpDown" className="h-4 w-4 text-slate-400" />
          </>
        )}
      </button>
      {dd.open && (
        <Menu className={`${collapsed ? "left-full top-0 ml-2 mt-0" : "left-0 right-0"} min-w-[260px]`}>
          <div className="border-b border-slate-100 px-4 py-2.5 sb-label">Bots in this organization</div>
          <div className="max-h-[300px] overflow-y-auto py-1">
            {bots.map((b) => (
              <button key={b.id} onClick={() => { setBotId(b.id); dd.setOpen(false); }}
                className="flex w-full items-center gap-3 px-4 py-2 text-left hover:bg-slate-50">
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-sm text-ink">{b.name}</span>
                  <span className="block text-[12px] text-slate-500">{b.status === "paused" ? "Paused" : b.published_version ? `Live · v${b.published_version}` : "Draft"}</span>
                </span>
                {b.id === botId && <Icon name="check" className="h-4 w-4 text-indigo-600" />}
              </button>
            ))}
            {!bots.length && <p className="px-4 py-2 text-sm text-slate-500">No bots yet.</p>}
          </div>
          {can("editor") && (
            <button onClick={() => { dd.setOpen(false); nav("/bots/new"); }}
              className="flex w-full items-center gap-2.5 border-t border-slate-100 px-4 py-2.5 text-sm text-ink hover:bg-slate-50">
              <Icon name="plus" className="h-4 w-4" /> New bot
            </button>
          )}
        </Menu>
      )}
    </div>
  );
}

function AccountMenu() {
  const { me, logout } = useAuth();
  const dd = useDropdown();
  const email = me?.user.email ?? "";
  const initials = (me?.user.full_name || email).split(/[\s@.]+/).filter(Boolean).slice(0, 2).map((w) => w[0]!.toUpperCase()).join("");
  return (
    <div className="relative" ref={dd.ref}>
      <button onClick={() => dd.setOpen(!dd.open)} aria-label="Account menu"
        className="grid h-10 w-10 place-items-center rounded-full bg-indigo-600 text-sm font-semibold text-white hover:bg-indigo-700">
        {initials || "?"}
      </button>
      {dd.open && (
        <Menu className="right-0 w-64">
          <div className="border-b border-slate-100 px-4 py-3">
            <div className="truncate text-sm font-medium text-ink">{me?.user.full_name || email}</div>
            {me?.user.full_name && <div className="truncate text-[13px] text-slate-500">{email}</div>}
          </div>
          <Link to="/account" onClick={() => dd.setOpen(false)} className="flex items-center gap-2.5 px-4 py-2.5 text-sm text-ink hover:bg-slate-50">
            <Icon name="user" className="h-4 w-4" /> My account
          </Link>
          <button onClick={() => logout()} className="flex w-full items-center gap-2.5 border-t border-slate-100 px-4 py-2.5 text-sm text-ink hover:bg-slate-50">
            <Icon name="logout" className="h-4 w-4" /> Sign out
          </button>
        </Menu>
      )}
    </div>
  );
}

export default function Layout() {
  const { me, role, can, orgId } = useAuth();
  const waiting = useWaiting(orgId, can("operator")).data?.waiting ?? 0;
  const orgsQ = useOrgs();
  const [collapsed, setCollapsed] = useState(() => localStorage.getItem("sb.nav") === "collapsed");
  const suspended = me?.user.is_super_admin
    ? orgsQ.data?.items.find((o) => o.id === orgId)?.status === "suspended"
    : me?.memberships.find((m) => m.org_id === orgId)?.org_status === "suspended";

  function toggle() {
    localStorage.setItem("sb.nav", collapsed ? "open" : "collapsed");
    setCollapsed(!collapsed);
  }

  const linkCls = ({ isActive }: { isActive: boolean }) =>
    `group flex items-center gap-3 rounded-lg ${collapsed ? "justify-center px-2" : "px-3"} py-2 text-[15px] transition ${
      isActive ? "bg-slate-100 font-medium text-ink" : "text-slate-600 hover:bg-slate-50 hover:text-ink"
    }`;

  return (
    <div className="flex min-h-screen">
      <aside className={`sticky top-0 flex h-screen shrink-0 flex-col border-r border-slate-200 bg-white transition-[width] ${collapsed ? "w-[76px]" : "w-[272px]"}`}>
        <div className={`flex h-[68px] items-center ${collapsed ? "justify-center" : "justify-between px-5"}`}>
          {!collapsed && (
            <Link to="/" className="flex items-center gap-2 text-[19px] font-bold tracking-tight text-ink">
              <span className="grid h-7 w-7 place-items-center rounded-lg bg-ink text-white"><Icon name="chat" className="h-4 w-4" /></span>
              SupportBot
            </Link>
          )}
          <button onClick={toggle} className="rounded-md p-1.5 text-slate-500 hover:bg-slate-100 hover:text-ink"
            aria-label={collapsed ? "Expand menu" : "Collapse menu"} title={collapsed ? "Expand menu" : "Collapse menu"}>
            <Icon name="panel" className="h-5 w-5" />
          </button>
        </div>

        {orgId && <BotSwitcher collapsed={collapsed} />}

        <nav className="mt-3 flex-1 overflow-y-auto px-3 pb-4">
          {NAV.map((g) => {
            if (g.superOnly && !me?.user.is_super_admin) return null;
            if (g.needsOrg && !orgId) return null;
            const items = g.items.filter((m) =>
              (m.path === "/overview" ? !!orgId && !!role : true) &&
              (g.superOnly || can(m.min) || (!role && m.path === "/orgs")));
            if (!items.length) return null;
            return (
              <div key={g.title ?? "top"} className={g.title ? "mt-5" : "mt-1"}>
                {g.title && (collapsed ? <div className="mx-3 mb-2 border-t border-slate-100" /> : <div className="sb-label px-3 pb-2">{g.title}</div>)}
                <div className="space-y-0.5">
                  {items.map((m) => (
                    <NavLink key={m.path} to={m.path} end={m.end} className={linkCls} title={collapsed ? m.label : undefined}>
                      <span className="relative">
                        <Icon name={m.icon} />
                        {collapsed && m.path === "/conversations" && waiting > 0 && <span className="absolute -right-1 -top-1 h-2 w-2 rounded-full bg-amber-500" />}
                      </span>
                      {!collapsed && <span className="flex-1 truncate">{m.label}</span>}
                      {!collapsed && m.path === "/conversations" && waiting > 0 && (
                        <span className="rounded-full bg-amber-500 px-1.5 text-[11px] font-semibold text-white" title="Chats waiting for a person">{waiting}</span>
                      )}
                    </NavLink>
                  ))}
                </div>
              </div>
            );
          })}
          {!orgId && !me?.user.is_super_admin && !collapsed && (
            <p className="px-3 pt-4 text-[13px] leading-5 text-slate-500">Create or choose an organization to see the rest of the menu.</p>
          )}
        </nav>

      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-20 flex h-[68px] items-center justify-between border-b border-slate-200 bg-white/95 px-6 backdrop-blur">
          <div className="flex items-center gap-3">
            <OrgSwitcher />
            {(role || me?.user.is_super_admin) && (
              <span className="rounded-md border border-slate-200 bg-slate-50 px-2.5 py-1 text-[13px] text-slate-700">
                {me?.user.is_super_admin ? "Super admin" : roleLabel(role!)}
                {suspended && <span className="text-red-600"> · Suspended</span>}
              </span>
            )}
          </div>
          <div className="flex items-center gap-3">
            <AccountMenu />
          </div>
        </header>
        <main className="flex-1 px-8 py-7">
          {suspended && (
            <div className="mb-5 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800">
              {me?.user.is_super_admin
                ? "This organization is suspended: its members cannot sign in to it and its bots are not answering. Resume it under All organizations."
                : "This organization has been suspended by the platform administrator, so its pages and bots are unavailable. Contact the administrator."}
            </div>
          )}
          <Outlet />
        </main>
      </div>
    </div>
  );
}
