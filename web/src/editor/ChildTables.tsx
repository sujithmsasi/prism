import { useState } from "react";
import { Columns3, ListTree, Plus, Trash2 } from "lucide-react";
import { api, type ChildTable, type Column, type FieldError, type ObjectSpec, type SpecSource } from "@/api";
import { MANY_TABLES, useFold } from "@/components/Fold";
import { LongList } from "@/components/LongList";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox, Input, NativeSelect } from "@/components/ui/input";
import { DatalakeCheckbox, FoundToDatalake, stagingOnlyNote } from "./Datalake";
import { TYPES, blankToNull, errorsAt } from "./model";

const mono = "font-mono text-xs";

/** Which value a column takes when its path holds a list (D178). */
export function PickSelect({ column, label, winners, onChange }: { column: Column; label: string; winners: boolean; onChange: (v: Column["pick"]) => void }) {
  return (
    <NativeSelect aria-label={label} className="min-w-36 text-xs" value={column.pick ?? ""} onChange={(e) => onChange((e.target.value || null) as Column["pick"])}>
      <option value="">{winners ? "Winning value" : "Value as it is"}</option>
      <option value="first">First value</option>
      <option value="all">All values, as text</option>
      <option value="count">How many values</option>
      {(winners || column.pick === "json") && <option value="json">The whole list, as text</option>}
    </NativeSelect>
  );
}

/** Settings of a JSON file: where the records are, how a winner is marked, which records to load or delete. */
export function JsonSourceFields({
  source,
  columns,
  errors,
  onChange,
}: {
  source: SpecSource;
  columns: Column[];
  errors: FieldError[];
  onChange: (patch: Partial<SpecSource>) => void;
}) {
  const at = (f: string) => errorsAt(errors, ["source", "file_json", f]);
  const match = (f: "keep" | "deleted_when", what: string) => {
    const m = source[f];
    const equals = Array.isArray(m?.equals) ? m.equals.join(", ") : (m?.equals ?? "");
    const set = (path: string, text: string) => {
      const values = text.split(",").map((v) => v.trim());
      onChange({ [f]: path.trim() || text.trim() ? { path, equals: values.length > 1 ? values : text } : null });
    };
    return (
      <JsonField label={what} errors={at(f)} className="md:col-span-3">
        <div className="flex items-center gap-2">
          <Input aria-label={`${what}: path`} className={mono} placeholder="none, for example $.status" value={m?.path ?? ""} onChange={(e) => set(e.target.value, equals)} />
          <span className="text-xs text-muted-foreground">is</span>
          <Input aria-label={`${what}: value`} className={mono} placeholder="deleted" value={equals} onChange={(e) => set(m?.path ?? "", e.target.value)} />
        </div>
      </JsonField>
    );
  };
  return (
    <>
      <JsonField label="Where the records are" errors={at("records_path")}>
        <Input aria-label="Where the records are" className={mono} placeholder="$" value={source.records_path ?? "$"} onChange={(e) => onChange({ records_path: e.target.value })} />
        <span className="text-xs text-muted-foreground">$ is the file itself. Use $.entities when the list is inside one object.</span>
      </JsonField>
      <JsonField label="Mark of the winning value" errors={at("values")}>
        <Input
          aria-label="Mark of the winning value"
          className={mono}
          placeholder="none, for example ov"
          value={source.values?.winner_flag ?? ""}
          onChange={(e) => onChange({ values: e.target.value ? { winner_flag: e.target.value, value_field: source.values?.value_field ?? "value" } : null })}
        />
        <span className="text-xs text-muted-foreground">For files where each attribute is a list and one value wins. If no value has the mark, the column is blank.</span>
      </JsonField>
      {source.values && (
        <JsonField label="Field that holds the value" errors={[]}>
          <Input
            aria-label="Field that holds the value"
            className={mono}
            value={source.values.value_field}
            onChange={(e) => onChange({ values: { winner_flag: source.values!.winner_flag, value_field: e.target.value } })}
          />
        </JsonField>
      )}
      <JsonField label="Last changed column" errors={at("updated_column")}>
        <NativeSelect aria-label="Last changed column" value={source.updated_column ?? ""} onChange={(e) => onChange({ updated_column: e.target.value || null })}>
          <option value="">None</option>
          {columns.map((c) => (
            <option key={c.name} value={c.name}>{c.name}</option>
          ))}
        </NativeSelect>
        <span className="text-xs text-muted-foreground">A new time alone does not make a new version of the row.</span>
      </JsonField>
      {match("keep", "Load only records where")}
      {match("deleted_when", "A record is deleted when")}
    </>
  );
}

