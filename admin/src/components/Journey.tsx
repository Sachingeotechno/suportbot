import type { InputHTMLAttributes, ReactNode } from "react";
import { Link } from "react-router-dom";

// Full-screen flows, one page per step (like the Vapi and
// LiveKit Cloud onboarding): a step rail on the left, one question on the right.
export const JOURNEY = ["Account", "Organization", "Bot"] as const;
export type JourneyStep = (typeof JOURNEY)[number];

export function JourneyShell<S extends string = JourneyStep>({
  current,
  done,
  onJump,
  exit,
  steps = JOURNEY as unknown as readonly S[],
  wide,
  children,
}: {
  current: S;
  done: Partial<Record<S, boolean>>;
  onJump?: (s: S) => void;
  exit?: ReactNode;
  steps?: readonly S[];
  /** Wider column, for pages of cards (choosing a template). */
  wide?: boolean;
  children: ReactNode;
}) {
  const JOURNEY = steps;
  const idx = JOURNEY.indexOf(current);
  return (
    <div className="sb-login flex min-h-screen flex-col bg-white text-neutral-900">
      <header className="flex items-center justify-between border-b border-neutral-200 px-6 py-4 sm:px-8">
        <a href="/" className="text-xl font-bold tracking-tight">SupportBot</a>
        <div className="text-sm text-neutral-600">{exit}</div>
      </header>
      {/* Thin progress bar across the top, as on small screens the rail is hidden. */}
      <div className="h-1 bg-neutral-100">
        <div className="h-1 bg-[#0b3327] transition-all duration-500" style={{ width: `${((idx + 1) / JOURNEY.length) * 100}%` }} />
      </div>
      <div className="flex flex-1">
        <aside className="hidden w-64 shrink-0 border-r border-neutral-200 bg-neutral-50 px-6 py-8 md:block">
          <ol className="space-y-1">
            {JOURNEY.map((s, i) => {
              const isDone = !!done[s];
              const isCur = s === current;
              const canJump = !!onJump && s !== "Account" && (isDone || i <= idx);
              return (
                <li key={s}>
                  <button
                    type="button"
                    disabled={!canJump}
                    onClick={() => onJump?.(s)}
                    className={`flex w-full items-center gap-3 rounded-md px-2 py-2 text-left text-sm ${isCur ? "bg-white font-semibold shadow-sm ring-1 ring-neutral-200" : ""} ${canJump && !isCur ? "hover:bg-white" : ""}`}
                  >
                    <span
                      className={`flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-xs font-semibold ${
                        isDone ? "bg-[#0b3327] text-white" : isCur ? "bg-[#f7b32b] text-[#0e211a]" : "bg-white text-neutral-400 ring-1 ring-neutral-300"
                      }`}
                    >
                      {isDone && !isCur ? "✓" : i + 1}
                    </span>
                    <span className={isDone || isCur ? "text-neutral-900" : "text-neutral-400"}>{s}</span>
                  </button>
                </li>
              );
            })}
          </ol>
        </aside>
        <main className="flex min-w-0 flex-1 justify-center px-6 py-10 sm:px-10">
          <div key={current} className={`sb-step w-full ${wide ? "max-w-[820px]" : "max-w-[520px]"}`}>{children}</div>
        </main>
      </div>
    </div>
  );
}

export function StepHead<S extends string = JourneyStep>({ step, title, text, steps = JOURNEY as unknown as readonly S[] }: { step: S; title: string; text: ReactNode; steps?: readonly S[] }) {
  return (
    <div className="mb-7">
      <p className="mb-2 text-sm font-medium text-neutral-500">
        Step {steps.indexOf(step) + 1} of {steps.length}
      </p>
      <h1 className="text-3xl font-medium tracking-tight sm:text-4xl">{title}</h1>
      <p className="mt-2 text-neutral-600">{text}</p>
    </div>
  );
}

export function PrimaryBtn({ children, ...p }: React.ButtonHTMLAttributes<HTMLButtonElement>) {
  return (
    <button
      {...p}
      className="h-12 w-full rounded-md bg-[#0b3327] font-medium text-white transition-colors hover:bg-[#1d5a48] disabled:opacity-60"
    >
      {children}
    </button>
  );
}

/** Back / Skip row under the main button. */
export function StepFoot({ onBack, onSkip, skipLabel = "Skip for now" }: { onBack?: () => void; onSkip?: () => void; skipLabel?: string }) {
  return (
    <div className="mt-3 flex items-center justify-between text-sm">
      {onBack ? <button type="button" onClick={onBack} className="py-2 text-neutral-600 hover:text-black">← Back</button> : <span />}
      {onSkip && <button type="button" onClick={onSkip} className="py-2 text-neutral-600 hover:text-black">{skipLabel} →</button>}
    </div>
  );
}

export function Choice({ selected, onClick, title, text }: { selected: boolean; onClick: () => void; title: string; text?: string }) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={selected}
      className={`flex w-full flex-col justify-start rounded-md border px-3.5 py-3 text-left ${selected ? "border-[#0b3327] bg-[#e6f2ec]" : "border-neutral-300 hover:border-neutral-500"}`}
    >
      <span className="block font-medium">{title}</span>
      {text && <span className="block text-sm text-neutral-600">{text}</span>}
    </button>
  );
}

export function JInput({ className = "", ...p }: InputHTMLAttributes<HTMLInputElement>) {
  return (
    <input
      {...p}
      className={"h-12 w-full rounded-md border border-neutral-400 bg-white px-3.5 text-base outline-none focus:border-[#0b3327] focus:ring-2 focus:ring-[#f7b32b]/40 " + className}
    />
  );
}

export function ExitLink({ to = "/bots", children = "Exit to dashboard" }: { to?: string; children?: ReactNode }) {
  return <Link to={to} className="hover:text-black">{children}</Link>;
}
