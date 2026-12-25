import { useState } from "react";
import { useAnalyticsDays, useAnalyticsSummary, useAnswerUnanswered, useDismissUnanswered, useTopQuestions, useUnanswered } from "../api/hooks";
import type { AnalyticsDay, UnansweredItem } from "../api/types";
import BotPicker from "../components/BotPicker";
import { Badge, Button, Card, ErrorBox, Field, Input, PageHeader, Table } from "../components/ui";
import { useAuth } from "../lib/auth";
import { useCurrentBot } from "../lib/currentBot";

const iso = (d: Date) => d.toISOString().slice(0, 10);
const pct = (v: number | null) => (v == null ? "—" : `${Math.round(v * 100)}%`);

function Stat({ label, value, hint }: { label: string; value: string | number; hint?: string }) {
  return (
    <div className="rounded-lg border border-slate-200 bg-white px-4 py-3 shadow-sm">
      <div className="text-xs text-slate-500">{label}</div>
      <div className="mt-1 text-2xl font-semibold tabular-nums text-slate-900">{value}</div>
      {hint && <div className="text-[11px] text-slate-400">{hint}</div>}
    </div>
  );
}

/** Bars for one series per day; the other series show in the tooltip. */
function DayBars({ days, series }: { days: AnalyticsDay[]; series: "bookings" | "conversations" }) {
  const [hover, setHover] = useState<number | null>(null);
  const max = Math.max(1, ...days.map((d) => d[series]));
  const W = 720, H = 180, pad = 24;
  const bw = (W - pad) / Math.max(1, days.length);
  const ticks = [0, Math.ceil(max / 2), max];
  const color = series === "bookings" ? "#f7b32b" : "#1d5a48";
  return (
    <div className="relative">
      <svg viewBox={`0 0 ${W} ${H + 22}`} className="w-full" role="img" aria-label={`${series} per day`}>
        {ticks.map((t) => {
          const y = H - (t / max) * (H - 10);
          return <g key={t}><line x1={pad} x2={W} y1={y} y2={y} stroke="#cfdad4" /><text x={pad - 6} y={y + 3} fontSize="10" textAnchor="end" fill="#8a9c93">{t}</text></g>;
        })}
        {days.map((d, i) => {
          const h = (d[series] / max) * (H - 10);
          const x = pad + i * bw;
          return (
            <g key={d.day} onMouseEnter={() => setHover(i)} onMouseLeave={() => setHover(null)}>
              <rect x={x} y={0} width={bw} height={H} fill="transparent" />
              <rect x={x + bw * 0.15} y={H - h} width={Math.max(1, bw * 0.7)} height={h} rx={2} fill={color} opacity={hover === null || hover === i ? 1 : 0.5} />
              {(days.length <= 14 || i % Math.ceil(days.length / 10) === 0) && (
                <text x={x + bw / 2} y={H + 14} fontSize="10" textAnchor="middle" fill="#66766e">{d.day.slice(5)}</text>
              )}
            </g>
          );
        })}
      </svg>
      {hover !== null && days[hover] && (
        <div className="pointer-events-none absolute right-0 top-0 rounded border border-slate-200 bg-white px-3 py-2 text-xs shadow">
          <b>{days[hover].day}</b><br />
          Bookings {days[hover].bookings} · Conversations {days[hover].conversations}<br />
          Handoffs {days[hover].handoffs} · Messages {days[hover].messages}
        </div>
      )}
    </div>
  );
}

function UnansweredRow({ botId, item }: { botId: string; item: UnansweredItem }) {
  const { can } = useAuth();
  const answer = useAnswerUnanswered(botId);
  const dismiss = useDismissUnanswered(botId);
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState(item.question);
  const [a, setA] = useState("");
  return (
    <tr className="align-top">
      <td className="px-3 py-2">
        <div className="text-sm text-slate-800">{item.question || <i className="text-slate-400">(no question)</i>}</div>
        <div className="mt-0.5 line-clamp-2 text-xs text-slate-500">Bot: {item.reply}</div>
        {open && (
          <div className="mt-2 space-y-2 rounded border border-slate-200 p-2">
            <Field label="Question"><Input value={q} onChange={(e) => setQ(e.target.value)} /></Field>
            <Field label="Answer the bot should give">
              <textarea className="w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm" rows={3} value={a} onChange={(e) => setA(e.target.value)} />
            </Field>
            <div className="flex gap-2">
              <Button disabled={!a.trim() || q.trim().length < 3 || answer.isPending} onClick={() => answer.mutate({ id: item.message_id, question: q.trim(), answer: a.trim() })}>Save as Q&amp;A</Button>
              <Button variant="ghost" onClick={() => setOpen(false)}>Cancel</Button>
            </div>
            <ErrorBox error={answer.error} />
          </div>
        )}
      </td>
      <td className="px-3 py-2"><Badge>{item.reason === "thumbs_down" ? "👎 thumbs down" : "no answer"}</Badge></td>
      <td className="whitespace-nowrap px-3 py-2 text-xs text-slate-500">{new Date(item.created_at).toLocaleString()}</td>
      <td className="whitespace-nowrap px-3 py-2 text-right">
        {can("editor") && !open && <>
          <Button variant="secondary" onClick={() => setOpen(true)}>Answer</Button>
          <Button variant="ghost" onClick={() => dismiss.mutate(item.message_id)} disabled={dismiss.isPending}>Dismiss</Button>
        </>}
      </td>
    </tr>
  );
}

