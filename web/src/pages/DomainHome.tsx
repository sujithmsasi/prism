import { api, type ObjectSummary } from "../api";
import { Badge, Chip, Empty, ErrorBox } from "../components/common";
import { formatTime, humanize, runStatus } from "../format";
import { href } from "../router";
import { useLoad } from "../useLoad";

export function ObjectCard({ o }: { o: ObjectSummary }) {
  const status = o.last_run ? runStatus(o.last_run.status) : null;
  const t = o.tests;
  return (
    <a className="card card-link" href={href.object(o.domain, o.object)}>
      <div className="card-head">
        <h3 className="mono">{o.object}</h3>
        {status ? <Badge tone={status.tone}>{status.label}</Badge> : <Badge tone="muted">Not run yet</Badge>}
      </div>
      <p className="muted clamp">{o.description}</p>
      <div className="chips">
        <Chip label="Tier" value={humanize(o.freshness_tier)} />
        <Chip label="Source" value={o.system} />
        <Chip label="Columns" value={o.column_count} />
        <Chip label="Base rows" value={o.base_rows} />
      </div>
      <div className="card-foot">
        <span>
          Last run <strong>{formatTime(o.last_run?.finished)}</strong>
        </span>
        <span>
          {t.total === 0 ? (
            "No tests run"
          ) : (
            <>
              Tests <strong className={t.failed ? "text-bad" : "text-good"}>{t.passed}/{t.total} passed</strong>
              {t.warned > 0 && <span className="text-warn"> · {t.warned} warn</span>}
            </>
          )}
        </span>
        {o.open_alerts > 0 && <Badge tone="warn">{o.open_alerts} schema change{o.open_alerts > 1 ? "s" : ""}</Badge>}
      </div>
    </a>
  );
}

export function DomainHome({ domain }: { domain: string }) {
  const { data, error, loading } = useLoad(() => api.domain(domain), [domain]);
  if (error) return <ErrorBox error={error} />;
  if (loading && !data) return <Empty>Loading…</Empty>;
  if (!data) return null;
  return (
    <div className="page">
      <header className="page-head">
        <div>
          <div className="eyebrow">Domain</div>
          <h1 className="mono">{data.domain}</h1>
          <p className="muted">{data.description}</p>
        </div>
        <div className="head-actions">
          <button className="btn" disabled title="Arrives with the onboarding wizard (week 3)">
            Onboard a source object
          </button>
        </div>
      </header>

      <section>
        <h2>Objects</h2>
        {data.objects.length === 0 ? (
          <Empty>No objects in this domain yet.</Empty>
        ) : (
          <div className="cards">
            {data.objects.map((o) => (
              <ObjectCard key={o.object} o={o} />
            ))}
          </div>
        )}
      </section>

      <section>
        <h2>Source systems</h2>
        <table className="grid">
          <thead>
            <tr>
              <th>System</th>
              <th>Connector</th>
              <th>Landing location</th>
              <th>Description</th>
            </tr>
          </thead>
          <tbody>
            {data.source_systems.map((s) => (
              <tr key={s.name}>
                <td className="mono">{s.name}</td>
                <td className="mono">{s.connector}</td>
                <td className="mono">{s.landing_location}</td>
                <td>{s.description}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="muted small">Owner: {data.owner}</p>
      </section>
    </div>
  );
}
