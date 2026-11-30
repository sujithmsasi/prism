import { useState, type ReactNode } from "react";
import {
  ChevronRight,
  Database,
  FolderTree,
  GitBranch,
  Laptop,
  Menu,
  Moon,
  Sun,
  Table2,
  Upload,
  X,
} from "lucide-react";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { useDomains, useHealth } from "@/queries";
import { href, type Route } from "@/router";
import { useTheme, type Theme } from "@/theme";

export type Crumb = { label: ReactNode; href?: string };

function Brand() {
  return (
    <a href="#/" className="flex items-center gap-2.5 px-2 hover:no-underline">
      <span className="grid size-8 place-items-center rounded-lg bg-gradient-to-br from-primary to-violet-500 text-white shadow-sm">
        <svg viewBox="0 0 24 24" className="size-4" fill="none" stroke="currentColor" strokeWidth="2.2" aria-hidden>
          <path d="M12 3 3 19h18L12 3Z" strokeLinejoin="round" />
          <path d="M12 3v16" strokeLinecap="round" opacity=".6" />
        </svg>
      </span>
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
}: {
  href?: string;
  icon: ReactNode;
  active?: boolean;
  children: ReactNode;
  depth?: number;
  disabled?: boolean;
  pill?: string;
}) {
  const cls = cn(
    "group flex items-center gap-2.5 rounded-md px-2 py-1.5 text-sm transition-colors [&_svg]:size-4 [&_svg]:shrink-0",
    depth > 0 && "pl-7",
    active ? "bg-accent font-medium text-foreground" : "text-muted-foreground hover:bg-accent/60 hover:text-foreground",
    disabled && "pointer-events-none opacity-55",
  );
  const inner = (
    <>
      <span className={cn(active ? "text-primary" : "")}>{icon}</span>
      <span className="min-w-0 flex-1 truncate">{children}</span>
      {pill && <span className="rounded border px-1.5 text-[10px] uppercase tracking-wide">{pill}</span>}
    </>
  );
  if (disabled || !to) return <div className={cls} aria-disabled>{inner}</div>;
  return (
    <a href={to} className={cn(cls, "hover:no-underline")} aria-current={active ? "page" : undefined}>
      {inner}
    </a>
  );
}

function Sidebar({ route, onNavigate }: { route: Route; onNavigate?: () => void }) {
  const domains = useDomains();
  const health = useHealth();
  const activeDomain = route.page === "home" ? null : route.domain;
  const activeObject = route.page === "object" || route.page === "edit" ? route.object : null;
  return (
    <div className="flex h-full flex-col" onClick={(e) => (e.target as HTMLElement).closest("a") && onNavigate?.()}>
      <div className="flex h-14 items-center border-b border-sidebar-border px-3">
        <Brand />
      </div>
      <nav className="flex-1 space-y-6 overflow-y-auto px-3 py-4">
        <div>
          <div className="px-2 pb-1.5 text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">Catalog</div>
          <div className="space-y-0.5">
            {(domains.data ?? []).map((d) => (
              <div key={d.domain} className="space-y-0.5">
                <NavItem
                  href={href.domain(d.domain)}
                  icon={<FolderTree />}
                  active={activeDomain === d.domain && !activeObject}
                >
                  {d.domain}
                </NavItem>
                {d.objects.map((o) => (
                  <NavItem
                    key={o}
                    depth={1}
                    href={href.object(d.domain, o)}
                    icon={<Table2 />}
                    active={activeDomain === d.domain && activeObject === o}
                  >
                    {o}
                  </NavItem>
                ))}
              </div>
            ))}
          </div>
        </div>
        <div>
          <div className="px-2 pb-1.5 text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">Build</div>
          <div className="space-y-0.5">
            <NavItem
              icon={<Upload />}
              href={href.onboard(activeDomain ?? domains.data?.[0]?.domain ?? "")}
              active={route.page === "onboard"}
              disabled={!domains.data?.length}
            >
              Onboard a source
            </NavItem>
            <NavItem icon={<GitBranch />} disabled pill="Soon">
              Lineage
            </NavItem>
          </div>
        </div>
      </nav>
      <div className="border-t border-sidebar-border p-3">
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

function ThemeMenu() {
  const { theme, setTheme } = useTheme();
  const options: { value: Theme; label: string; icon: ReactNode }[] = [
    { value: "light", label: "Light", icon: <Sun /> },
    { value: "dark", label: "Dark", icon: <Moon /> },
    { value: "system", label: "System", icon: <Laptop /> },
  ];
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="ghost" size="icon" aria-label="Theme">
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
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

export function AppShell({ route, crumbs, children }: { route: Route; crumbs: Crumb[]; children: ReactNode }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="min-h-screen bg-background">
      <aside className="fixed inset-y-0 left-0 z-30 hidden w-64 border-r border-sidebar-border bg-sidebar lg:block">
        <Sidebar route={route} />
      </aside>
      {open && (
        <div className="fixed inset-0 z-40 lg:hidden">
          <div className="absolute inset-0 bg-black/40" onClick={() => setOpen(false)} />
          <aside className="absolute inset-y-0 left-0 w-64 border-r border-sidebar-border bg-sidebar shadow-xl">
            <Button variant="ghost" size="icon" className="absolute right-2 top-3" onClick={() => setOpen(false)} aria-label="Close menu">
              <X />
            </Button>
            <Sidebar route={route} onNavigate={() => setOpen(false)} />
          </aside>
        </div>
      )}
      <div className="lg:pl-64">
        <header className="sticky top-0 z-20 flex h-14 items-center gap-3 border-b bg-background/85 px-4 backdrop-blur sm:px-6">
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
                  <span className="truncate font-medium">{c.label}</span>
                )}
              </span>
            ))}
          </nav>
          <span className="hidden rounded-full border px-2.5 py-0.5 text-xs text-muted-foreground sm:inline">Prototype</span>
          <ThemeMenu />
        </header>
        <main className="mx-auto max-w-[1440px] px-4 py-6 sm:px-6 lg:px-8">{children}</main>
      </div>
    </div>
  );
}
