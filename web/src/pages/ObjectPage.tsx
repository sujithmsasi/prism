import { useEffect, useState } from "react";
import { api, type ObjectSpec, type Run, type SchemaEvent } from "../api";
import { ChecksTable } from "../components/ChecksTable";
import { DataTable } from "../components/DataTable";
import { PipelineStrip } from "../components/PipelineStrip";
import { Badge, Chip, Empty, ErrorBox } from "../components/common";
import { formatTime, humanize, runStatus } from "../format";
import { href } from "../router";
import { useLoad } from "../useLoad";

const TABS = ["spec", "runs", "tests", "alerts", "data"] as const;
const TAB_LABEL: Record<string, string> = {
  spec: "Spec",
  runs: "Runs",
  tests: "Tests",
  alerts: "Schema changes",
  data: "Data",
};

export function ObjectPage({ domain, object, tab }: { domain: string; object: string; tab: string }) {
  const detail = useLoad(() => api.object(domain, object), [domain, object]);
  const runs = useLoad(() => api.runs(domain, object), [domain, object]);
  const events = useLoad(() => api.schemaEvents(domain, object), [domain, object]);
  const samples = useLoad(() => api.samples(), []);
  const [sample, setSample] = useState("clean");
  const [running, setRunning] = useState(false);
  const [runError, setRunError] = useState<string | null>(null);
  const [lastResults, setLastResults] = useState<Run[] | null>(null);
  const [selectedRun, setSelectedRun] = useState<string | null>(null);
  const [confirmReset, setConfirmReset] = useState(false);

  const reloadAll = async () => {
    await Promise.all([detail.reload(), runs.reload(), events.reload()]);
  };

  const runNow = async () => {
    setRunning(true);
    setRunError(null);
    try {
      const res = await api.runNow(domain, object, sample === "landed" ? null : sample);
      setLastResults(res.results);
      if (res.results.length) setSelectedRun(res.results[res.results.length - 1].batch_id);
      await reloadAll();
    } catch (e) {
      setRunError(e instanceof Error ? e.message : String(e));
    } finally {
      setRunning(false);
    }
  };

  const reset = async () => {
    if (!confirmReset) {
      setConfirmReset(true);
      return;
    }
    setConfirmReset(false);
    await api.reset();
    setLastResults(null);
    setSelectedRun(null);
    await reloadAll();
  };

  if (detail.error) return <ErrorBox error={detail.error} />;
  if (!detail.data) return <Empty>Loading…</Empty>;
  const { summary, spec, yaml } = detail.data;
  const runList = runs.data ?? [];
  const pending = (events.data ?? []).filter((e) => e.decision === "pending");
  const stripRun = runList.find((r) => r.rows && r.rows.file != null) ?? null;
  const active = (TABS as readonly string[]).includes(tab) ? tab : "spec";

  return (
    <div className="page">
      <nav className="crumbs">
        <a href={href.domain(domain)}>{domain}</a> <span>/</span> <span className="mono">{object}</span>
      </nav>
      <header className="page-head">
        <div>
          <div className="eyebrow">Object · spec version {summary.spec_version}</div>
          <h1 className="mono">{object}</h1>
          <p className="muted">{summary.description}</p>
          <div className="chips">
            <Chip label="Source" value={`${summary.system} · ${summary.connector}`} />
            <Chip label="Tier" value={humanize(summary.freshness_tier)} />
            <Chip label="Load" value={humanize(summary.load_mode)} />
            <Chip label="History" value={summary.history.toUpperCase()} />
            <Chip label="Table" value={<span className="mono">{summary.table_name}</span>} />
          </div>
        </div>
        <div className="run-box">
          <label className="field-label" htmlFor="sample">
            Run with
          </label>
          <select id="sample" value={sample} onChange={(e) => setSample(e.target.value)} disabled={running}>
            <option value="landed">Files already in landing</option>
            {(samples.data ?? []).map((s, i) => (
              <option key={s.name} value={s.name}>
                Sample {i + 1}: {humanize(s.name)}
              </option>
            ))}
          </select>
          <span className="muted small">
            {sample === "landed"
              ? "Runs every file in the landing folder; files already loaded are skipped."
              : `${samples.data?.find((s) => s.name === sample)?.description ?? ""}. Synthetic file, landed then run.`}
          </span>
          <div className="row">
            <button className="btn btn-primary" onClick={runNow} disabled={running}>
              {running ? "Running…" : "Run now"}
            </button>
            <a className="btn" href={href.edit(domain, object)}>
              Edit spec
            </a>
          </div>
          <button className="link-btn small" onClick={reset} onBlur={() => setConfirmReset(false)}>
            {confirmReset ? "Click again to delete local landing and warehouse data" : "Reset local data"}
          </button>
        </div>
      </header>

      <ErrorBox error={runError} />
      {lastResults && <RunResultBanner results={lastResults} />}

      {pending.length > 0 && (
        <div className="notice notice-warn">
          <strong>Schema change flagged.</strong> {describeEvent(pending[0])} The load stopped before staging.{" "}
          <a href={href.edit(domain, object, pending[0].batch_id)}>Review the change in the spec editor</a>
          {pending.length > 1 && <span className="muted"> ({pending.length} flagged in total)</span>}
        </div>
      )}

      <PipelineStrip run={stripRun} />

      <div className="tabs" role="tablist">
        {TABS.map((t) => (
          <a
            key={t}
            role="tab"
            aria-selected={active === t}
            className={`tab ${active === t ? "tab-active" : ""}`}
            href={href.object(domain, object, t)}
          >
            {TAB_LABEL[t]}
            {t === "runs" && runList.length > 0 && <span className="count">{runList.length}</span>}
            {t === "alerts" && pending.length > 0 && <span className="count count-warn">{pending.length}</span>}
            {t === "tests" && summary.tests.total > 0 && (
              <span className={`count ${summary.tests.failed ? "count-bad" : "count-good"}`}>
                {summary.tests.passed}/{summary.tests.total}
              </span>
            )}
          </a>
        ))}
      </div>

      <div className="tab-body">
        {active === "spec" && <SpecTab spec={spec} yaml={yaml} />}
        {active === "runs" && (
          <RunsTab
            runs={runList}
            onPick={(id) => {
              setSelectedRun(id);
              window.location.hash = href.object(domain, object, "tests");
            }}
          />
        )}
        {active === "tests" && <TestsTab runs={runList} selected={selectedRun} onSelect={setSelectedRun} />}
        {active === "alerts" && <AlertsTab events={events.data ?? []} domain={domain} object={object} />}
        {active === "data" && <DataTab domain={domain} object={object} version={runList.length} />}
      </div>
    </div>
  );
}

