import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

const TAB_KEYS = {
  CURRENT: "current",
  ML: "ml",
  CHANGES: "changes",
  SLOT: "slot",
  RUNS: "runs",
};
const BUILD_TAG = "ui-ml-observatory-2026-04-28";

function buildUrl(path, params = {}) {
  const search = new URLSearchParams();
  Object.entries(params).forEach(([key, value]) => {
    if (value !== undefined && value !== null && value !== "") {
      search.set(key, String(value));
    }
  });
  const query = search.toString();
  return query ? `${path}?${query}` : path;
}

async function fetchJson(path, params = {}) {
  const response = await fetch(buildUrl(path, params));
  if (!response.ok) {
    let message = `${response.status} ${response.statusText}`;
    try {
      const errorPayload = await response.json();
      if (errorPayload?.detail) {
        message = typeof errorPayload.detail === "string" ? errorPayload.detail : JSON.stringify(errorPayload.detail);
      }
    } catch {
      // keep default message
    }
    throw new Error(message);
  }
  return response.json();
}

function formatDateTime(value) {
  if (!value) {
    return "--";
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return String(value);
  }
  return date.toLocaleString();
}

function formatNumber(value, maximumFractionDigits = 2) {
  if (value === undefined || value === null || value === "") {
    return "--";
  }
  const parsed = Number(value);
  if (!Number.isFinite(parsed)) {
    return String(value);
  }
  return new Intl.NumberFormat(undefined, {
    maximumFractionDigits,
  }).format(parsed);
}

function formatSignedNumber(value, maximumFractionDigits = 2) {
  if (value === undefined || value === null || value === "") {
    return "--";
  }
  const parsed = Number(value);
  if (!Number.isFinite(parsed)) {
    return String(value);
  }
  return parsed > 0 ? `+${formatNumber(parsed, maximumFractionDigits)}` : formatNumber(parsed, maximumFractionDigits);
}

function formatList(values) {
  if (!Array.isArray(values) || values.length === 0) {
    return "--";
  }
  return values.join(", ");
}

function formatChangeDetails(details) {
  if (!Array.isArray(details) || details.length === 0) {
    return "--";
  }
  return details
    .map((item) => `${item.field}: ${item.old ?? "null"} -> ${item.new ?? "null"}`)
    .join(" | ");
}

function toneFromStatus(status) {
  if (status === "healthy" || status === "success") {
    return "good";
  }
  if (status === "failed") {
    return "bad";
  }
  if (status === "stale" || status === "skipped" || status === "warning") {
    return "warn";
  }
  return "neutral";
}

function MetricCard({ title, value, tone = "neutral", note }) {
  return (
    <div className={`metric-card metric-${tone}`}>
      <p className="metric-title">{title}</p>
      <p className="metric-value">{value}</p>
      {note ? <p className="metric-note">{note}</p> : null}
    </div>
  );
}

function SectionCard({ title, children, extra }) {
  return (
    <section className="section-card">
      <div className="section-head">
        <h2>{title}</h2>
        {extra}
      </div>
      {children}
    </section>
  );
}

function StatusPill({ label, tone = "neutral" }) {
  return <span className={`status-pill status-${tone}`}>{label}</span>;
}

