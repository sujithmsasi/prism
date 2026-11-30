import type { ReactNode } from "react";
import type { Tone } from "../format";

export function Badge({ tone, children }: { tone: Tone; children: ReactNode }) {
  return <span className={`badge badge-${tone}`}>{children}</span>;
}

export function Chip({ label, value }: { label: string; value: ReactNode }) {
  return (
    <span className="chip">
      <span className="chip-label">{label}</span> {value}
    </span>
  );
}

export function ErrorBox({ error }: { error: string | null }) {
  if (!error) return null;
  return (
    <div className="notice notice-bad" role="alert">
      {error}
    </div>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="empty">{children}</div>;
}
