import { useEffect, useState, type ReactNode } from "react";
import {
  BarChart3,
  Boxes,
  Check,
  ChevronDown,
  ChevronRight,
  ClipboardList,
  Clock,
  Database,
  FileInput,
  FolderTree,
  Gauge,
  GitBranch,
  History,
  Laptop,
  Layers,
  LayoutGrid,
  Maximize2,
  Menu,
  Minimize2,
  Moon,
  Network,
  Plus,
  ScrollText,
  Search,
  Settings,
  Sparkles,
  SquareTerminal,
  Star,
  Sun,
  Upload,
  X,
} from "lucide-react";
import type { ConnectionStatus } from "@/api";
import { Tooltip } from "@/components/ui/tooltip";
import { CommandPalette } from "@/components/CommandPalette";
import { UserMenu } from "@/components/UserMenu";
import { HealthDot, SystemIcon } from "@/components/health";
import { cn } from "@/lib/utils";
import { useRecent } from "@/lib/recent";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { useDomains, useHealth, useLlmStatus, useSidebar } from "@/queries";
import { href, routeDomain, type Route } from "@/router";
import { useTheme, type Theme } from "@/theme";
import { usePersisted } from "@/lib/persist";
import { PrismLogo } from "@/components/Logo";
import { AssistantPanel } from "@/assistant/AssistantPanel";
import { routeContext } from "@/assistant/context";

const ASSISTANT_OPEN_KEY = "prism.assistant.open";
export const PAGE_WIDTH_KEY = "prism.layout.width";
export type PageWidth = "full" | "centered";

/** Page content uses the whole window by default; "centered" keeps the older 1440px column (D126). */
export function mainClass(width: PageWidth): string {
  return cn("w-full px-4 py-6 sm:px-6 lg:px-8 2xl:px-10", width === "centered" && "mx-auto max-w-[1440px]");
}

function AskButton({ open, onToggle }: { open: boolean; onToggle: () => void }) {
  const mac = typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.platform);
  return (
    <button
      type="button"
      onClick={onToggle}
      aria-pressed={open}
      aria-label="Ask PRISM (Ctrl+I)"
      title="Ask PRISM"
      className={cn(
        "inline-flex h-8 items-center gap-1.5 rounded-md border px-2.5 text-sm font-medium shadow-xs transition-colors",
        open ? "border-primary/40 bg-primary/10 text-primary" : "bg-card hover:bg-accent",
      )}
    >
      <Sparkles className="size-4 text-primary" />
      <span className={cn("hidden", !open && "sm:inline")}>Ask PRISM</span>
      <kbd className={cn("hidden rounded border px-1 text-[10px] font-normal text-muted-foreground", !open && "lg:inline")}>{mac ? "⌘" : "Ctrl"} I</kbd>
    </button>
  );
}

export type Crumb = { label: ReactNode; href?: string };

function Brand() {
  return (
    <a href="#/" className="flex items-center gap-2.5 px-2 hover:no-underline">
      <PrismLogo className="size-8 rounded-lg shadow-sm" />
      <span className="leading-tight">
        <span className="block text-sm font-semibold tracking-wide">PRISM</span>
        <span className="block text-[11px] text-muted-foreground">Data platform</span>
      </span>
    </a>
  );
}

function NavItem({
  href: to,
  icon,
  active,
  children,
  depth = 0,
  disabled,
  pill,
  trailing,
  tip,
}: {
  href?: string;
  icon: ReactNode;
  active?: boolean;
  children: ReactNode;
  depth?: number;
  disabled?: boolean;
  pill?: string;
  trailing?: ReactNode;
  /** One sentence on what the page is for, shown on hover and keyboard focus (D132). */
  tip?: ReactNode;
}) {
  const cls = cn(
    "group flex items-center gap-2.5 rounded-md px-2 py-1.5 text-sm transition-colors [&_svg]:size-4 [&_svg]:shrink-0",
    depth > 0 && "pl-7",
    active
      ? "bg-accent font-medium text-foreground shadow-[inset_2px_0_0_var(--primary)]"
      : "text-muted-foreground hover:bg-accent/60 hover:text-foreground",
    disabled && "pointer-events-none opacity-55",
  );
  const inner = (
    <>
      <span className={cn(active ? "text-primary" : "")}>{icon}</span>
      <span className="min-w-0 flex-1 truncate">{children}</span>
      {pill && <span className="rounded border px-1.5 text-[10px] uppercase tracking-wide">{pill}</span>}
      {trailing}
    </>
  );
  const item =
    disabled || !to ? (
      <div className={cls} aria-disabled>{inner}</div>
    ) : (
      <a href={to} className={cn(cls, "hover:no-underline")} aria-current={active ? "page" : undefined}>
        {inner}
      </a>
    );
  return tip ? <Tooltip content={tip}>{item}</Tooltip> : item;
}

