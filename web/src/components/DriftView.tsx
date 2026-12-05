import type { DriftCheck, DriftStatus } from "@/lib/api";

const BADGES: Record<DriftStatus, string> = {
  stable: "badge badge-success",
  warning: "badge badge-warning",
  drift: "badge badge-danger",
  insufficient_data: "badge",
};

export function DriftBadge({ status }: { status: DriftStatus }) {
  return <span className={BADGES[status]}>{status.replace("_", " ")}</span>;
}

/** Live share per bin next to the training share, as two thin bars. */
export function BinBars({ reference, live }: { reference: number[]; live: number[] }) {
  const total = live.reduce((a, b) => a + b, 0);
  const liveShare = live.map((c) => (total ? c / total : 0));
  const max = Math.max(...reference, ...liveShare, 0.01);
  const width = 12;
  return (
    <svg
      width={reference.length * (width + 4)}
      height={40}
      role="img"
      aria-label={`Training vs live share per bin: ${reference
        .map((r, i) => `bin ${i}: ${(r * 100).toFixed(0)}% vs ${(liveShare[i] * 100).toFixed(0)}%`)
        .join(", ")}`}
    >
      {reference.map((r, i) => {
        const x = i * (width + 4);
        const h1 = (r / max) * 36;
        const h2 = (liveShare[i] / max) * 36;
        return (
          <g key={i}>
            <rect x={x} y={40 - h1} width={width / 2} height={h1} fill="#8a94a6" />
            <rect x={x + width / 2} y={40 - h2} width={width / 2} height={h2} fill="#2f6fd0" />
          </g>
        );
      })}
    </svg>
  );
}

/** Features sorted by PSI with thresholds, statuses, and bin comparison. */
export function DriftTable({ check }: { check: DriftCheck }) {
  const { warning_psi, drift_psi } = check.reference.thresholds;
  const features = [...check.features].sort((a, b) => (b.psi ?? -1) - (a.psi ?? -1));
  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr>
            <th>Feature</th>
            <th className="num">PSI</th>
            <th>Status</th>
            <th>Training (grey) vs live (blue)</th>
            <th className="num">Inputs</th>
          </tr>
        </thead>
        <tbody>
          {features.map((f) => (
            <tr key={f.feature}>
              <td>{f.feature}</td>
              <td className="num">{f.psi === null ? "—" : f.psi.toFixed(3)}</td>
              <td>
                <DriftBadge status={f.status} />
              </td>
              <td>
                <BinBars reference={f.reference_proportions} live={f.live_counts} />
              </td>
              <td className="num">
                {f.live_samples}
                {f.unseen ? <span className="hint"> (+{f.unseen} unseen)</span> : null}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="hint">
        Population Stability Index: below {warning_psi} stable, {warning_psi} to {drift_psi}{" "}
        warning, {drift_psi} or more drift. At least {check.reference.thresholds.min_samples} inputs
        are needed.
      </p>
    </div>
  );
}
