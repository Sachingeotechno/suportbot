// Template cards in plain words: what the bot does for customers, not entity or action keys.
// Shared by sign-up and New bot so a template looks the same everywhere.

export interface TemplateInfo {
  key: string;
  name: string;
  description: string;
  entities?: string[];
  actions?: string[];
}

const words = (k: string) => k.replace(/_/g, " ").trim();
const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);
function plural(s: string) {
  if (/(s|x|ch|sh)$/.test(s)) return `${s}es`;
  if (/[^aeiou]y$/.test(s)) return `${s.slice(0, -1)}ies`;
  return `${s}s`;
}

/** "check_appointment_status" → "Check appointment status". */
export const actionLabel = (a: string) => cap(words(a));
/** ["department", "fee_structure"] → "departments, fee structures". */
export const keepsLabel = (es: string[]) => es.map((e) => plural(words(e))).join(", ");

const TINTS = ["bg-emerald-100 text-emerald-800", "bg-sky-100 text-sky-800", "bg-amber-100 text-amber-800", "bg-rose-100 text-rose-800", "bg-violet-100 text-violet-800"];

function Mark({ name, i }: { name: string; i: number }) {
  return (
    <span className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-lg text-sm font-semibold ${i < 0 ? "bg-neutral-100 text-neutral-600" : TINTS[i % TINTS.length]}`}>
      {i < 0 ? "+" : name.trim().charAt(0).toUpperCase()}
    </span>
  );
}

export function TemplatePicker({
  templates,
  value,
  onChange,
  blankLast = true,
}: {
  templates: TemplateInfo[];
  value: string;
  onChange: (key: string) => void;
  blankLast?: boolean;
}) {
  const blank: TemplateInfo = { key: "", name: "Start from scratch", description: "An empty bot. You add the answers, forms and actions yourself." };
  const list = blankLast ? [...templates, blank] : [blank, ...templates];
  return (
    <div className="grid gap-3 sm:grid-cols-2" role="radiogroup" aria-label="Starting point">
      {list.map((t) => {
        const sel = value === t.key;
        const idx = t.key ? templates.indexOf(t) : -1;
        const acts = t.actions ?? [];
        return (
          <button
            type="button"
            role="radio"
            aria-checked={sel}
            key={t.key || "blank"}
            onClick={() => onChange(t.key)}
            className={`flex flex-col justify-start rounded-lg border p-4 text-left transition ${sel ? "border-[#0b3327] bg-[#e6f2ec] ring-1 ring-[#0b3327]" : "border-neutral-300 hover:border-neutral-500"}`}
          >
            <span className="mb-2 flex items-center gap-3">
              <Mark name={t.name} i={idx} />
              <span className="font-semibold leading-tight">{t.name}</span>
            </span>
            <span className="text-sm text-neutral-600">{t.description.replace(/\s*\([A-Z]{2,}-[^)]*\)/g, "")}</span>
            {acts.length > 0 && (
              <ul className="mt-3 space-y-0.5 text-sm text-neutral-700">
                {acts.slice(0, 4).map((a) => <li key={a}>✓ {actionLabel(a)}</li>)}
                {acts.length > 4 && <li className="text-neutral-500">+ {acts.length - 4} more</li>}
              </ul>
            )}
            {t.entities && t.entities.length > 0 && (
              <span className="mt-2 text-xs text-neutral-500">Comes with lists of {keepsLabel(t.entities)}</span>
            )}
          </button>
        );
      })}
    </div>
  );
}
