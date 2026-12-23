import { Link } from "react-router-dom";
import { useCurrentBot } from "../lib/currentBot";

export default function BotPicker({ current }: { current: ReturnType<typeof useCurrentBot> }) {
  const { botId, setBotId, bots, loading } = current;
  if (loading) return null;
  if (!bots.length)
    return (
      <p className="text-sm text-slate-500">
        No bots yet. <Link className="text-indigo-600 underline" to="/bots">Create one</Link> first.
      </p>
    );
  return (
    <label className="flex items-center gap-2 text-sm">
      <span className="text-slate-600">Bot</span>
      <select className="rounded-md border border-slate-300 bg-white px-2 py-1" value={botId ?? ""} onChange={(e) => setBotId(e.target.value)}>
        {bots.map((b) => (
          <option key={b.id} value={b.id}>
            {b.name}
          </option>
        ))}
      </select>
    </label>
  );
}
