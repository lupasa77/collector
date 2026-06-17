import { useCallback, useEffect, useState } from "react";
import {
  Bar,
  CartesianGrid,
  ComposedChart,
  Legend,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

// --- API ----------------------------------------------------------------------

async function api(path, params = {}) {
  const qs = new URLSearchParams(
    Object.fromEntries(Object.entries(params).filter(([, v]) => v != null && v !== ""))
  ).toString();
  const res = await fetch(`${path}${qs ? "?" + qs : ""}`);
  if (!res.ok) throw new Error(`HTTP ${res.status} ${res.statusText}`);
  return res.json();
}

async function post(path, body = {}) {
  const res = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) throw new Error(`HTTP ${res.status} ${res.statusText}`);
  return res.json();
}

// --- Helpers ------------------------------------------------------------------

const MARKETS = {
  ibex_dayahead: { label: "Day-Ahead", fields: ["price"], defaultField: "price" },
  ibex_during: { label: "Intraday 1h", fields: ["last_price", "average_price", "max_price", "min_price", "traded_energy"], defaultField: "last_price" },
  ibex_during_15: { label: "Intraday 15m", fields: ["last_price", "average_price", "max_price", "min_price", "traded_energy"], defaultField: "last_price" },
};

const FIELD_LABELS = {
  price: "Price",
  last_price: "Last price",
  average_price: "Average price",
  max_price: "Max price",
  min_price: "Min price",
  traded_energy: "Traded volume",
};

const STATUS_LABELS = {
  healthy: "Healthy",
  success: "Success",
  running: "Running",
  queued: "Queued",
  failed: "Failed",
  warning: "Warning",
  stale: "Stale",
  degraded: "Degraded",
  skipped: "Skipped",
  unknown: "Unknown",
  ok: "OK",
};

function fmtDt(iso) {
  if (!iso) return "-";
  return new Date(iso).toLocaleString("en-GB", {
    timeZone: "UTC",
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  }) + " UTC";
}

function fmtNum(v, decimals = 1) {
  if (v == null || !Number.isFinite(Number(v))) return "-";
  return Number(v).toLocaleString("en-US", { minimumFractionDigits: decimals, maximumFractionDigits: decimals });
}

function cleanUiText(value, fallback = "-") {
  if (value == null) return fallback;
  const text = String(value).trim();
  if (!text || text === "\u0432\u0402\u201d") return fallback;
  return text
    .replaceAll("\u0432\u0402\u201d", fallback)
    .replaceAll("\u0412\u00b7", "|")
    .replaceAll("\u0432\u0402\u00a6", "...")
    .replaceAll("\u0432\u2020\u00bb", "")
    .replaceAll("\u0432\u2013\u00b6", "")
    .replaceAll("\u0413\u2014", "x")
    .trim() || fallback;
}

function getRunMetricSnapshot(run) {
  const metrics = run?.metrics_json || {};
  return {
    candidate: metrics.candidate_mae_final,
    baseline: metrics.baseline_mae_final,
    improvement: metrics.mae_improvement_vs_baseline,
    mlNotActive: run?.ml_metrics_state === "ml_not_active",
  };
}

function renderRunMetricValue(run, key, decimals = 2) {
  const snapshot = getRunMetricSnapshot(run);
  if (snapshot.mlNotActive && (key === "candidate" || key === "improvement")) {
    return <span title="This run stayed on fallback baseline, so ML correction was not active.">ML not active</span>;
  }
  return fmtNum(snapshot[key], decimals);
}

function runImprovementTone(run) {
  const improvement = getRunMetricSnapshot(run).improvement;
  if (improvement == null || !Number.isFinite(Number(improvement))) return undefined;
  return Number(improvement) > 0 ? "good" : "bad";
}

function fmtAgo(iso) {
  if (!iso) return "never";
  const sec = Math.floor((Date.now() - new Date(iso).getTime()) / 1000);
  if (sec < 60) return `${sec}s ago`;
  if (sec < 3600) return `${Math.floor(sec / 60)}m ago`;
  if (sec < 86400) return `${Math.floor(sec / 3600)}h ago`;
  return `${Math.floor(sec / 86400)}d ago`;
}

