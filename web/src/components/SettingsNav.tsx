// The Settings sections: how PRISM reaches Claude (D40), where each domain's jobs are published (D86), the LUMEN releases
// that exist (D186), the app log's level (D89), where requests read Jira stories and Confluence pages (D134), and the sensitivity labels
// that decide what the AI sees (D154), the columns PRISM adds to every table (D182), and who may do each request
// step (D169).
import { Columns3, GitBranch, KeyRound, PackageSearch, ScrollText, ShieldCheck, Sparkles, Ticket } from "lucide-react";
import { cn } from "@/lib/utils";
import { href } from "@/router";

const SECTIONS = [
  { id: "llm", label: "LLM connection", icon: Sparkles },
  { id: "domain-repos", label: "Domain repositories", icon: GitBranch },
  { id: "lumen", label: "LUMEN releases", icon: PackageSearch },
  { id: "logging", label: "Logging", icon: ScrollText },
  { id: "jira-confluence", label: "Jira and Confluence", icon: Ticket },
  { id: "sensitive-data", label: "Sensitive data", icon: ShieldCheck },
  { id: "standards", label: "Standards", icon: Columns3 },
  { id: "access", label: "Access", icon: KeyRound },
];

export function SettingsNav({ section }: { section: string }) {
  const current = SECTIONS.some((s) => s.id === section) ? section : "llm";
  return (
    <nav aria-label="Settings sections" className={cn("mb-6 flex gap-1 border-b", current === "domain-repos" ? "max-w-6xl" : "max-w-5xl")}>
      {SECTIONS.map(({ id, label, icon: Icon }) => (
        <a
          key={id}
          href={href.settings(id)}
          aria-current={current === id ? "page" : undefined}
          className={cn(
            "-mb-px inline-flex items-center gap-1.5 border-b-2 px-3 py-2 text-sm hover:no-underline",
            current === id ? "border-primary font-medium text-foreground" : "border-transparent text-muted-foreground hover:text-foreground",
          )}
        >
          <Icon className="size-4" /> {label}
        </a>
      ))}
    </nav>
  );
}
