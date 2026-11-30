import { useEffect, useMemo, useState, type ReactNode } from "react";
import { api, type FieldError, type ObjectSpec, type SchemaEvent, type SpecPreview } from "../api";
import { Badge, Empty, ErrorBox } from "../components/common";
import { diffLines } from "../format";
import { href } from "../router";
import {
  GENERATED_TESTS,
  TYPES,
  addColumn,
  blankToNull,
  describeLoc,
  errorsAt,
  moveKey,
  removeColumn,
  toggleGenerated,
  toggleKey,
  updateColumn,
} from "./model";

interface Props {
  domain: string;
  object: string;
  event: string | null;
}

export function SpecEditor({ domain, object, event }: Props) {
  const [published, setPublished] = useState<{ spec: ObjectSpec; yaml: string } | null>(null);
  const [draft, setDraft] = useState<ObjectSpec | null>(null);
  const [fromEvent, setFromEvent] = useState<SchemaEvent | null>(null);
  const [preview, setPreview] = useState<SpecPreview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [side, setSide] = useState<"yaml" | "diff">("yaml");

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const detail = await api.object(domain, object);
        let start = detail.spec;
        let ev: SchemaEvent | null = null;
        if (event) {
          const res = await api.schemaEventDraft(domain, object, event);
          start = res.spec;
          ev = res.event;
        }
        if (cancelled) return;
        setPublished({ spec: detail.spec, yaml: detail.yaml });
        setDraft(start);
        setFromEvent(ev);
        if (ev) setSide("diff");
      } catch (e) {
        if (!cancelled) setError(e instanceof Error ? e.message : String(e));
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [domain, object, event]);

  // Validate in core on every change (debounced); the form never keeps its own copy of the rules.
  useEffect(() => {
    if (!draft) return;
    const t = setTimeout(() => {
      api
        .previewSpec(draft, `${domain}/${object}`)
        .then(setPreview)
        .catch((e) => setError(e instanceof Error ? e.message : String(e)));
    }, 250);
    return () => clearTimeout(t);
  }, [draft, domain, object]);

  const diff = useMemo(
    () => (published && preview?.yaml ? diffLines(published.yaml, preview.yaml) : []),
    [published, preview],
  );

  if (error) return <ErrorBox error={error} />;
  if (!draft || !published) return <Empty>Loading…</Empty>;

  const errors = preview?.errors ?? [];
  const set = (next: ObjectSpec) => setDraft(next);
  const colNames = draft.columns.map((c) => c.name);

  return (
    <div className="page">
      <nav className="crumbs">
        <a href={href.domain(domain)}>{domain}</a> <span>/</span>{" "}
        <a className="mono" href={href.object(domain, object)}>
          {object}
        </a>{" "}
        <span>/</span> <span>Edit spec</span>
      </nav>
      <header className="page-head">
        <div>
          <div className="eyebrow">Spec editor · draft from version {published.spec.spec_version}</div>
          <h1 className="mono">{object}</h1>
          {fromEvent && (
            <p className="notice notice-warn">
              Started from the schema change in <span className="mono">{fromEvent.file}</span>: the new column
              {fromEvent.added.length > 1 ? "s were" : " was"} added below as optional text. Adjust the name, type and
              description, then check the diff.
            </p>
          )}
        </div>
        <div className="run-box">
          <StatusLine preview={preview} />
          <button className="btn" disabled title="Save, approve and publish arrive with the metadata database">
            Save draft
          </button>
          <span className="muted small">Saving, approval and publishing come with the metadata database (week 2).</span>
          <button className="link-btn small" onClick={() => set(published.spec)}>
            Discard changes
          </button>
        </div>
      </header>

      <div className="editor">
        <div className="editor-form">
          <Section title="Basics">
            <div className="form-grid">
              <Field label="Description" errors={errorsAt(errors, ["description"])} wide>
                <textarea
                  value={draft.description ?? ""}
                  onChange={(e) => set({ ...draft, description: blankToNull(e.target.value) })}
                />
              </Field>
              <Field label="Owner" errors={errorsAt(errors, ["owner"])}>
                <input value={draft.owner} onChange={(e) => set({ ...draft, owner: e.target.value })} />
              </Field>
              <Field label="Freshness tier" errors={errorsAt(errors, ["freshness_tier"])}>
                <select value={draft.freshness_tier} onChange={(e) => set({ ...draft, freshness_tier: e.target.value })}>
                  <option value="end_of_day">End of day</option>
                  <option value="intraday">Intraday</option>
                  <option value="near_real_time">Near real time</option>
                </select>
              </Field>
              <Field label="Load mode" errors={errorsAt(errors, ["load_mode"])}>
                <select value={draft.load_mode} onChange={(e) => set({ ...draft, load_mode: e.target.value })}>
                  <option value="incremental_file">Incremental file</option>
                  <option value="full_file">Full file</option>
                </select>
              </Field>
            </div>
          </Section>

          <Section title="Source">
            <div className="form-grid">
              <Field label="Landing location" errors={errorsAt(errors, ["source", "location"])} wide>
                <input
                  value={draft.source.location}
                  onChange={(e) => set({ ...draft, source: { ...draft.source, location: e.target.value } })}
                />
              </Field>
              <Field label="File pattern" errors={errorsAt(errors, ["source", "file_pattern"])}>
                <input
                  value={draft.source.file_pattern}
                  onChange={(e) => set({ ...draft, source: { ...draft.source, file_pattern: e.target.value } })}
                />
              </Field>
              <Field label="Schema change policy" errors={errorsAt(errors, ["schema_change"])}>
                <select value={draft.schema_change} onChange={(e) => set({ ...draft, schema_change: e.target.value })}>
                  <option value="stop_and_flag">Stop and flag</option>
                  <option value="allow_new_columns">Allow new columns</option>
                </select>
              </Field>
            </div>
          </Section>

          <Section title={`Columns (${draft.columns.length})`}>
            <div className="table-scroll">
              <table className="grid grid-form">
                <thead>
                  <tr>
                    <th>Name</th>
                    <th>Source header</th>
                    <th>Type</th>
                    <th title="Required: blank values fail required_not_null">Req.</th>
                    <th>Key</th>
                    <th>Pattern</th>
                    <th>Description</th>
                    <th></th>
                  </tr>
                </thead>
                <tbody>
                  {draft.columns.map((c, i) => {
                    const errs = errorsAt(errors, ["columns", i]);
                    const fieldErr = (f: string) => errorsAt(errors, ["columns", i, f]).length > 0;
                    const isNew = !published.spec.columns.some((p) => p.source === c.source);
                    return (
                      <tr key={i} className={isNew ? "row-new" : ""}>
                        <td>
                          <input
                            aria-label={`Column ${i + 1} name`}
                            className={`mono wide ${fieldErr("name") ? "input-bad" : ""}`}
                            value={c.name}
                            onChange={(e) => set(updateColumn(draft, i, { name: e.target.value }))}
                          />
                          {errs.map((er) => (
                            <div key={er.msg} className="field-error">
                              {er.msg}
                            </div>
                          ))}
                        </td>
                        <td>
                          <input
                            aria-label={`Column ${i + 1} source header`}
                            className="wide"
                            value={c.source}
                            onChange={(e) => set(updateColumn(draft, i, { source: e.target.value }))}
                          />
                        </td>
                        <td>
                          <input
                            aria-label={`Column ${i + 1} type`}
                            className={`mono narrow ${fieldErr("type") ? "input-bad" : ""}`}
                            list="types"
                            value={c.type}
                            onChange={(e) => set(updateColumn(draft, i, { type: e.target.value }))}
                          />
                        </td>
                        <td className="center">
                          <input
                            type="checkbox"
                            aria-label={`Column ${i + 1} required`}
                            checked={c.required}
                            onChange={(e) => set(updateColumn(draft, i, { required: e.target.checked }))}
                          />
                        </td>
                        <td className="center">
                          <input
                            type="checkbox"
                            aria-label={`Column ${i + 1} in key`}
                            checked={draft.key.includes(c.name)}
                            onChange={() => set(toggleKey(draft, c.name))}
                          />
                        </td>
                        <td>
                          <input
                            aria-label={`Column ${i + 1} pattern`}
                            className={`mono narrow ${fieldErr("pattern") ? "input-bad" : ""}`}
                            value={c.pattern ?? ""}
                            onChange={(e) => set(updateColumn(draft, i, { pattern: blankToNull(e.target.value) }))}
                          />
                        </td>
                        <td>
                          <input
                            aria-label={`Column ${i + 1} description`}
                            value={c.description ?? ""}
                            onChange={(e) => set(updateColumn(draft, i, { description: blankToNull(e.target.value) }))}
                          />
                        </td>
                        <td>
                          <button className="icon-btn" title="Remove column" onClick={() => set(removeColumn(draft, i))}>
                            ×
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
              <datalist id="types">
                {TYPES.map((t) => (
                  <option key={t} value={t} />
                ))}
              </datalist>
            </div>
            <button className="btn" onClick={() => set(addColumn(draft))}>
              Add column
            </button>
          </Section>

          <Section title="Key order">
            <FieldErrors errors={errorsAt(errors, ["key"])} />
            {errors.filter((e) => e.loc.length === 0).map((e) => (
              <div key={e.msg} className="field-error">
                {e.msg}
              </div>
            ))}
            <ol className="key-list">
              {draft.key.map((k, i) => (
                <li key={k}>
                  <span className={`mono ${colNames.includes(k) ? "" : "text-bad"}`}>{k}</span>
                  <span className="muted small">{draft.columns.find((c) => c.name === k)?.required ? "required" : "may be blank"}</span>
                  <button className="icon-btn" disabled={i === 0} onClick={() => set(moveKey(draft, i, -1))} title="Move up">
                    ↑
                  </button>
                  <button
                    className="icon-btn"
                    disabled={i === draft.key.length - 1}
                    onClick={() => set(moveKey(draft, i, 1))}
                    title="Move down"
                  >
                    ↓
                  </button>
                </li>
              ))}
            </ol>
            {draft.key.length === 0 && <p className="muted">Tick Key on at least one column.</p>}
          </Section>

          <Section title="Base">
            <div className="form-grid">
              <Field label="History" errors={errorsAt(errors, ["base", "history"])}>
                <select value={draft.base.history} onChange={(e) => set({ ...draft, base: { ...draft.base, history: e.target.value } })}>
                  <option value="scd1">SCD1 (keep latest)</option>
                  <option value="scd2">SCD2 (keep history)</option>
                </select>
              </Field>
              <Field label="Dedupe" errors={errorsAt(errors, ["base", "dedupe"])}>
                <select value={draft.base.dedupe} onChange={(e) => set({ ...draft, base: { ...draft.base, dedupe: e.target.value } })}>
                  <option value="exact_duplicates">Skip exact duplicates</option>
                  <option value="none">None</option>
                </select>
              </Field>
            </div>
          </Section>

          <Section title="Tests">
            <div className="toggles">
              {GENERATED_TESTS.map((t) => (
                <label key={t} className="toggle">
                  <input type="checkbox" checked={draft.tests.generated.includes(t)} onChange={() => set(toggleGenerated(draft, t))} />
                  <span className="mono">{t}</span>
                </label>
              ))}
            </div>
            {draft.tests.business.map((b, i) => (
              <div key={i} className="biz-test">
                <div className="mono">{b.name}</div>
                <textarea
                  aria-label={`Business test ${b.name} rule`}
                  value={b.rule}
                  onChange={(e) => {
                    const business = draft.tests.business.map((x, j) => (j === i ? { ...x, rule: e.target.value } : x));
                    set({ ...draft, tests: { ...draft.tests, business } });
                  }}
                />
                <label className="toggle">
                  <input
                    type="checkbox"
                    checked={b.status === "to_confirm"}
                    onChange={(e) => {
                      const status: "active" | "to_confirm" = e.target.checked ? "to_confirm" : "active";
                      const business = draft.tests.business.map((x, j) => (j === i ? { ...x, status } : x));
                      set({ ...draft, tests: { ...draft.tests, business } });
                    }}
                  />
                  To confirm (warns instead of failing)
                </label>
              </div>
            ))}
          </Section>
        </div>

        <aside className="editor-side">
          <div className="segmented">
            <button className={side === "yaml" ? "seg seg-active" : "seg"} onClick={() => setSide("yaml")}>
              YAML preview
            </button>
            <button className={side === "diff" ? "seg seg-active" : "seg"} onClick={() => setSide("diff")}>
              Diff vs published
            </button>
          </div>
          {errors.length > 0 && (
            <div className="notice notice-bad">
              <strong>{errors.length} problem{errors.length > 1 ? "s" : ""}</strong>
              <ul>
                {errors.map((e, i) => (
                  <li key={i}>
                    <span className="mono">{describeLoc(e.loc)}</span>: {e.msg}
                  </li>
                ))}
              </ul>
            </div>
          )}
          {preview?.change && preview.change.kind !== "none" && (
            <div className={`notice ${preview.change.kind === "breaking" ? "notice-bad" : ""}`}>
              <strong>{preview.change.kind === "breaking" ? "Breaking change" : "Compatible change"}</strong>
              <ul>
                {[...preview.change.breaking, ...preview.change.compatible].map((c) => (
                  <li key={c}>{c}</li>
                ))}
              </ul>
              {preview.change.kind === "breaking" && (
                <div className="small">Base is not rebuilt after a breaking change in the prototype.</div>
              )}
            </div>
          )}
          {side === "yaml" ? (
            <pre className="code">{preview?.yaml ?? (preview ? "Fix the problems to see the YAML." : "…")}</pre>
          ) : (
            <pre className="code diff">
              {diff.length === 0
                ? "Fix the problems to see the diff."
                : diff.map((d, i) => (
                    <div key={i} className={`diff-${d.kind}`}>
                      {d.kind === "add" ? "+ " : d.kind === "del" ? "- " : "  "}
                      {d.text}
                    </div>
                  ))}
            </pre>
          )}
        </aside>
      </div>
    </div>
  );
}

function StatusLine({ preview }: { preview: SpecPreview | null }) {
  if (!preview) return <Badge tone="muted">Checking…</Badge>;
  if (!preview.valid) return <Badge tone="bad">Not valid</Badge>;
  const kind = preview.change?.kind ?? "none";
  return (
    <span className="row">
      <Badge tone="good">Valid</Badge>
      {kind === "none" ? <Badge tone="muted">No changes</Badge> : <Badge tone={kind === "breaking" ? "bad" : "warn"}>{kind}</Badge>}
    </span>
  );
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="form-section">
      <h3>{title}</h3>
      {children}
    </section>
  );
}

function FieldErrors({ errors }: { errors: FieldError[] }) {
  return (
    <>
      {errors.map((e) => (
        <div key={e.msg} className="field-error">
          {e.msg}
        </div>
      ))}
    </>
  );
}

function Field({ label, errors, wide, children }: { label: string; errors: FieldError[]; wide?: boolean; children: ReactNode }) {
  return (
    <label className={`field ${wide ? "field-wide" : ""} ${errors.length ? "field-bad" : ""}`}>
      <span className="field-label">{label}</span>
      {children}
      <FieldErrors errors={errors} />
    </label>
  );
}