function fmtSlot(iso) {
  if (!iso) return "-";
  return new Date(iso).toLocaleString("en-GB", {
    timeZone: "UTC",
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function statusTone(status) {
  if (["healthy", "success", "ok"].includes(status)) return "good";
  if (["failed", "degraded", "stale"].includes(status)) return "bad";
  if (["warning", "running", "queued"].includes(status)) return "warn";
  return "neutral";
}

function errorMessage(error) {
  if (!error) return "Unknown error";
  if (typeof error === "string") return error;
  if (error instanceof Error && error.message) return error.message;
  return String(error);
}

function summarizeHealthProblem(health) {
  if (!health) return "";
  if (health.db_ok === false) {
    return `Database unavailable: ${health.db_error || "could not open a connection."}`;
  }
  if (health.schema_ok === false) {
    const firstIssue = Array.isArray(health.blocking_issues) ? health.blocking_issues[0] : "";
    return `Database schema does not match API expectations: ${firstIssue || health.schema_error || "some tables or columns are missing."}`;
  }
  return "";
}

// --- Primitives ---------------------------------------------------------------

function Pill({ label, tone = "neutral", small }) {
  const clr = {
    good: ["rgba(17,118,95,0.13)", "#0a6b54"],
    bad: ["rgba(177,73,47,0.13)", "#b1492f"],
    warn: ["rgba(166,120,18,0.15)", "#a67812"],
    neutral: ["rgba(95,108,122,0.11)", "#5a6573"],
  }[tone] || ["rgba(95,108,122,0.11)", "#5a6573"];
  return (
    <span className={`pill pill-${tone}`} style={{ fontSize: small ? 11 : 12, padding: small ? "1px 7px" : "3px 10px" }}>
      {STATUS_LABELS[label] ?? label}
    </span>
  );
}

function Dot({ tone = "neutral" }) {
  const clr = { good: "#11765f", bad: "#b1492f", warn: "#c4962f", neutral: "#87929c" }[tone] || "#87929c";
  return <span style={{ display: "inline-block", width: 8, height: 8, borderRadius: "50%", background: clr, flexShrink: 0 }} />;
}

function Card({ title, subtitle, children, action, flush, className = "" }) {
  return (
    <div className={`card ${className}`}>
      {(title || action) && (
        <div className="card-head">
          <div>
            <div className="card-title">{title}</div>
            {subtitle && <div className="card-subtitle">{subtitle}</div>}
          </div>
          {action && <div className="card-action">{action}</div>}
        </div>
      )}
      <div className={flush ? "card-body-flush" : "card-body"}>{children}</div>
    </div>
  );
}

function Btn({ children, onClick, variant = "primary", disabled, loading, small }) {
  return (
    <button className={`btn btn-${variant} ${small ? "btn-small" : ""}`.trim()} onClick={onClick} disabled={disabled || loading}>
      {loading ? "..." : children}
    </button>
  );
}

function Input({ label, type = "text", value, onChange, min, max }) {
  return (
    <label className="field-label">
      <span>{label}</span>
      <input className="field-input" type={type} value={value} onChange={(e) => onChange(e.target.value)} min={min} max={max} />
    </label>
  );
}

function Select({ label, value, onChange, options }) {
  return (
    <label className="field-label">
      {label && <span>{label}</span>}
      <select className="field-select" value={value} onChange={(e) => onChange(e.target.value)}>
        {options.map((o) => (
          <option key={o.value} value={o.value}>{o.label}</option>
        ))}
      </select>
    </label>
  );
}

function Alert({ message, tone = "bad", onClose }) {
  if (!message) return null;
  return (
    <div className={`alert-bar alert-${tone}`}>
      <span>{message}</span>
      {onClose && <button className="alert-close" onClick={onClose}>x</button>}
    </div>
  );
}

function Spinner() {
  return <div className="spinner" />;
}

function Empty({ text }) {
  return <div className="empty-text">{text}</div>;
}

function KvRow({ label, value, tone }) {
  return (
    <div className="kv-row">
      <span className="kv-label">{label}</span>
      <span className={`kv-value ${tone ? `kv-${tone}` : ""}`}>{value}</span>
    </div>
  );
}

function StatCard({ label, value, sub, tone = "neutral", onClick }) {
  return (
    <div className={`stat-card stat-${tone} ${onClick ? "stat-clickable" : ""}`} onClick={onClick}>
      <div className="stat-label">{label}</div>
      <div className="stat-value">{value}</div>
      {sub && <div className="stat-sub">{sub}</div>}
    </div>
  );
}

// --- Shared chart tooltip ------------------------------------------------------

function ChartTooltip({ active, payload, label }) {
  if (!active || !payload?.length) return null;
  return (
    <div className="chart-tooltip">
      <div className="chart-tooltip-label">{label}</div>
      {payload.map((entry) => (
        <div key={entry.dataKey} style={{ color: entry.color, fontSize: 13 }}>
          {entry.name}: <strong>{fmtNum(entry.value)}</strong>
        </div>
      ))}
    </div>
  );
}

// --- Constants ----------------------------------------------------------------

const COMPARISON_SERIES_INFO = {
  actual: {
    label: "Actual",
    description: "Real settled price from ibex_actual_prices for each slot of the selected delivery day.",
  },
  baseline: {
    label: "Baseline",
    description: "Rule-based replay value from predict_historical_slots at the day start, before ML correction.",
  },
  ml: {
    label: "ML forecast",
    description: "Model replay forecast for the same day and field, using the latest successful training run.",
  },
  dayahead: {
    label: "Day-ahead",
    description: "Latest published day-ahead market price from ibex_dayahead_history; hourly prices are repeated for 15m charts.",
  },
  profile_forecast: {
    label: "Profile forecast",
    description: "Day-ahead profile pipeline curve built for the selected delivery date from historical price profiles.",
  },
  yesterday: {
    label: "Yesterday baseline",
    description: "Previous day's actual price curve, shifted onto the selected day as a naive comparison baseline.",
  },
};

function ComparisonLegend({ payload, hiddenSeries, onToggle }) {
  if (!payload?.length) return null;
  return (
    <div className="comparison-legend">
      {payload.map((entry) => {
        const key = entry.dataKey;
        const info = COMPARISON_SERIES_INFO[key] ?? { label: entry.value, description: "Comparison chart series." };
        const isHidden = Boolean(hiddenSeries[key]);
        return (
          <button
            key={key}
            type="button"
            className={`comparison-legend-item${isHidden ? " is-hidden" : ""}`}
            onClick={() => onToggle(key)}
            aria-pressed={!isHidden}
            aria-label={`${isHidden ? "Show" : "Hide"} ${info.label}`}
          >
            <span className="comparison-legend-dot" style={{ borderColor: entry.color }}>
              <span style={{ background: entry.color }} />
            </span>
            <span className="comparison-legend-label">{info.label}</span>
            <span className="comparison-legend-help" role="tooltip">
              {info.description}
            </span>
          </button>
        );
      })}
    </div>
  );
}

const SCOPE_OPTIONS = [
  { value: "all_history", label: "Full history" },
  { value: "last_n_days", label: "Last N days" },
  { value: "custom_range", label: "Custom range" },
];

const TRAINING_METHOD_OPTIONS = [
  { value: "gradient_boosting", label: "Gradient Boosting" },
  { value: "random_forest", label: "Random Forest" },
  { value: "ridge", label: "Ridge regression" },
];

const WEEKDAY_LABELS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

const GAP_SOURCE_LABELS = { runs: "Runs", history: "History", both: "Both" };

const STRATEGY_EXPLANATIONS = {
  ml_delta_model: "ML beat the baseline and is correcting the forecast.",
  ml_correction: "ML correction is active and improves the baseline.",
  naive_current_value: "Baseline uses the latest published value.",
  baseline_router: "Baseline router selects the best baseline by horizon.",
  fallback_baseline: "Fallback baseline is active because ML did not beat the baseline in training.",
};

// --- Overview tab -------------------------------------------------------------

function OverviewTab({ health, collector, mlStatus, actions, refresh }) {
  const dbTone = health?.db_ok ? "good" : "bad";
  const schemaTone = health?.schema_ok ? "good" : health ? "bad" : "neutral";
  const colTone = statusTone(collector?.status);
  const mlTone = statusTone(mlStatus?.status);
  const latestRun = collector?.latest_run;
  const schemaIssues = Array.isArray(health?.blocking_issues) ? health.blocking_issues : [];

  return (
    <div className="tab-grid">
      {/* Status strip */}
      <div className="status-strip">
        <StatCard
          label="Database"
          value={health?.db_ok ? "Connected" : "Offline"}
          sub={health?.db_error || "psycopg2 | UTC"}
          tone={dbTone}
        />
        <StatCard
          label="Schema"
          value={health ? (health.schema_ok ? "Compatible" : "Issues found") : "..."}
          sub={health?.schema_summary || "source | history | ML"}
          tone={schemaTone}
        />
        <StatCard
          label="Collector"
          value={collector ? (STATUS_LABELS[collector.status] ?? collector.status) : "..."}
          sub={latestRun ? `Latest: ${fmtAgo(latestRun.started_at)} | +${latestRun.rows_inserted ?? 0} rows` : "No data"}
          tone={colTone}
        />
        <StatCard
          label="ML model"
          value={mlStatus ? (STATUS_LABELS[mlStatus.status] ?? mlStatus.status) : "..."}
          sub={
            mlStatus?.latest_run
              ? `Trained ${fmtAgo(mlStatus.latest_run.finished_at)} | strategy: ${cleanUiText(mlStatus.latest_run.selected_strategy)}`
              : "Not trained yet"
          }
          tone={mlTone}
        />
      </div>

      <div className="two-col">
        {/* Collector info */}
        <Card title="Latest collector run">
          {latestRun ? (
            <>
              <KvRow label="Status" value={<Pill label={latestRun.status} tone={statusTone(latestRun.status)} />} />
              <KvRow label="Started" value={fmtDt(latestRun.started_at)} />
              <KvRow label="Finished" value={fmtDt(latestRun.finished_at)} />
              <KvRow label="Rows added" value={latestRun.rows_inserted ?? "-"} />
              {latestRun.error_message && (
                <div className="error-box">{latestRun.error_message}</div>
              )}
            </>
          ) : (
            <Empty text="Collector has not run yet. Check DB_HOST and environment variables." />
          )}
        </Card>

        {/* ML info */}
        <Card title="ML model status">
          {mlStatus?.latest_run ? (
            <>
              <KvRow label="Status" value={<Pill label={mlStatus.latest_run.status} tone={statusTone(mlStatus.latest_run.status)} />} />
              <KvRow label="Table" value={mlStatus.latest_run.table_name ?? "-"} />
              <KvRow label="Field" value={mlStatus.latest_run.target_field ?? "-"} />
              <KvRow label="Strategy" value={cleanUiText(mlStatus.latest_run.selected_strategy)} />
              <KvRow label="Training finished" value={fmtDt(mlStatus.latest_run.finished_at)} />
              <KvRow label="MAE (ML)" value={renderRunMetricValue(mlStatus.latest_run, "candidate")} />
              <KvRow label="MAE (baseline)" value={renderRunMetricValue(mlStatus.latest_run, "baseline")} />
            </>
          ) : (
            <Empty text='Model has not been trained yet. Open the "Model" tab and click "Train".' />
          )}
        </Card>
      </div>

      {schemaIssues.length > 0 && (
        <Card title="What blocks data loading" subtitle="Compatibility check between the database and API">
          <div style={{ display: "grid", gap: 10 }}>
            {schemaIssues.map((issue, index) => (
              <div key={`${index}-${issue}`} className="error-box">{issue}</div>
            ))}
          </div>
        </Card>
      )}

      {/* Recent tasks */}
      <Card title="Recent background tasks" action={<Btn variant="secondary" small onClick={refresh}>Refresh</Btn>}>
        {actions.length === 0 ? (
          <Empty text="No background tasks yet." />
        ) : (
          <table className="data-table">
            <thead>
              <tr>
                <th>Task</th>
                <th>Status</th>
                <th>Started</th>
                <th>Finished</th>
                <th>Details</th>
              </tr>
            </thead>
            <tbody>
              {actions.slice(0, 10).map((task) => (
                <tr key={task.task_id}>
                  <td>{task.label ?? task.action_type}</td>
                  <td><Pill label={task.status} tone={statusTone(task.status)} /></td>
                  <td>{fmtDt(task.started_at)}</td>
                  <td>{fmtDt(task.finished_at)}</td>
                  <td className="td-muted">{task.error_message || task.result?.message || "-"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
    </div>
  );
}

// --- Forecast tab -------------------------------------------------------------

function ForecastTab({ table }) {
  const [rows, setRows] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [lookback, setLookback] = useState(24);
  const [lookahead, setLookahead] = useState(72);
  const fields = MARKETS[table]?.fields ?? [];
  const defaultField = MARKETS[table]?.defaultField ?? fields[0];
  const [field, setField] = useState(defaultField);

  useEffect(() => { setField(MARKETS[table]?.defaultField ?? fields[0]); }, [table]);

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const data = await api("/api/forecasts/current", { table, lookback_hours: lookback, lookahead_hours: lookahead });
      setRows(data.rows ?? []);
    } catch (e) {
      setError(e.message);
    } finally {
      setLoading(false);
    }
  }, [table, lookback, lookahead]);

  useEffect(() => { load(); }, [load]);

  const chartData = rows.map((r) => ({
    label: fmtSlot(r.time_slot),
    value: r[field] != null ? Number(r[field]) : null,
  }));

  const fieldOptions = fields.map((f) => ({ value: f, label: FIELD_LABELS[f] ?? f }));

  return (
    <div className="tab-grid">
      <Card title="Current market values" subtitle={MARKETS[table]?.label}>
        <div className="toolbar">
          <Select label="Field" value={field} onChange={setField} options={fieldOptions} />
          <Input label="Lookback (h)" type="number" value={lookback} onChange={(v) => setLookback(Number(v))} min={1} max={240} />
          <Input label="Lookahead (h)" type="number" value={lookahead} onChange={(v) => setLookahead(Number(v))} min={1} max={240} />
          <Btn onClick={load} loading={loading} small>Load</Btn>
        </div>
        {error && <Alert message={error} />}
        {loading && <Spinner />}
        {!loading && rows.length === 0 && <Empty text="No data for the selected window." />}
        {!loading && chartData.some((d) => d.value != null) && (
          <div style={{ marginTop: 16 }}>
            <ResponsiveContainer width="100%" height={300}>
              <LineChart data={chartData} margin={{ top: 4, right: 16, bottom: 4, left: 16 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="rgba(85,98,112,0.14)" />
                <XAxis dataKey="label" tick={{ fontSize: 11, fill: "#5f6c7a" }} interval="preserveStartEnd" />
                <YAxis tick={{ fontSize: 11, fill: "#5f6c7a" }} />
                <Tooltip content={<ChartTooltip />} />
                <ReferenceLine x={fmtSlot(new Date().toISOString())} stroke="#c45e2f" strokeDasharray="4 3" label={{ value: "Now", position: "top", fontSize: 11, fill: "#c45e2f" }} />
                <Line type="monotone" dataKey="value" name={FIELD_LABELS[field] ?? field} stroke="#0f766e" strokeWidth={2} dot={false} connectNulls />
              </LineChart>
            </ResponsiveContainer>
          </div>
        )}
      </Card>

      {!loading && rows.length > 0 && (
        <Card title="Values table" flush>
          <table className="data-table">
            <thead>
              <tr>
                <th>Slot</th>
                {fields.map((f) => <th key={f}>{FIELD_LABELS[f] ?? f}</th>)}
                <th>Updated</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.time_slot}>
                  <td className="td-mono">{fmtDt(r.time_slot)}</td>
                  {fields.map((f) => <td key={f}>{fmtNum(r[f])}</td>)}
                  <td className="td-muted">{fmtAgo(r.updated_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      )}
    </div>
  );
}

// --- History tab --------------------------------------------------------------

function HistoryTab({ table }) {
  const [changes, setChanges] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [lookback, setLookback] = useState(24);
  const [lookahead, setLookahead] = useState(72);
  const [slotInput, setSlotInput] = useState("");
  const [slotRows, setSlotRows] = useState([]);
  const [slotLoading, setSlotLoading] = useState(false);
  const [slotError, setSlotError] = useState("");

  const fields = MARKETS[table]?.fields ?? [];

  const loadChanges = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const data = await api("/api/history/changes", { table, lookback_hours: lookback, lookahead_hours: lookahead, limit: 2000 });
      setChanges(data.rows ?? []);
    } catch (e) {
      setError(e.message);
    } finally {
      setLoading(false);
    }
  }, [table, lookback, lookahead]);

  useEffect(() => { loadChanges(); }, [loadChanges]);

  const loadSlot = async () => {
    if (!slotInput) return;
    setSlotLoading(true);
    setSlotError("");
    try {
      const iso = new Date(slotInput + ":00Z").toISOString();
      const data = await api("/api/history/slot", { table, time_slot: iso });
      setSlotRows(data.rows ?? []);
    } catch (e) {
      setSlotError(e.message);
    } finally {
      setSlotLoading(false);
    }
  };

  const realChanges = changes.filter((r) => !r.is_initial && r.changed_count > 0);

  const defaultField = MARKETS[table]?.defaultField ?? fields[0];
  const slotChartData = slotRows.map((r) => ({
    label: fmtDt(r.captured_at),
    value: r[defaultField] != null ? Number(r[defaultField]) : null,
  }));

  return (
    <div className="tab-grid">
      <Card title="Change history" subtitle={MARKETS[table]?.label}>
        <div className="toolbar">
          <Input label="Lookback (h)" type="number" value={lookback} onChange={(v) => setLookback(Number(v))} min={1} max={240} />
          <Input label="Lookahead (h)" type="number" value={lookahead} onChange={(v) => setLookahead(Number(v))} min={1} max={240} />
          <Btn onClick={loadChanges} loading={loading} small>Load</Btn>
        </div>
        <div style={{ marginBottom: 12, fontSize: 13, color: "#64717d" }}>
          Total rows: <strong>{changes.length}</strong> | changes: <strong>{realChanges.length}</strong>
        </div>
        {error && <Alert message={error} />}
        {loading && <Spinner />}
        {!loading && realChanges.length === 0 && <Empty text="No changes in the selected period." />}
        {!loading && realChanges.length > 0 && (
          <table className="data-table">
            <thead>
              <tr>
                <th>Slot</th>
                <th>Captured</th>
                <th>Changed fields</th>
                <th>Details</th>
              </tr>
            </thead>
            <tbody>
              {realChanges.slice(0, 200).map((r) => (
                <tr key={`${r.time_slot}-${r.captured_at}-${r.id}`}>
                  <td className="td-mono">{fmtSlot(r.time_slot)}</td>
                  <td className="td-muted">{fmtDt(r.captured_at)}</td>
                  <td>
                    {r.changed_fields?.filter((f) => f !== "initial_snapshot").map((f) => (
                      <Pill key={f} label={FIELD_LABELS[f] ?? f} tone="warn" small />
                    ))}
                  </td>
                  <td>
                    {(r.change_details ?? []).map((d) => (
                      <span key={d.field} className="change-detail">
                        {FIELD_LABELS[d.field] ?? d.field}: {fmtNum(d.old)}{" -> "}{fmtNum(d.new)}
                      </span>
                    ))}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>

      <Card title="Slot evolution" subtitle="Select a slot to see how the value changed">
        <div className="toolbar">
          <Input label="Slot (UTC, example: 2026-05-21T12:00)" type="datetime-local" value={slotInput} onChange={setSlotInput} />
          <Btn onClick={loadSlot} loading={slotLoading} small disabled={!slotInput}>Show</Btn>
        </div>
        {slotError && <Alert message={slotError} />}
        {slotLoading && <Spinner />}
        {!slotLoading && slotRows.length === 0 && slotInput && <Empty text="No data for this slot." />}
        {!slotLoading && slotRows.length > 0 && (
          <>
            <div style={{ marginBottom: 8, fontSize: 13, color: "#64717d" }}>
              Versions: <strong>{slotRows.length}</strong> | field: <strong>{FIELD_LABELS[defaultField] ?? defaultField}</strong>
            </div>
            <ResponsiveContainer width="100%" height={240}>
              <LineChart data={slotChartData} margin={{ top: 4, right: 16, bottom: 4, left: 16 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="rgba(85,98,112,0.14)" />
                <XAxis dataKey="label" tick={{ fontSize: 10, fill: "#5f6c7a" }} interval="preserveStartEnd" />
                <YAxis tick={{ fontSize: 11, fill: "#5f6c7a" }} />
                <Tooltip content={<ChartTooltip />} />
                <Line type="stepAfter" dataKey="value" name={FIELD_LABELS[defaultField] ?? defaultField} stroke="#315d8b" strokeWidth={2} dot={{ r: 3 }} connectNulls />
              </LineChart>
            </ResponsiveContainer>
            <table className="data-table" style={{ marginTop: 12 }}>
              <thead>
                <tr>
                  <th>Captured</th>
                  {fields.map((f) => <th key={f}>{FIELD_LABELS[f] ?? f}</th>)}
                </tr>
              </thead>
              <tbody>
                {slotRows.map((r) => (
                  <tr key={r.id}>
                    <td className="td-muted">{fmtDt(r.captured_at)}</td>
                    {fields.map((f) => (
                      <td key={f} className={r.changed_fields?.includes(f) ? "td-changed" : ""}>{fmtNum(r[f])}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </>
        )}
      </Card>
    </div>
  );
}

// --- Gap Timeline component ---------------------------------------------------

function GapTimeline({ gapsData }) {
  const gaps = gapsData?.gaps ?? [];
  if (!gaps.length) {
    return <div className="gap-timeline-empty">No gaps detected - data collection is continuous.</div>;
  }

  const allStarts = gaps.map((g) => new Date(g.gap_start).getTime());
  const allEnds = gaps.map((g) => new Date(g.gap_end).getTime());
  const rangeStart = Math.min(...allStarts);
  const rangeEnd = Math.max(...allEnds);
  const rangeDuration = rangeEnd - rangeStart || 1;

  return (
    <div className="gap-timeline">
      <div className="gap-timeline-meta">
        {gaps.length} gap(s) | threshold {Math.round(gapsData.gap_threshold_seconds / 60)} min
      </div>
      <div className="gap-timeline-bar-wrap">
        <div className="gap-timeline-bar">
          {gaps.map((gap, i) => {
            const gs = new Date(gap.gap_start).getTime();
            const ge = new Date(gap.gap_end).getTime();
            const left = ((gs - rangeStart) / rangeDuration) * 100;
            const width = Math.max(((ge - gs) / rangeDuration) * 100, 0.4);
            const hours = (gap.duration_seconds / 3600).toFixed(1);
            const tone = gap.detected_by === "both" ? "gap-both" : gap.detected_by === "runs" ? "gap-runs" : "gap-hist";
            return (
              <div
                key={i}
                className={`gap-segment ${tone}`}
                style={{ left: `${left}%`, width: `${width}%` }}
                title={`${fmtDt(gap.gap_start)} - ${fmtDt(gap.gap_end)} (${hours} h, ${GAP_SOURCE_LABELS[gap.detected_by] ?? gap.detected_by})`}
              />
            );
          })}
        </div>
      </div>
      <div className="gap-timeline-dates">
        <span>{fmtDt(gaps[0].gap_start)}</span>
        <span>{fmtDt(gaps[gaps.length - 1].gap_end)}</span>
      </div>
      <table className="data-table" style={{ marginTop: 12 }}>
        <thead>
          <tr><th>Gap start</th><th>Gap end</th><th>Duration</th><th>Source</th></tr>
        </thead>
        <tbody>
          {gaps.map((gap, i) => (
            <tr key={i}>
              <td className="td-mono">{fmtDt(gap.gap_start)}</td>
              <td className="td-mono">{fmtDt(gap.gap_end)}</td>
              <td>{Math.round(gap.duration_seconds / 3600)} h {Math.round((gap.duration_seconds % 3600) / 60)} min</td>
              <td><Pill label={GAP_SOURCE_LABELS[gap.detected_by] ?? gap.detected_by} tone={gap.detected_by === "both" ? "bad" : "warn"} /></td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

// --- Coverage bar chart -------------------------------------------------------

function CoverageBar({ data, labels, title }) {
  if (!data?.length) return null;
  const max = Math.max(...data, 1);
  return (
    <div className="coverage-chart">
      <div className="coverage-title">{title}</div>
      <div className="coverage-bars">
        {data.map((v, i) => (
          <div key={i} className="coverage-col">
            <div className="coverage-bar-wrap">
              <div className="coverage-bar-fill" style={{ height: `${(v / max) * 100}%` }} title={`${v}`} />
            </div>
            <div className="coverage-label">{labels ? labels[i] : i}</div>
          </div>
        ))}
      </div>
    </div>
  );
}

// --- Dataset tab -------------------------------------------------------------

function DatasetTab({ table }) {
  const defaultField = MARKETS[table]?.defaultField ?? "last_price";
  const [form, setForm] = useState({
    target_field: defaultField,
    dataset_scope: "all_history",
    dataset_days: "",
    dataset_start_utc: "",
    dataset_end_utc: "",
  });
  const [gapsData, setGapsData] = useState(null);
  const [preview, setPreview] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  const buildParams = () => {
    const p = { table, target_field: form.target_field, dataset_scope: form.dataset_scope };
    if (form.dataset_scope === "last_n_days" && form.dataset_days) p.dataset_days = form.dataset_days;
    if (form.dataset_scope === "custom_range") {
      if (form.dataset_start_utc) p.dataset_start_utc = new Date(form.dataset_start_utc + ":00Z").toISOString();
      if (form.dataset_end_utc) p.dataset_end_utc = new Date(form.dataset_end_utc + ":00Z").toISOString();
    }
    return p;
  };

  const load = async () => {
    setLoading(true);
    setError("");
    try {
      const params = buildParams();
      const gapParams = { table };
      if (params.dataset_start_utc) gapParams.dataset_start_utc = params.dataset_start_utc;
      if (params.dataset_end_utc) gapParams.dataset_end_utc = params.dataset_end_utc;
      const [g, p] = await Promise.all([
        api("/api/dataset/gaps", gapParams),
        api("/api/dataset/preview", params),
      ]);
      setGapsData(g);
      setPreview(p);
    } catch (e) {
      setError(e.message);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    setForm((f) => ({ ...f, target_field: MARKETS[table]?.defaultField ?? "last_price" }));
  }, [table]);

  useEffect(() => { load(); }, [table]);

  const fieldOptions = (MARKETS[table]?.fields ?? []).map((f) => ({ value: f, label: FIELD_LABELS[f] ?? f }));
  const ga = preview?.gap_analysis;
  const cov = preview?.coverage;
  const summary = preview?.summary;
  const ready = preview?.ready_for_training;

  return (
    <div className="tab-grid">
      {/* Config form */}
      <Card title="Dataset setup">
        <div className="toolbar">
          <Select label="Target field" value={form.target_field} onChange={(v) => setForm((f) => ({ ...f, target_field: v }))} options={fieldOptions} />
          <Select label="Range" value={form.dataset_scope} onChange={(v) => setForm((f) => ({ ...f, dataset_scope: v }))} options={SCOPE_OPTIONS} />
          {form.dataset_scope === "last_n_days" && (
            <Input label="Days" type="number" value={form.dataset_days} onChange={(v) => setForm((f) => ({ ...f, dataset_days: v }))} min={1} max={3650} />
          )}
          {form.dataset_scope === "custom_range" && (
            <>
              <Input label="From (UTC)" type="datetime-local" value={form.dataset_start_utc} onChange={(v) => setForm((f) => ({ ...f, dataset_start_utc: v }))} />
              <Input label="To (UTC)" type="datetime-local" value={form.dataset_end_utc} onChange={(v) => setForm((f) => ({ ...f, dataset_end_utc: v }))} />
            </>
          )}
          <Btn onClick={load} loading={loading} small>Refresh</Btn>
        </div>
        {error && <Alert message={error} />}
      </Card>

      {/* Gap timeline */}
      <Card title="Gap timeline" subtitle="Red segments mark periods with no data collection">
        {loading && <Spinner />}
        {!loading && gapsData && <GapTimeline gapsData={gapsData} />}
      </Card>

      {/* Classification stats + coverage */}
      {!loading && preview && (
        <div className="two-col">
          <Card title="Slot classification">
            {ga ? (
              <>
                <div className="slot-counts">
                  <div className="slot-count-row slot-clean">
                    <span className="slot-count-label">Clean</span>
                    <span className="slot-count-num">{ga.slot_counts?.clean ?? 0}</span>
                  </div>
                  <div className="slot-count-row slot-target-corrupt">
                    <span className="slot-count-label">Target inside gap</span>
                    <span className="slot-count-num">{ga.slot_counts?.target_corrupt ?? 0}</span>
                  </div>
                  <div className="slot-count-row slot-hist-corrupt">
                    <span className="slot-count-label">History corrupted</span>
                    <span className="slot-count-num">{ga.slot_counts?.history_corrupt ?? 0}</span>
                  </div>
                </div>
                <div style={{ marginTop: 16, borderTop: "1px solid rgba(85,98,112,0.12)", paddingTop: 12 }}>
                  <KvRow label="Total slots" value={ga.total_slots} />
                  <KvRow label="Usable" value={ga.usable_slots} tone="good" />
                  <KvRow label="Excluded" value={ga.excluded_slots} tone={ga.excluded_slots > 0 ? "bad" : "neutral"} />
                  {ga.rows_lost_to_gaps > 0 && (
                    <KvRow label="~Rows lost" value={`~${ga.rows_lost_to_gaps}`} tone="warn" />
                  )}
                  {ga.usable_rows_estimate != null && (
                    <KvRow label="~Usable rows" value={`~${ga.usable_rows_estimate}`} tone="good" />
                  )}
                </div>
              </>
            ) : (
              <Empty text="No classification data." />
            )}
          </Card>

          <Card title="Schedule coverage">
            {cov ? (
              <>
                <CoverageBar data={cov.by_weekday} labels={WEEKDAY_LABELS} title="By weekday" />
                <CoverageBar
                  data={cov.by_hour}
                  labels={Array.from({ length: 24 }, (_, i) => (i % 6 === 0 ? `${i}h` : ""))}
                  title="By hour of day (UTC)"
                />
              </>
            ) : (
              <Empty text="No coverage data." />
            )}
          </Card>
        </div>
      )}

      {/* Summary & verdict */}
      {!loading && preview && (
        <Card title="Summary: training readiness">
          <div className={`dataset-verdict ${ready ? "verdict-ready" : "verdict-blocked"}`}>
            {ready ? "Dataset is ready for training" : `Dataset is not ready: ${preview.message}`}
          </div>
          {summary && (
            <div style={{ marginTop: 16 }}>
              <KvRow label="Rows (total)" value={summary.filtered_rows} />
              <KvRow label="Unique slots" value={summary.filtered_slots} />
              <KvRow label="Training rows" value={summary.train_rows} />
              <KvRow label="Test rows" value={summary.test_rows} />
              <KvRow label="Minimum rows" value={summary.min_train_rows} />
              <KvRow label="Minimum slots" value={summary.min_unique_slots} />
              <KvRow label="Data window from" value={fmtDt(summary.filtered_window_start_utc)} />
              <KvRow label="Data window to" value={fmtDt(summary.filtered_window_end_utc)} />
            </div>
          )}
        </Card>
      )}
    </div>
  );
}

// --- Training result detail ---------------------------------------------------

function TrainingResultCard({ task }) {
  if (!task) return null;
  const r = task.result;
  const metrics = r?.training_result?.metrics ?? r?.metrics;
  const rawStrategy = r?.training_result?.selected_strategy ?? r?.selected_strategy ?? r?.training_result?.status;
  const strategy = cleanUiText(rawStrategy, "");
  const explanation = strategy ? (STRATEGY_EXPLANATIONS[strategy] ?? strategy) : null;

  return (
    <div>
      <div className="training-strategy-label">
        {strategy ? strategy : (task.status === "running" ? "Training in progress..." : "-")}
      </div>
      {explanation && <div className="training-strategy-desc">{explanation}</div>}

      {task.status === "running" && (
        <div style={{ display: "flex", alignItems: "center", gap: 10, marginTop: 12 }}>
          <Spinner />
          <span style={{ color: "#64717d", fontSize: 13 }}>Training is running...</span>
        </div>
      )}

      {task.error_message && (
        <div className="error-box" style={{ marginTop: 12 }}>{task.error_message}</div>
      )}

      {metrics && (
        <div className="metrics-strip" style={{ marginTop: 16 }}>
          <StatCard label="MAE ML" value={fmtNum(metrics.candidate_mae_final, 2)} tone="neutral" />
          <StatCard label="MAE Baseline" value={fmtNum(metrics.baseline_mae_final, 2)} tone="neutral" />
          <StatCard
            label="MAE improvement"
            value={fmtNum(metrics.mae_improvement_vs_baseline, 2)}
            tone={metrics.mae_improvement_vs_baseline > 0 ? "good" : "bad"}
          />
          <StatCard label="RMSE ML" value={fmtNum(metrics.candidate_rmse_final, 2)} tone="neutral" />
        </div>
      )}

      {r?.training_result?.feature_importances?.length > 0 && (
        <div style={{ marginTop: 16 }}>
          <div style={{ fontWeight: 600, marginBottom: 8, fontSize: 13 }}>Feature importance (top 10)</div>
          {r.training_result.feature_importances.slice(0, 10).map((fi) => (
            <div key={fi.feature} className="feature-importance-row">
              <span className="feature-name">{fi.feature}</span>
              <div className="feature-bar-wrap">
                <div
                  className="feature-bar-fill"
                  style={{
                    width: `${Math.max(0, (fi.importance_mean / (r.training_result.feature_importances[0]?.importance_mean || 1)) * 100)}%`,
                  }}
                />
              </div>
              <span className="feature-score">{fmtNum(fi.importance_mean, 4)}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

// --- Training tab -------------------------------------------------------------

function TrainingTab({ table, mlStatus, refresh }) {
  const defaultField = MARKETS[table]?.defaultField ?? "last_price";
  const [method, setMethod] = useState("gradient_boosting");
  const [scope, setScope] = useState("all_history");
  const [days, setDays] = useState("");
  const [preview, setPreview] = useState(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [taskId, setTaskId] = useState(null);
  const [task, setTask] = useState(null);
  const [training, setTraining] = useState(false);
  const [trainError, setTrainError] = useState("");
  const [runs, setRuns] = useState([]);
  const [runsLoading, setRunsLoading] = useState(false);
  const [compareIds, setCompareIds] = useState([]);

  const loadPreview = async () => {
    setPreviewLoading(true);
    try {
      const params = { table, target_field: defaultField, dataset_scope: scope };
      if (scope === "last_n_days" && days) params.dataset_days = days;
      const data = await api("/api/dataset/preview", params);
      setPreview(data);
    } catch (_) {
      setPreview(null);
    } finally {
      setPreviewLoading(false);
    }
  };

  useEffect(() => { loadPreview(); }, [table, scope, days]);

  const loadRuns = async () => {
    setRunsLoading(true);
    try {
      const data = await api("/api/ml/runs", { table, target_field: defaultField, limit: 15 });
      setRuns(data.rows ?? []);
    } catch (_) {
      setRuns([]);
    } finally {
      setRunsLoading(false);
    }
  };

  useEffect(() => { loadRuns(); }, [table]);

  useEffect(() => {
    if (!taskId) return;
    let active = true;
    const poll = async () => {
      if (!active) return;
      try {
        const data = await api(`/api/actions/${taskId}`);
        setTask(data);
        if (!["running", "queued"].includes(data.status)) {
          refresh();
          loadRuns();
          return;
        }
      } catch (_) {}
      if (active) setTimeout(poll, 3000);
    };
    poll();
    return () => { active = false; };
  }, [taskId]);

  const handleTrain = async () => {
    setTraining(true);
    setTrainError("");
    setTask(null);
    try {
      const body = { table, target_field: defaultField, training_method: method, dataset_scope: scope };
      if (scope === "last_n_days" && days) body.dataset_days = Number(days);
      const resp = await post("/api/actions/ml/train-once", body);
      setTaskId(resp.task_id);
      setTask(resp);
    } catch (e) {
      setTrainError(e.message);
    } finally {
      setTraining(false);
    }
  };

  const readyForTraining = preview?.ready_for_training;
  const taskRunning = task && ["running", "queued"].includes(task.status);

  const toggleCompare = (id) => {
    setCompareIds((prev) =>
      prev.includes(id) ? prev.filter((x) => x !== id) : prev.length < 2 ? [...prev, id] : [prev[1], id]
    );
  };

  const compareRuns = compareIds.map((id) => runs.find((r) => r.id === id)).filter(Boolean);

  return (
    <div className="tab-grid">
      <div className="two-col">
        {/* Training form */}
        <Card title="Start training">
          <div className="toolbar">
            <Select label="Method" value={method} onChange={setMethod} options={TRAINING_METHOD_OPTIONS} />
            <Select label="Range" value={scope} onChange={setScope} options={SCOPE_OPTIONS} />
            {scope === "last_n_days" && (
              <Input label="Days" type="number" value={days} onChange={setDays} min={1} max={3650} />
            )}
          </div>

          {/* Dataset readiness */}
          {previewLoading && <div style={{ fontSize: 13, color: "#64717d", marginTop: 8 }}>Checking dataset...</div>}
          {!previewLoading && preview && (
            <div className={`dataset-verdict ${readyForTraining ? "verdict-ready" : "verdict-blocked"}`} style={{ margin: "12px 0" }}>
              {readyForTraining
                ? `Dataset ready | ~${preview.gap_analysis?.usable_rows_estimate ?? preview.summary?.filtered_rows ?? "?"} rows | ${preview.gap_analysis?.usable_slots ?? preview.summary?.filtered_slots ?? "?"} slots`
                : preview.message || "Dataset not ready"}
            </div>
          )}

          <div style={{ display: "flex", gap: 12, alignItems: "center", flexWrap: "wrap" }}>
            <Btn
              onClick={handleTrain}
              loading={training}
              disabled={!readyForTraining || training || taskRunning}
            >
              Train
            </Btn>
            {taskRunning && <span style={{ fontSize: 13, color: "#64717d" }}>Task {taskId?.slice(0, 8)} is running...</span>}
            {trainError && <span style={{ fontSize: 13, color: "#b1492f" }}>{trainError}</span>}
          </div>
        </Card>

        {/* Current ML status */}
        <Card title="Active model">
          {mlStatus?.latest_run ? (
            <>
              <KvRow label="Strategy" value={cleanUiText(mlStatus.latest_run.selected_strategy)} />
              <KvRow label="Method" value={cleanUiText(mlStatus.latest_run.candidate_model_name)} />
              <KvRow label="Trained at" value={fmtDt(mlStatus.latest_run.finished_at)} />
              {mlStatus.latest_run.metrics_json && (
                <>
                  <KvRow label="MAE ML" value={renderRunMetricValue(mlStatus.latest_run, "candidate", 2)} />
                  <KvRow label="MAE Baseline" value={renderRunMetricValue(mlStatus.latest_run, "baseline", 2)} />
                  <KvRow
                    label="Improvement"
                    value={renderRunMetricValue(mlStatus.latest_run, "improvement", 2)}
                    tone={runImprovementTone(mlStatus.latest_run)}
                  />
                </>
              )}
            </>
          ) : (
            <Empty text="The model has not been trained yet." />
          )}
        </Card>
      </div>

      {/* Task result */}
      {task && (
        <Card title={`Result: ${task.label ?? task.action_type}`} subtitle={`Task ${task.task_id?.slice(0, 8)}`}>
          <div style={{ marginBottom: 12 }}>
            <Pill label={task.status} tone={statusTone(task.status)} />
            {task.finished_at && <span style={{ marginLeft: 12, fontSize: 12, color: "#64717d" }}>finished {fmtDt(task.finished_at)}</span>}
          </div>
          <TrainingResultCard task={task} />
        </Card>
      )}

      {/* Training history */}
      <Card
        title="Training history"
        subtitle="Select up to two runs to compare"
        action={<Btn variant="secondary" small onClick={loadRuns} loading={runsLoading}>Refresh</Btn>}
        flush
      >
        {runsLoading && <div style={{ padding: 16 }}><Spinner /></div>}
        {!runsLoading && runs.length === 0 && <div style={{ padding: 16 }}><Empty text="No training runs yet." /></div>}
        {!runsLoading && runs.length > 0 && (
          <table className="data-table">
            <thead>
              <tr>
                <th></th>
                <th>#</th>
                <th>Status</th>
                <th>Strategy</th>
                <th>Method</th>
                <th>Train / Test</th>
                <th>MAE ML</th>
                <th>MAE Base</th>
                <th>Improvement</th>
                <th>Finished</th>
              </tr>
            </thead>
            <tbody>
              {runs.map((r) => {
                const selected = compareIds.includes(r.id);
                return (
                  <tr key={r.id} className={selected ? "tr-selected" : ""} style={{ cursor: "pointer" }} onClick={() => toggleCompare(r.id)}>
                    <td><input type="checkbox" checked={selected} onChange={() => toggleCompare(r.id)} onClick={(e) => e.stopPropagation()} /></td>
                    <td className="td-muted">{r.id}</td>
                    <td><Pill label={r.status} tone={statusTone(r.status)} /></td>
                    <td style={{ fontSize: 12 }}>{cleanUiText(r.selected_strategy)}</td>
                    <td style={{ fontSize: 12 }}>{cleanUiText(r.candidate_model_name)}</td>
                    <td className="td-muted">{r.train_rows ?? "-"} / {r.test_rows ?? "-"}</td>
                    <td>{renderRunMetricValue(r, "candidate", 2)}</td>
                    <td>{renderRunMetricValue(r, "baseline", 2)}</td>
                    <td>{renderRunMetricValue(r, "improvement", 2)}</td>
                    <td className="td-muted">{fmtDt(r.finished_at)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </Card>

      {/* Comparison panel */}
      {compareRuns.length === 2 && (
        <Card title={`Comparison: #${compareRuns[0].id} vs #${compareRuns[1].id}`}>
          <div className="two-col">
            {compareRuns.map((r) => {
              const m = r.metrics_json;
              return (
                <div key={r.id}>
                  <div style={{ fontWeight: 700, marginBottom: 8 }}>Run #{r.id}</div>
                  <KvRow label="Status" value={<Pill label={r.status} tone={statusTone(r.status)} />} />
                  <KvRow label="Strategy" value={cleanUiText(r.selected_strategy)} />
                  <KvRow label="Method" value={cleanUiText(r.candidate_model_name)} />
                  <KvRow label="Train rows" value={r.train_rows ?? "-"} />
                  <KvRow label="Test rows" value={r.test_rows ?? "-"} />
                  {m && (
                    <>
                      <KvRow label="MAE ML" value={renderRunMetricValue(r, "candidate", 2)} />
                      <KvRow label="MAE Base" value={renderRunMetricValue(r, "baseline", 2)} />
                      <KvRow label="Improvement" value={renderRunMetricValue(r, "improvement", 2)} tone={runImprovementTone(r)} />
                    </>
                  )}
                  <KvRow label="Finished" value={fmtDt(r.finished_at)} />
                </div>
              );
            })}
          </div>
        </Card>
      )}
    </div>
  );
}

// --- Model tab ----------------------------------------------------------------

function ModelTab({ table, mlStatus, refresh }) {
  const defaultField = MARKETS[table]?.defaultField ?? "last_price";
  const [trainMsg, setTrainMsg] = useState("");
  const [trainLoading, setTrainLoading] = useState(false);
  const [predictions, setPredictions] = useState([]);
  const [predLoading, setPredLoading] = useState(false);
  const [predError, setPredError] = useState("");
  const [replayDate, setReplayDate] = useState("");
  const [replayRows, setReplayRows] = useState([]);
  const [replayMetrics, setReplayMetrics] = useState(null);
  const [replayLoading, setReplayLoading] = useState(false);
  const [replayError, setReplayError] = useState("");

  const loadPredictions = useCallback(async () => {
    setPredLoading(true);
    setPredError("");
    try {
      const data = await api("/api/ml/predictions/current", {
        table,
        target_field: defaultField,
        lookahead_hours: 72,
      });
      setPredictions(data.rows ?? []);
    } catch (e) {
      setPredError(e.message);
    } finally {
      setPredLoading(false);
    }
  }, [table, defaultField]);

  useEffect(() => { loadPredictions(); }, [loadPredictions]);

  const handleTrain = async () => {
    setTrainLoading(true);
    setTrainMsg("");
    try {
      const resp = await post("/api/actions/ml/train-once", {
        table,
        target_field: defaultField,
        training_method: "ridge",
      });
      setTrainMsg(`Task started: ${resp.task_id}`);
      refresh();
    } catch (e) {
      setTrainMsg(`Error: ${e.message}`);
    } finally {
      setTrainLoading(false);
    }
  };

  const handleReplay = async () => {
    if (!replayDate) return;
    setReplayLoading(true);
    setReplayError("");
    try {
      const iso = new Date(replayDate + ":00Z").toISOString();
      const data = await api("/api/ml/predictions/replay", {
        table,
        target_field: defaultField,
        as_of_utc: iso,
        lookahead_hours: 72,
      });
      setReplayRows(data.rows ?? []);
      setReplayMetrics(data.replay_metrics ?? null);
    } catch (e) {
      setReplayError(e.message);
    } finally {
      setReplayLoading(false);
    }
  };

  const latestRun = mlStatus?.latest_run;

  const predChartData = predictions.map((r) => ({
    label: fmtSlot(r.time_slot),
    baseline: r.baseline_predicted_final_value != null ? Number(r.baseline_predicted_final_value) : null,
    ml: r.model_predicted_final_value != null ? Number(r.model_predicted_final_value) : null,
    active: r.selected_predicted_final_value != null ? Number(r.selected_predicted_final_value) : null,
  }));

  const replayChartData = replayRows.map((r) => ({
    label: fmtSlot(r.time_slot),
    baseline: r.baseline_predicted_final_value != null ? Number(r.baseline_predicted_final_value) : null,
    ml: r.model_predicted_final_value != null ? Number(r.model_predicted_final_value) : null,
    actual: r.actual_final_value != null ? Number(r.actual_final_value) : null,
  }));

  return (
    <div className="tab-grid">
      <div className="two-col">
        {/* ML Status */}
        <Card title="Model status">
          {latestRun ? (
            <>
              <KvRow label="Status" value={<Pill label={latestRun.status} tone={statusTone(latestRun.status)} />} />
              <KvRow label="Strategy" value={cleanUiText(latestRun.selected_strategy)} />
              <KvRow label="Training method" value={cleanUiText(latestRun.candidate_model_name)} />
              <KvRow label="Training rows" value={latestRun.train_rows ?? "-"} />
              <KvRow label="Test rows" value={latestRun.test_rows ?? "-"} />
              {latestRun.metrics_json && (
                <>
                  <KvRow label="MAE ML" value={renderRunMetricValue(latestRun, "candidate")} />
                  <KvRow label="MAE Baseline" value={renderRunMetricValue(latestRun, "baseline")} />
                  <KvRow label="Improvement" value={renderRunMetricValue(latestRun, "improvement")} tone={runImprovementTone(latestRun)} />
                </>
              )}
              <KvRow label="Finished" value={fmtDt(latestRun.finished_at)} />
            </>
          ) : (
            <Empty text="The model has not been trained yet." />
          )}
        </Card>

        {/* Train */}
        <Card title="Model training">
          <p style={{ margin: "0 0 16px", color: "#64717d", fontSize: 14, lineHeight: 1.6 }}>
            Start training on the full accumulated history. The current method is Ridge regression.
            Training will take a few minutes, and the status will appear in the Background tasks block on the Overview tab.
          </p>
          <div style={{ display: "flex", gap: 12, alignItems: "center", flexWrap: "wrap" }}>
            <Btn onClick={handleTrain} loading={trainLoading} disabled={trainLoading}>
              Train now
            </Btn>
            {trainMsg && (
              <span style={{ fontSize: 13, color: trainMsg.startsWith("Error") ? "#b1492f" : "#0a6b54" }}>
                {trainMsg}
              </span>
            )}
          </div>
        </Card>
      </div>

      {/* Current predictions */}
      <Card
        title="Current forecast"
        subtitle={`${MARKETS[table]?.label} | ${FIELD_LABELS[defaultField] ?? defaultField}`}
        action={<Btn variant="secondary" small onClick={loadPredictions} loading={predLoading}>Refresh</Btn>}
      >
        {predError && <Alert message={predError} />}
        {predLoading && <Spinner />}
        {!predLoading && predictions.length === 0 && (
          <Empty text="No forecast is available. Either the model is not trained yet, or there is no history in the selected window." />
        )}
        {!predLoading && predChartData.some((d) => d.active != null) && (
          <ResponsiveContainer width="100%" height={300}>
            <LineChart data={predChartData} margin={{ top: 4, right: 16, bottom: 4, left: 16 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="rgba(85,98,112,0.14)" />
              <XAxis dataKey="label" tick={{ fontSize: 11, fill: "#5f6c7a" }} interval="preserveStartEnd" />
              <YAxis tick={{ fontSize: 11, fill: "#5f6c7a" }} />
              <Tooltip content={<ChartTooltip />} />
              <Legend />
              <Line type="monotone" dataKey="baseline" name="Baseline" stroke="#826046" strokeWidth={1.5} dot={false} strokeDasharray="5 4" connectNulls />
              <Line type="monotone" dataKey="ml" name="ML forecast" stroke="#315d8b" strokeWidth={1.5} dot={false} connectNulls />
              <Line type="monotone" dataKey="active" name="Active forecast" stroke="#0f766e" strokeWidth={2.5} dot={false} connectNulls />
            </LineChart>
          </ResponsiveContainer>
        )}
      </Card>

      {/* Replay */}
      <Card title="Quality check (Replay)" subtitle="Choose a timestamp and see how accurate the forecast was">
        <div className="toolbar">
          <Input label="Timestamp (UTC)" type="datetime-local" value={replayDate} onChange={setReplayDate} />
          <Btn onClick={handleReplay} loading={replayLoading} small disabled={!replayDate}>Run</Btn>
        </div>
        {replayError && <Alert message={replayError} />}
        {replayLoading && <Spinner />}
        {!replayLoading && replayMetrics && (
          <div className="metrics-strip">
            <StatCard label="Rows with actuals" value={replayMetrics.rows_with_actuals ?? "-"} tone="neutral" />
            <StatCard label="MAE Baseline" value={fmtNum(replayMetrics.baseline_mae_final)} tone="neutral" />
            <StatCard label="MAE ML" value={fmtNum(replayMetrics.model_mae_final)} tone="neutral" />
            <StatCard label="Improvement" value={fmtNum(replayMetrics.mae_improvement_vs_baseline)} tone={replayMetrics.mae_improvement_vs_baseline > 0 ? "good" : "bad"} />
          </div>
        )}
        {!replayLoading && replayChartData.length > 0 && (
          <div style={{ marginTop: 16 }}>
            <ResponsiveContainer width="100%" height={280}>
              <LineChart data={replayChartData} margin={{ top: 4, right: 16, bottom: 4, left: 16 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="rgba(85,98,112,0.14)" />
                <XAxis dataKey="label" tick={{ fontSize: 11, fill: "#5f6c7a" }} interval="preserveStartEnd" />
                <YAxis tick={{ fontSize: 11, fill: "#5f6c7a" }} />
                <Tooltip content={<ChartTooltip />} />
                <Legend />
                <Line type="monotone" dataKey="actual" name="Actual" stroke="#161f28" strokeWidth={2} dot={false} connectNulls />
                <Line type="monotone" dataKey="baseline" name="Baseline" stroke="#826046" strokeWidth={1.5} dot={false} strokeDasharray="5 4" connectNulls />
                <Line type="monotone" dataKey="ml" name="ML forecast" stroke="#315d8b" strokeWidth={1.5} dot={false} connectNulls />
              </LineChart>
            </ResponsiveContainer>
          </div>
        )}
      </Card>
    </div>
  );
}

// --- System tab ---------------------------------------------------------------

function SystemTab({ actions, refresh }) {
  const [runs, setRuns] = useState([]);
  const [runsLoading, setRunsLoading] = useState(false);
  const [runsError, setRunsError] = useState("");
  const [actionMsg, setActionMsg] = useState("");
  const [actionLoading, setActionLoading] = useState("");

  const loadRuns = useCallback(async () => {
    setRunsLoading(true);
    setRunsError("");
    try {
      const data = await api("/api/collector/runs", { limit: 50 });
      setRuns(data.rows ?? []);
    } catch (e) {
      setRuns([]);
      setRunsError(e.message);
    } finally {
      setRunsLoading(false);
    }
  }, []);

  useEffect(() => { loadRuns(); }, [loadRuns]);

  const triggerCollector = async () => {
    setActionLoading("collector");
    setActionMsg("");
    try {
      const resp = await post("/api/actions/collector/run-once");
      setActionMsg(`Collector started: ${resp.task_id}`);
      refresh();
    } catch (e) {
      setActionMsg(`Error: ${e.message}`);
    } finally {
      setActionLoading("");
    }
  };

  const triggerPredict = async () => {
    setActionLoading("predict");
    setActionMsg("");
    try {
      const resp = await post("/api/actions/ml/predict-current", {
        table: "ibex_during_15",
        target_field: "last_price",
        lookahead_hours: 72,
      });
      setActionMsg(`Forecast generated: ${resp.task_id}`);
      refresh();
    } catch (e) {
      setActionMsg(`Error: ${e.message}`);
    } finally {
      setActionLoading("");
    }
  };

  return (
    <div className="tab-grid">
      {/* Manual actions */}
      <Card title="Manual actions">
        <div className="action-row">
          <div className="action-block">
            <div className="action-block-title">Run collector cycle</div>
            <div className="action-block-desc">One forced cycle that writes history from the source tables.</div>
            <Btn onClick={triggerCollector} loading={actionLoading === "collector"} disabled={!!actionLoading}>
              Run Collector
            </Btn>
          </div>
          <div className="action-block">
            <div className="action-block-title">Generate forecast</div>
            <div className="action-block-desc">One run of the current predictions for ibex_during_15 | last_price.</div>
            <Btn onClick={triggerPredict} loading={actionLoading === "predict"} disabled={!!actionLoading}>
              Generate forecast
            </Btn>
          </div>
        </div>
        {actionMsg && (
          <div style={{ marginTop: 12, fontSize: 13, color: actionMsg.startsWith("Error") ? "#b1492f" : "#0a6b54" }}>
            {actionMsg}
          </div>
        )}
      </Card>

      {/* Collector runs */}
      <Card title="Collector run history" action={<Btn variant="secondary" small onClick={loadRuns} loading={runsLoading}>Refresh</Btn>} flush>
        {runsError && <div style={{ padding: 16 }}><Alert message={runsError} /></div>}
        {runsLoading && <div style={{ padding: 16 }}><Spinner /></div>}
        {!runsLoading && runs.length === 0 && <div style={{ padding: 16 }}><Empty text="No runs." /></div>}
        {!runsLoading && runs.length > 0 && (
          <table className="data-table">
            <thead>
              <tr>
                <th>#</th>
                <th>Status</th>
                <th>Started</th>
                <th>Finished</th>
                <th>Rows added</th>
                <th>Error</th>
              </tr>
            </thead>
            <tbody>
              {runs.map((r) => (
                <tr key={r.id}>
                  <td className="td-muted">{r.id}</td>
                  <td><Pill label={r.status} tone={statusTone(r.status)} /></td>
                  <td>{fmtDt(r.started_at)}</td>
                  <td>{fmtDt(r.finished_at)}</td>
                  <td>{r.rows_inserted ?? "-"}</td>
                  <td className="td-muted td-truncate">{r.error_message ?? "-"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>

      {/* Background tasks */}
      <Card title="Background tasks" action={<Btn variant="secondary" small onClick={refresh}>Refresh</Btn>} flush>
        {actions.length === 0 && <div style={{ padding: 16 }}><Empty text="No tasks." /></div>}
        {actions.length > 0 && (
          <table className="data-table">
            <thead>
              <tr>
                <th>Task</th>
                <th>Status</th>
                <th>Started</th>
                <th>Finished</th>
                <th>Result</th>
              </tr>
            </thead>
            <tbody>
              {actions.map((task) => (
                <tr key={task.task_id}>
                  <td>{task.label ?? task.action_type}</td>
                  <td><Pill label={task.status} tone={statusTone(task.status)} /></td>
                  <td>{fmtDt(task.started_at)}</td>
                  <td>{fmtDt(task.finished_at)}</td>
                  <td className="td-muted td-truncate">{task.error_message || task.result?.message || "-"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
    </div>
  );
}

// --- Forecast Comparison tab --------------------------------------------------

function ForecastComparisonTab({ table }) {
  const isDayAheadComparison = table === "ibex_dayahead";
  const today = new Date().toISOString().slice(0, 10);
  const yesterday = new Date(Date.now() - 86400000).toISOString().slice(0, 10);
  const maxDate = new Date(Date.now() + (isDayAheadComparison ? 3 : -1) * 86400000).toISOString().slice(0, 10);
  const [date, setDate] = useState(isDayAheadComparison ? today : yesterday);
  const defaultField = MARKETS[table]?.defaultField ?? "last_price";
  const [targetField, setTargetField] = useState(defaultField);
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [hiddenSeries, setHiddenSeries] = useState({});

  useEffect(() => {
    setTargetField(MARKETS[table]?.defaultField ?? "last_price");
    setHiddenSeries({});
    setDate((current) => {
      if (isDayAheadComparison) return today;
      return current > maxDate ? maxDate : current;
    });
  }, [table, maxDate, isDayAheadComparison, today]);

  const toggleSeries = useCallback((key) => {
    setHiddenSeries((prev) => ({ ...prev, [key]: !prev[key] }));
  }, []);

  const load = useCallback(async () => {
    if (!date) return;
    setLoading(true);
    setError("");
    try {
      const result = await api("/api/comparison/day", { date, table, target_field: targetField });
      setData(result);
    } catch (e) {
      setError(e.message);
      setData(null);
    } finally {
      setLoading(false);
    }
  }, [date, table, targetField]);

  useEffect(() => { load(); }, [load]);

  const rows = data?.rows ?? [];
  const chartData = rows.map((r) => ({
    label: fmtSlot(r.time_slot),
    actual: r.actual != null ? Number(r.actual) : null,
    baseline: r.baseline != null ? Number(r.baseline) : null,
    ml: r.ml != null ? Number(r.ml) : null,
    dayahead: r.dayahead != null ? Number(r.dayahead) : null,
    profile_forecast: r.profile_forecast != null ? Number(r.profile_forecast) : null,
    yesterday: r.yesterday != null ? Number(r.yesterday) : null,
    is_future: Boolean(r.is_future),
  }));

  const hasActual = chartData.some((d) => d.actual != null);
  const hasBaseline = chartData.some((d) => d.baseline != null);
  const hasML = chartData.some((d) => d.ml != null);
  const hasDayAhead = chartData.some((d) => d.dayahead != null);
  const hasProfileForecast = chartData.some((d) => d.profile_forecast != null);
  const hasYesterday = chartData.some((d) => d.yesterday != null);
  const hasAnyLine = hasActual || hasBaseline || hasML || hasDayAhead || hasProfileForecast || hasYesterday;
  const isFutureMode = data?.mode === "future";
  const isTodayMode = data?.mode === "today";
  const showMetrics = hasActual && !isFutureMode;
  const nowLabel = isTodayMode
    ? chartData.find((d) => d.is_future)?.label
    : null;

  const metrics = data?.metrics ?? {};
  const metricRows = isDayAheadComparison
    ? [
        { key: "baseline", label: "Baseline" },
        { key: "dayahead", label: "Day-ahead" },
        { key: "profile_forecast", label: "Profile forecast" },
        { key: "ml", label: "ML forecast" },
        { key: "yesterday", label: "Yesterday baseline" },
      ]
    : [
        { key: "baseline", label: "Baseline" },
        { key: "ml", label: "ML forecast" },
        { key: "dayahead", label: "Day-ahead" },
      ];
  const activeSources = metricRows.map(({ key }) => key).filter((k) => metrics[k]?.mae != null);
  const renderedMetricRows = metricRows.filter(({ key }) => metrics[key]?.mae != null);
  const getVals = (col) => activeSources.map((k) => metrics[k]?.[col]).filter((v) => v != null);
  const bestMAE = getVals("mae").length ? Math.min(...getVals("mae")) : null;
  const bestSC = getVals("shape_correlation").length ? Math.max(...getVals("shape_correlation")) : null;
  const bestCH = getVals("cheap_hours_hit").length ? Math.max(...getVals("cheap_hours_hit")) : null;
  const bestPH = getVals("peak_hours_hit").length ? Math.max(...getVals("peak_hours_hit")) : null;

  const fieldOptions = (MARKETS[table]?.fields ?? []).map((f) => ({ value: f, label: FIELD_LABELS[f] ?? f }));
  const xInterval = Math.max(1, Math.floor(chartData.length / 10));
  const comparisonLegendPayload = [
    { dataKey: "actual", value: "Actual", color: "#161f28" },
    hasBaseline ? { dataKey: "baseline", value: "Baseline", color: "#826046" } : null,
    hasML ? { dataKey: "ml", value: "ML forecast", color: "#d9480f" } : null,
    hasDayAhead ? { dataKey: "dayahead", value: "Day-ahead", color: "#11765f" } : null,
    isDayAheadComparison && hasProfileForecast ? { dataKey: "profile_forecast", value: "Profile forecast", color: "#0057ff" } : null,
    isDayAheadComparison && hasYesterday ? { dataKey: "yesterday", value: "Yesterday baseline", color: "#7b4eb3" } : null,
  ].filter(Boolean);

  return (
    <div className="tab-grid">
      <Card title="Forecast vs actual comparison" subtitle={MARKETS[table]?.label}>
        <div className="toolbar">
          <Input label="Delivery date" type="date" value={date} onChange={setDate} max={maxDate} />
          <Select label="Field" value={targetField} onChange={setTargetField} options={fieldOptions} />
          <Btn onClick={load} loading={loading} small>Load</Btn>
        </div>

        {error && <Alert message={error} />}
        {!loading && data?.is_incomplete && (
          <Alert message={data.incomplete_message} tone="warn" />
        )}
        {!loading && data?.replay_error && (
          <Alert message={`Forecast unavailable: ${data.replay_error}`} tone="warn" />
        )}
        {loading && <Spinner />}

        {!loading && data?.future_message && (
          <Alert message={data.future_message} tone={data.plan_status === "no_plan" ? "warn" : "good"} />
        )}
        {!loading && data && !hasAnyLine && (
          <Empty text="No actual prices were found for this day. Check that the actuals writer filled the ibex_actual_prices table." />
        )}

        {!loading && hasAnyLine && (
          <div style={{ marginTop: 16 }}>
            <ResponsiveContainer width="100%" height={320}>
              <LineChart data={chartData} margin={{ top: 4, right: 16, bottom: 4, left: 16 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="rgba(85,98,112,0.14)" />
                <XAxis dataKey="label" tick={{ fontSize: 10, fill: "#5f6c7a" }} interval={xInterval} />
                <YAxis tick={{ fontSize: 11, fill: "#5f6c7a" }} />
                <Tooltip content={<ChartTooltip />} />
                {nowLabel && <ReferenceLine x={nowLabel} stroke="#b1492f" strokeDasharray="4 3" label={{ value: "Now", fontSize: 11, fill: "#b1492f" }} />}
                <Line type="monotone" dataKey="actual" name="Actual" stroke="#161f28" strokeWidth={2.5} dot={false} connectNulls hide={hiddenSeries.actual} />
                {hasBaseline && (
                  <Line type="monotone" dataKey="baseline" name="Baseline" stroke="#826046" strokeWidth={1.5} dot={false} strokeDasharray="5 4" connectNulls hide={hiddenSeries.baseline} />
                )}
                {hasML && (
                  <Line type="monotone" dataKey="ml" name="ML forecast" stroke="#d9480f" strokeWidth={1.8} strokeDasharray={data?.mode === "past" ? undefined : "5 4"} strokeOpacity={data?.mode === "past" ? 1 : 0.65} dot={false} connectNulls hide={hiddenSeries.ml} />
                )}
                {hasDayAhead && (
                  <Line type="monotone" dataKey="dayahead" name="Day-ahead" stroke="#11765f" strokeWidth={1.5} dot={false} strokeDasharray="3 2" strokeOpacity={data?.mode === "past" ? 1 : 0.65} connectNulls hide={hiddenSeries.dayahead} />
                )}
                {isDayAheadComparison && hasProfileForecast && (
                  <Line type="monotone" dataKey="profile_forecast" name="Profile forecast" stroke="#0057ff" strokeWidth={2} strokeDasharray={data?.mode === "past" ? undefined : "5 4"} strokeOpacity={data?.mode === "past" ? 1 : 0.65} dot={false} connectNulls hide={hiddenSeries.profile_forecast} />
                )}
                {isDayAheadComparison && hasYesterday && (
                  <Line type="monotone" dataKey="yesterday" name="Yesterday baseline" stroke="#7b4eb3" strokeWidth={1.5} dot={false} strokeDasharray="2 3" strokeOpacity={data?.mode === "past" ? 1 : 0.65} connectNulls hide={hiddenSeries.yesterday} />
                )}
              </LineChart>
            </ResponsiveContainer>
            <ComparisonLegend payload={comparisonLegendPayload} hiddenSeries={hiddenSeries} onToggle={toggleSeries} />
          </div>
        )}
      </Card>

      {!loading && showMetrics && (isDayAheadComparison || activeSources.length > 0) && (
        <Card title="Day metrics" subtitle={`Forecast for ${date} | as of ${data?.as_of_utc?.slice(0, 16)} UTC`}>
          <table className="data-table">
            <thead>
              <tr>
                <th>Forecast</th>
                <th>MAE</th>
                <th title="Rank correlation of the curve shape">Shape Corr.</th>
                <th title="Match rate of the 4 cheapest slots">Cheap slots</th>
                <th title="Match rate of the 4 most expensive slots">Peak slots</th>
              </tr>
            </thead>
            <tbody>
              {renderedMetricRows.map(({ key, label }) => {
                const m = metrics[key] ?? {};
                return (
                  <tr key={key}>
                    <td>{label}</td>
                    <td className={m.mae === bestMAE ? "td-best" : ""}>{fmtNum(m.mae, 1)}</td>
                    <td className={m.shape_correlation === bestSC ? "td-best" : ""}>{fmtNum(m.shape_correlation, 3)}</td>
                    <td className={m.cheap_hours_hit === bestCH ? "td-best" : ""}>{m.cheap_hours_hit != null ? `${Math.round(m.cheap_hours_hit * 100)}%` : "-"}</td>
                    <td className={m.peak_hours_hit === bestPH ? "td-best" : ""}>{m.peak_hours_hit != null ? `${Math.round(m.peak_hours_hit * 100)}%` : "-"}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          {data?.summary_text && (
            <div className="comparison-summary">{data.summary_text}</div>
          )}
          <div style={{ marginTop: 12, fontSize: 12, color: "#64717d" }}>
            {data?.actual_slots_found != null && (
              <span>Actuals: {data.actual_slots_found} of {data.expected_slots} slots | </span>
            )}
            {!data?.dayahead_available && <span>Day-ahead data is unavailable</span>}
          </div>
        </Card>
      )}
    </div>
  );
}

// --- Plan ahead tab -----------------------------------------------------------

function selectHours(rows, basis) {
  const usable = rows
    .map((r) => ({ hour: new Date(r.time_slot).getUTCHours(), value: r[basis] == null ? null : Number(r[basis]) }))
    .filter((r) => Number.isFinite(r.value));
  return {
    cheap: usable.slice().sort((a, b) => a.value - b.value).slice(0, 4).map((r) => r.hour).sort((a, b) => a - b),
    peak: usable.slice().sort((a, b) => b.value - a.value).slice(0, 4).map((r) => r.hour).sort((a, b) => a - b),
  };
}

function HourPill({ hour, tone }) {
  return <span className={`hour-pill ${tone}`}>{String(hour).padStart(2, "0")}:00</span>;
}

function PlanCard({ plan, dayLabel }) {
  const [basis, setBasis] = useState("ml_forecast");
  const rows = plan?.rows ?? [];
  const hasML = rows.some((r) => r.ml_forecast != null);
  const effectiveBasis = basis === "ml_forecast" && !hasML ? "profile_forecast" : basis;
  const picks = selectHours(rows, effectiveBasis);
  const chartRows = rows.map((r) => ({
    hour: `${String(new Date(r.time_slot).getUTCHours()).padStart(2, "0")}:00`,
    profile: r.profile_forecast == null ? null : Number(r.profile_forecast),
    ml: r.ml_forecast == null ? null : Number(r.ml_forecast),
    yesterday: r.yesterday_baseline == null ? null : Number(r.yesterday_baseline),
    dayahead: r.dayahead_at_cutoff == null ? null : Number(r.dayahead_at_cutoff),
  }));
  return (
    <Card title={dayLabel} subtitle={plan?.delivery_date ?? "-"}>
      {plan?.status !== "ok" ? (
        <Empty text="No plan generated yet. Click Generate." />
      ) : (
        <>
          <ResponsiveContainer width="100%" height={170}>
            <LineChart data={chartRows} margin={{ top: 4, right: 8, bottom: 0, left: 0 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="rgba(85,98,112,0.14)" />
              <XAxis dataKey="hour" tick={{ fontSize: 9, fill: "#5f6c7a" }} interval={5} />
              <YAxis tick={{ fontSize: 10, fill: "#5f6c7a" }} width={34} />
              <Tooltip content={<ChartTooltip />} />
              <Line type="monotone" dataKey="profile" name="Profile" stroke="#0057ff" strokeWidth={1.8} strokeDasharray="5 4" strokeOpacity={0.65} dot={false} connectNulls />
              {hasML && <Line type="monotone" dataKey="ml" name="ML" stroke="#d9480f" strokeWidth={1.8} strokeDasharray="5 4" strokeOpacity={0.65} dot={false} connectNulls />}
              <Line type="monotone" dataKey="yesterday" name="Yesterday" stroke="#7b4eb3" strokeWidth={1.5} strokeDasharray="3 3" strokeOpacity={0.65} dot={false} connectNulls />
              {chartRows.some((r) => r.dayahead != null) && <Line type="monotone" dataKey="dayahead" name="Day-ahead" stroke="#11765f" strokeWidth={1.5} strokeDasharray="3 2" strokeOpacity={0.65} dot={false} connectNulls />}
            </LineChart>
          </ResponsiveContainer>
          <div className="basis-row">
            <span>Use as basis:</span>
            <button className={effectiveBasis === "ml_forecast" ? "active" : ""} disabled={!hasML} onClick={() => setBasis("ml_forecast")}>ML</button>
            <button className={effectiveBasis === "profile_forecast" ? "active" : ""} onClick={() => setBasis("profile_forecast")}>Profile</button>
          </div>
          <div className="pill-row">{picks.cheap.map((h) => <HourPill key={`c${h}`} hour={h} tone="cheap" />)}</div>
          <div className="pill-row">{picks.peak.map((h) => <HourPill key={`p${h}`} hour={h} tone="peak" />)}</div>
        </>
      )}
    </Card>
  );
}

function PlanAheadTab() {
  const dates = [1, 2, 3].map((h) => new Date(Date.now() + h * 86400000).toISOString().slice(0, 10));
  const [plans, setPlans] = useState({});
  const [loading, setLoading] = useState(false);
  const [action, setAction] = useState(null);

  const loadPlans = useCallback(async () => {
    setLoading(true);
    try {
      const entries = await Promise.all(dates.map(async (d) => [d, await api("/api/plan/", { date: d })]));
      setPlans(Object.fromEntries(entries));
    } finally {
      setLoading(false);
    }
  }, [dates.join("|")]);

  useEffect(() => { loadPlans(); }, [loadPlans]);

  const generate = async () => {
    setAction(null);
    try {
      const result = await post("/api/actions/plan/generate");
      setAction({ ok: true, text: `Last generated: ${fmtDt(result.cutoff_utc)} (cutoff)` });
      await loadPlans();
    } catch (e) {
      setAction({ ok: false, text: e.message });
    }
  };

  const latestCutoff = Object.values(plans).find((p) => p?.status === "ok")?.cutoff_utc;
  const summaryRows = dates.map((d, idx) => {
    const plan = plans[d];
    const basis = (plan?.rows ?? []).some((r) => r.ml_forecast != null) ? "ml_forecast" : "profile_forecast";
    const picks = selectHours(plan?.rows ?? [], basis);
    return { label: `D+${idx + 1}`, date: d, cheap: picks.cheap, peak: picks.peak };
  });

  return (
    <div className="tab-grid">
      <Card title="Plan ahead" subtitle="Locked day-ahead forecast for D+1, D+2, D+3" action={<Btn onClick={generate} small>Generate plan now</Btn>}>
        {action && <Alert message={action.text} tone={action.ok ? "good" : "bad"} onClose={() => setAction(null)} />}
        {!action && latestCutoff && <Alert message={`Plan locked at ${fmtDt(latestCutoff)}. Won't change on reload.`} tone="good" />}
        {!action && !latestCutoff && <Alert message="No plan generated yet. Click Generate." tone="warn" />}
        {loading && <Spinner />}
        <div className="plan-card-grid">
          {dates.map((d, idx) => <PlanCard key={d} plan={plans[d]} dayLabel={`D+${idx + 1}`} />)}
        </div>
      </Card>
      <Card title="Schedule summary" subtitle="Copy-ready cheap and peak hours">
        <table className="data-table">
          <thead><tr><th>Day</th><th>Date</th><th>Cheap hours</th><th>Peak hours</th></tr></thead>
          <tbody>
            {summaryRows.map((r) => (
              <tr key={r.date}>
                <td>{r.label}</td>
                <td>{r.date}</td>
                <td>{r.cheap.map((h) => `${String(h).padStart(2, "0")}:00`).join(", ") || "-"}</td>
                <td>{r.peak.map((h) => `${String(h).padStart(2, "0")}:00`).join(", ") || "-"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>
    </div>
  );
}

// --- Day-ahead Plan tab -------------------------------------------------------

function DayaheadPlanTab() {
  const tomorrow = new Date(Date.now() + 86400000).toISOString().slice(0, 10);
  const yesterday = new Date(Date.now() - 86400000).toISOString().slice(0, 10);

  const [forecastDate, setForecastDate] = useState(tomorrow);
  const [compareDate, setCompareDate] = useState(yesterday);
  const [forecast, setForecast] = useState(null);
  const [fcLoading, setFcLoading] = useState(false);
  const [fcError, setFcError] = useState("");
  const [comparison, setComparison] = useState(null);
  const [cmpLoading, setCmpLoading] = useState(false);
  const [cmpError, setCmpError] = useState("");
  const [profiles, setProfiles] = useState([]);
  const [profLoading, setProfLoading] = useState(false);
  const [actionMsg, setActionMsg] = useState(null);

  const loadForecast = useCallback(async () => {
    if (!forecastDate) return;
    setFcLoading(true);
    setFcError("");
    try {
      const r = await api("/api/profile/forecast", { delivery_date: forecastDate });
      setForecast(r);
    } catch (e) {
      setFcError(e.message);
      setForecast(null);
    } finally {
      setFcLoading(false);
    }
  }, [forecastDate]);

  const loadComparison = useCallback(async () => {
    if (!compareDate) return;
    setCmpLoading(true);
    setCmpError("");
    try {
      const r = await api("/api/profile/comparison", { delivery_date: compareDate });
      setComparison(r);
    } catch (e) {
      setCmpError(e.message);
      setComparison(null);
    } finally {
      setCmpLoading(false);
    }
  }, [compareDate]);

  const loadProfiles = useCallback(async () => {
    setProfLoading(true);
    try {
      const r = await api("/api/profile/profiles");
      setProfiles(r.profiles ?? []);
    } catch (_) {
      setProfiles([]);
    } finally {
      setProfLoading(false);
    }
  }, []);

  useEffect(() => { loadForecast(); }, [loadForecast]);
  useEffect(() => { loadComparison(); }, [loadComparison]);
  useEffect(() => { loadProfiles(); }, [loadProfiles]);

  const handleRebuild = async () => {
    try {
      const r = await post("/api/actions/profile/rebuild");
      setActionMsg({ ok: true, text: `Task started: ${r.task_id ?? "ok"}` });
    } catch (e) {
      setActionMsg({ ok: false, text: e.message });
    }
  };

  const handleForecastOnce = async () => {
    try {
      const r = await post("/api/actions/profile/forecast-once");
      setActionMsg({ ok: true, text: `Task started: ${r.task_id ?? "ok"}` });
    } catch (e) {
      setActionMsg({ ok: false, text: e.message });
    }
  };

  // Forecast chart data
  const fcHours = (forecast?.hours ?? []).slice().sort((a, b) => a.hour_utc - b.hour_utc);
  const cheapSet = new Set(forecast?.cheap_hours ?? []);
  const peakSet = new Set(forecast?.peak_hours ?? []);
  const fcChartData = fcHours.map((h) => ({
    hour: `${String(h.hour_utc).padStart(2, "0")}:00`,
    price: h.price != null ? Number(h.price) : null,
    isCheap: cheapSet.has(h.hour_utc),
    isPeak: peakSet.has(h.hour_utc),
  }));

  const fcCustomDot = (props) => {
    const { cx, cy, payload } = props;
    if (payload.isCheap) return <circle key={`c${cx}`} cx={cx} cy={cy} r={5} fill="#11765f" stroke="#fff" strokeWidth={1} />;
    if (payload.isPeak) return <circle key={`p${cx}`} cx={cx} cy={cy} r={5} fill="#b1492f" stroke="#fff" strokeWidth={1} />;
    return <circle key={`n${cx}`} cx={cx} cy={cy} r={2} fill="#315d8b" stroke="none" />;
  };

  // Comparison chart data
  const cmpActuals = comparison?.actuals ?? [];
  const cmpFcMap = {};
  (comparison?.forecast?.hours ?? []).forEach((h) => { cmpFcMap[h.hour_utc] = h.price; });
  const cmpBlMap = {};
  (comparison?.naive_baseline ?? []).forEach((h) => { cmpBlMap[h.hour_utc] = h.price; });
  const cmpChartData = cmpActuals.map((a) => ({
    hour: `${String(a.hour_utc).padStart(2, "0")}:00`,
    actual: a.price != null ? Number(a.price) : null,
    forecast: cmpFcMap[a.hour_utc] != null ? Number(cmpFcMap[a.hour_utc]) : null,
    baseline: cmpBlMap[a.hour_utc] != null ? Number(cmpBlMap[a.hour_utc]) : null,
  }));

  const fcMetrics = comparison?.forecast_metrics;
  const blMetrics = comparison?.naive_baseline_metrics;
  const bestSpearman = [fcMetrics?.spearman, blMetrics?.spearman].filter((v) => v != null).reduce((a, b) => Math.max(a, b), -Infinity);

  return (
    <div className="tab-grid">
      {/* -- Forecast card -- */}
      <Card
        title="Day-ahead profile forecast"
        subtitle="Client A | battery charge / discharge"
        action={
          <div style={{ display: "flex", gap: 8 }}>
            <Btn onClick={handleRebuild} variant="secondary" small>Rebuild profiles</Btn>
            <Btn onClick={handleForecastOnce} small>Run forecast</Btn>
          </div>
        }
      >
        <div className="toolbar">
          <Input label="Delivery date" type="date" value={forecastDate} onChange={setForecastDate} />
          <Btn onClick={loadForecast} loading={fcLoading} small>Load</Btn>
        </div>

        {actionMsg && (
          <Alert
            message={actionMsg.text}
            tone={actionMsg.ok ? "good" : "bad"}
            onClose={() => setActionMsg(null)}
          />
        )}
        {fcError && <Alert message={fcError} />}
        {fcLoading && <Spinner />}

        {!fcLoading && forecast?.status === "not_found" && (
          <Empty text={`No forecast found for ${forecastDate}. Run the forecast manually or wait until 12:00 Sofia.`} />
        )}
        {!fcLoading && forecast?.status === "no_profile" && (
          <Empty text={forecast.message ?? "Profiles have not been built yet. Click Rebuild profiles."} />
        )}

        {!fcLoading && forecast?.status === "ok" && fcChartData.length > 0 && (
          <>
            <div style={{ marginBottom: 8, fontSize: 12, color: "#5f6c7a" }}>
              Profile: <strong>{forecast.profile_group_used}</strong> |{" "}
              {forecast.sample_days} days | generated {fmtDt(forecast.generated_at_utc)}
            </div>
            <ResponsiveContainer width="100%" height={280}>
              <LineChart data={fcChartData} margin={{ top: 4, right: 16, bottom: 4, left: 16 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="rgba(85,98,112,0.14)" />
                <XAxis dataKey="hour" tick={{ fontSize: 10, fill: "#5f6c7a" }} interval={3} />
                <YAxis tick={{ fontSize: 11, fill: "#5f6c7a" }} />
                <Tooltip content={<ChartTooltip />} />
                <Line
                  type="monotone"
                  dataKey="price"
                  name="Forecast (median)"
                  stroke="#315d8b"
                  strokeWidth={2}
                  dot={fcCustomDot}
                  activeDot={{ r: 5 }}
                />
              </LineChart>
            </ResponsiveContainer>
            <div style={{ marginTop: 8, fontSize: 12, color: "#5f6c7a", display: "flex", gap: 20, flexWrap: "wrap" }}>
              <span>
                <span style={{ display: "inline-block", width: 10, height: 10, borderRadius: "50%", background: "#11765f", marginRight: 4, verticalAlign: "middle" }} />
                Cheap (charge):{" "}
                {[...cheapSet].sort((a, b) => a - b).map((h) => `${String(h).padStart(2, "0")}:00`).join(", ")}
              </span>
              <span>
                <span style={{ display: "inline-block", width: 10, height: 10, borderRadius: "50%", background: "#b1492f", marginRight: 4, verticalAlign: "middle" }} />
                Peak (discharge):{" "}
                {[...peakSet].sort((a, b) => a - b).map((h) => `${String(h).padStart(2, "0")}:00`).join(", ")}
              </span>
            </div>
          </>
        )}
      </Card>

      {/* -- Comparison card -- */}
      <Card title="Comparison with actuals" subtitle="Profile vs actual day-ahead prices (ibex_dayahead_history)">
        <div className="toolbar">
          <Input label="Date" type="date" value={compareDate} onChange={setCompareDate} max={yesterday} />
          <Btn onClick={loadComparison} loading={cmpLoading} small>Load</Btn>
        </div>

        {cmpError && <Alert message={cmpError} />}
        {cmpLoading && <Spinner />}

        {!cmpLoading && comparison?.status === "no_actuals" && (
          <Empty text={comparison.message ?? "Actual prices for this day are unavailable."} />
        )}

        {!cmpLoading && comparison?.status === "ok" && cmpChartData.length > 0 && (
          <>
            <ResponsiveContainer width="100%" height={260}>
              <LineChart data={cmpChartData} margin={{ top: 4, right: 16, bottom: 4, left: 16 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="rgba(85,98,112,0.14)" />
                <XAxis dataKey="hour" tick={{ fontSize: 10, fill: "#5f6c7a" }} interval={3} />
                <YAxis tick={{ fontSize: 11, fill: "#5f6c7a" }} />
                <Tooltip content={<ChartTooltip />} />
                <Legend />
                <Line type="monotone" dataKey="actual" name="Actual" stroke="#161f28" strokeWidth={2.5} dot={false} connectNulls />
                {comparison.forecast && (
                  <Line type="monotone" dataKey="forecast" name="Profile" stroke="#315d8b" strokeWidth={1.5} dot={false} connectNulls />
                )}
                {comparison.naive_baseline && (
                  <Line type="monotone" dataKey="baseline" name="Yesterday's prices" stroke="#826046" strokeWidth={1.5} strokeDasharray="5 4" dot={false} connectNulls />
                )}
              </LineChart>
            </ResponsiveContainer>

            {(fcMetrics || blMetrics) && (
              <table className="data-table" style={{ marginTop: 12 }}>
                <thead>
                  <tr>
                    <th>Forecast</th>
                    <th>MAE</th>
                    <th title="Spearman rank correlation for the curve shape">Spearman</th>
                    <th title="Share of matching cheap hours">Cheap</th>
                    <th title="Share of matching peak hours">Peak</th>
                  </tr>
                </thead>
                <tbody>
                  {fcMetrics?.mae != null && (
                    <tr>
                      <td>Profile</td>
                      <td>{fmtNum(fcMetrics.mae, 1)}</td>
                      <td className={fcMetrics.spearman === bestSpearman ? "td-best" : ""}>{fmtNum(fcMetrics.spearman, 3)}</td>
                      <td>{fcMetrics.cheap_hours_hit != null ? `${Math.round(fcMetrics.cheap_hours_hit * 100)}%` : "-"}</td>
                      <td>{fcMetrics.peak_hours_hit != null ? `${Math.round(fcMetrics.peak_hours_hit * 100)}%` : "-"}</td>
                    </tr>
                  )}
                  {blMetrics?.mae != null && (
                    <tr>
                      <td>Yesterday's prices</td>
                      <td>{fmtNum(blMetrics.mae, 1)}</td>
                      <td className={blMetrics.spearman === bestSpearman ? "td-best" : ""}>{fmtNum(blMetrics.spearman, 3)}</td>
                      <td>{blMetrics.cheap_hours_hit != null ? `${Math.round(blMetrics.cheap_hours_hit * 100)}%` : "-"}</td>
                      <td>{blMetrics.peak_hours_hit != null ? `${Math.round(blMetrics.peak_hours_hit * 100)}%` : "-"}</td>
                    </tr>
                  )}
                </tbody>
              </table>
            )}

            {comparison.summary_text && (
              <div className="comparison-summary">{comparison.summary_text}</div>
            )}
          </>
        )}
      </Card>

      {/* -- Profiles list card -- */}
      <Card title="Available profiles">
        {profLoading && <Spinner />}
        {!profLoading && profiles.length === 0 && (
          <Empty text="Profiles have not been built yet. Click Rebuild profiles above." />
        )}
        {!profLoading && profiles.length > 0 && (
          <table className="data-table">
            <thead>
              <tr>
                <th>Group</th>
                <th>Days</th>
                <th>Average price</th>
                <th>Updated</th>
                <th>Complete</th>
              </tr>
            </thead>
            <tbody>
              {profiles.map((p) => (
                <tr key={p.profile_group}>
                  <td><code>{p.profile_group}</code></td>
                  <td>{p.sample_days}</td>
                  <td>{fmtNum(p.avg_price, 1)}</td>
                  <td>{fmtDt(p.built_at)}</td>
                  <td style={{ color: p.is_complete ? "#11765f" : "#b1492f" }}>
                    {p.is_complete ? "Yes" : "No"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
    </div>
  );
}

// --- Profitability tab --------------------------------------------------------

function isoDate(offsetDays = 0) {
  const d = new Date();
  d.setUTCDate(d.getUTCDate() + offsetDays);
  return d.toISOString().slice(0, 10);
}

const PROFITABILITY_STRATEGIES = [
  { key: "perfect", label: "Perfect", color: "#1f6f99" },
  { key: "ml", label: "ML", color: "#0f766e" },
  { key: "profile", label: "Profile", color: "#7b5ea7" },
  { key: "yesterday", label: "Yesterday", color: "#b07d2f" },
  { key: "mladen", label: "Mladen", color: "#b1492f" },
  { key: "random", label: "Random", color: "#64717d" },
];

function strategyLabel(key) {
  return PROFITABILITY_STRATEGIES.find((s) => s.key === key)?.label ?? key;
}

function ProfitabilityTab() {
  const [fromDate, setFromDate] = useState(isoDate(-13));
  const [toDate, setToDate] = useState(isoDate(0));
  const [idleThreshold, setIdleThreshold] = useState("1");
  const [viewMode, setViewMode] = useState("period");
  const [profitMode, setProfitMode] = useState("actual");
  const [backtestView, setBacktestView] = useState("cumulative");
  const [runs, setRuns] = useState([]);
  const [selectedRunId, setSelectedRunId] = useState("");
  const [summary, setSummary] = useState(null);
  const [daily, setDaily] = useState(null);
  const [runTask, setRunTask] = useState(null);
  const [backtestLoading, setBacktestLoading] = useState(false);
  const [backtestError, setBacktestError] = useState("");
  const [selectedDay, setSelectedDay] = useState("");
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const payload = await api("/api/profitability/elhim", {
        from_date: fromDate,
        to_date: toDate,
        idle_threshold_kw: idleThreshold,
      });
      setData(payload);
      const firstDay = payload?.per_day?.[0]?.date;
      setSelectedDay((current) => current || firstDay || "");
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setLoading(false);
    }
  }, [fromDate, toDate, idleThreshold]);

  useEffect(() => { load(); }, [load]);

  const loadRuns = useCallback(async () => {
    try {
      const payload = await api("/api/profitability/runs", { limit: 50 });
      const rows = payload?.rows ?? [];
      setRuns(rows);
      setSelectedRunId((current) => current || (rows[0]?.id ? String(rows[0].id) : ""));
    } catch (e) {
      setBacktestError(errorMessage(e));
    }
  }, []);

  const loadBacktest = useCallback(async (runId = selectedRunId) => {
    if (!runId) {
      setSummary(null);
      setDaily(null);
      return;
    }
    setBacktestLoading(true);
    setBacktestError("");
    try {
      const [summaryPayload, dailyPayload] = await Promise.all([
        api("/api/profitability/summary", { run_id: runId }),
        api("/api/profitability/daily", { run_id: runId }),
      ]);
      setSummary(summaryPayload);
      setDaily(dailyPayload);
    } catch (e) {
      setBacktestError(errorMessage(e));
    } finally {
      setBacktestLoading(false);
    }
  }, [selectedRunId]);

  useEffect(() => { loadRuns(); }, [loadRuns]);
  useEffect(() => { if (selectedRunId) loadBacktest(selectedRunId); }, [selectedRunId, loadBacktest]);

  const runBacktest = useCallback(async () => {
    setBacktestLoading(true);
    setBacktestError("");
    setRunTask(null);
    try {
      const task = await post("/api/actions/profitability/run", {
        from_date: fromDate,
        to_date: toDate,
        seed: 42,
      });
      setRunTask(task);
      if (task.run_id) setSelectedRunId(String(task.run_id));
      let latest = task;
      for (let i = 0; i < 120 && ["running", "queued"].includes(latest.status); i += 1) {
        await new Promise((resolve) => setTimeout(resolve, 2000));
        latest = await api(`/api/actions/${task.task_id}`);
        setRunTask({ ...latest, run_id: task.run_id ?? latest.run_id });
      }
      if (latest.status === "failed") {
        throw new Error(latest.error_message || "Backtest failed.");
      }
      await loadRuns();
      await loadBacktest(task.run_id ?? latest.result?.run_id);
    } catch (e) {
      setBacktestError(errorMessage(e));
    } finally {
      setBacktestLoading(false);
    }
  }, [fromDate, toDate, loadBacktest, loadRuns]);

  const perSlot = data?.per_slot ?? [];
  const perDay = data?.per_day ?? [];
  const activeDay = selectedDay || perDay[0]?.date || "";
  const slotRows = perSlot
    .filter((row) => viewMode === "period" || row.slot_start_utc?.slice(0, 10) === activeDay)
    .map((row) => ({
      label: fmtSlot(row.slot_start_utc),
      charge: -Number(row.charge_kwh || 0),
      discharge: Number(row.discharge_kwh || 0),
      soc: row.soc_pct == null ? null : Number(row.soc_pct),
      revenue: Number(row.revenue_slot || 0),
    }));
  let cumulative = 0;
  const revenueRows = perDay.map((row) => {
    cumulative += Number(row.revenue_day || 0);
    return {
      date: row.date,
      revenue_day: Number(row.revenue_day || 0),
      cumulative,
    };
  });
  let byStrategyCumulative = {};
  const backtestRows = (daily?.rows ?? []).map((row) => {
    const next = { date: row.date };
    PROFITABILITY_STRATEGIES.forEach((strategy) => {
      const value = Number(row[strategy.key] ?? 0);
      byStrategyCumulative[strategy.key] = (byStrategyCumulative[strategy.key] ?? 0) + value;
      next[strategy.key] = backtestView === "cumulative" ? byStrategyCumulative[strategy.key] : value;
    });
    return next;
  });
  const summaryStrategies = summary?.strategies ?? [];
  const selectedRun = summary?.run ?? runs.find((run) => String(run.id) === String(selectedRunId));
  const skippedDays = selectedRun?.skipped_days_json ?? [];

  return (
    <div className="tab-grid">
      <Card title="Profitability" subtitle={profitMode === "actual" ? "Actual Elhim operation" : "Strategy backtest"}>
        <div className="basis-row" style={{ marginTop: 0, marginBottom: 14 }}>
          <button className={profitMode === "actual" ? "active" : ""} onClick={() => setProfitMode("actual")}>Actual Elhim</button>
          <button className={profitMode === "backtest" ? "active" : ""} onClick={() => setProfitMode("backtest")}>Strategy backtest</button>
        </div>
        <div className="toolbar">
          <Input label="From" type="date" value={fromDate} onChange={setFromDate} />
          <Input label="To" type="date" value={toDate} onChange={setToDate} />
          {profitMode === "actual" ? (
            <>
              <Input label="Idle kW" type="number" value={idleThreshold} onChange={setIdleThreshold} min={0} max={100} />
              <Select
                label="Chart"
                value={viewMode}
                onChange={setViewMode}
                options={[
                  { value: "period", label: "Period" },
                  { value: "day", label: "Day" },
                ]}
              />
              {viewMode === "day" && (
                <Select
                  label="Day"
                  value={activeDay}
                  onChange={setSelectedDay}
                  options={perDay.map((row) => ({ value: row.date, label: row.date }))}
                />
              )}
              <Btn onClick={load} loading={loading} small>Load</Btn>
            </>
          ) : (
            <>
              <Select
                label="Saved run"
                value={selectedRunId}
                onChange={setSelectedRunId}
                options={[
                  { value: "", label: runs.length ? "Select run" : "No runs yet" },
                  ...runs.map((run) => ({
                    value: String(run.id),
                    label: `#${run.id} ${run.from_date}..${run.to_date}`,
                  })),
                ]}
              />
              <Select
                label="Chart"
                value={backtestView}
                onChange={setBacktestView}
                options={[
                  { value: "cumulative", label: "Cumulative" },
                  { value: "daily", label: "Daily" },
                ]}
              />
              <Btn onClick={runBacktest} loading={backtestLoading} small>Run backtest</Btn>
              <Btn onClick={() => loadBacktest()} loading={backtestLoading} variant="secondary" small>Refresh</Btn>
            </>
          )}
        </div>

        {profitMode === "actual" && (
          <>
            {error && <Alert message={error} />}
            {loading && <Spinner />}
            {data && (
              <>
                <div className="metrics-strip" style={{ marginTop: 14 }}>
                  <KvRow label="Charge" value={`${fmtNum(data.total_charge_kwh)} kWh`} />
                  <KvRow label="Discharge" value={`${fmtNum(data.total_discharge_kwh)} kWh`} />
                  <KvRow label="Revenue" value={`${fmtNum(data.total_revenue, 2)} BGN`} tone={Number(data.total_revenue) >= 0 ? "good" : "bad"} />
                  <KvRow label="Battery" value={`${fmtNum(data.rated_capacity, 0)} kWh / ${fmtNum(data.rated_power, 0)} kW`} />
                </div>
                {data.slots_missing_price > 0 && (
                  <Alert message={`${data.slots_missing_price} slots have no actual intraday price; revenue for them is 0.`} tone="warn" />
                )}
              </>
            )}
          </>
        )}

        {profitMode === "backtest" && (
          <>
            {backtestError && <Alert message={backtestError} />}
            {runTask && ["running", "queued"].includes(runTask.status) && (
              <Alert tone="warn" message={`Backtest #${runTask.run_id ?? selectedRunId} is ${runTask.status}.`} />
            )}
            {backtestLoading && <Spinner />}
            {summary?.headline && <div className="comparison-summary">{summary.headline}</div>}
            {selectedRun && (
              <div className="metrics-strip" style={{ marginTop: 14 }}>
                <KvRow label="Run" value={`#${selectedRun.id}`} />
                <KvRow label="Period" value={`${selectedRun.from_date}..${selectedRun.to_date}`} />
                <KvRow label="Seed" value={selectedRun.seed} />
                <KvRow label="Skipped days" value={Array.isArray(skippedDays) ? skippedDays.length : 0} />
              </div>
            )}
          </>
        )}
      </Card>

      {profitMode === "actual" && (
      <Card title="Charge and discharge" subtitle={viewMode === "day" ? activeDay : "Selected period"}>
        {!loading && slotRows.length === 0 && <Empty text="No operation data for the selected period." />}
        {slotRows.length > 0 && (
          <ResponsiveContainer width="100%" height={320}>
            <ComposedChart data={slotRows} margin={{ top: 8, right: 18, bottom: 4, left: 10 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="rgba(85,98,112,0.14)" />
              <XAxis dataKey="label" tick={{ fontSize: 10, fill: "#5f6c7a" }} interval="preserveStartEnd" />
              <YAxis yAxisId="energy" tick={{ fontSize: 11, fill: "#5f6c7a" }} />
              <YAxis yAxisId="soc" orientation="right" domain={[0, 100]} tick={{ fontSize: 11, fill: "#5f6c7a" }} />
              <Tooltip content={<ChartTooltip />} />
              <Legend />
              <Bar yAxisId="energy" dataKey="charge" name="Charge kWh" fill="#b1492f" />
              <Bar yAxisId="energy" dataKey="discharge" name="Discharge kWh" fill="#0f766e" />
              <Line yAxisId="soc" type="monotone" dataKey="soc" name="SoC %" stroke="#315d8b" strokeWidth={2} dot={false} connectNulls />
            </ComposedChart>
          </ResponsiveContainer>
        )}
      </Card>
      )}

      {profitMode === "actual" && (
      <Card title="Cumulative revenue">
        {revenueRows.length > 0 && (
          <ResponsiveContainer width="100%" height={280}>
            <LineChart data={revenueRows} margin={{ top: 8, right: 18, bottom: 4, left: 10 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="rgba(85,98,112,0.14)" />
              <XAxis dataKey="date" tick={{ fontSize: 11, fill: "#5f6c7a" }} />
              <YAxis tick={{ fontSize: 11, fill: "#5f6c7a" }} />
              <Tooltip content={<ChartTooltip />} />
              <Legend />
              <Line type="monotone" dataKey="cumulative" name="Cumulative BGN" stroke="#0f766e" strokeWidth={2} dot={{ r: 3 }} />
              <Line type="monotone" dataKey="revenue_day" name="Daily BGN" stroke="#315d8b" strokeWidth={1.8} dot={false} />
            </LineChart>
          </ResponsiveContainer>
        )}
      </Card>
      )}

      {profitMode === "actual" && perDay.length > 0 && (
        <Card title="Daily totals" flush>
          <table className="data-table">
            <thead>
              <tr>
                <th>Date</th>
                <th>Charge kWh</th>
                <th>Discharge kWh</th>
                <th>Cycles</th>
                <th>Revenue BGN</th>
              </tr>
            </thead>
            <tbody>
              {perDay.map((row) => (
                <tr key={row.date}>
                  <td className="td-mono">{row.date}</td>
                  <td>{fmtNum(row.charge_kwh)}</td>
                  <td>{fmtNum(row.discharge_kwh)}</td>
                  <td>{fmtNum(row.cycles, 3)}</td>
                  <td>{fmtNum(row.revenue_day, 2)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      )}

      {profitMode === "backtest" && (
        <Card title={backtestView === "cumulative" ? "Cumulative strategy revenue" : "Daily strategy revenue"}>
          {!backtestLoading && backtestRows.length === 0 && <Empty text="Run a backtest or select a saved run." />}
          {backtestRows.length > 0 && (
            <ResponsiveContainer width="100%" height={320}>
              <LineChart data={backtestRows} margin={{ top: 8, right: 18, bottom: 4, left: 10 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="rgba(85,98,112,0.14)" />
                <XAxis dataKey="date" tick={{ fontSize: 11, fill: "#5f6c7a" }} />
                <YAxis tick={{ fontSize: 11, fill: "#5f6c7a" }} />
                <Tooltip content={<ChartTooltip />} />
                <Legend />
                {PROFITABILITY_STRATEGIES.map((strategy) => (
                  <Line
                    key={strategy.key}
                    type="monotone"
                    dataKey={strategy.key}
                    name={strategy.label}
                    stroke={strategy.color}
                    strokeWidth={strategy.key === "ml" || strategy.key === "mladen" ? 2.5 : 1.8}
                    dot={false}
                    connectNulls
                  />
                ))}
              </LineChart>
            </ResponsiveContainer>
          )}
          {Array.isArray(skippedDays) && skippedDays.length > 0 && (
            <Alert
              tone="warn"
              message={`Skipped days: ${skippedDays.map((d) => `${d.date} (${(d.reasons ?? []).join(", ")})`).join("; ")}`}
            />
          )}
        </Card>
      )}

      {profitMode === "backtest" && summaryStrategies.length > 0 && (
        <Card title="Strategy summary" flush>
          <table className="data-table">
            <thead>
              <tr>
                <th>Strategy</th>
                <th>Total BGN</th>
                <th>Daily mean</th>
                <th>% Perfect</th>
                <th>Days won vs Mladen</th>
                <th>Worst diff</th>
                <th>Best diff</th>
              </tr>
            </thead>
            <tbody>
              {summaryStrategies.map((row) => (
                <tr key={row.name} className={row.name === "perfect" ? "td-best" : ""}>
                  <td>
                    <span style={{ color: PROFITABILITY_STRATEGIES.find((s) => s.key === row.name)?.color, fontWeight: 700 }}>
                      {strategyLabel(row.name)}
                    </span>
                  </td>
                  <td>{fmtNum(row.total, 2)}</td>
                  <td>{fmtNum(row.daily_mean, 2)}</td>
                  <td>{row.pct_of_perfect == null ? "-" : `${fmtNum(Number(row.pct_of_perfect) * 100, 1)}%`}</td>
                  <td>{row.days_won_vs_mladen}</td>
                  <td>{fmtNum(row.worst_day_diff, 2)}</td>
                  <td>{fmtNum(row.best_day_diff, 2)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      )}
    </div>
  );
}

// --- Root App -----------------------------------------------------------------

export default function App() {
  const [tab, setTab] = useState("overview");
  const [market, setMarket] = useState("ibex_during_15");
  const [refreshKey, setRefreshKey] = useState(0);
  const [health, setHealth] = useState(null);
  const [collector, setCollector] = useState(null);
  const [mlStatus, setMlStatus] = useState(null);
  const [actions, setActions] = useState([]);
  const [globalLoading, setGlobalLoading] = useState(true);
  const [globalError, setGlobalError] = useState("");

  const loadGlobal = useCallback(async () => {
    try {
      const [h, c, ml, a] = await Promise.allSettled([
        api("/api/health"),
        api("/api/collector/status"),
        api("/api/ml/status", { table: market, target_field: MARKETS[market]?.defaultField }),
        api("/api/actions", { limit: 20 }),
      ]);
      const endpointResults = [
        ["health", h],
        ["collector/status", c],
        ["ml/status", ml],
        ["actions", a],
      ];
      const failedEndpoints = endpointResults.filter(([, result]) => result.status === "rejected");
      setHealth(h.status === "fulfilled" ? h.value : null);
      setCollector(c.status === "fulfilled" ? c.value : null);
      setMlStatus(ml.status === "fulfilled" ? ml.value : null);
      setActions(a.status === "fulfilled" ? (a.value?.rows ?? []) : []);
      setGlobalError(
        failedEndpoints.length > 0
          ? failedEndpoints.map(([label, result]) => `${label}: ${errorMessage(result.reason)}`).join(" | ")
          : ""
      );
    } catch (e) {
      setGlobalError(errorMessage(e));
    } finally {
      setGlobalLoading(false);
    }
  }, [market]);

  useEffect(() => { loadGlobal(); }, [loadGlobal, refreshKey]);

  useEffect(() => {
    const hasRunning = actions.some((a) => ["running", "queued"].includes(a?.status));
    const timer = setInterval(loadGlobal, hasRunning ? 5000 : 30000);
    return () => clearInterval(timer);
  }, [actions, loadGlobal]);

  const refresh = useCallback(() => setRefreshKey((k) => k + 1), []);

  const tabs = [
    { key: "overview", label: "Overview" },
    { key: "forecast", label: "Forecast" },
    { key: "history", label: "History" },
    { key: "dataset", label: "Dataset" },
    { key: "training", label: "Training" },
    { key: "model", label: "Model" },
    { key: "comparison", label: "Comparison" },
    { key: "profitability", label: "Profitability" },
    { key: "plan_ahead", label: "Plan ahead" },
    { key: "dayahead_plan", label: "Day-ahead" },
    { key: "system", label: "System" },
  ];

  const showMarketPicker = ["forecast", "history", "model", "dataset", "training", "comparison"].includes(tab);

  const dbTone = health?.db_ok ? "good" : health ? "bad" : "neutral";
  const colTone = statusTone(collector?.status);
  const mlTone = statusTone(mlStatus?.status);
  const healthProblem = summarizeHealthProblem(health);

  return (
    <div className="app-root">
      {/* -- Top header -- */}
      <header className="app-header">
        <div className="app-header-brand">GridPredition</div>

        <nav className="app-nav">
          {tabs.map((t) => (
            <button
              key={t.key}
              className={`app-nav-btn ${tab === t.key ? "active" : ""}`}
              onClick={() => setTab(t.key)}
            >
              {t.label}
            </button>
          ))}
        </nav>

        <div className="app-header-status">
          <Dot tone={dbTone} />
          <span className="status-label">DB</span>
          <Dot tone={colTone} />
          <span className="status-label">Collector</span>
          <Dot tone={mlTone} />
          <span className="status-label">ML</span>
          <button className="refresh-btn" onClick={refresh}></button>
        </div>
      </header>

      {/* -- Market picker -- */}
      {showMarketPicker && (
        <div className="market-picker">
          <span className="market-picker-label">Market:</span>
          {Object.entries(MARKETS).map(([key, spec]) => (
            <button
              key={key}
              className={`market-btn ${market === key ? "active" : ""}`}
              onClick={() => setMarket(key)}
            >
              {spec.label}
            </button>
          ))}
        </div>
      )}

      {/* -- Main -- */}
      <main className="app-main">
        {globalLoading && !health && (
          <div style={{ textAlign: "center", padding: 64 }}><Spinner /></div>
        )}
        {healthProblem && <Alert message={healthProblem} tone={health?.db_ok === false ? "bad" : "warn"} />}
        {globalError && <Alert message={`Load error: ${globalError}`} />}

        {tab === "overview" && (
          <OverviewTab health={health} collector={collector} mlStatus={mlStatus} actions={actions} refresh={refresh} />
        )}
        {tab === "forecast" && <ForecastTab table={market} refreshKey={refreshKey} />}
        {tab === "history" && <HistoryTab table={market} refreshKey={refreshKey} />}
        {tab === "dataset" && <DatasetTab table={market} />}
        {tab === "training" && <TrainingTab table={market} mlStatus={mlStatus} refresh={refresh} />}
        {tab === "model" && <ModelTab table={market} mlStatus={mlStatus} refresh={refresh} />}
        {tab === "comparison" && <ForecastComparisonTab table={market} />}
        {tab === "profitability" && <ProfitabilityTab />}
        {tab === "plan_ahead" && <PlanAheadTab />}
        {tab === "dayahead_plan" && <DayaheadPlanTab />}
        {tab === "system" && <SystemTab actions={actions} refresh={refresh} />}
      </main>
    </div>
  );
}