function describeEvent(e: SchemaEvent): string {
  const parts = [];
  if (e.added.length) parts.push(`new column${e.added.length > 1 ? "s" : ""} ${e.added.map((a) => `"${a}"`).join(", ")}`);
  if (e.missing.length) parts.push(`missing ${e.missing.map((a) => `"${a}"`).join(", ")}`);
  return `${e.file} has ${parts.join(" and ")}.`;
}

function RunResultBanner({ results }: { results: Run[] }) {
  if (results.length === 0) {
    return <div className="notice">No files found in landing. Pick a sample file to land and run one.</div>;
  }
  return (
    <div className="notice">
      {results.map((r) => {
        const s = runStatus(r.status);
        return (
          <div key={r.batch_id} className="result-line">
            <Badge tone={s.tone}>{s.label}</Badge> <span className="mono">{r.file}</span>{" "}
            <span className="muted">{r.message}</span>
          </div>
        );
      })}
    </div>
  );
}

function SpecTab({ spec, yaml }: { spec: ObjectSpec; yaml: string }) {
  return (
    <div className="split">
      <div>
        <h3>Columns</h3>
        <table className="grid">
          <thead>
            <tr>
              <th>Name</th>
              <th>Source header</th>
              <th>Type</th>
              <th>Required</th>
              <th>Key</th>
              <th>Pattern</th>
            </tr>
          </thead>
          <tbody>
            {spec.columns.map((c) => {
              const k = spec.key.indexOf(c.name);
              return (
                <tr key={c.name}>
                  <td className="mono">{c.name}</td>
                  <td>{c.source}</td>
                  <td className="mono">{c.type}</td>
                  <td>{c.required ? "yes" : ""}</td>
                  <td>{k >= 0 ? <Badge tone="muted">key {k + 1}</Badge> : ""}</td>
                  <td className="mono">{c.pattern}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
        {spec.key_description && <p className="muted small">Key: {spec.key_description}</p>}
        <h3>Tests</h3>
        <div className="chips">
          {spec.tests.generated.map((t) => (
            <span key={t} className="chip mono">
              {t}
            </span>
          ))}
        </div>
        {spec.tests.business.map((b) => (
          <div key={b.name} className="biz-test">
            <div>
              <span className="mono">{b.name}</span>{" "}
              {b.status === "to_confirm" && <Badge tone="warn">to confirm</Badge>}
            </div>
            <div>{b.rule}</div>
            {b.description && <div className="muted small">{b.description}</div>}
          </div>
        ))}
      </div>
      <div>
        <h3>YAML (generated, read-only)</h3>
        <pre className="code">{yaml}</pre>
      </div>
    </div>
  );
}

function RunsTab({ runs, onPick }: { runs: Run[]; onPick: (id: string) => void }) {
  if (runs.length === 0) return <Empty>No runs yet. Pick a sample file and press Run now.</Empty>;
  return (
    <table className="grid">
      <thead>
        <tr>
          <th>Started</th>
          <th>File</th>
          <th>Status</th>
          <th>File rows</th>
          <th>Staging</th>
          <th>Datalake</th>
          <th>Base new / upd / skip</th>
          <th>Tests</th>
        </tr>
      </thead>
      <tbody>
        {runs.map((r) => {
          const s = runStatus(r.status);
          const failed = r.checks.filter((c) => c.status === "FAIL").length;
          const n = (v: number | undefined) => (v == null ? "–" : v);
          return (
            <tr key={r.batch_id} className="clickable" onClick={() => onPick(r.batch_id)} title="Show this run's tests">
              <td className="nowrap">{formatTime(r.started)}</td>
              <td className="mono">{r.file}</td>
              <td>
                <Badge tone={s.tone}>{s.label}</Badge>
              </td>
              <td>{n(r.rows.file)}</td>
              <td>{n(r.rows.staging)}</td>
              <td>{n(r.rows.datalake)}</td>
              <td>
                {r.rows.base_inserted == null ? "–" : `${r.rows.base_inserted} / ${r.rows.base_updated} / ${r.rows.base_skipped}`}
              </td>
              <td>
                {r.checks.length === 0 ? "–" : failed ? <span className="text-bad">{failed} failed</span> : `${r.checks.length} ok`}
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

function TestsTab({
  runs,
  selected,
  onSelect,
}: {
  runs: Run[];
  selected: string | null;
  onSelect: (id: string) => void;
}) {
  const tested = runs.filter((r) => r.checks.length > 0);
  if (tested.length === 0) {
    return <Empty>No test results yet. Tests run once a file reaches staging.</Empty>;
  }
  const run = tested.find((r) => r.batch_id === selected) ?? tested[0];
  const counts = { pass: 0, FAIL: 0, warn: 0 };
  run.checks.forEach((c) => (counts[c.status] += 1));
  return (
    <div>
      <div className="row toolbar">
        <label className="field-label" htmlFor="run-pick">
          Run
        </label>
        <select id="run-pick" value={run.batch_id} onChange={(e) => onSelect(e.target.value)}>
          {tested.map((r) => (
            <option key={r.batch_id} value={r.batch_id}>
              {r.file} · {runStatus(r.status).label} · {formatTime(r.started)}
            </option>
          ))}
        </select>
        <span className="text-good">{counts.pass} passed</span>
        {counts.FAIL > 0 && <span className="text-bad">{counts.FAIL} failed</span>}
        {counts.warn > 0 && <span className="text-warn">{counts.warn} warning</span>}
      </div>
      <p className="muted small">{run.message}</p>
      <ChecksTable checks={run.checks} />
    </div>
  );
}

function AlertsTab({ events, domain, object }: { events: SchemaEvent[]; domain: string; object: string }) {
  if (events.length === 0) return <Empty>No schema changes flagged. Every file matched the spec's columns.</Empty>;
  return (
    <table className="grid">
      <thead>
        <tr>
          <th>Flagged</th>
          <th>File</th>
          <th>New columns</th>
          <th>Missing columns</th>
          <th>Policy</th>
          <th>Decision</th>
          <th></th>
        </tr>
      </thead>
      <tbody>
        {events.map((e) => (
          <tr key={e.batch_id}>
            <td className="nowrap">{formatTime(e.time)}</td>
            <td className="mono">{e.file}</td>
            <td>{e.added.join(", ") || "–"}</td>
            <td>{e.missing.join(", ") || "–"}</td>
            <td className="mono">{e.policy}</td>
            <td>
              <Badge tone={e.decision === "pending" ? "warn" : "muted"}>{e.decision}</Badge>
            </td>
            <td>
              <a href={href.edit(domain, object, e.batch_id)}>Review in editor</a>
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function DataTab({ domain, object, version }: { domain: string; object: string; version: number }) {
  const [layer, setLayer] = useState("base");
  const data = useLoad(() => api.data(domain, object, layer), [domain, object, layer]);
  const { reload } = data;
  useEffect(() => {
    void reload();
  }, [version, reload]);
  return (
    <div>
      <div className="row toolbar">
        <div className="segmented" role="group" aria-label="Layer">
          {["staging", "datalake", "base"].map((l) => (
            <button key={l} className={layer === l ? "seg seg-active" : "seg"} onClick={() => setLayer(l)}>
              {humanize(l)}
            </button>
          ))}
        </div>
        {data.data && (
          <span className="muted">
            <span className="mono">{data.data.table}</span> · showing {data.data.rows.length} of {data.data.total} rows
          </span>
        )}
      </div>
      <ErrorBox error={data.error} />
      {data.data && data.data.rows.length === 0 && <Empty>This table is empty.</Empty>}
      {data.data && data.data.rows.length > 0 && <DataTable columns={data.data.columns} rows={data.data.rows} />}
    </div>
  );
}