function JsonField({ label, errors, className, children }: { label: string; errors: FieldError[]; className?: string; children: React.ReactNode }) {
  return (
    <div className={`flex flex-col gap-1.5 ${className ?? ""}`}>
      <span className="text-xs font-medium text-muted-foreground">{label}</span>
      {children}
      {errors.map((e) => (
        <span key={e.msg} className="text-xs text-danger">{e.msg}</span>
      ))}
    </div>
  );
}

/** The columns of one table. With many tables, each opens with its own button. */
function Fold({ name, columns, closed, problem, children }: { name: string; columns: number; closed: boolean; problem: boolean; children: React.ReactNode }) {
  const { open, toggle } = useFold(name, columns, closed, problem);
  return (
    <>
      {closed && <div className="px-2 py-1">{toggle}</div>}
      {open && children}
    </>
  );
}

const newColumn = (n: number): Column => ({
  name: `new_column_${n}`, source: `$.new_column_${n}`, type: "string", required: false, pattern: null, time_zone_from: null, description: null,
});

/** The list around a list, and the path inside its items: $.lines[].taxes is $.lines and $.taxes. */
export function splitItemPath(path: string): [string, string] {
  const marks = [...path.matchAll(/\['(?:[^'\\]|\\.)+'\]|(\[\])/g)].filter((m) => m[1]);
  const last = marks[marks.length - 1];
  return last ? [path.slice(0, last.index), `$${path.slice(last.index! + 2)}`] : ["", path];
}

/** The spec with one table less: its list is then a column, with the JSON text, in the table around it. */
export function asColumn(spec: ObjectSpec, table: ChildTable): ObjectSpec {
  const [outer, source] = splitItemPath(table.path);
  const under = (path: string) => path === table.path || path.startsWith(`${table.path}[]`);
  const tables = (spec.child_tables ?? []).filter((t) => !under(t.path));
  const add = (columns: Column[], short: string): Column[] => {
    let name = short;
    while (columns.some((c) => c.name === name)) name += "_list";
    return [...columns, { ...newColumn(1), name, source, ...(spec.source.values ? { pick: "json" as const } : {}) }];
  };
  if (!outer) return { ...spec, columns: add(spec.columns, table.name), child_tables: tables };
  return { ...spec, child_tables: tables.map((t) => (t.path === outer ? { ...t, columns: add(t.columns, table.name.replace(`${t.name}_`, "")) } : t)) };
}

/** The spec with a table for a list. A column that held the text of the same list goes. */
export function asTable(spec: ObjectSpec, table: ChildTable): ObjectSpec {
  const [outer, source] = splitItemPath(table.path);
  const rest = <T extends { columns: Column[]; key: string[] }>(t: T): T => {
    const columns = t.columns.filter((c) => c.source !== source || t.key.includes(c.name));
    return columns.length ? { ...t, columns } : t;
  };
  const tables = (spec.child_tables ?? []).map((t) => (t.path === outer ? rest(t) : t));
  let name = table.name;
  while (tables.some((t) => t.name === name)) name += "_2";
  return { ...(outer ? spec : rest(spec)), child_tables: [...tables, { ...table, name }] };
}

/** Lists in the object's data that have no table yet, each one click away from one. */
function OtherLists({ draftId, draft, onChange }: { draftId: string; draft: ObjectSpec; onChange: (spec: ObjectSpec) => void }) {
  const [found, setFound] = useState<Awaited<ReturnType<typeof api.jsonLists>> | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const find = async () => {
    setBusy(true);
    setError(null);
    try {
      const keep = draft.source.keep?.equals;
      setFound(await api.jsonLists(draftId, { records_path: draft.source.records_path, kind: Array.isArray(keep) ? keep[0] : keep }));
    } catch (e) {
      setError(e instanceof Error ? e.message.replace(/^\d+: /, "") : String(e));
    } finally {
      setBusy(false);
    }
  };
  const open = found?.lists.filter((l) => !(draft.child_tables ?? []).some((t) => t.path === l.path)) ?? [];
  return (
    <div className="space-y-3 border-t pt-4">
      <div className="flex flex-wrap items-center gap-3">
        <Button variant="outline" size="sm" disabled={busy} onClick={find}>
          <ListTree /> {busy ? "Reading the file…" : "Find lists without a table"}
        </Button>
        <span className="text-xs text-muted-foreground">Looks in the newest landed file, or in the sample.</span>
      </div>
      {error && <p className="text-xs text-danger">{error}</p>}
      {found && open.length === 0 && <p className="text-sm text-muted-foreground">Every list in {found.file} has a table.</p>}
      {open.length > 0 && (
        <ul className="divide-y rounded-lg border">
          {open.map((l) => (
            <li key={l.path} className="flex flex-wrap items-center gap-3 px-3 py-2 text-sm">
              <span className="font-mono text-xs">{l.path}</span>
              <span className="text-xs text-muted-foreground">up to {l.most_items.toLocaleString()} items, {l.table.columns.length} columns</span>
              <Button variant="outline" size="sm" className="ml-auto" aria-label={`Make a table of ${l.path}`} onClick={() => onChange(asTable(draft, l.table))}>
                <Plus /> Make a table
              </Button>
            </li>
          ))}
        </ul>
      )}
      {open.length > 0 && (
        <p className="text-xs text-muted-foreground">
          A new table fills from the next load. A record that is not in that file gets its rows when it comes again.
        </p>
      )}
    </div>
  );
}

/** The lists inside a JSON record that become their own tables (D178). */
export function ChildTablesCard({
  draft,
  draftId,
  errors,
  onChange,
  sensitivity,
}: {
  draftId?: string;
  draft: ObjectSpec;
  errors: FieldError[];
  onChange: (spec: ObjectSpec) => void;
  sensitivity: (label: string, value: string | null, onChange: (v: string | null) => void) => React.ReactNode;
}) {
  const tables = draft.child_tables ?? [];
  const setTables = (next: ChildTable[]) => onChange({ ...draft, child_tables: next });
  const update = (i: number, patch: Partial<ChildTable>) => setTables(tables.map((t, j) => (j === i ? { ...t, ...patch } : t)));
  const updateColumn = (i: number, j: number, patch: Partial<Column>) => {
    const t = tables[i];
    const old = t.columns[j].name;
    const renamed = patch.name !== undefined && patch.name !== old;
    update(i, {
      columns: t.columns.map((c, k) => (k === j ? { ...c, ...patch } : c)),
      ...(renamed ? { key: t.key.map((k) => (k === old ? patch.name! : k)) } : {}),
    });
  };
  const add = () => {
    let n = tables.length + 1;
    while (tables.some((t) => t.name === `list_${n}`)) n++;
    setTables([...tables, { name: `list_${n}`, path: `$.list_${n}`, description: null, key: ["item_number"],
      columns: [{ ...newColumn(1), name: "item_number", source: "@index", type: "int", required: true }, newColumn(2)] }]);
  };
  return (
    <Card>
      <CardHeader className="items-center">
        <div>
          <CardTitle>Tables for lists in the record</CardTitle>
          <CardDescription>
            Each list becomes its own table, with one row for each item and the key of its record. When an item is gone from the record, its row is closed.
            For a list inside another list, write [] after the outer list, such as $.lines[].taxes. There, @parent.id is a value of the outer item.
          </CardDescription>
        </div>
        <Button variant="outline" size="sm" className="ml-auto" onClick={add}>
          <Plus /> Add a table
        </Button>
      </CardHeader>
      <CardContent className="space-y-5">
        {tables.length === 0 && <p className="text-sm text-muted-foreground">No tables yet. A list without a table can be a column with its JSON text. Else it stays only in the landed file.</p>}
        {tables.map((t, i) => {
          const errs = errorsAt(errors, ["child_tables", i]);
          const needed = new Map(t.key.map((k) => [k, "Part of the key"]));
          const leftOut = stagingOnlyNote(t.columns);
          return (
            <section key={i} className="rounded-lg border" aria-label={`Table ${t.name}`}>
              <div className="flex flex-wrap items-end gap-3 border-b bg-muted/40 p-3">
                <JsonField label="Table name" errors={[]}>
                  <div className="flex items-center gap-1">
                    <span className="font-mono text-xs text-muted-foreground">{draft.object}_</span>
                    <Input aria-label={`Table ${i + 1} name`} className={`w-32 ${mono}`} value={t.name} onChange={(e) => update(i, { name: e.target.value })} />
                  </div>
                </JsonField>
                <JsonField label="Path of the list" errors={[]} className="min-w-40 flex-1">
                  <Input aria-label={`Table ${i + 1} path`} className={mono} value={t.path} onChange={(e) => update(i, { path: e.target.value })} />
                </JsonField>
                {(!splitItemPath(t.path)[0] || tables.some((o) => o.path === splitItemPath(t.path)[0])) && (
                  <Button variant="ghost" size="sm" aria-label={`Keep ${t.name} as one column`} onClick={() => onChange(asColumn(draft, t))}>
                    <Columns3 /> Keep as one column
                  </Button>
                )}
                <Button variant="ghost" size="sm" aria-label={`Remove table ${t.name}`} onClick={() => setTables(tables.filter((_, j) => j !== i))}>
                  <Trash2 /> Remove table
                </Button>
              </div>
              {errs.map((e) => (
                <div key={e.loc.join(".") + e.msg} className="px-3 pt-2 text-xs text-danger">{e.msg}</div>
              ))}
              {leftOut && <div className="px-3 pt-2 text-xs text-muted-foreground">{leftOut}.</div>}
              <Fold name={t.name} columns={t.columns.length} closed={tables.length > MANY_TABLES} problem={errs.length > 0}>
                <LongList
                  items={t.columns}
                  text={(c) => `${c.name} ${c.source}`}
                  what={`columns of ${t.name}`}
                  always={(j) => errorsAt(errors, ["child_tables", i, "columns", j]).length > 0}
                  actions={(found) => <FoundToDatalake columns={t.columns} found={found} needed={needed} onChange={(columns) => update(i, { columns })} />}
                >
                  {(rows) => (
                    <div className="overflow-x-auto">
                      <table className="w-full text-sm">
                        <thead>
                          <tr className="border-b text-left text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
                            <th className="px-3 py-2">Name</th>
                            <th className="px-2 py-2 text-center">Key</th>
                            <th className="px-2 py-2 text-center" title="Staging gets every column. Untick one to leave it out of the datalake">Datalake</th>
                            <th className="px-3 py-2">Path in the item</th>
                            <th className="px-3 py-2">Take</th>
                            <th className="px-3 py-2">Type</th>
                            <th className="px-2 py-2 text-center">Required</th>
                            <th className="px-3 py-2">Sensitivity</th>
                            <th className="px-3 py-2">Pattern</th>
                            <th className="px-3 py-2">Description</th>
                            <th className="px-2 py-2" />
                          </tr>
                        </thead>
                        <tbody>
                          {rows.map(({ item: c, index: j }) => (
                            <tr key={j} className="border-b last:border-0">
                              <td className="px-3 py-1.5">
                                <Input aria-label={`${t.name} column ${j + 1} name`} className={`min-w-40 ${mono}`} value={c.name} onChange={(e) => updateColumn(i, j, { name: e.target.value })} />
                              </td>
                              <td className="px-2 py-1.5 text-center align-middle">
                                <Checkbox
                                  aria-label={`${t.name} column ${j + 1} in key`}
                                  checked={t.key.includes(c.name)}
                                  onChange={() => update(i, { key: t.key.includes(c.name) ? t.key.filter((k) => k !== c.name) : [...t.key, c.name],
                                    columns: t.columns.map((x, k) => (k === j && !t.key.includes(c.name) ? { ...x, required: true, staging_only: false } : x)) })}
                                />
                              </td>
                              <td className="px-2 py-1.5 text-center align-middle">
                                <DatalakeCheckbox column={c} label={`${t.name} column ${j + 1} to the datalake`} needed={needed.get(c.name)} onChange={(staging_only) => updateColumn(i, j, { staging_only })} />
                              </td>
                              <td className="px-3 py-1.5">
                                <Input aria-label={`${t.name} column ${j + 1} path`} className={`min-w-48 ${mono}`} value={c.source} onChange={(e) => updateColumn(i, j, { source: e.target.value })} />
                              </td>
                              <td className="px-3 py-1.5">
                                {!["@index", "@parent_index"].includes(c.source) && (
                                  <PickSelect column={c} label={`${t.name} column ${j + 1} take`} winners={!!draft.source.values} onChange={(pick) => updateColumn(i, j, { pick })} />
                                )}
                              </td>
                              <td className="px-3 py-1.5">
                                <Input aria-label={`${t.name} column ${j + 1} type`} className={`min-w-28 ${mono}`} list="child-types" value={c.type} onChange={(e) => updateColumn(i, j, { type: e.target.value })} />
                              </td>
                              <td className="px-2 py-1.5 text-center align-middle">
                                <Checkbox aria-label={`${t.name} column ${j + 1} required`} checked={c.required} onChange={(e) => updateColumn(i, j, { required: e.target.checked })} />
                              </td>
                              <td className="px-3 py-1.5">
                                {sensitivity(`${t.name} column ${j + 1} sensitivity`, c.classification ?? null, (v) => updateColumn(i, j, { classification: v }))}
                              </td>
                              <td className="px-3 py-1.5">
                                <Input aria-label={`${t.name} column ${j + 1} pattern`} className={`min-w-28 ${mono}`} value={c.pattern ?? ""} onChange={(e) => updateColumn(i, j, { pattern: blankToNull(e.target.value) })} />
                              </td>
                              <td className="px-3 py-1.5">
                                <Input aria-label={`${t.name} column ${j + 1} description`} className="min-w-40" value={c.description ?? ""} onChange={(e) => updateColumn(i, j, { description: blankToNull(e.target.value) })} />
                              </td>
                              <td className="px-2 py-1.5">
                                <Button
                                  variant="ghost"
                                  size="icon"
                                  aria-label={`Remove ${t.name} column ${j + 1}`}
                                  onClick={() => update(i, { columns: t.columns.filter((_, k) => k !== j), key: t.key.filter((k) => k !== c.name) })}
                                >
                                  <Trash2 className="text-muted-foreground" />
                                </Button>
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </LongList>
                <div className="border-t p-2">
                  <Button variant="ghost" size="sm" onClick={() => update(i, { columns: [...t.columns, newColumn(t.columns.length + 1)] })}>
                    <Plus /> Add a column to {t.name}
                  </Button>
                </div>
              </Fold>
            </section>
          );
        })}
        <datalist id="child-types">
          {TYPES.map((t) => (
            <option key={t} value={t} />
          ))}
        </datalist>
        {draftId && <OtherLists draftId={draftId} draft={draft} onChange={onChange} />}
      </CardContent>
    </Card>
  );
}