/** What each side-bar page is for (D132). One place, so the tooltips read as one voice. */
export const NAV_TIPS = {
  home: "Every domain you can see, with its owners and load health",
  activity: "Who signed in, changed, deleted or ran what, newest first",
  logs: "PRISM's own warnings and errors, for troubleshooting",
  aiUse: "Every AI call: tokens, cache, cost estimate and whether the answer was used",
  overview: "This domain's source systems, objects and load health",
  system: (name: string, count: number) => `${name}: ${count} object${count === 1 ? "" : "s"}, their ingestion methods and last loads`,
  recent: "An object you opened recently",
  newDomain: "Create a domain with its owners, source systems and repositories",
  onboard: "Add a file, database, CDC, Kafka or Salesforce object to the datalake",
  requests: "Build or change a model from a requirement: the agent drafts the intent and spec, people correct and accept",
  models: "Build base, master and mart tables from datalake objects, with the agent, steps or SQL",
  base: "Cleaned, conformed tables built from datalake objects",
  master: "One golden record per business entity, merged across sources",
  mart: "Tables ready for reports: facts (numbers) and dimensions (who, what, when)",
  importJob: "Turn an existing PySpark or SQL job into a draft multi-step model",
  runGroups: "Objects that load together in one job",
  workflows: "Order, waits and branches between jobs",
  query: "Read-only SQL over your local test tables",
  lineage: "Column lineage from specs and model SQL; not built yet",
  settings: "LLM connection, repositories, logging, Jira and Confluence",
} as const;

/** Base, Master, Mart and Import under Models (D132), shown while a Models page is open. */
function ModelLayerItems({ domain, route, counts }: { domain: string; route: Route; counts?: { base: number; master: number; mart: number } }) {
  const layer = route.page === "models" ? route.layer : route.page === "model" ? route.layer : null;
  const count = (n?: number) => (n != null ? <span className="text-xs tabular-nums text-muted-foreground">{n}</span> : undefined);
  return (
    <div className="space-y-0.5" aria-label="Model layers">
      <NavItem depth={1} icon={<Database />} href={href.models(domain, "base")} active={route.page === "models" && layer === "base"} tip={NAV_TIPS.base} trailing={count(counts?.base)}>
        Base
      </NavItem>
      <NavItem depth={1} icon={<Star />} href={href.models(domain, "master")} active={route.page === "models" && layer === "master"} tip={NAV_TIPS.master} trailing={count(counts?.master)}>
        Master
      </NavItem>
      <NavItem depth={1} icon={<BarChart3 />} href={href.models(domain, "mart")} active={route.page === "models" && layer === "mart"} tip={NAV_TIPS.mart} trailing={count(counts?.mart)}>
        Mart
      </NavItem>
      <NavItem depth={1} icon={<FileInput />} href={href.modelImport(domain)} active={route.page === "model-import"} tip={NAV_TIPS.importJob}>
        Import existing job
      </NavItem>
    </div>
  );
}

function SectionLabel({ children }: { children: ReactNode }) {
  return <div className="px-2 pb-1.5 text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">{children}</div>;
}

