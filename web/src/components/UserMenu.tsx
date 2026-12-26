import { Compass, History, LogOut, ShieldCheck } from "lucide-react";
import { useCurrentUser } from "@/components/AuthGate";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { href } from "@/router";
import { initials, ROLE_LABEL, useSignOut } from "@/workspace";

export function UserMenu() {
  const user = useCurrentUser();
  const signOut = useSignOut();
  if (!user) return null;
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <button
          type="button"
          aria-label={`Account: ${user.name}`}
          className="grid size-8 place-items-center rounded-full bg-gradient-to-br from-primary to-violet-500 text-[11px] font-semibold text-white shadow-sm ring-offset-background focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2"
        >
          {initials(user.name)}
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="min-w-64">
        <DropdownMenuLabel className="normal-case">
          <div className="text-sm font-medium text-foreground">{user.name}</div>
          <div className="font-mono text-xs font-normal text-muted-foreground">{user.username}</div>
        </DropdownMenuLabel>
        <div className="mx-2 mb-2 flex items-start gap-2 rounded-md bg-muted/60 px-2 py-1.5 text-xs text-muted-foreground">
          <ShieldCheck className="mt-0.5 size-3.5 shrink-0 text-primary" />
          <span>
            <span className="font-medium text-foreground">{ROLE_LABEL[user.role]}</span> · {user.role_description.split(": ")[1] ?? user.role_description}
          </span>
        </div>
        <DropdownMenuSeparator />
        <DropdownMenuItem onSelect={() => (window.location.hash = href.tour())}>
          <Compass /> Take a tour
        </DropdownMenuItem>
        <DropdownMenuItem onSelect={() => (window.location.hash = href.activity())}>
          <History /> Activity log
        </DropdownMenuItem>
        <DropdownMenuItem onSelect={() => signOut.mutate()}>
          <LogOut /> Sign out
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
