import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { CHART_GRID_COLOR, CHART_TICK_COLOR, formatCellValue } from "../lib/dashboard";

export function MetricCard({ title, value, tone = "neutral", note }) {
  return (
    <div className={`metric-card metric-${tone}`}>
      <p className="metric-title">{title}</p>
      <p className="metric-value">{value}</p>
      {note ? <p className="metric-note">{note}</p> : null}
    </div>
  );
}

export function QuickFact({ label, value, note }) {
  return (
    <article className="quick-fact">
      <p className="quick-fact-label">{label}</p>
      <p className="quick-fact-value">{value}</p>
      {note ? <p className="quick-fact-note">{note}</p> : null}
    </article>
  );
}

export function SectionCard({ title, description, children, extra }) {
  return (
    <section className="section-card">
      <div className="section-head">
        <div className="section-title-group">
          <h2>{title}</h2>
          {description ? <p>{description}</p> : null}
        </div>
        {extra}
      </div>
      {children}
    </section>
  );
}

export function StatusPill({ label, tone = "neutral" }) {
  return <span className={`status-pill status-${tone}`}>{label}</span>;
}

export function PipelineStageCard({ step, title, summary, tone = "neutral", details = [] }) {
  return (
    <article className={`pipeline-stage pipeline-${tone}`}>
      <div className="pipeline-step">{step}</div>
      <div className="pipeline-body">
        <div className="pipeline-head">
          <h3>{title}</h3>
          <StatusPill label={summary} tone={tone} />
        </div>
        <div className="pipeline-details">
          {details.map((detail) => (
            <p key={`${title}-${detail.label}`}>
              <span>{detail.label}</span>
              <strong>{detail.value}</strong>
            </p>
          ))}
        </div>
      </div>
    </article>
  );
}

export function InsightBars({ rows, valueKey, labelKey, color, emptyText }) {
  if (!rows || rows.length === 0) {
    return <p className="empty-text">{emptyText}</p>;
  }

  return (
    <div className="chart-wrap chart-wrap-compact">
      <ResponsiveContainer width="100%" height={280}>
        <BarChart data={rows} layout="vertical" margin={{ left: 20, right: 18, top: 8, bottom: 8 }}>
          <CartesianGrid strokeDasharray="3 3" stroke={CHART_GRID_COLOR} />
          <XAxis type="number" tick={{ fill: CHART_TICK_COLOR, fontSize: 12 }} />
          <YAxis dataKey={labelKey} type="category" width={140} tick={{ fill: CHART_TICK_COLOR, fontSize: 12 }} />
          <Tooltip />
          <Bar dataKey={valueKey} fill={color} radius={[0, 10, 10, 0]} />
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}

export function DataTable({ columns, rows, emptyText = "No data yet." }) {
  if (!rows || rows.length === 0) {
    return <p className="empty-text">{emptyText}</p>;
  }

  return (
    <div className="table-wrap">
      <table className="data-table">
        <thead>
          <tr>
            {columns.map((column) => (
              <th key={column.key}>{column.label}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, index) => (
            <tr key={row.id ?? `${row.time_slot ?? "row"}-${index}`}>
              {columns.map((column) => (
                <td key={column.key}>
                  {column.render ? column.render(row[column.key], row) : formatCellValue(row[column.key])}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
