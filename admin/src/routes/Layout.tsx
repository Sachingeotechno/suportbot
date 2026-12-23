import { NavLink, Outlet } from "react-router-dom";
import { useOrgs, useWaiting } from "../api/hooks";
import { useAuth } from "../lib/auth";
import { MODULES, SETTINGS } from "./modules";

function OrgSwitcher() {
  const { me, orgId, setOrgId } = useAuth();
  const orgsQ = useOrgs();
  const options = me?.user.is_super_admin
    ? (orgsQ.data?.items ?? []).map((o) => ({ id: o.id, name: o.name, suspended: o.status === "suspended" }))
    : (me?.memberships ?? []).map((m) => ({ id: m.org_id, name: m.org_name, suspended: m.org_status === "suspended" }));
  return (
    <select
      aria-label="Organization"
      className="rounded-md border border-slate-300 bg-white px-2 py-1 text-sm"
      value={orgId ?? ""}
      onChange={(e) => setOrgId(e.target.value || null)}
    >
      <option value="">{options.length ? "Select organization…" : "No organizations"}</option>
      {options.map((o) => (
        <option key={o.id} value={o.id}>
          {o.name}{o.suspended ? " (suspended)" : ""}
        </option>
      ))}
    </select>
  );
}

const linkCls = ({ isActive }: { isActive: boolean }) =>
  `flex items-center justify-between rounded-md px-3 py-1.5 text-sm ${
    isActive ? "bg-indigo-50 font-medium text-indigo-700" : "text-slate-600 hover:bg-slate-100"
  }`;

export default function Layout() {
  const { me, role, can, logout, orgId } = useAuth();
  const waiting = useWaiting(orgId, can("operator")).data?.waiting ?? 0;
  const orgsQ = useOrgs();
  const suspended = me?.user.is_super_admin
    ? orgsQ.data?.items.find((o) => o.id === orgId)?.status === "suspended"
    : me?.memberships.find((m) => m.org_id === orgId)?.org_status === "suspended";
  return (
    <div className="flex min-h-screen">
      <aside className="w-60 shrink-0 border-r border-slate-200 bg-white">
        <div className="px-4 py-4 text-base font-semibold text-indigo-700">SupportBot</div>
        <nav className="space-y-0.5 px-2">
          {MODULES.filter((m) => !role || can(m.min)).map((m) => (
            <NavLink key={m.path} to={m.path} className={linkCls}>
              <span>{m.label}</span>
              {m.path === "/conversations" && waiting > 0 && (
                <span className="rounded-full bg-amber-500 px-1.5 text-[11px] font-semibold text-white" title="Chats waiting for a person">{waiting}</span>
              )}
            </NavLink>
          ))}
          <div className="px-3 pb-1 pt-4 text-[11px] font-semibold uppercase tracking-wide text-slate-400">Settings</div>
          {SETTINGS.filter((m) => can(m.min)).map((m) => (
            <NavLink key={m.path} to={m.path} className={linkCls}>
              {m.label}
            </NavLink>
          ))}
          {me?.user.is_super_admin && (
            <>
              <div className="px-3 pb-1 pt-4 text-[11px] font-semibold uppercase tracking-wide text-slate-400">Platform</div>
              <NavLink to="/platform" end className={linkCls}>Overview</NavLink>
              <NavLink to="/users" className={linkCls}>All users</NavLink>
              <NavLink to="/platform/orgs" className={linkCls}>All organizations</NavLink>
              <NavLink to="/platform/bots" className={linkCls}>All bots</NavLink>
              <NavLink to="/platform/activity" className={linkCls}>Activity log</NavLink>
            </>
          )}
        </nav>
      </aside>
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex items-center justify-between border-b border-slate-200 bg-white px-6 py-2.5">
          <OrgSwitcher />
          <div className="flex items-center gap-3 text-sm">
            <NavLink to="/account" className="text-slate-600 hover:text-indigo-700" title="My account: password and two-factor login">
              {me?.user.email}
              {role && <span className="ml-2 rounded bg-slate-100 px-1.5 py-0.5 text-xs">{role.replace("_", " ")}</span>}
            </NavLink>
            <button className="text-slate-500 hover:text-slate-800" onClick={() => logout()}>
              Sign out
            </button>
          </div>
        </header>
        <main className="flex-1 p-6">
          {suspended && (
            <div className="mb-4 rounded-md border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800">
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
