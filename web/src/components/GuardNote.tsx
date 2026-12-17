// What the sensitive-data guard did for one AI answer (D153): column names only, never values.
import { ShieldCheck } from "lucide-react";
import type { GuardReport } from "@/api";

/** Which columns the AI saw only in masked form, or not at all (D153). Names only. */
export function GuardNote({ report }: { report?: GuardReport | null }) {
  if (!report || (report.masked.length === 0 && report.hidden.length === 0)) return null;
  return (
    <p className="mt-2 flex flex-wrap items-center gap-1 text-xs text-muted-foreground" aria-label="Sensitive data note">
      <ShieldCheck className="size-3.5" />
      {report.masked.length > 0 && <span>AI saw only the format of: {report.masked.join(", ")}.</span>}
      {report.hidden.length > 0 && <span>AI did not see the values of: {report.hidden.join(", ")}.</span>}
    </p>
  );
}
