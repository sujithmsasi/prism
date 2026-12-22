import { KeyRound } from "lucide-react";
import type { ColumnProfile, JsonChoices, JsonList, ListChoice, ProfiledTable } from "@/api";
import { useFold } from "@/components/Fold";
import { LongList } from "@/components/LongList";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { NativeSelect } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";

const PLACES: Record<string, string> = { "@index": "Place in the list", "@parent_index": "Place of the outer item" };

/** Where the items of a table are, in words. */
export function childNote(t: ProfiledTable): string {
  const inside = t.path.includes("[]") ? " This list is inside the items of another list." : "";
  return `One row for each item of ${t.path}. One list has up to ${t.most_items} of them.${inside}`;
}

const LIST_CHOICES: [ListChoice, string][] = [["table", "Its own table"], ["text", "One column, as text"], ["leave_out", "Leave out"]];

/** One choice for each list in the record. */
export function ListChoices({ lists, choices = {}, busy, onChange }: { lists: JsonList[]; choices?: JsonChoices["lists"]; busy: boolean; onChange: (next: JsonChoices["lists"]) => void }) {
  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle>What to do with each list</CardTitle>
          <CardDescription>
            Make a table when people need to filter, join or count the items. Else keep the list as JSON text in one column. A list left out stays only in the
            landed files.
          </CardDescription>
        </div>
        <div className="ml-auto flex flex-wrap gap-2">
          <Button size="sm" variant="outline" disabled={busy} onClick={() => onChange({ "*": "text" })}>Keep all as text</Button>
          <Button size="sm" variant="outline" disabled={busy || Object.keys(choices).length === 0} onClick={() => onChange(undefined)}>Use the suggestions</Button>
        </div>
      </CardHeader>
      <LongList items={lists} text={(l) => l.path} what="lists">
        {(rows) => (
          <Table>
            <TableHeader>
              <TableRow className="hover:bg-transparent">
                <TableHead>List</TableHead>
                <TableHead>What is in it</TableHead>
                <TableHead className="text-right">Most items</TableHead>
                <TableHead>Becomes</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map(({ item: l }) => (
                <TableRow key={l.path}>
                  <TableCell className="py-2 font-mono text-xs">{l.path}</TableCell>
                  <TableCell className="py-2">{l.objects ? "Items with fields" : "Values without field names"}</TableCell>
                  <TableCell className="py-2 text-right tabular-nums">{l.most_items.toLocaleString()}</TableCell>
                  <TableCell className="py-2">
                    <NativeSelect aria-label={`${l.path} becomes`} className="min-w-44" value={l.choice} disabled={busy} onChange={(e) => onChange({ ...choices, [l.path]: e.target.value as ListChoice })}>
                      {LIST_CHOICES.map(([value, label]) => (
                        <option key={value} value={value}>{label}{value === l.suggested ? " (suggested)" : ""}</option>
                      ))}
                    </NativeSelect>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </LongList>
    </Card>
  );
}

/** The columns PRISM found for one table, with their types and examples. */
export function ProfileTable({ title, what, note, columns, keys, closed = false }: { title: React.ReactNode; what: string; note: string; columns: ColumnProfile[]; keys: string[]; closed?: boolean }) {
  const { open, toggle } = useFold(what.replace("columns of ", ""), columns.length, closed);
  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle>{title}</CardTitle>
          <CardDescription>{note}</CardDescription>
        </div>
        {closed && <div className="ml-auto">{toggle}</div>}
      </CardHeader>
      {open && <LongList items={columns} text={(c) => `${c.name} ${c.header}`} what={what}>
        {(rows) => (
          <Table>
            <TableHeader>
              <TableRow className="hover:bg-transparent">
                <TableHead>Path in the record</TableHead>
                <TableHead>Column name</TableHead>
                <TableHead>Type</TableHead>
                <TableHead className="text-right">Blanks</TableHead>
                <TableHead>Examples</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map(({ item: c }) => (
                <TableRow key={c.header}>
                  <TableCell className="py-2 font-mono text-xs">{PLACES[c.header] ?? c.header}</TableCell>
                  <TableCell className="py-2 font-mono text-xs">
                    {c.name}{" "}
                    {keys.includes(c.header) && (
                      <Badge tone="good" className="ml-1">
                        <KeyRound /> Key
                      </Badge>
                    )}
                  </TableCell>
                  <TableCell className="py-2">
                    <Badge tone="outline" className="font-mono">{c.type}</Badge>
                  </TableCell>
                  <TableCell className="py-2 text-right tabular-nums">
                    {c.nulls === 0 ? <span className="text-muted-foreground">0</span> : `${c.nulls} (${Math.round(c.null_rate * 100)}%)`}
                  </TableCell>
                  <TableCell className="max-w-72 truncate py-2 font-mono text-xs text-muted-foreground">{c.examples.join(" · ")}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </LongList>}
    </Card>
  );
}
