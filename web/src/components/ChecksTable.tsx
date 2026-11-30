import type { Check } from "../api";
import { checkTone } from "../format";
import { Badge } from "./common";

export function ChecksTable({ checks }: { checks: Check[] }) {
  return (
    <table className="grid">
      <thead>
        <tr>
          <th>Result</th>
          <th>Layer</th>
          <th>Test</th>
          <th>Detail</th>
        </tr>
      </thead>
      <tbody>
        {checks.map((c) => (
          <tr key={`${c.layer}-${c.name}`} className={c.passed ? "" : `row-${checkTone(c.status)}`}>
            <td>
              <Badge tone={checkTone(c.status)}>{c.status === "pass" ? "pass" : c.status === "warn" ? "warn" : "FAIL"}</Badge>
            </td>
            <td>{c.layer}</td>
            <td className="mono">{c.name}</td>
            <td>
              {c.detail}
              {!c.passed && c.samples.length > 0 && (
                <ul className="samples">
                  {c.samples.map((s) => (
                    <li key={s} className="mono">
                      {s}
                    </li>
                  ))}
                </ul>
              )}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
