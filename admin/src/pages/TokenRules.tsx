import { Link } from "react-router-dom";
import { useActions } from "../api/hooks";
import BotPicker from "../components/BotPicker";
import { Card, ErrorBox, PageHeader, Table } from "../components/ui";
import { useCurrentBot } from "../lib/currentBot";

/** Read-only overview of every generate_token step; rules are edited in the action config. */
export default function TokenRules() {
  const current = useCurrentBot();
  const actions = useActions(current.botId);
  const rows = (actions.data ?? []).flatMap((a) =>
    (a.config.steps ?? []).filter((s: any) => s.type === "generate_token").map((s: any, i: number) => ({ a, s, i })),
  );
  return (
    <div className="space-y-4">
      <div className="flex items-start justify-between">
        <PageHeader title="Token rules" subtitle="How reference numbers are generated. Sequential numbers are atomic per scope: no gaps, no duplicates." />
        <BotPicker current={current} />
      </div>
      <ErrorBox error={actions.error} />
      <Card>
        <Table head={["Action", "Format", "Counter scope", "Reset", "Saved in"]}>
          {rows.map(({ a, s, i }) => (
            <tr key={a.id + i}>
              <td className="px-3 py-2"><Link className="font-mono text-xs text-indigo-700 hover:underline" to="/actions">{a.name}</Link></td>
              <td className="px-3 py-2 font-mono text-xs">{s.format}</td>
              <td className="px-3 py-2 font-mono text-xs">{s.format.includes("{seq") ? (s.scope ?? "(whole entity)") : "— (random)"}</td>
              <td className="px-3 py-2">{s.reset ?? "never"}</td>
              <td className="px-3 py-2 font-mono text-xs">{s.target_field}</td>
            </tr>
          ))}
        </Table>
        {rows.length === 0 && <p className="py-4 text-center text-sm text-slate-500">No action generates tokens yet. Add a generate_token step to a composite action.</p>}
        <p className="mt-4 text-xs text-slate-500">
          Placeholders: <code>{"{seq:03}"}</code> zero-padded counter, <code>{"{rand:6}"}</code> random code, <code>{"{YYYYMMDD}"}</code> today,
          <code>{" {field}"}</code> or <code>{"{field.subfield:YYYYMMDD}"}</code> values from the booking. A scope such as
          <code>{" {department.code}:{appointment_date}"}</code> gives each department-day its own counter.
        </p>
      </Card>
    </div>
  );
}
