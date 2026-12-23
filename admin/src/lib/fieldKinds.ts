// Plain-language names for entity field types, shared by the Lists & forms and Bot actions pages.
import type { Entity, EntityField, FieldType } from "../api/types";

export const KINDS: { type: FieldType; label: string; hint: string }[] = [
  { type: "text", label: "Short text", hint: "Names, codes, titles" },
  { type: "long_text", label: "Paragraph", hint: "Notes, descriptions, complaints" },
  { type: "phone", label: "Mobile number", hint: "Checked and kept private" },
  { type: "email", label: "Email", hint: "Checked and kept private" },
  { type: "integer", label: "Whole number", hint: "Age, seats, daily limit" },
  { type: "number", label: "Amount", hint: "Fees, prices (decimals allowed)" },
  { type: "date", label: "Date", hint: "Visit date, date of birth" },
  { type: "time", label: "Time", hint: "Opening time, slot time" },
  { type: "datetime", label: "Date and time", hint: "An exact moment" },
  { type: "enum", label: "Choice list", hint: "Pick from options: status, gender, days" },
  { type: "boolean", label: "Yes / No", hint: "Active, paid, verified" },
  { type: "reference", label: "Link to another list", hint: "e.g. a doctor's department" },
  { type: "token", label: "Reference number", hint: "Filled in by a bot action, e.g. OPD-20261210-001" },
  { type: "file", label: "File", hint: "An attached document" },
];
export const kindLabel = (t: FieldType) => KINDS.find((k) => k.type === t)?.label ?? t;

export const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
export const INDIAN_MOBILE = "^[6-9]\\d{9}$";

export const toKey = (s: string) =>
  s.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "").replace(/^[^a-z]+/, "").slice(0, 40);

/** A question the bot can ask for a field, used when the admin leaves it empty. */
export function suggestAsk(label: string, type: FieldType, options?: string[] | null): string {
  const l = label.trim();
  if (!l) return "";
  const low = l.charAt(0).toLowerCase() + l.slice(1);
  switch (type) {
    case "phone": return "Your 10-digit mobile number?";
    case "email": return "Your email address?";
    case "date": return `Which ${low}?`;
    case "time": return `What time (${low})?`;
    case "enum": return options?.length ? `${l}? (${options.join(" / ")})` : `${l}?`;
    case "boolean": return `${l}? (yes / no)`;
    default: return `${l}?`;
  }
}

/** Plain-language summary of a field's rules. */
export function describeRules(f: EntityField, byId: Record<string, Entity>): string {
  const out: string[] = [];
  const v = f.validation ?? {};
  if (f.type === "enum" && f.options) out.push(f.options.join(", ") + (v.multiple ? " (several allowed)" : ""));
  if (f.type === "reference" && f.ref_entity_id) out.push(`links to ${byId[f.ref_entity_id]?.label.en ?? "another list"}`);
  if (f.type === "phone" && v.regex === INDIAN_MOBILE) out.push("Indian 10-digit mobile");
  else if (v.regex) out.push(`pattern ${v.regex}`);
  if (v.min !== undefined && v.max !== undefined) out.push(`${v.min} to ${v.max}`);
  else if (v.min !== undefined) out.push(`at least ${v.min}`);
  else if (v.max !== undefined) out.push(`at most ${v.max}`);
  if (v.max_length) out.push(`up to ${v.max_length} characters`);
  if (v.min_date || v.max_date) out.push(`${dateWords(v.min_date) ?? "any date"} to ${dateWords(v.max_date) ?? "any date"}`);
  return out.join(" · ");
}

export function dateWords(d?: string): string | undefined {
  if (!d) return undefined;
  if (d === "today") return "today";
  if (d === "today+1") return "tomorrow";
  const m = d.match(/^today\+(\d+)$/);
  if (m) return `${m[1]} days ahead`;
  return d;
}