export function DomainSwitcher({ current }: { current: string | null }) {
  const domains = useDomains();
  const list = domains.data ?? [];
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <button
          type="button"
          className="flex w-full items-center gap-2.5 rounded-lg border border-sidebar-border bg-card px-2.5 py-2 text-left text-sm shadow-xs hover:bg-accent/60"
          aria-label="Switch domain"
        >
          <FolderTree className="size-4 text-primary" />
          <span className="min-w-0 flex-1">
            <span className="block text-[10px] font-medium uppercase tracking-wider text-muted-foreground">Domain</span>
            <span className="block truncate font-mono text-[13px] font-medium">{current ?? "Choose a domain"}</span>
          </span>
          <ChevronDown className="size-4 text-muted-foreground" />
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="min-w-56">
        <DropdownMenuLabel>Domains</DropdownMenuLabel>
        {list.map((d) => (
          <DropdownMenuItem key={d.domain} onSelect={() => (window.location.hash = href.domain(d.domain))}>
            {d.domain === current ? <Check /> : <span className="size-4" />}
            <span className="font-mono text-[13px]">{d.domain}</span>
            <span className="ml-auto text-xs text-muted-foreground">{d.object_count}</span>
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

export function aiPill(status: ConnectionStatus | undefined): { label: string; dot: string } {
  switch (status?.state) {
    case "connected":
      return { label: "AI: connected", dot: "bg-success" };
    case "failed":
      return { label: "AI: last test failed", dot: "bg-danger" };
    case "sso_expired":
      return { label: "AI: sign in to AWS", dot: "bg-warning" };
    case "untested":
      return { label: "AI: not tested", dot: "bg-warning" };
    case "not_set_up":
      return { label: "AI: not set up", dot: "bg-muted-foreground/50" };
    default:
      return { label: "AI: …", dot: "bg-muted-foreground/30" };
  }
}

export function AiStatusPill({ className }: { className?: string }) {
  const status = useLlmStatus();
  const pill = aiPill(status.data);
  return (
    <a
      href={href.settings("llm")}
      title={status.data?.message ?? undefined}
      className={cn(
        "inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs text-muted-foreground hover:bg-accent hover:text-foreground hover:no-underline",
        className,
      )}
    >
      <span className={cn("size-1.5 rounded-full", pill.dot)} aria-hidden />
      <Sparkles className="size-3" />
      {pill.label}
    </a>
  );
}

function Sidebar({ route, activeSystem, onNavigate }: { route: Route; activeSystem: string | null; onNavigate?: () => void }) {
  const domains = useDomains();
  const health = useHealth();
  const domain = routeDomain(route) ?? domains.data?.[0]?.domain ?? null;
  const side = useSidebar(domain);
  const recent = useRecent(domain);
  const activeObject = route.page === "object" || route.page === "edit" ? route.object : null;
  return (
    <div className="flex h-full flex-col" onClick={(e) => (e.target as HTMLElement).closest("a") && onNavigate?.()}>
      <div className="flex h-14 items-center border-b border-sidebar-border px-3">
        <Brand />
      </div>
      <div className="border-b border-sidebar-border p-3">
        <DomainSwitcher current={domain} />
      </div>
      <nav className="flex-1 space-y-6 overflow-y-auto px-3 py-4" aria-label="Catalog">
        <div className="space-y-0.5">
          <NavItem href={href.home()} icon={<LayoutGrid />} active={route.page === "home" || route.page === "new-domain"} tip={NAV_TIPS.home}>
            All domains
          </NavItem>
          <NavItem href={href.activity()} icon={<History />} active={route.page === "activity"} tip={NAV_TIPS.activity}>
            Activity log
          </NavItem>
          <NavItem href={href.logs()} icon={<ScrollText />} active={route.page === "logs"} tip={NAV_TIPS.logs}>
            App logs
          </NavItem>
          <NavItem href={href.aiUse()} icon={<Gauge />} active={route.page === "ai-use"} tip={NAV_TIPS.aiUse}>
            AI use
          </NavItem>
        </div>
        <div>
          <SectionLabel>Source systems</SectionLabel>
          <div className="space-y-0.5">
            {domain && (
              <NavItem href={href.domain(domain)} icon={<FolderTree />} active={route.page === "domain"} tip={NAV_TIPS.overview}>
                Overview
              </NavItem>
            )}
            {(side.data?.systems ?? []).map((s) => (
              <NavItem
                key={s.name}
                href={href.system(domain as string, s.name)}
                icon={<SystemIcon methods={s.methods} />}
                active={activeSystem === s.name && (route.page === "system" || !!activeObject)}
                tip={NAV_TIPS.system(s.name, s.object_count)}
                trailing={
                  <span className="flex items-center gap-2">
                    <span className="text-xs tabular-nums text-muted-foreground">{s.object_count}</span>
                    <HealthDot health={s.health} />
                  </span>
                }
              >
                <span className="font-mono text-[13px]">{s.name}</span>
              </NavItem>
            ))}
          </div>
        </div>
        {recent.length > 0 && (
          <div>
            <SectionLabel>Recent</SectionLabel>
            <div className="space-y-0.5">
              {recent.map((r) => (
                <NavItem
                  key={`${r.domain}/${r.object}`}
                  href={href.object(r.domain, r.object)}
                  icon={<Clock />}
                  active={activeObject === r.object}
                  tip={NAV_TIPS.recent}
                >
                  <span className="font-mono text-[13px]">{r.object}</span>
                </NavItem>
              ))}
            </div>
          </div>
        )}
        <div>
          <SectionLabel>Build</SectionLabel>
          <div className="space-y-0.5">
            <NavItem icon={<Plus />} href={href.newDomain()} active={route.page === "new-domain"} tip={NAV_TIPS.newDomain}>
              New domain
            </NavItem>
            <NavItem
              icon={<ClipboardList />}
              href={domain ? href.requests(domain) : undefined}
              active={route.page === "requests" || route.page === "request"}
              disabled={!domain}
              tip={NAV_TIPS.requests}
              trailing={side.data?.requests_open ? <span className="text-xs tabular-nums text-muted-foreground">{side.data.requests_open}</span> : undefined}
            >
              Requests
            </NavItem>
            <NavItem icon={<Upload />} href={domain ? href.onboard(domain) : undefined} active={route.page === "onboard"} disabled={!domain} tip={NAV_TIPS.onboard}>
              Onboard a source
            </NavItem>
            <NavItem
              icon={<Layers />}
              href={domain ? href.models(domain) : undefined}
              active={(route.page === "models" && !route.layer) || route.page === "model"}
              disabled={!domain}
              tip={NAV_TIPS.models}
              trailing={side.data?.models ? <span className="text-xs tabular-nums text-muted-foreground">{side.data.models.total}</span> : undefined}
            >
              Models
            </NavItem>
            {domain && (route.page === "models" || route.page === "model" || route.page === "model-import") && (
              <ModelLayerItems domain={domain} route={route} counts={side.data?.models} />
            )}
            <NavItem
              icon={<Boxes />}
              href={domain ? href.runGroups(domain) : undefined}
              active={route.page === "run-groups" || route.page === "run-group" || route.page === "run-group-edit"}
              disabled={!domain}
              tip={NAV_TIPS.runGroups}
            >
              Run groups
            </NavItem>
            <NavItem
              icon={<Network />}
              href={domain ? href.workflows(domain) : undefined}
              active={route.page === "workflows" || route.page === "workflow"}
              disabled={!domain}
              tip={NAV_TIPS.workflows}
            >
              Workflows
            </NavItem>
            <NavItem
              icon={<SquareTerminal />}
              href={domain ? href.query(domain) : undefined}
              active={route.page === "query"}
              disabled={!domain}
              tip={NAV_TIPS.query}
            >
              Query data
            </NavItem>
            <NavItem icon={<GitBranch />} disabled pill="Soon" tip={NAV_TIPS.lineage}>
              Lineage
            </NavItem>
          </div>
        </div>
      </nav>
      <div className="space-y-2 border-t border-sidebar-border p-3">
        <NavItem href={href.settings("llm")} icon={<Settings />} active={route.page === "settings"} tip={NAV_TIPS.settings}>
          Settings
        </NavItem>
        <div className="rounded-lg border border-sidebar-border bg-card p-3 text-xs">
          <div className="flex items-center gap-2 font-medium">
            <span className={cn("size-2 rounded-full", health.data ? "bg-success" : health.isError ? "bg-danger" : "bg-muted-foreground")} />
            Local environment
          </div>
          <div className="mt-1 flex items-center gap-1.5 text-muted-foreground">
            <Database className="size-3.5" /> {health.data?.engine ?? "connecting…"}
          </div>
          <div className="mt-1 text-muted-foreground">Synthetic data only</div>
        </div>
      </div>
    </div>
  );
}

function SearchButton({ onOpen, compact = false }: { onOpen: () => void; compact?: boolean }) {
  const mac = typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.platform);
  return (
    <button
      type="button"
      onClick={onOpen}
      className={cn(
        "hidden h-8 items-center gap-2 rounded-md border bg-card px-2.5 text-sm text-muted-foreground shadow-xs hover:bg-accent md:flex",
        compact ? "w-44" : "w-64",
      )}
      aria-label="Search (Ctrl+K)"
    >
      <Search className="size-4" />
      <span className="flex-1 truncate whitespace-nowrap text-left">{compact ? "Search…" : "Search catalog…"}</span>
      <kbd className="rounded border px-1.5 text-[10px]">{mac ? "⌘" : "Ctrl"} K</kbd>
    </button>
  );
}

function ThemeMenu({ width, onWidth }: { width: PageWidth; onWidth: (w: PageWidth) => void }) {
  const { theme, setTheme } = useTheme();
  const options: { value: Theme; label: string; icon: ReactNode }[] = [
    { value: "light", label: "Light", icon: <Sun /> },
    { value: "dark", label: "Dark", icon: <Moon /> },
    { value: "system", label: "System", icon: <Laptop /> },
  ];
  const widths: { value: PageWidth; label: string; icon: ReactNode }[] = [
    { value: "full", label: "Full width", icon: <Maximize2 /> },
    { value: "centered", label: "Centered", icon: <Minimize2 /> },
  ];
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="ghost" size="icon" aria-label="Theme and layout">
          <Sun className="dark:hidden" />
          <Moon className="hidden dark:block" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="min-w-36">
        <DropdownMenuLabel>Theme</DropdownMenuLabel>
        {options.map((o) => (
          <DropdownMenuItem key={o.value} onSelect={() => setTheme(o.value)} className={theme === o.value ? "font-medium" : ""}>
            {o.icon} {o.label}
          </DropdownMenuItem>
        ))}
        <DropdownMenuLabel>Page width</DropdownMenuLabel>
        {widths.map((o) => (
          <DropdownMenuItem key={o.value} onSelect={() => onWidth(o.value)} className={width === o.value ? "font-medium" : ""}>
            {o.icon} {o.label}
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

export function AppShell({
  route,
  crumbs,
  activeSystem = null,
  children,
}: {
  route: Route;
  crumbs: Crumb[];
  activeSystem?: string | null;
  children: ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const [palette, setPalette] = useState(false);
  const [assistant, setAssistant] = useState(() => {
    try {
      return localStorage.getItem(ASSISTANT_OPEN_KEY) === "1";
    } catch {
      return false;
    }
  });
  const [savedWidth, setWidth] = usePersisted<PageWidth>(PAGE_WIDTH_KEY, "full");
  const width: PageWidth = savedWidth === "centered" ? "centered" : "full";
  const domains = useDomains();
  const domain = routeDomain(route) ?? domains.data?.[0]?.domain ?? null;

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPalette((p) => !p);
      }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "i") {
        e.preventDefault();
        setAssistant((a) => !a);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  useEffect(() => {
    try {
      localStorage.setItem(ASSISTANT_OPEN_KEY, assistant ? "1" : "0");
    } catch {
      /* storage blocked */
    }
  }, [assistant]);

  return (
    <div className="min-h-screen bg-background">
      <aside className="sidebar-scope fixed inset-y-0 left-0 z-30 hidden w-64 border-r border-sidebar-border lg:block">
        <Sidebar route={route} activeSystem={activeSystem} />
      </aside>
      {open && (
        <div className="fixed inset-0 z-40 lg:hidden">
          <div className="absolute inset-0 bg-black/40" onClick={() => setOpen(false)} />
          <aside className="sidebar-scope absolute inset-y-0 left-0 w-64 border-r border-sidebar-border shadow-xl">
            <Button variant="ghost" size="icon" className="absolute right-2 top-3" onClick={() => setOpen(false)} aria-label="Close menu">
              <X />
            </Button>
            <Sidebar route={route} activeSystem={activeSystem} onNavigate={() => setOpen(false)} />
          </aside>
        </div>
      )}
      <CommandPalette open={palette} onClose={() => setPalette(false)} domain={domain} />
      <AssistantPanel open={assistant} onClose={() => setAssistant(false)} context={routeContext(route)} />
      <div className={cn("lg:pl-64 transition-[padding] duration-200", assistant && "xl:pr-[420px]")}>
        <header className="sticky top-0 z-20 flex h-14 items-center gap-3 border-b bg-header px-4 shadow-xs backdrop-blur sm:px-6">
          <Button variant="ghost" size="icon" className="lg:hidden" onClick={() => setOpen(true)} aria-label="Open menu">
            <Menu />
          </Button>
          <nav aria-label="Breadcrumb" className="flex min-w-0 flex-1 items-center gap-1.5 text-sm">
            {crumbs.map((c, i) => (
              <span key={i} className="flex min-w-0 items-center gap-1.5">
                {i > 0 && <ChevronRight className="size-3.5 shrink-0 text-muted-foreground" />}
                {c.href ? (
                  <a href={c.href} className="truncate text-muted-foreground hover:text-foreground hover:no-underline">
                    {c.label}
                  </a>
                ) : (
                  <span className="truncate font-medium" aria-current="page">{c.label}</span>
                )}
              </span>
            ))}
          </nav>
          <SearchButton onOpen={() => setPalette(true)} compact={assistant} />
          <Button variant="ghost" size="icon" className="md:hidden" onClick={() => setPalette(true)} aria-label="Search">
            <Search />
          </Button>
          <AskButton open={assistant} onToggle={() => setAssistant((a) => !a)} />
          {!assistant && <AiStatusPill className="hidden md:inline-flex" />}
          <ThemeMenu width={width} onWidth={setWidth} />
          <UserMenu />
        </header>
        <main className={mainClass(width)} data-width={width}>{children}</main>
      </div>
    </div>
  );
}
