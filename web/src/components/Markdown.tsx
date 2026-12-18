// A small Markdown view for request files (D134): headings, lists, quotes, tables, `code` and **bold**.
// It builds React elements, never HTML strings, so file text cannot inject markup.
import { createContext, useContext, type ReactNode } from "react";
import { cn } from "@/lib/utils";

/** A page can show `names` its own way, such as a catalog name a reviewer can click to check (D160). Return null to
 * keep the plain code look. */
export const CodeRenderer = createContext<((text: string) => ReactNode | null) | null>(null);

function InlineCode({ text }: { text: string }) {
  const render = useContext(CodeRenderer);
  const custom = render?.(text);
  return custom ?? <code className="rounded bg-muted px-1 font-mono text-[0.85em]">{text}</code>;
}

export function inline(text: string): ReactNode[] {
  const out: ReactNode[] = [];
  const re = /(`[^`]+`|\*\*[^*]+\*\*)/g;
  let last = 0;
  let m: RegExpExecArray | null;
  while ((m = re.exec(text))) {
    if (m.index > last) out.push(text.slice(last, m.index));
    const token = m[0];
    out.push(
      token.startsWith("`") ? (
        <InlineCode key={m.index} text={token.slice(1, -1)} />
      ) : (
        <strong key={m.index}>{token.slice(2, -2)}</strong>
      ),
    );
    last = m.index + token.length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

const cells = (line: string) => line.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());

export function Markdown({ text, className }: { text: string; className?: string }) {
  const lines = text.replace(/\r\n/g, "\n").split("\n");
  const blocks: ReactNode[] = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim() || line.startsWith("<!--")) {
      i += 1;
      continue;
    }
    if (line.startsWith("```")) {
      const lang = line.slice(3).trim();
      const code: string[] = [];
      i += 1;
      while (i < lines.length && !lines[i].startsWith("```")) code.push(lines[i++]);
      i += 1;
      blocks.push(
        <pre key={i} className="max-h-96 overflow-auto rounded-md border bg-muted/40 p-3 font-mono text-xs leading-relaxed">
          {code.map((c, n) => (
            <div
              key={n}
              className={cn(
                lang === "diff" && c.startsWith("+") && !c.startsWith("+++") && "bg-success-soft text-success",
                lang === "diff" && c.startsWith("-") && !c.startsWith("---") && "bg-danger-soft text-danger",
              )}
            >
              {c || " "}
            </div>
          ))}
        </pre>,
      );
    } else if (line.startsWith("# ")) {
      blocks.push(<h2 key={i} className="text-lg font-semibold">{inline(line.slice(2))}</h2>);
      i += 1;
    } else if (line.startsWith("## ")) {
      blocks.push(<h3 key={i} className="pt-2 text-sm font-semibold uppercase tracking-wide text-muted-foreground">{inline(line.slice(3))}</h3>);
      i += 1;
    } else if (line.startsWith("|")) {
      const rows: string[][] = [];
      while (i < lines.length && lines[i].startsWith("|")) {
        if (!/^\|[\s|:-]+\|$/.test(lines[i].trim())) rows.push(cells(lines[i]));
        i += 1;
      }
      const [head, ...body] = rows;
      blocks.push(
        <div key={i} className="overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead>
              <tr className="border-b">{head?.map((c, n) => <th key={n} className="px-2 py-1 font-medium text-muted-foreground">{inline(c)}</th>)}</tr>
            </thead>
            <tbody>
              {body.map((r, n) => (
                <tr key={n} className="border-b last:border-0">
                  {r.map((c, k) => <td key={k} className="px-2 py-1 align-top break-words [overflow-wrap:anywhere]">{inline(c)}</td>)}
                </tr>
              ))}
            </tbody>
          </table>
        </div>,
      );
    } else if (line.startsWith("- ")) {
      const items: string[] = [];
      while (i < lines.length && lines[i].startsWith("- ")) items.push(lines[i++].slice(2));
      blocks.push(
        <ul key={i} className="list-disc space-y-0.5 pl-5">
          {items.map((t, n) => <li key={n}>{inline(t)}</li>)}
        </ul>,
      );
    } else if (line.startsWith(">")) {
      const quote: string[] = [];
      while (i < lines.length && lines[i].startsWith(">")) quote.push(lines[i++].replace(/^>\s?/, ""));
      blocks.push(<blockquote key={i} className="border-l-2 border-primary/40 pl-3 italic text-foreground/80">{inline(quote.join(" "))}</blockquote>);
    } else {
      const para: string[] = [lines[i++]];
      while (i < lines.length && lines[i].trim() && !/^(#|- |>|\||```)/.test(lines[i])) para.push(lines[i++]);
      blocks.push(<p key={i}>{inline(para.join(" "))}</p>);
    }
  }
  return <div className={cn("space-y-2 text-sm leading-relaxed", className)}>{blocks}</div>;
}