export default function Analytics() {
  const current = useCurrentBot();
  const botId = current.botId;
  const [to, setTo] = useState(iso(new Date()));
  const [from, setFrom] = useState(iso(new Date(Date.now() - 29 * 86400_000)));
  const [series, setSeries] = useState<"bookings" | "conversations">("bookings");
  const [page, setPage] = useState(1);
  const sum = useAnalyticsSummary(botId, from, to);
  const days = useAnalyticsDays(botId, from, to);
  const top = useTopQuestions(botId, from, to);
  const un = useUnanswered(botId, page);
  const s = sum.data;
  const pages = un.data ? Math.max(1, Math.ceil(un.data.total / un.data.size)) : 1;

  return (
    <div className="space-y-4">
      <div className="flex items-start justify-between">
        <PageHeader title="Analytics" subtitle="Conversations, bookings and what the bot could not answer. Playground chats are not counted." />
        <BotPicker current={current} />
      </div>
      <div className="flex flex-wrap items-end gap-3 text-sm">
        <Field label="From"><Input type="date" value={from} max={to} onChange={(e) => setFrom(e.target.value)} /></Field>
        <Field label="To"><Input type="date" value={to} min={from} onChange={(e) => setTo(e.target.value)} /></Field>
        {s && <span className="pb-2 text-xs text-slate-500">Days in {s.timezone}</span>}
      </div>
      <ErrorBox error={sum.error} />
      {s && (
        <div className="grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-6">
          <Stat label="Conversations" value={s.conversations} />
          <Stat label="Bookings" value={s.bookings} hint="records created by the bot" />
          <Stat label="Resolved" value={pct(s.resolution_rate)} />
          <Stat label="Handoffs" value={s.handoffs} hint={`${pct(s.handoff_rate)} of conversations`} />
          <Stat label="Feedback" value={`👍 ${s.thumbs_up} · 👎 ${s.thumbs_down}`} />
          <Stat label="LLM cost" value={s.llm_cost_usd == null ? "—" : `$${s.llm_cost_usd.toFixed(2)}`} hint={`${(s.tokens_in + s.tokens_out).toLocaleString()} tokens${s.llm_model ? ` · ${s.llm_model}` : ""}`} />
        </div>
      )}
      <Card title={series === "bookings" ? "Bookings per day" : "Conversations per day"} actions={
        <div className="flex gap-1">
          <Button variant={series === "bookings" ? "primary" : "ghost"} onClick={() => setSeries("bookings")}>Bookings</Button>
          <Button variant={series === "conversations" ? "primary" : "ghost"} onClick={() => setSeries("conversations")}>Conversations</Button>
        </div>
      }>
        <ErrorBox error={days.error} />
        {days.data && <DayBars days={days.data.days} series={series} />}
      </Card>
      <div className="grid gap-4 lg:grid-cols-[1fr_2fr]">
        <Card title="Top questions">
          <ErrorBox error={top.error} />
          <ol className="space-y-1 text-sm">
            {top.data?.map((t) => (
              <li key={t.question} className="flex justify-between gap-3"><span className="truncate text-slate-700">{t.question}</span><span className="tabular-nums text-slate-500">{t.count}</span></li>
            ))}
          </ol>
          {top.data?.length === 0 && <p className="text-sm text-slate-500">No conversations in this period.</p>}
        </Card>
        <Card title={`Unanswered and 👎 (${un.data?.total ?? 0})`}>
          <p className="mb-2 text-xs text-slate-500">Turn a question into a Q&amp;A pair: it is indexed in a few seconds and the bot uses it from then on.</p>
          <ErrorBox error={un.error} />
          {botId && <Table head={["Question", "Why", "When", ""]}>{un.data?.items.map((i) => <UnansweredRow key={i.message_id} botId={botId} item={i} />)}</Table>}
          {un.data?.items.length === 0 && <p className="py-4 text-center text-sm text-slate-500">Nothing to review.</p>}
          {pages > 1 && (
            <div className="mt-3 flex items-center justify-end gap-2 text-xs">
              <Button variant="ghost" disabled={page <= 1} onClick={() => setPage(page - 1)}>‹ Prev</Button>
              <span>{page} / {pages}</span>
              <Button variant="ghost" disabled={page >= pages} onClick={() => setPage(page + 1)}>Next ›</Button>
            </div>
          )}
        </Card>
      </div>
    </div>
  );
}
