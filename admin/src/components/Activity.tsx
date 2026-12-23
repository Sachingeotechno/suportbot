import { Fragment, useState } from "react";
import type { ActivityRow } from "../api/types";

// Plain-language sentences for audit-log actions. Unknown actions fall back to a readable form of the code.
const T = (r: ActivityRow) => r.target_label ?? "";
const d = (r: ActivityRow, k: string) => (r.diff?.[k] as string | undefined) ?? "";
const SENTENCES: Record<string, (r: ActivityRow) => string> = {
  "auth.signup": (r) => `Signed up and created organization “${d(r, "org")}”`,
  "auth.login": () => "Logged in",
  "auth.login_failed": (r) => `Failed login${d(r, "reason") ? ` (${d(r, "reason")})` : ""}`,
  "auth.totp_failed": () => "Entered a wrong two-step code",
  "auth.totp_setup": () => "Started two-step login setup",
  "auth.totp_enabled": () => "Turned on two-step login",
  "auth.totp_disabled": () => "Turned off two-step login",
  "auth.password_changed": () => "Changed their password",
  "auth.refresh_reuse_detected": () => "Old session token reused: all sessions signed out",
  "org.create": (r) => `Created organization “${T(r)}”${d(r, "via") ? ` (${d(r, "via")})` : ""}`,
  "org.update": () => "Changed organization settings",
  "org.suspend": (r) => `Suspended organization “${T(r)}”`,
  "org.resume": (r) => `Resumed organization “${T(r)}”`,
  "org.delete": (r) => `Deleted organization “${T(r)}”`,
  "bot.create": (r) => `Created bot “${T(r)}”`,
  "bot.from_template": (r) => `Created bot “${T(r)}” from the ${d(r, "template") || "a"} template`,
  "bot.update": (r) => `Edited bot “${T(r)}”`,
  "bot.publish": (r) => `Published bot “${T(r)}”`,
  "bot.rollback": (r) => `Rolled back bot “${T(r)}”`,
  "bot.delete": (r) => `Deleted bot “${T(r)}”`,
  "bot.pause": (r) => `Paused bot “${T(r)}”`,
  "bot.resume": (r) => `Set bot “${T(r)}” live again`,
  "bot.widget": (r) => `Changed the website widget of “${T(r)}”`,
  "bot.import": (r) => `Imported bot “${T(r)}”`,
  "bot.export": (r) => `Exported bot “${T(r)}”`,
  "member.add": (r) => `Added ${T(r)} as ${d(r, "role").replace("_", " ")}`,
  "member.role_change": (r) => `Changed ${T(r)}'s role`,
  "member.remove": (r) => `Removed ${T(r)} from the organization`,
  "member.password_reset": (r) => `Reset ${T(r)}'s password`,
  "member.totp_reset": (r) => `Reset ${T(r)}'s two-step login`,
  "user.block": (r) => `Blocked ${T(r)}`,
  "user.unblock": (r) => `Unblocked ${T(r)}`,
};

const VERBS: Record<string, string> = {
  create: "Created", update: "Edited", delete: "Deleted", import: "Imported", export: "Exported", reorder: "Reordered", revoke: "Revoked",
  test: "Tested", reindex: "Re-indexed", retry: "Retried", takeover: "Took over", release: "Handed back to the bot",
};
const NOUNS: Record<string, string> = {
  action: "bot action", entity: "list", field: "field", record: "record", knowledge: "knowledge source", secret: "secret",
  api_key: "API key", datasource: "data source", webhook: "webhook delivery", conversation: "conversation", channel: "channel",
};

export function describe(r: ActivityRow): string {
  const f = SENTENCES[r.action];
  if (f) return f(r);
  const [area, ...rest] = r.action.split(".");
  const verb = rest[rest.length - 1] ?? "";
  const noun = NOUNS[area] ?? area.replace(/_/g, " ");
  const label = r.target_label ? ` “${r.target_label}”` : "";
  if (area === "record" && verb === "import") return `Imported records (${r.diff?.created ?? 0} added)`;
  if (area === "channel") return `${verb === "delete" ? "Removed" : "Set up"} the ${rest[0]} channel`;
  if (VERBS[verb]) return `${VERBS[verb]} ${noun}${label}`;
  return `${noun} ${rest.join(" ").replace(/_/g, " ")}${label}`.replace(/^./, (c) => c.toUpperCase());
}

export const isFailure = (a: string) => a.includes("failed") || a.includes("reuse_detected");

const fmtVal = (v: unknown): string =>
  Array.isArray(v) && v.length === 2 && typeof v[0] !== "object" ? `${v[0] ?? "—"} → ${v[1] ?? "—"}` : typeof v === "object" ? JSON.stringify(v) : String(v);

