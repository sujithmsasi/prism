// Settings > Sensitive data (D153): the sensitivity labels in use and what the AI may see for each. Read-only:
// the scheme lives in config.yaml (sensitive_data), so an organisation can put its own scheme there.
import { AlertTriangle, ShieldCheck } from "lucide-react";
import type { SensitiveAction } from "@/api";
import { Callout, ErrorState, Mono, PageHeader, PageSkeleton } from "@/components/page";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { useSensitiveScheme } from "@/queries";

const AI_GETS: Record<SensitiveAction, { text: string; tone: "good" | "warn" | "bad" }> = {
  keep: { text: "Sees the values", tone: "good" },
  mask: { text: "Sees the format only (AB-12 becomes XX-99)", tone: "warn" },
  hide: { text: "Does not see the values", tone: "bad" },
};

const CHECKS: Record<string, string> = {
  email: "Looks like an email",
  phone: "Looks like a phone number",
  card_number: "Looks like a card number (with a valid check digit)",
  iban: "Looks like an IBAN (with valid check digits)",
};

export function SensitiveDataSettingsPage() {
  const view = useSensitiveScheme();
  if (view.error) return <ErrorState error={view.error} />;
  if (!view.data) return <PageSkeleton />;
  const v = view.data;
  return (
    <div className="max-w-5xl space-y-6">
      <PageHeader
        eyebrow="Settings"
        title="Sensitive data"
        description="Before PRISM sends table values to the AI, it checks each column's sensitivity label. Values of sensitive columns are masked or left out. Emails, card numbers and IBANs are removed from every message, whatever the label."
      />
      {v.problem && (
        <Callout tone="bad" icon={<AlertTriangle />} title="The sensitive_data block in config.yaml has a mistake">
          {v.problem}. PRISM will not send table values to the AI until it is fixed. This page shows the default labels.
        </Callout>
      )}
      <Callout tone="info" icon={<ShieldCheck />} title={v.source === "config" ? "Labels from config.yaml" : "Default labels"}>
        These are stand-in labels until your organisation's own scheme is added. To change them, edit <Mono className="text-xs">sensitive_data</Mono> in
        config.yaml and restart PRISM.
      </Callout>
      <Card>
        <CardHeader>
          <div>
            <CardTitle>Labels</CardTitle>
            <CardDescription>
              Lowest first. A column gets its label from its spec first, then from its name, then from its values. A column nothing flags is{" "}
              <Mono className="text-xs">{v.unlabelled}</Mono>.
            </CardDescription>
          </div>
        </CardHeader>
        <CardContent>
          <table className="w-full text-sm" aria-label="Sensitivity labels">
            <thead>
              <tr className="border-b text-left text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
                <th className="py-2 pr-3">Label</th>
                <th className="py-2 pr-3">What the AI gets</th>
                <th className="py-2">Name parts that give this label</th>
              </tr>
            </thead>
            <tbody>
              {v.labels.map((l) => (
                <tr key={l.label} className="border-b last:border-0 align-top">
                  <td className="py-2 pr-3">
                    <Mono className="text-xs">{l.label}</Mono>
                  </td>
                  <td className="py-2 pr-3">
                    <Badge tone={AI_GETS[l.ai].tone}>{AI_GETS[l.ai].text}</Badge>
                  </td>
                  <td className="py-2 text-xs text-muted-foreground">{(v.names[l.label] ?? []).join(", ") || "None"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </CardContent>
      </Card>
      <Card>
        <CardHeader>
          <div>
            <CardTitle>Value checks</CardTitle>
            <CardDescription>When at least half of a column's filled sample values pass a check, the column gets that label.</CardDescription>
          </div>
        </CardHeader>
        <CardContent>
          <ul className="space-y-1 text-sm" aria-label="Value checks">
            {Object.entries(v.values).map(([check, label]) => (
              <li key={check}>
                {CHECKS[check] ?? check}: <Mono className="text-xs">{label}</Mono>
              </li>
            ))}
            {Object.keys(v.values).length === 0 && <li className="text-muted-foreground">No value checks are on.</li>}
          </ul>
        </CardContent>
      </Card>
    </div>
  );
}
