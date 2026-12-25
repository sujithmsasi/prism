// Pure helpers for the code lists page (D218). Core checks every list; these only edit the draft.
import type { CodeValue } from "@/api";

/** One row of the form: the codes of each source system as one text, with commas between them. */
export interface CodeRow { value: string; meaning: string; codes: Record<string, string> }

/** `R, RF` is two codes. A code with a comma or a quote in it stands in quotes: `"A,B"`. */
export function codesOf(text: string): string[] {
  const out: string[] = [];
  let code = "", quoted = false, open = false;
  const end = () => {
    const one = quoted ? code : code.trim();
    if (one) out.push(one);
    code = "";
    quoted = false;
  };
  for (let i = 0; i < text.length; i++) {
    const c = text[i]!;
    if (open) {
      if (c === '"' && text[i + 1] === '"') { code += '"'; i++; } else if (c === '"') open = false;
      else code += c;
    } else if (c === '"' && !code.trim() && !quoted) { code = ""; quoted = open = true; } else if (c === "," || c === "\n") end();
    else if (!quoted || c.trim()) code += c;
  }
  end();
  return out;
}

/** A quote that is opened and not closed takes all the codes after it. */
export const openQuote = (text: string): boolean => (text.match(/"/g)?.length ?? 0) % 2 === 1;

export const codesText = (codes: string[]): string => codes.map((c) => (/[",\n]/.test(c) || c !== c.trim() ? `"${c.replace(/"/g, '""')}"` : c)).join(", ");

export const rowsOf = (values: CodeValue[]): CodeRow[] =>
  values.map((v) => ({ value: v.value, meaning: v.meaning, codes: Object.fromEntries(Object.entries(v.codes ?? {}).map(([s, c]) => [s, codesText(c)])) }));

/** What the server gets: without blank rows, and without a source system that has no code in a row. */
export function valuesOf(rows: CodeRow[]): CodeValue[] {
  return rows
    .map((r) => ({ value: r.value.trim(), meaning: r.meaning.trim(),
      codes: Object.fromEntries(Object.entries(r.codes).map(([s, t]) => [s, codesOf(t)] as const).filter(([, c]) => c.length > 0)) }))
    .filter((v) => v.value || v.meaning || Object.keys(v.codes).length > 0);
}

export const systemsOf = (rows: CodeRow[]): string[] => [...new Set(rows.flatMap((r) => Object.keys(r.codes)))].sort();

export const listName = (text: string): string => text.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^[_0-9]+|_+$/g, "");