function Details({ diff }: { diff: Record<string, unknown> | null }) {
  const entries = Object.entries(diff ?? {}).filter(([, v]) => v !== null && v !== "");
  if (!entries.length) return <span className="text-slate-400">—</span>;
  return (
    <span className="text-xs text-slate-600">
      {entries.slice(0, 3).map(([k, v]) => (
        <span key={k} className="mr-2 inline-block max-w-[16rem] truncate align-bottom"><span className="text-slate-400">{k.replace(/_/g, " ")}:</span> {fmtVal(v)}</span>
      ))}
      {entries.length > 3 && <span className="text-slate-400">+{entries.length - 3} more</span>}
    </span>
  );
}

const when = (s: string) => new Date(s).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });

/** Audit rows as a readable table: when, who, what happened, where, details, IP. Click a row for everything recorded. */
export function ActivityTable({ rows, showOrg = true, showActor = true, onUser, onOrg }: {
  rows: ActivityRow[]; showOrg?: boolean; showActor?: boolean; onUser?: (id: string) => void; onOrg?: (id: string) => void;
}) {
  const [open, setOpen] = useState<number | null>(null);
  const head = ["When", ...(showActor ? ["Who"] : []), "What happened", ...(showOrg ? ["Organization"] : []), "Details", "IP address"];
  const cols = head.length;
  return (
    <div className="overflow-x-auto rounded-md border border-slate-200">
      <table className="w-full text-left text-sm">
        <thead className="bg-slate-50 text-xs uppercase tracking-wide text-slate-500">
          <tr>{head.map((h) => <th key={h} className="px-3 py-2 font-medium">{h}</th>)}</tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {rows.map((r) => (
            <Fragment key={r.id}>
              <tr className={`cursor-pointer hover:bg-slate-50 ${open === r.id ? "bg-slate-50" : ""}`} onClick={() => setOpen(open === r.id ? null : r.id)}>
                <td className="whitespace-nowrap px-3 py-2 text-slate-500">{when(r.created_at)}</td>
                {showActor && (
                  <td className="px-3 py-2">
                    {r.user_id && onUser && r.actor_email ? (
                      <button className="text-left text-indigo-700 hover:underline" onClick={(e) => { e.stopPropagation(); onUser(r.user_id!); }}>
                        {r.actor_name || r.actor_email}
                      </button>
                    ) : <span>{r.actor_name || r.actor_email || <span className="text-slate-400">Unknown</span>}</span>}
                    {r.actor_name && r.actor_email && <div className="text-xs text-slate-500">{r.actor_email}</div>}
                    {r.actor_super && <div className="text-xs text-indigo-600">Super admin</div>}
                  </td>
                )}
                <td className={`px-3 py-2 ${isFailure(r.action) ? "font-medium text-red-700" : "text-slate-900"}`}>
                  {describe(r)}
                  <div className="font-mono text-[11px] text-slate-400">{r.action}</div>
                </td>
                {showOrg && (
                  <td className="px-3 py-2 text-slate-600">
                    {r.org_id && onOrg && r.org_name ? (
                      <button className="text-left hover:underline" onClick={(e) => { e.stopPropagation(); onOrg(r.org_id!); }}>{r.org_name}</button>
                    ) : r.org_name ?? <span className="text-slate-400">—</span>}
                  </td>
                )}
                <td className="px-3 py-2"><Details diff={r.diff} /></td>
                <td className="whitespace-nowrap px-3 py-2 text-xs text-slate-500">{r.ip ?? "—"}</td>
              </tr>
              {open === r.id && (
                <tr className="bg-slate-50">
                  <td colSpan={cols} className="px-3 pb-3 pt-1">
                    <dl className="grid gap-x-6 gap-y-1 text-xs sm:grid-cols-[10rem_1fr]">
                      <dt className="text-slate-500">Time</dt><dd>{new Date(r.created_at).toString()}</dd>
                      <dt className="text-slate-500">Action code</dt><dd className="font-mono">{r.action}</dd>
                      <dt className="text-slate-500">Done by</dt><dd>{r.actor_email ?? r.actor_name ?? "—"}{r.user_id ? <span className="ml-2 font-mono text-slate-400">{r.user_id}</span> : null}</dd>
                      <dt className="text-slate-500">Organization</dt><dd>{r.org_name ?? "—"}{r.org_id ? <span className="ml-2 font-mono text-slate-400">{r.org_id}</span> : null}</dd>
                      <dt className="text-slate-500">Target</dt><dd>{r.target_type ? `${r.target_type}: ${r.target_label ?? ""}` : "—"}{r.target_id ? <span className="ml-2 font-mono text-slate-400">{r.target_id}</span> : null}</dd>
                      <dt className="text-slate-500">IP address</dt><dd>{r.ip ?? "—"}</dd>
                      <dt className="text-slate-500">Recorded details</dt>
                      <dd><pre className="whitespace-pre-wrap break-all rounded bg-white p-2 font-mono ring-1 ring-slate-200">{r.diff ? JSON.stringify(r.diff, null, 2) : "None"}</pre></dd>
                    </dl>
                  </td>
                </tr>
              )}
            </Fragment>
          ))}
        </tbody>
      </table>
      {rows.length === 0 && <p className="px-3 py-6 text-center text-sm text-slate-500">No activity matches.</p>}
    </div>
  );
}
