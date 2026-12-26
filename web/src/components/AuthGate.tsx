import { createContext, useContext, type ReactNode } from "react";
import { Loader2 } from "lucide-react";
import { LoginPage } from "@/pages/LoginPage";
import { NotSignedIn, useMe, type User } from "@/workspace";

const UserContext = createContext<User | null>(null);

/** The signed-in user, or null when sign-in is turned off. */
export const useCurrentUser = () => useContext(UserContext);

/**
 * Shows the sign-in page until the API says a session exists (D47). When the API cannot be reached, the
 * app still renders so its own "cannot reach the API" message shows.
 */
export function AuthGate({ children }: { children: ReactNode }) {
  const me = useMe();
  if (me.isPending) {
    return (
      <div className="grid min-h-screen place-items-center bg-background text-muted-foreground">
        <Loader2 className="size-5 animate-spin" aria-label="Loading" />
      </div>
    );
  }
  if (me.error instanceof NotSignedIn) return <LoginPage />;
  return <UserContext.Provider value={me.data?.user ?? null}>{children}</UserContext.Provider>;
}
