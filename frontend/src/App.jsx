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

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || "http://localhost:8000";

const TAB_KEYS = {
  CURRENT: "current",
  CHANGES: "changes",
  SLOT: "slot",
  RUNS: "runs",
};

function buildUrl(path, params = {}) {
  const url = new URL(path, API_BASE_URL);
  Object.entries(params).forEach(([key, value]) => {
    if (value !== undefined && value !== null && value !== "") {
      url.searchParams.set(key, String(value));
    }
  });
  return url.toString();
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

function MetricCard({ title, value, tone = "neutral" }) {
  return (
    <div className={`metric-card metric-${tone}`}>
      <p className="metric-title">{title}</p>
      <p className="metric-value">{value}</p>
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
  const [selectedSlot, setSelectedSlot] = useState("");
  const [activeTab, setActiveTab] = useState(TAB_KEYS.CURRENT);
  const [autoRefresh, setAutoRefresh] = useState(true);
  const [refreshSeconds, setRefreshSeconds] = useState(30);

  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [lastRefreshAt, setLastRefreshAt] = useState(null);

  const [collectorStatus, setCollectorStatus] = useState(null);
  const [collectorRuns, setCollectorRuns] = useState([]);
  const [currentForecastRows, setCurrentForecastRows] = useState([]);
  const [historyRows, setHistoryRows] = useState([]);
  const [versionsRows, setVersionsRows] = useState([]);
  const [slotRows, setSlotRows] = useState([]);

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
    if (!selectedTable) {
      return;
    }
    setLoading(true);
    setError("");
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
      setLastRefreshAt(new Date());
    } catch (requestError) {
      setError(requestError.message || "Failed to load data.");
    } finally {
      setLoading(false);
    }
  }, [historyLimit, lookaheadHours, lookbackHours, runsLimit, selectedTable, versionsDays]);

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

  const healthTone = collectorStatus?.status === "healthy"
    ? "good"
    : collectorStatus?.status === "failed"
      ? "bad"
      : collectorStatus?.status === "stale"
        ? "warn"
        : "neutral";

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

  return (
    <div className="app-shell">
      <header className="hero">
        <div>
          <p className="eyebrow">IBEX Forecast Intelligence</p>
          <h1>History Monitor</h1>
          <p className="hero-text">
            Monitor recorded forecasts and every change they went through per time_slot.
          </p>
        </div>
        <div className="hero-actions">
          <button className="primary-btn" onClick={() => loadMainData()}>
            Refresh
          </button>
          <div className="refresh-info">
            Last refresh: {lastRefreshAt ? lastRefreshAt.toLocaleTimeString() : "--"}
          </div>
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
            Metric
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
            Runs rows
            <input
              type="number"
              min={10}
              max={1000}
              value={runsLimit}
              onChange={(event) => setRunsLimit(Number(event.target.value))}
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
          title="Age (sec)"
          value={collectorStatus?.age_seconds ?? "--"}
          tone={collectorStatus?.is_stale ? "warn" : "neutral"}
        />
        <MetricCard
          title="Latest Run Rows"
          value={collectorStatus?.latest_run?.rows_inserted ?? "--"}
          tone="neutral"
        />
        <MetricCard
          title="Latest Run Status"
          value={collectorStatus?.latest_run?.status || "--"}
          tone={collectorStatus?.latest_run?.status === "failed" ? "bad" : "neutral"}
        />
      </section>

      {error && <p className="error-banner">Error: {error}</p>}
      {loading && <p className="loading-banner">Loading data...</p>}

      <nav className="tabs-row">
        <button className={activeTab === TAB_KEYS.CURRENT ? "tab active" : "tab"} onClick={() => setActiveTab(TAB_KEYS.CURRENT)}>
          Current Forecasts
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