function PipelineStageCard({ step, title, summary, tone = "neutral", details = [] }) {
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

function InsightBars({ rows, valueKey, labelKey, color, emptyText }) {
  if (!rows || rows.length === 0) {
    return <p className="empty-text">{emptyText}</p>;
  }

  return (
    <div className="chart-wrap chart-wrap-compact">
      <ResponsiveContainer width="100%" height={280}>
        <BarChart data={rows} layout="vertical" margin={{ left: 20, right: 18, top: 8, bottom: 8 }}>
          <CartesianGrid strokeDasharray="3 3" stroke="#29404f" />
          <XAxis type="number" />
          <YAxis dataKey={labelKey} type="category" width={130} tick={{ fill: "#c8d9e7", fontSize: 12 }} />
          <Tooltip />
          <Bar dataKey={valueKey} fill={color} radius={[0, 8, 8, 0]} />
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}

function DataTable({ columns, rows, emptyText = "No data" }) {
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
                  {column.render ? column.render(row[column.key], row) : row[column.key] ?? "--"}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export default function App() {
  const [meta, setMeta] = useState(null);
  const [selectedTable, setSelectedTable] = useState("");
  const [selectedMetric, setSelectedMetric] = useState("");
  const [lookbackHours, setLookbackHours] = useState(24);
  const [lookaheadHours, setLookaheadHours] = useState(72);
  const [historyLimit, setHistoryLimit] = useState(5000);
  const [versionsDays, setVersionsDays] = useState(7);
  const [runsLimit, setRunsLimit] = useState(200);
  const [mlRunsLimit, setMlRunsLimit] = useState(24);
  const [selectedSlot, setSelectedSlot] = useState("");
  const [activeTab, setActiveTab] = useState(TAB_KEYS.CURRENT);
  const [autoRefresh, setAutoRefresh] = useState(true);
  const [refreshSeconds, setRefreshSeconds] = useState(30);

  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [mlError, setMlError] = useState("");
  const [lastRefreshAt, setLastRefreshAt] = useState(null);

  const [collectorStatus, setCollectorStatus] = useState(null);
  const [collectorRuns, setCollectorRuns] = useState([]);
  const [currentForecastRows, setCurrentForecastRows] = useState([]);
  const [historyRows, setHistoryRows] = useState([]);
  const [versionsRows, setVersionsRows] = useState([]);
  const [slotRows, setSlotRows] = useState([]);
  const [mlStatus, setMlStatus] = useState(null);
  const [mlRuns, setMlRuns] = useState([]);
  const [mlPredictions, setMlPredictions] = useState(null);

  const tableNames = useMemo(() => Object.keys(meta?.tables || {}), [meta]);
  const tableSpec = useMemo(
    () => (selectedTable && meta?.tables ? meta.tables[selectedTable] : null),
    [meta, selectedTable]
  );
  const metricOptions = tableSpec?.fields || [];

  const loadMeta = useCallback(async () => {
    const payload = await fetchJson("/api/meta");
    setMeta(payload);
  }, []);

  const loadMainData = useCallback(async () => {
    if (!selectedTable || !selectedMetric) {
      return;
    }
    setLoading(true);
    setError("");
    setMlError("");
    try {
      const [statusPayload, runsPayload, currentPayload, changesPayload, versionsPayload] = await Promise.all([
        fetchJson("/api/collector/status"),
        fetchJson("/api/collector/runs", { limit: runsLimit }),
        fetchJson("/api/forecasts/current", {
          table: selectedTable,
          lookback_hours: lookbackHours,
          lookahead_hours: lookaheadHours,
        }),
        fetchJson("/api/history/changes", {
          table: selectedTable,
          lookback_hours: lookbackHours,
          lookahead_hours: lookaheadHours,
          limit: historyLimit,
        }),
        fetchJson("/api/history/versions", {
          table: selectedTable,
          captured_lookback_days: versionsDays,
        }),
      ]);

      setCollectorStatus(statusPayload);
      setCollectorRuns(runsPayload.rows || []);
      setCurrentForecastRows(currentPayload.rows || []);
      setHistoryRows(changesPayload.rows || []);
      setVersionsRows(versionsPayload.rows || []);

      const mlResults = await Promise.allSettled([
        fetchJson("/api/ml/status", { table: selectedTable, target_field: selectedMetric }),
        fetchJson("/api/ml/runs", { table: selectedTable, target_field: selectedMetric, limit: mlRunsLimit }),
        fetchJson("/api/ml/predictions/current", {
          table: selectedTable,
          target_field: selectedMetric,
          lookback_hours: 0,
          lookahead_hours: lookaheadHours,
        }),
      ]);

      const [mlStatusResult, mlRunsResult, mlPredictionsResult] = mlResults;
      const mlMessages = [];

      if (mlStatusResult.status === "fulfilled") {
        setMlStatus(mlStatusResult.value);
      } else {
        setMlStatus(null);
        mlMessages.push(`ML status: ${mlStatusResult.reason?.message || "failed to load"}`);
      }

      if (mlRunsResult.status === "fulfilled") {
        setMlRuns(mlRunsResult.value.rows || []);
      } else {
        setMlRuns([]);
        mlMessages.push(`ML runs: ${mlRunsResult.reason?.message || "failed to load"}`);
      }

      if (mlPredictionsResult.status === "fulfilled") {
        setMlPredictions(mlPredictionsResult.value);
      } else {
        setMlPredictions(null);
        mlMessages.push(`ML predictions: ${mlPredictionsResult.reason?.message || "not available yet"}`);
      }

      setMlError(mlMessages.join(" | "));
      setLastRefreshAt(new Date());
    } catch (requestError) {
      setError(requestError.message || "Failed to load data.");
    } finally {
      setLoading(false);
    }
  }, [
    historyLimit,
    lookaheadHours,
    lookbackHours,
    mlRunsLimit,
    runsLimit,
    selectedMetric,
    selectedTable,
    versionsDays,
  ]);

  const loadSlotData = useCallback(async () => {
    if (!selectedTable || !selectedSlot) {
      setSlotRows([]);
      return;
    }
    try {
      const payload = await fetchJson("/api/history/slot", {
        table: selectedTable,
        time_slot: selectedSlot,
      });
      setSlotRows(payload.rows || []);
    } catch (requestError) {
      setError(requestError.message || "Failed to load slot evolution.");
    }
  }, [selectedSlot, selectedTable]);

  useEffect(() => {
    loadMeta().catch((requestError) => {
      setError(requestError.message || "Failed to load metadata.");
    });
  }, [loadMeta]);

  useEffect(() => {
    if (tableNames.length > 0 && !selectedTable) {
      setSelectedTable(tableNames[0]);
    }
  }, [selectedTable, tableNames]);

  useEffect(() => {
    if (!tableSpec) {
      return;
    }
    if (!metricOptions.includes(selectedMetric)) {
      setSelectedMetric(tableSpec.default_metric || metricOptions[0] || "");
    }
  }, [metricOptions, selectedMetric, tableSpec]);

  useEffect(() => {
    loadMainData().catch((requestError) => {
      setError(requestError.message || "Failed to load data.");
    });
  }, [loadMainData]);

  useEffect(() => {
    const slots = [...new Set((historyRows || []).map((row) => row.time_slot).filter(Boolean))];
    if (slots.length === 0) {
      setSelectedSlot("");
      return;
    }
    if (!selectedSlot || !slots.includes(selectedSlot)) {
      setSelectedSlot(slots[0]);
    }
  }, [historyRows, selectedSlot]);

  useEffect(() => {
    loadSlotData().catch((requestError) => {
      setError(requestError.message || "Failed to load slot data.");
    });
  }, [loadSlotData]);

  useEffect(() => {
    if (!autoRefresh || refreshSeconds <= 0) {
      return;
    }
    const timerId = setInterval(() => {
      loadMainData().catch(() => {});
    }, refreshSeconds * 1000);
    return () => clearInterval(timerId);
  }, [autoRefresh, loadMainData, refreshSeconds]);

  const healthTone = toneFromStatus(collectorStatus?.status);
  const mlHealthTone = toneFromStatus(mlStatus?.status);

  const currentChartRows = useMemo(
    () =>
      (currentForecastRows || []).map((row) => ({
        ...row,
        time_slot_label: formatDateTime(row.time_slot),
      })),
    [currentForecastRows]
  );

  const versionsChartRows = useMemo(
    () =>
      (versionsRows || []).map((row) => ({
        ...row,
        time_slot_label: formatDateTime(row.time_slot),
      })),
    [versionsRows]
  );

  const slotChartRows = useMemo(
    () =>
      (slotRows || []).map((row) => ({
        ...row,
        captured_at_label: formatDateTime(row.captured_at),
      })),
    [slotRows]
  );

  const mlLatestRun = mlStatus?.latest_run || null;
  const mlMetrics = mlPredictions?.metrics || mlLatestRun?.metrics_json || null;
  const mlCorrelations = mlPredictions?.top_correlations || mlLatestRun?.top_correlations_json || [];
  const mlImportances = mlPredictions?.feature_importances || mlLatestRun?.feature_importances_json || [];
  const mlPredictionRows = mlPredictions?.rows || [];
  const selectedStrategy = mlPredictions?.selected_strategy || mlLatestRun?.selected_strategy || "unknown";
  const candidateBeatsBaseline = Boolean(mlMetrics?.candidate_beats_baseline);
  const strategyTone = selectedStrategy === "ml_delta_model" ? "good" : selectedStrategy === "unknown" ? "neutral" : "warn";

  const mlRunChartRows = useMemo(
    () =>
      [...(mlRuns || [])]
        .reverse()
        .map((row) => ({
          ...row,
          started_at_label: formatDateTime(row.started_at),
          baseline_mae_final: row.metrics_json?.baseline_mae_final ?? null,
          candidate_mae_final: row.metrics_json?.candidate_mae_final ?? null,
          baseline_rmse_final: row.metrics_json?.baseline_rmse_final ?? null,
          candidate_rmse_final: row.metrics_json?.candidate_rmse_final ?? null,
        })),
    [mlRuns]
  );

  const mlPredictionChartRows = useMemo(
    () =>
      mlPredictionRows.map((row) => ({
        ...row,
        time_slot_label: formatDateTime(row.time_slot),
      })),
    [mlPredictionRows]
  );

  const pipelineStages = useMemo(
    () => [
      {
        step: "01",
        title: "History Capture",
        summary: collectorStatus?.status || "unknown",
        tone: healthTone,
        details: [
          { label: "Collector run", value: collectorStatus?.latest_run?.status || "--" },
          { label: "Rows inserted", value: formatNumber(collectorStatus?.latest_run?.rows_inserted, 0) },
          { label: "Age", value: collectorStatus?.age_seconds ? `${collectorStatus.age_seconds}s` : "--" },
        ],
      },
      {
        step: "02",
        title: "Training Set Build",
        summary: mlLatestRun?.status || "unknown",
        tone: mlHealthTone,
        details: [
          { label: "Train rows", value: formatNumber(mlLatestRun?.train_rows, 0) },
          { label: "Train slots", value: formatNumber(mlLatestRun?.train_slots, 0) },
          { label: "Window", value: `${formatDateTime(mlLatestRun?.window_start)} -> ${formatDateTime(mlLatestRun?.window_end)}` },
        ],
      },
      {
        step: "03",
        title: "Challenger Training",
        summary: mlLatestRun?.candidate_model_name || "--",
        tone: candidateBeatsBaseline ? "good" : "warn",
        details: [
          { label: "Candidate MAE", value: formatNumber(mlMetrics?.candidate_mae_final) },
          { label: "Candidate RMSE", value: formatNumber(mlMetrics?.candidate_rmse_final) },
          { label: "Finished at", value: formatDateTime(mlLatestRun?.finished_at) },
        ],
      },
      {
        step: "04",
        title: "Strategy Gate",
        summary: selectedStrategy,
        tone: strategyTone,
        details: [
          { label: "Baseline MAE", value: formatNumber(mlMetrics?.baseline_mae_final) },
          { label: "MAE delta", value: formatSignedNumber(mlMetrics?.mae_improvement_vs_baseline) },
          { label: "Gate decision", value: candidateBeatsBaseline ? "Challenger wins" : "Baseline stays live" },
        ],
      },
      {
        step: "05",
        title: "Live Serving",
        summary: `${formatNumber(mlPredictionRows.length, 0)} slots`,
        tone: mlPredictionRows.length > 0 ? "good" : "neutral",
        details: [
          { label: "Prediction target", value: selectedMetric || "--" },
          { label: "Generated", value: formatDateTime(mlPredictions?.prediction_generated_at_utc) },
          { label: "Current horizon", value: `${lookaheadHours}h ahead` },
        ],
      },
    ],
    [
      candidateBeatsBaseline,
      collectorStatus,
      healthTone,
      lookaheadHours,
      mlHealthTone,
      mlLatestRun,
      mlMetrics,
      mlPredictionRows.length,
      mlPredictions,
      selectedMetric,
      selectedStrategy,
      strategyTone,
    ]
  );

  return (
    <div className="app-shell">
      <header className="hero">
        <div>
          <p className="eyebrow">IBEX Forecast Intelligence</p>
          <h1>History + Self-Learning Control Room</h1>
          <p className="hero-text">
            Track source updates, revision dynamics, challenger training, strategy gating, and live ML output in one place.
          </p>
        </div>
        <div className="hero-actions">
          <button className="primary-btn" onClick={() => loadMainData()}>
            Refresh
          </button>
          <div className="refresh-info">
            Last refresh: {lastRefreshAt ? lastRefreshAt.toLocaleTimeString() : "--"}
          </div>
          <div className="refresh-info">Build: {BUILD_TAG}</div>
        </div>
      </header>

      <SectionCard title="Scope Settings">
        <div className="controls-grid">
          <label>
            Source table
            <select value={selectedTable} onChange={(event) => setSelectedTable(event.target.value)}>
              {tableNames.map((tableName) => (
                <option key={tableName} value={tableName}>
                  {tableName}
                </option>
              ))}
            </select>
          </label>

          <label>
            Metric / ML target
            <select value={selectedMetric} onChange={(event) => setSelectedMetric(event.target.value)}>
              {metricOptions.map((metricName) => (
                <option key={metricName} value={metricName}>
                  {metricName}
                </option>
              ))}
            </select>
          </label>

          <label>
            Lookback (hours)
            <input
              type="number"
              min={1}
              max={240}
              value={lookbackHours}
              onChange={(event) => setLookbackHours(Number(event.target.value))}
            />
          </label>

          <label>
            Lookahead (hours)
            <input
              type="number"
              min={1}
              max={240}
              value={lookaheadHours}
              onChange={(event) => setLookaheadHours(Number(event.target.value))}
            />
          </label>

          <label>
            History rows
            <input
              type="number"
              min={100}
              max={50000}
              value={historyLimit}
              onChange={(event) => setHistoryLimit(Number(event.target.value))}
            />
          </label>

          <label>
            Versions lookback (days)
            <input
              type="number"
              min={1}
              max={120}
              value={versionsDays}
              onChange={(event) => setVersionsDays(Number(event.target.value))}
            />
          </label>

          <label>
            Collector runs rows
            <input
              type="number"
              min={10}
              max={1000}
              value={runsLimit}
              onChange={(event) => setRunsLimit(Number(event.target.value))}
            />
          </label>

          <label>
            ML runs rows
            <input
              type="number"
              min={5}
              max={200}
              value={mlRunsLimit}
              onChange={(event) => setMlRunsLimit(Number(event.target.value))}
            />
          </label>

          <label className="inline-toggle">
            Auto refresh
            <input
              type="checkbox"
              checked={autoRefresh}
              onChange={(event) => setAutoRefresh(event.target.checked)}
            />
          </label>

          <label>
            Refresh interval (sec)
            <input
              type="number"
              min={5}
              max={300}
              value={refreshSeconds}
              onChange={(event) => setRefreshSeconds(Number(event.target.value))}
            />
          </label>
        </div>
      </SectionCard>

      <section className="metrics-row">
        <MetricCard title="Collector Health" value={collectorStatus?.status || "unknown"} tone={healthTone} />
        <MetricCard
          title="Collector Age"
          value={collectorStatus?.age_seconds ? `${collectorStatus.age_seconds}s` : "--"}
          tone={collectorStatus?.is_stale ? "warn" : "neutral"}
          note={`Run status: ${collectorStatus?.latest_run?.status || "--"}`}
        />
        <MetricCard
          title="ML Trainer"
          value={mlStatus?.status || "unknown"}
          tone={mlHealthTone}
          note={mlLatestRun?.candidate_model_name || "No challenger yet"}
        />
        <MetricCard
          title="Live Strategy"
          value={selectedStrategy}
          tone={strategyTone}
          note={`Target: ${selectedMetric || "--"}`}
        />
        <MetricCard
          title="Baseline MAE"
          value={formatNumber(mlMetrics?.baseline_mae_final)}
          tone="neutral"
          note={`Test rows: ${formatNumber(mlLatestRun?.test_rows, 0)}`}
        />
        <MetricCard
          title="Challenger MAE"
          value={formatNumber(mlMetrics?.candidate_mae_final)}
          tone={candidateBeatsBaseline ? "good" : "warn"}
          note={`Delta vs baseline: ${formatSignedNumber(mlMetrics?.mae_improvement_vs_baseline)}`}
        />
      </section>

      {error && <p className="error-banner">Error: {error}</p>}
      {loading && <p className="loading-banner">Loading data...</p>}
      {mlError && !error && <p className="info-banner">ML note: {mlError}</p>}

      <nav className="tabs-row">
        <button className={activeTab === TAB_KEYS.CURRENT ? "tab active" : "tab"} onClick={() => setActiveTab(TAB_KEYS.CURRENT)}>
          Current Forecasts
        </button>
        <button className={activeTab === TAB_KEYS.ML ? "tab active" : "tab"} onClick={() => setActiveTab(TAB_KEYS.ML)}>
          ML Control Room
        </button>
        <button className={activeTab === TAB_KEYS.CHANGES ? "tab active" : "tab"} onClick={() => setActiveTab(TAB_KEYS.CHANGES)}>
          Change Feed
        </button>
        <button className={activeTab === TAB_KEYS.SLOT ? "tab active" : "tab"} onClick={() => setActiveTab(TAB_KEYS.SLOT)}>
          Slot Evolution
        </button>
        <button className={activeTab === TAB_KEYS.RUNS ? "tab active" : "tab"} onClick={() => setActiveTab(TAB_KEYS.RUNS)}>
          Collector Runs
        </button>
      </nav>

      {activeTab === TAB_KEYS.CURRENT && (
        <SectionCard title="Current Forecast Snapshot">
          <div className="chart-wrap">
            <ResponsiveContainer width="100%" height={320}>
              <LineChart data={currentChartRows}>
                <CartesianGrid strokeDasharray="3 3" stroke="#29404f" />
                <XAxis dataKey="time_slot_label" angle={-30} height={70} textAnchor="end" />
                <YAxis />
                <Tooltip />
                <Legend />
                <Line type="monotone" dataKey={selectedMetric} stroke="#f4a261" strokeWidth={2} dot={false} />
              </LineChart>
            </ResponsiveContainer>
          </div>

          <DataTable
            columns={[
              { key: "time_slot", label: "time_slot", render: (value) => formatDateTime(value) },
              ...metricOptions.map((metricName) => ({ key: metricName, label: metricName })),
              { key: "updated_at", label: "updated_at", render: (value) => formatDateTime(value) },
              { key: "created_at", label: "created_at", render: (value) => formatDateTime(value) },
            ]}
            rows={currentForecastRows}
            emptyText="No source rows in selected window."
          />
        </SectionCard>
      )}

      {activeTab === TAB_KEYS.ML && (
        <div className="section-stack">
          <SectionCard title="Pipeline Flow">
            <div className="pipeline-grid">
              {pipelineStages.map((stage) => (
                <PipelineStageCard key={stage.step} {...stage} />
              ))}
            </div>
          </SectionCard>

          <SectionCard title="Learning Decision">
            <div className="decision-banner">
              <div>
                <p className="decision-title">
                  {candidateBeatsBaseline
                    ? "Challenger beat baseline on the latest evaluation window."
                    : "Baseline remains live while the challenger keeps learning."}
                </p>
                <p className="decision-text">
                  Selected strategy: <strong>{selectedStrategy}</strong>. Evaluation window:{" "}
                  <strong>{formatDateTime(mlLatestRun?.evaluation_start)}</strong>
                  {" -> "}
                  <strong>{formatDateTime(mlLatestRun?.evaluation_end)}</strong>.
                </p>
              </div>
              <div className="decision-stats">
                <div>
                  <span>MAE improvement</span>
                  <strong>{formatSignedNumber(mlMetrics?.mae_improvement_vs_baseline)}</strong>
                </div>
                <div>
                  <span>RMSE improvement</span>
                  <strong>{formatSignedNumber(mlMetrics?.rmse_improvement_vs_baseline)}</strong>
                </div>
              </div>
            </div>
          </SectionCard>

          <div className="split-grid">
            <SectionCard title="Run Trend">
              <div className="chart-wrap chart-wrap-compact">
                <ResponsiveContainer width="100%" height={300}>
                  <LineChart data={mlRunChartRows}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#29404f" />
                    <XAxis dataKey="started_at_label" angle={-30} height={70} textAnchor="end" />
                    <YAxis />
                    <Tooltip />
                    <Legend />
                    <Line type="monotone" dataKey="baseline_mae_final" name="baseline_mae" stroke="#f4a261" strokeWidth={2} dot />
                    <Line type="monotone" dataKey="candidate_mae_final" name="candidate_mae" stroke="#2a9d8f" strokeWidth={2} dot />
                  </LineChart>
                </ResponsiveContainer>
              </div>
            </SectionCard>

            <SectionCard title="Run History">
              <DataTable
                columns={[
                  { key: "started_at", label: "started_at", render: (value) => formatDateTime(value) },
                  { key: "status", label: "status" },
                  { key: "selected_strategy", label: "selected_strategy" },
                  { key: "train_rows", label: "train_rows", render: (value) => formatNumber(value, 0) },
                  {
                    key: "metrics_json",
                    label: "baseline_mae / candidate_mae",
                    render: (value) =>
                      `${formatNumber(value?.baseline_mae_final)} / ${formatNumber(value?.candidate_mae_final)}`,
                  },
                ]}
                rows={mlRuns}
                emptyText="No ML runs recorded yet."
              />
            </SectionCard>
          </div>

          <div className="split-grid">
            <SectionCard title="Discovered Correlations">
              <InsightBars
                rows={mlCorrelations}
                valueKey="abs_correlation"
                labelKey="feature"
                color="#f4a261"
                emptyText="No correlation insights yet."
              />
            </SectionCard>

            <SectionCard title="Permutation Importances">
              <InsightBars
                rows={mlImportances}
                valueKey="importance_mean"
                labelKey="feature"
                color="#2a9d8f"
                emptyText="No feature importance insights yet."
              />
            </SectionCard>
          </div>

          <SectionCard title="Live Prediction Overlay">
            <div className="chart-wrap">
              <ResponsiveContainer width="100%" height={360}>
                <LineChart data={mlPredictionChartRows}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#29404f" />
                  <XAxis dataKey="time_slot_label" angle={-30} height={74} textAnchor="end" />
                  <YAxis />
                  <Tooltip />
                  <Legend />
                  <Line
                    type="monotone"
                    dataKey="baseline_predicted_final_value"
                    name="baseline_final"
                    stroke="#f4a261"
                    strokeWidth={2}
                    dot={false}
                  />
                  <Line
                    type="monotone"
                    dataKey="model_predicted_final_value"
                    name="challenger_final"
                    stroke="#2a9d8f"
                    strokeWidth={2}
                    dot={false}
                  />
                  <Line
                    type="monotone"
                    dataKey="selected_predicted_final_value"
                    name="selected_final"
                    stroke="#e76f51"
                    strokeWidth={3}
                    dot={false}
                  />
                </LineChart>
              </ResponsiveContainer>
            </div>

            <DataTable
              columns={[
                { key: "time_slot", label: "time_slot", render: (value) => formatDateTime(value) },
                { key: "current_target_value", label: "current", render: (value) => formatNumber(value) },
                {
                  key: "baseline_predicted_final_value",
                  label: "baseline_final",
                  render: (value) => formatNumber(value),
                },
                {
                  key: "model_predicted_final_value",
                  label: "challenger_final",
                  render: (value) => formatNumber(value),
                },
                {
                  key: "selected_predicted_final_value",
                  label: "selected_final",
                  render: (value) => formatNumber(value),
                },
                {
                  key: "selected_predicted_delta",
                  label: "selected_delta",
                  render: (value) => formatSignedNumber(value),
                },
                { key: "hours_to_delivery", label: "hours_to_delivery", render: (value) => formatNumber(value) },
                { key: "revision_number", label: "revision_number", render: (value) => formatNumber(value, 0) },
              ]}
              rows={mlPredictionRows}
              emptyText="ML predictions are not available yet."
            />
          </SectionCard>
        </div>
      )}

      {activeTab === TAB_KEYS.CHANGES && (
        <SectionCard title="History Change Feed">
          <div className="chart-wrap">
            <ResponsiveContainer width="100%" height={320}>
              <BarChart data={versionsChartRows}>
                <CartesianGrid strokeDasharray="3 3" stroke="#29404f" />
                <XAxis dataKey="time_slot_label" angle={-30} height={70} textAnchor="end" />
                <YAxis />
                <Tooltip />
                <Legend />
                <Bar dataKey="versions" fill="#2a9d8f" />
              </BarChart>
            </ResponsiveContainer>
          </div>

          <DataTable
            columns={[
              { key: "captured_at", label: "captured_at", render: (value) => formatDateTime(value) },
              { key: "time_slot", label: "time_slot", render: (value) => formatDateTime(value) },
              { key: selectedMetric, label: selectedMetric },
              { key: "changed_fields", label: "changed_fields", render: (value) => formatList(value) },
              { key: "change_details", label: "change_details", render: (value) => formatChangeDetails(value) },
            ]}
            rows={historyRows}
            emptyText="No history rows in selected window."
          />
        </SectionCard>
      )}

      {activeTab === TAB_KEYS.SLOT && (
        <SectionCard
          title="Selected Slot Evolution"
          extra={
            <select value={selectedSlot} onChange={(event) => setSelectedSlot(event.target.value)}>
              <option value="">Select time_slot</option>
              {[...new Set(historyRows.map((row) => row.time_slot).filter(Boolean))].map((slot) => (
                <option key={slot} value={slot}>
                  {formatDateTime(slot)}
                </option>
              ))}
            </select>
          }
        >
          <div className="chart-wrap">
            <ResponsiveContainer width="100%" height={320}>
              <LineChart data={slotChartRows}>
                <CartesianGrid strokeDasharray="3 3" stroke="#29404f" />
                <XAxis dataKey="captured_at_label" angle={-30} height={70} textAnchor="end" />
                <YAxis />
                <Tooltip />
                <Legend />
                <Line type="monotone" dataKey={selectedMetric} stroke="#e76f51" strokeWidth={2} dot />
              </LineChart>
            </ResponsiveContainer>
          </div>

          <DataTable
            columns={[
              { key: "captured_at", label: "captured_at", render: (value) => formatDateTime(value) },
              { key: selectedMetric, label: selectedMetric },
              { key: "changed_fields", label: "changed_fields", render: (value) => formatList(value) },
              { key: "change_details", label: "change_details", render: (value) => formatChangeDetails(value) },
            ]}
            rows={slotRows}
            emptyText="Select a time_slot to inspect evolution."
          />
        </SectionCard>
      )}

      {activeTab === TAB_KEYS.RUNS && (
        <SectionCard title="Collector Runs">
          <DataTable
            columns={[
              { key: "started_at", label: "started_at", render: (value) => formatDateTime(value) },
              { key: "finished_at", label: "finished_at", render: (value) => formatDateTime(value) },
              { key: "status", label: "status" },
              { key: "rows_inserted", label: "rows_inserted" },
              { key: "error_message", label: "error_message" },
            ]}
            rows={collectorRuns}
            emptyText="No collector runs yet."
          />
        </SectionCard>
      )}
    </div>
  );
}
