"use client";

// A dependency-free grouped bar chart: one group per metric, one bar per run.
// Metric values are between 0 and 1, so the axis is fixed to that range,
// which keeps runs comparable across charts.

export const SERIES_COLORS = ["#2f6fd0", "#e07b39", "#2a9d6b", "#a55bc4", "#c94a5a", "#5b8a9e"];

export interface ChartSeries {
  id: string;
  label: string;
  values: Record<string, number | undefined>;
}

export function MetricChart({
  metrics,
  series,
  height = 240,
}: {
  metrics: readonly string[];
  series: ChartSeries[];
  height?: number;
}) {
  const width = 640;
  const margin = { top: 16, right: 12, bottom: 36, left: 40 };
  const plotWidth = width - margin.left - margin.right;
  const plotHeight = height - margin.top - margin.bottom;
  const groupWidth = plotWidth / Math.max(metrics.length, 1);
  const barWidth = Math.min(28, (groupWidth * 0.8) / Math.max(series.length, 1));
  const y = (value: number) => margin.top + plotHeight * (1 - Math.max(0, Math.min(1, value)));
  const summary = series
    .map(
      (s) =>
        `${s.label}: ` +
        metrics.map((m) => `${m} ${s.values[m]?.toFixed(3) ?? "missing"}`).join(", "),
    )
    .join("; ");

  return (
    <figure style={{ margin: 0 }}>
      <svg
        className="chart"
        viewBox={`0 0 ${width} ${height}`}
        width="100%"
        role="img"
        aria-label={`Metric comparison. ${summary}`}
      >
        {[0, 0.25, 0.5, 0.75, 1].map((tick) => (
          <g key={tick}>
            <line className="axis" x1={margin.left} x2={width - margin.right} y1={y(tick)} y2={y(tick)} />
            <text x={margin.left - 6} y={y(tick) + 4} textAnchor="end">
              {tick.toFixed(2)}
            </text>
          </g>
        ))}
        {metrics.map((metric, mi) => {
          const groupX = margin.left + mi * groupWidth;
          const start = groupX + (groupWidth - barWidth * series.length) / 2;
          return (
            <g key={metric}>
              {series.map((s, si) => {
                const value = s.values[metric];
                if (value === undefined) return null;
                return (
                  <rect
                    key={s.id}
                    x={start + si * barWidth}
                    y={y(value)}
                    width={barWidth - 2}
                    height={margin.top + plotHeight - y(value)}
                    fill={SERIES_COLORS[si % SERIES_COLORS.length]}
                    rx={2}
                  >
                    <title>{`${s.label} ${metric}: ${value.toFixed(4)}`}</title>
                  </rect>
                );
              })}
              <text x={groupX + groupWidth / 2} y={height - 12} textAnchor="middle" className="bar-label">
                {metric.replace(/^test_/, "")}
              </text>
            </g>
          );
        })}
      </svg>
      <figcaption className="legend">
        {series.map((s, si) => (
          <span key={s.id}>
            <span
              className="legend-swatch"
              style={{ background: SERIES_COLORS[si % SERIES_COLORS.length] }}
            />
            {s.label}
          </span>
        ))}
      </figcaption>
    </figure>
  );
}
