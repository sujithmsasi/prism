// A small Markdown renderer for assistant replies: paragraphs, lists, fenced code, `code`, **bold**, *italic*
// and links. Built on React elements (never innerHTML), so model text cannot inject markup. No new dependency.
import type { ReactNode } from "react";

const INLINE = /(`[^`]+`|\*\*[^*]+\*\*|\[[^\]]+\]\([^)\s]+\)|\*[^*\s][^*]*\*)/g;

function safeHref(url: string): string | null {
  return /^(#\/|https:\/\/)/.test(url) ? url : null;
}

export function inline(text: string, key = ""): ReactNode[] {
  return text.split(INLINE).map((part, i) => {
    const k = `${key}${i}`;
    if (!part) return null;
    if (part.startsWith("`") && part.endsWith("`") && part.length > 1) {
      return <code key={k} className="rounded bg-muted px-1 py-0.5 font-mono text-[12px]">{part.slice(1, -1)}</code>;
    }
    if (part.startsWith("**") && part.endsWith("**")) return <strong key={k}>{part.slice(2, -2)}</strong>;
    const link = /^\[([^\]]+)\]\(([^)\s]+)\)$/.exec(part);
    if (link) {
      const to = safeHref(link[2]);
      return to ? (
        <a key={k} href={to} target={to.startsWith("https") ? "_blank" : undefined} rel="noreferrer">{link[1]}</a>
      ) : (
        <span key={k}>{link[1]}</span>
      );
    }
    if (part.startsWith("*") && part.endsWith("*") && part.length > 2) return <em key={k}>{part.slice(1, -1)}</em>;
    return part;
  });
}

type Block =
  | { kind: "p"; text: string }
  | { kind: "ul" | "ol"; items: string[] }
  | { kind: "code"; lang: string; text: string }
  | { kind: "h"; text: string };

export function parseBlocks(src: string): Block[] {
  const lines = src.replace(/\r\n/g, "\n").split("\n");
  const blocks: Block[] = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    const fence = /^```(\w*)/.exec(line.trim());
    if (fence) {
      const body: string[] = [];
      i++;
      while (i < lines.length && !lines[i].trim().startsWith("```")) body.push(lines[i++]);
      i++;
      blocks.push({ kind: "code", lang: fence[1], text: body.join("\n") });
      continue;
    }
    if (!line.trim()) {
      i++;
      continue;
    }
    const heading = /^#{1,4}\s+(.*)/.exec(line);
    if (heading) {
      blocks.push({ kind: "h", text: heading[1] });
      i++;
      continue;
    }
    const listKind = /^\s*[-*]\s+/.test(line) ? "ul" : /^\s*\d+[.)]\s+/.test(line) ? "ol" : null;
    if (listKind) {
      const items: string[] = [];
      const re = listKind === "ul" ? /^\s*[-*]\s+/ : /^\s*\d+[.)]\s+/;
      while (i < lines.length && lines[i].trim()) {
        if (re.test(lines[i])) items.push(lines[i].replace(re, ""));
        else if (items.length) items[items.length - 1] += ` ${lines[i].trim()}`;
        i++;
      }
      blocks.push({ kind: listKind, items });
      continue;
    }
    const para: string[] = [];
    while (i < lines.length && lines[i].trim() && !/^```|^#{1,4}\s|^\s*([-*]|\d+[.)])\s+/.test(lines[i])) para.push(lines[i++]);
    blocks.push({ kind: "p", text: para.join(" ") });
  }
  return blocks;
}

export function Markdown({ text }: { text: string }) {
  return (
    <div className="assistant-md space-y-2 text-sm leading-relaxed [overflow-wrap:anywhere]">
      {parseBlocks(text).map((b, i) => {
        if (b.kind === "code") {
          return (
            <pre key={i} className="overflow-x-auto rounded-md border bg-muted/60 p-2.5 font-mono text-[12px] leading-snug">
              <code>{b.text}</code>
            </pre>
          );
        }
        if (b.kind === "h") return <p key={i} className="font-semibold">{inline(b.text, `${i}-`)}</p>;
        if (b.kind === "p") return <p key={i}>{inline(b.text, `${i}-`)}</p>;
        const List = b.kind;
        return (
          <List key={i} className={List === "ul" ? "list-disc space-y-1 pl-5" : "list-decimal space-y-1 pl-5"}>
            {b.items.map((item, j) => (
              <li key={j}>{inline(item, `${i}-${j}-`)}</li>
            ))}
          </List>
        );
      })}
    </div>
  );
}
