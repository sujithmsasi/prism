import { useEffect, useState, type ReactNode } from "react";
import {
  BarChart3,
  BookA,
  BookOpenCheck,
  Boxes,
  Check,
  ChevronDown,
  ChevronRight,
  ClipboardList,
  ListChecks,
  Compass,
  Database,
  FileInput,
  FolderTree,
  Gauge,
  GitBranch,
  History,
  Laptop,
  Layers,
  LayoutGrid,
  Lightbulb,
  Maximize2,
  Menu,
  Minimize2,
  Moon,
  Network,
  Plus,
  Scale,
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
import type { ConnectionStatus, SidebarData, SidebarObject } from "@/api";
import { Tooltip } from "@/components/ui/tooltip";
import { CommandPalette } from "@/components/CommandPalette";
import { UserMenu } from "@/components/UserMenu";
import { HealthDot, SystemIcon } from "@/components/health";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { useDomains, useHealth, useLlmStatus, useSidebar } from "@/queries";
import { href, routeDomain, type Route } from "@/router";
import { useTheme, type Theme } from "@/theme";
import { usePersisted } from "@/lib/persist";
import { PrismLogo } from "@/components/Logo";
import { AssistantPanel } from "@/assistant/AssistantPanel";
import { routeContext } from "@/assistant/context";
import { Tour } from "@/tour/Tour";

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

/** Starts the guided tour (D200). On a phone it is in the account menu instead. */
function TourLink() {
  return (
    <a
      href={href.tour()}
      title="A 3-minute walk through PRISM"
      aria-label="Take a tour of PRISM"
      className="hidden h-8 items-center gap-1.5 rounded-md border bg-card px-2.5 text-sm font-medium text-foreground shadow-xs transition-colors hover:bg-accent hover:no-underline sm:inline-flex"
    >
      <Compass className="size-4 text-primary" />
      <span className="hidden xl:inline">Tour</span>
    </a>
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
  dense,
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
  /** Shorter rows for items under a parent: objects of a source system, model layers (D157). */
  dense?: boolean;
}) {
  const cls = cn(
    "group flex items-center gap-2.5 rounded-md px-2 text-sm transition-colors [&_svg]:size-4 [&_svg]:shrink-0",
    dense ? "py-1" : "py-1.5",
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
  knowledge: "Short notes on how the business and the source systems work, each approved by a person",
  overview: "This domain's source systems, objects and load health",
  system: (name: string, count: number) => `${name}: ${count} object${count === 1 ? "" : "s"}, their ingestion methods and last loads`,
  object: (name: string) => `Open ${name}: its spec, runs and tests`,
  seeAll: (system: string) => `Every object in ${system}, with filters`,
  newDomain: "Create a domain with its owners, source systems and repositories",
  addSource: "Add a file, database, CDC, Kafka, Salesforce or REST API object to the datalake",
  requests: "Build or change a model from a requirement: the agent drafts the intent and spec, people correct and accept",
  models: "Build base, master and mart tables from datalake objects, with the agent, steps or SQL",
  base: "Cleaned, conformed tables built from datalake objects",
  master: "One golden record per business entity, merged across sources",
  mart: "Tables ready for reports: facts (numbers) and dimensions (who, what, when)",
  importJob: "Turn an existing PySpark or SQL job into a draft multi-step model",
  runGroups: "Objects that load together in one job",
  workflows: "Order, waits and branches between jobs",
  dayCheck: "Whether each datalake table has the same numbers as its source",
  register: "Every table with its owner, how often it should be refreshed, and who uses it",
  query: "Read-only SQL over your local test tables",
  lineage: "Where every column comes from, and what uses it",
  glossary: "What each column means, how sensitive it is, and the Excel sheet for Collibra",
  codeLists: "One meaning for each code that a source system sends",
  settings: "LLM connection, repositories, logging, Jira and Confluence",
} as const;

/** An open source system shows this many objects; the rest are one click away on its page (D157). */
export const OBJECTS_SHOWN = 8;
const OPEN_SYSTEMS_KEY = "prism.nav.open-systems";

/** The objects an open system shows: all when few, else the first ones by name, always with the open object. */
export function visibleObjects(objects: SidebarObject[], current: string | null): SidebarObject[] {
  if (objects.length <= OBJECTS_SHOWN) return objects;
  const first = objects.slice(0, OBJECTS_SHOWN);
  if (!current || first.some((o) => o.name === current)) return first;
  const open = objects.find((o) => o.name === current);
  return open ? [...first.slice(0, OBJECTS_SHOWN - 1), open] : first;
}

/** Base, Master, Mart and Import under Models (D132), always shown under Models (D157). */
function ModelLayerItems({ domain, route, counts }: { domain: string; route: Route; counts?: { base: number; master: number; mart: number } }) {
  const layer = route.page === "models" ? route.layer : route.page === "model" ? route.layer : null;
  const count = (n?: number) => (n != null ? <span className="text-xs tabular-nums text-muted-foreground">{n}</span> : undefined);
  return (
    <div className="space-y-0.5" aria-label="Model layers">
      <NavItem dense depth={1} icon={<Database />} href={href.models(domain, "base")} active={route.page === "models" && layer === "base"} tip={NAV_TIPS.base} trailing={count(counts?.base)}>
        Base
      </NavItem>
      <NavItem dense depth={1} icon={<Star />} href={href.models(domain, "master")} active={route.page === "models" && layer === "master"} tip={NAV_TIPS.master} trailing={count(counts?.master)}>
        Master
      </NavItem>
      <NavItem dense depth={1} icon={<BarChart3 />} href={href.models(domain, "mart")} active={route.page === "models" && layer === "mart"} tip={NAV_TIPS.mart} trailing={count(counts?.mart)}>
        Mart
      </NavItem>
      <NavItem dense depth={1} icon={<FileInput />} href={href.modelImport(domain)} active={route.page === "model-import"} tip={NAV_TIPS.importJob}>
        Import existing job
      </NavItem>
    </div>
  );
}

/** One labelled group of the side menu (D157). */
function NavGroup({ label, className, children }: { label: string; className?: string; children: ReactNode }) {
  return (
    <div data-nav-group={label} className={className}>
      <div className="px-2 pb-1.5 text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">{label}</div>
      <div className="space-y-0.5">{children}</div>
    </div>
  );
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
        <DropdownMenuSeparator />
        <DropdownMenuItem title={NAV_TIPS.home} onSelect={() => (window.location.hash = href.home())}>
          <LayoutGrid />
          All domains
        </DropdownMenuItem>
        <DropdownMenuItem title={NAV_TIPS.newDomain} onSelect={() => (window.location.hash = href.newDomain())}>
          <Plus />
          New domain
        </DropdownMenuItem>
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

type SidebarSystem = SidebarData["systems"][number];

/** A source system in the menu: its page link, and a button that shows or hides its objects (D157). */
function SystemTree({
  domain,
  system,
  route,
  active,
  activeObject,
  open,
  onToggle,
}: {
  domain: string;
  system: SidebarSystem;
  route: Route;
  active: boolean;
  activeObject: string | null;
  open: boolean;
  onToggle: () => void;
}) {
  const objects = system.objects ?? [];
  const shown = visibleObjects(objects, active ? activeObject : null);
  const canOpen = objects.length > 0;
  return (
    <div>
      <div className="flex items-center gap-0.5">
        <button
          type="button"
          onClick={onToggle}
          disabled={!canOpen}
          aria-expanded={open}
          aria-label={`${open ? "Hide" : "Show"} objects in ${system.name}`}
          className="flex size-6 shrink-0 items-center justify-center rounded text-muted-foreground hover:bg-accent/60 hover:text-foreground disabled:opacity-40 [&_svg]:size-3.5"
        >
          {open ? <ChevronDown /> : <ChevronRight />}
        </button>
        <div className="min-w-0 flex-1">
          <NavItem
            href={href.system(domain, system.name)}
            icon={<SystemIcon methods={system.methods} />}
            active={active && route.page === "system"}
            tip={NAV_TIPS.system(system.name, system.object_count)}
            trailing={
              <span className="flex items-center gap-2">
                <span className="text-xs tabular-nums text-muted-foreground">{system.object_count}</span>
                <HealthDot health={system.health} />
              </span>
            }
          >
            <span className="font-mono text-[13px]">{system.name}</span>
          </NavItem>
        </div>
      </div>
      {open && canOpen && (
        <ul aria-label={`Objects in ${system.name}`} className="ml-3 space-y-0.5 border-l border-sidebar-border py-0.5 pl-2">
          {shown.map((o) => (
            <li key={o.name}>
              <NavItem
                dense
                href={href.object(domain, o.name)}
                icon={<span aria-hidden><HealthDot health={o.health} className="size-1.5" /></span>}
                active={active && activeObject === o.name}
                tip={NAV_TIPS.object(o.name)}
              >
                <span className="font-mono text-[12px]">{o.name}</span>
              </NavItem>
            </li>
          ))}
          {objects.length > shown.length && (
            <li>
              <NavItem dense href={href.system(domain, system.name)} icon={<span className="size-1.5" />} tip={NAV_TIPS.seeAll(system.name)}>
                <span className="text-primary">See all {objects.length} objects</span>
              </NavItem>
            </li>
          )}
        </ul>
      )}
    </div>
  );
}

/**
 * The side menu, grouped by the work people do (D157): the domain picker (with All domains and New domain), then
 * this domain's source data (each system opens to show its objects), build tables, run and check, and last the
 * pages that cover all domains.
 */
function Sidebar({ route, activeSystem, onNavigate }: { route: Route; activeSystem: string | null; onNavigate?: () => void }) {
  const domains = useDomains();
  const health = useHealth();
  const domain = routeDomain(route) ?? domains.data?.[0]?.domain ?? null;
  const side = useSidebar(domain);
  const [opened, setOpened] = usePersisted<string[]>(OPEN_SYSTEMS_KEY, []);
  // The open page's system opens by itself; a person who closes it keeps it closed on this page.
  const [closed, setClosed] = useState<string[]>([]);
  const activeObject = route.page === "object" || route.page === "edit" ? route.object : null;
  const keyOf = (name: string) => `${domain}/${name}`;
  const isOpen = (name: string) =>
    opened.includes(keyOf(name)) || (name === activeSystem && !closed.includes(keyOf(name)));
  const toggle = (name: string) => {
    const key = keyOf(name);
    const open = isOpen(name);
    setOpened((prev) => (open ? prev.filter((k) => k !== key) : [...prev.filter((k) => k !== key), key]));
    setClosed((prev) => (open ? [...prev.filter((k) => k !== key), key] : prev.filter((k) => k !== key)));
  };
  const count = (n?: number) => (n ? <span className="text-xs tabular-nums text-muted-foreground">{n}</span> : undefined);
  const forDomain = (to: (d: string) => string) => (domain ? to(domain) : undefined);
  return (
    <div className="flex h-full flex-col" onClick={(e) => (e.target as HTMLElement).closest("a") && onNavigate?.()}>
      <div className="flex h-14 items-center border-b border-sidebar-border px-3">
        <Brand />
      </div>
      <div className="border-b border-sidebar-border p-3">
        <DomainSwitcher current={domain} />
      </div>
      <nav className="flex flex-1 flex-col gap-4 overflow-y-auto px-3 py-3" aria-label="Catalog">
        {domain && (
          <div className="space-y-0.5">
            <NavItem href={href.domain(domain)} icon={<FolderTree />} active={route.page === "domain"} tip={NAV_TIPS.overview}>
              Overview
            </NavItem>
          </div>
        )}
        <NavGroup label="Source data">
          {domain &&
            (side.data?.systems ?? []).map((s) => (
              <SystemTree
                key={s.name}
                domain={domain}
                system={s}
                route={route}
                active={activeSystem === s.name && (route.page === "system" || !!activeObject)}
                activeObject={activeObject}
                open={isOpen(s.name)}
                onToggle={() => toggle(s.name)}
              />
            ))}
          <NavItem icon={<Upload />} href={forDomain(href.onboard)} active={route.page === "onboard"} disabled={!domain} tip={NAV_TIPS.addSource}>
            Add source data
          </NavItem>
        </NavGroup>
        <NavGroup label="Build tables">
          <NavItem
            icon={<ClipboardList />}
            href={forDomain(href.requests)}
            active={route.page === "requests" || route.page === "request"}
            disabled={!domain}
            tip={NAV_TIPS.requests}
            trailing={count(side.data?.requests_open)}
          >
            Requests
          </NavItem>
          <NavItem
            icon={<Layers />}
            href={forDomain((d) => href.models(d))}
            active={(route.page === "models" && !route.layer) || route.page === "model"}
            disabled={!domain}
            tip={NAV_TIPS.models}
            trailing={count(side.data?.models?.total)}
          >
            Models
          </NavItem>
          {domain && <ModelLayerItems domain={domain} route={route} counts={side.data?.models} />}
          <NavItem icon={<ListChecks />} href={forDomain((d) => href.codeLists(d))} active={route.page === "code-lists"} disabled={!domain} tip={NAV_TIPS.codeLists}>
            Code lists
          </NavItem>
        </NavGroup>
        <NavGroup label="Run and check">
          <NavItem
            icon={<Boxes />}
            href={forDomain(href.runGroups)}
            active={route.page === "run-groups" || route.page === "run-group" || route.page === "run-group-edit"}
            disabled={!domain}
            tip={NAV_TIPS.runGroups}
          >
            Run groups
          </NavItem>
          <NavItem
            icon={<Network />}
            href={forDomain(href.workflows)}
            active={route.page === "workflows" || route.page === "workflow"}
            disabled={!domain}
            tip={NAV_TIPS.workflows}
          >
            Workflows
          </NavItem>
          <NavItem icon={<Scale />} href={forDomain(href.dayCheck)} active={route.page === "day-check"} disabled={!domain} tip={NAV_TIPS.dayCheck}>
            End of day check
          </NavItem>
          <NavItem icon={<BookOpenCheck />} href={forDomain(href.register)} active={route.page === "register"} disabled={!domain} tip={NAV_TIPS.register}>
            Table register
          </NavItem>
          <NavItem icon={<SquareTerminal />} href={forDomain((d) => href.query(d))} active={route.page === "query"} disabled={!domain} tip={NAV_TIPS.query}>
            Query data
          </NavItem>
          <NavItem icon={<BookA />} href={forDomain((d) => href.glossary(d))} active={route.page === "glossary"} disabled={!domain} tip={NAV_TIPS.glossary}>
            Glossary
          </NavItem>
          <NavItem icon={<GitBranch />} href={forDomain((d) => href.lineage(d))} active={route.page === "lineage"} disabled={!domain} tip={NAV_TIPS.lineage}>
            Lineage
          </NavItem>
        </NavGroup>
        <NavGroup label="All domains" className="mt-auto border-t border-sidebar-border pt-4">
          <NavItem href={href.knowledge()} icon={<Lightbulb />} active={route.page === "knowledge"} tip={NAV_TIPS.knowledge}>
            Knowledge
          </NavItem>
          <NavItem href={href.activity()} icon={<History />} active={route.page === "activity"} tip={NAV_TIPS.activity}>
            Activity log
          </NavItem>
          <NavItem href={href.aiUse()} icon={<Gauge />} active={route.page === "ai-use"} tip={NAV_TIPS.aiUse}>
            AI use
          </NavItem>
          <NavItem href={href.logs()} icon={<ScrollText />} active={route.page === "logs"} tip={NAV_TIPS.logs}>
            App logs
          </NavItem>
          <NavItem href={href.settings("llm")} icon={<Settings />} active={route.page === "settings"} tip={NAV_TIPS.settings}>
            Settings
          </NavItem>
        </NavGroup>
      </nav>
      <div
        className="flex items-center gap-2 border-t border-sidebar-border px-5 py-2.5 text-xs text-muted-foreground"
        title={health.data ? `Local environment, engine ${health.data.engine}, synthetic data only` : undefined}
      >
        <span className={cn("size-2 shrink-0 rounded-full", health.data ? "bg-success" : health.isError ? "bg-danger" : "bg-muted-foreground")} />
        <span className="min-w-0 truncate">{health.data || health.isError ? "Local · Synthetic data" : "Connecting…"}</span>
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

  // The Ask PRISM panel would cover what the tour shows (D200).
  useEffect(() => {
    if (route.page === "tour") setAssistant(false);
  }, [route.page]);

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
      <Tour route={route} domain={domain} ready={!!domains.data} />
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
          <div data-tour="help" className="flex shrink-0 items-center gap-2">
            <TourLink />
            <AskButton open={assistant} onToggle={() => setAssistant((a) => !a)} />
          </div>
          {!assistant && <AiStatusPill className="hidden md:inline-flex" />}
          <ThemeMenu width={width} onWidth={setWidth} />
          <UserMenu />
        </header>
        <main className={mainClass(width)} data-width={width}>{children}</main>
      </div>
    </div>
  );
}
