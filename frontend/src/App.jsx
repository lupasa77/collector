import { useCallback, useEffect, useMemo, useState } from "react";
import { BrowserRouter, NavLink, Navigate, Outlet, Route, Routes, useOutletContext, useSearchParams } from "react-router-dom";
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
import { DataTable, InsightBars, MetricCard, PipelineStageCard, QuickFact, SectionCard, StatusPill } from "./components/dashboard-ui";
import {
  BUILD_TAG,
  CHART_GRID_COLOR,
  CHART_TICK_COLOR,
  COLOR_CORAL,
  COLOR_ORANGE,
  COLOR_TEAL,
  NAV_ITEMS,
  coerceNumber,
  fetchJson,
  postJson,
  formatChangeDetails,
  formatDateTime,
  formatDurationSeconds,
  formatFieldLabel,
  formatList,
  formatNumber,
  formatSignedNumber,
  formatStatusLabel,
  formatStrategyLabel,
  formatTableLabel,
  pickLatestDate,
  toneFromStatus,
} from "./lib/dashboard";

function useDashboardData(searchParams, setSearchParams) {
  const [meta, setMeta] = useState(null);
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

  const selectedTable = searchParams.get("table") || "";
  const selectedMetric = searchParams.get("metric") || "";
  const selectedSlot = searchParams.get("slot") || "";
  const lookbackHours = coerceNumber(searchParams.get("lookback"), 24);
  const lookaheadHours = coerceNumber(searchParams.get("lookahead"), 72);
  const historyLimit = coerceNumber(searchParams.get("historyLimit"), 5000);
  const versionsDays = coerceNumber(searchParams.get("versionsDays"), 7);
  const runsLimit = coerceNumber(searchParams.get("runsLimit"), 200);
  const mlRunsLimit = coerceNumber(searchParams.get("mlRunsLimit"), 24);
  const refreshSeconds = coerceNumber(searchParams.get("refreshSeconds"), 30);
  const autoRefresh = searchParams.get("autoRefresh") !== "false";

  const updateParams = useCallback(
    (updates) => {
      const next = new URLSearchParams(searchParams);
      Object.entries(updates).forEach(([key, value]) => {
        if (value === undefined || value === null || value === "") {
          next.delete(key);
        } else {
          next.set(key, String(value));
        }
      });
      setSearchParams(next, { replace: true });
    },
    [searchParams, setSearchParams]
  );

  const tableNames = useMemo(() => Object.keys(meta?.tables || {}), [meta]);
  const tableSpec = useMemo(
    () => (selectedTable && meta?.tables ? meta.tables[selectedTable] : null),
    [meta, selectedTable]
  );
  const metricOptions = tableSpec?.fields || [];
  const slotOptions = useMemo(
    () => [...new Set((historyRows || []).map((row) => row.time_slot).filter(Boolean))],
    [historyRows]
  );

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
        mlMessages.push(`ML forecast: ${mlPredictionsResult.reason?.message || "not available yet"}`);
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
      setError(requestError.message || "Failed to load slot history.");
    }
  }, [selectedSlot, selectedTable]);

  useEffect(() => {
    loadMeta().catch((requestError) => {
      setError(requestError.message || "Failed to load metadata.");
    });
  }, [loadMeta]);

  useEffect(() => {
    if (tableNames.length > 0 && !selectedTable) {
      updateParams({ table: tableNames[0] });
    }
  }, [selectedTable, tableNames, updateParams]);

  useEffect(() => {
    if (!tableSpec) {
      return;
    }
    if (!metricOptions.includes(selectedMetric)) {
      updateParams({ metric: tableSpec.default_metric || metricOptions[0] || "" });
    }
  }, [metricOptions, selectedMetric, tableSpec, updateParams]);

  useEffect(() => {
    loadMainData().catch((requestError) => {
      setError(requestError.message || "Failed to load data.");
    });
  }, [loadMainData]);

  useEffect(() => {
    if (slotOptions.length === 0) {
      if (selectedSlot) {
        updateParams({ slot: "" });
      }
      return;
    }
    if (!selectedSlot || !slotOptions.includes(selectedSlot)) {
      updateParams({ slot: slotOptions[0] });
    }
  }, [selectedSlot, slotOptions, updateParams]);

  useEffect(() => {
    loadSlotData().catch((requestError) => {
      setError(requestError.message || "Failed to load slot history.");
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

  const currentChartRows = useMemo(
    () =>
      currentForecastRows.map((row) => ({
        ...row,
        time_slot_label: formatDateTime(row.time_slot),
      })),
    [currentForecastRows]
  );

  const versionsChartRows = useMemo(
    () =>
      versionsRows.map((row) => ({
        ...row,
        time_slot_label: formatDateTime(row.time_slot),
      })),
    [versionsRows]
  );

  const slotChartRows = useMemo(
    () =>
      slotRows.map((row) => ({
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
  const healthTone = toneFromStatus(collectorStatus?.status);
  const mlHealthTone = toneFromStatus(mlStatus?.status);
  const strategyTone =
    selectedStrategy === "ml_delta_model" ? "good" : selectedStrategy === "unknown" ? "neutral" : "warn";

  const mlRunChartRows = useMemo(
    () =>
      [...mlRuns].reverse().map((row) => ({
        ...row,
        started_at_label: formatDateTime(row.started_at),
        baseline_mae_final: row.metrics_json?.baseline_mae_final ?? null,
        candidate_mae_final: row.metrics_json?.candidate_mae_final ?? null,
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

  const selectedTableLabel = formatTableLabel(selectedTable);
  const selectedMetricLabel = formatFieldLabel(selectedMetric);
  const latestSourceUpdate = pickLatestDate(currentForecastRows, "updated_at");
  const latestHistoryCapture = pickLatestDate(historyRows, "captured_at");
  const uniqueChangedSlots = useMemo(
    () => new Set(historyRows.map((row) => row.time_slot).filter(Boolean)).size,
    [historyRows]
  );

  const mostRevisedSlot = useMemo(() => {
    if (versionsRows.length === 0) {
      return null;
    }
    return versionsRows.reduce((best, row) => {
      if (!best) {
        return row;
      }
      return Number(row.versions || 0) > Number(best.versions || 0) ? row : best;
    }, null);
  }, [versionsRows]);

  const selectedSlotDelta = useMemo(() => {
    if (slotRows.length < 2 || !selectedMetric) {
      return null;
    }
    const firstValue = Number(slotRows[0]?.[selectedMetric]);
    const lastValue = Number(slotRows[slotRows.length - 1]?.[selectedMetric]);
    if (!Number.isFinite(firstValue) || !Number.isFinite(lastValue)) {
      return null;
    }
    return lastValue - firstValue;
  }, [selectedMetric, slotRows]);

  const currentWindowLabel = useMemo(() => {
    if (currentForecastRows.length === 0) {
      return "--";
    }
    return `${formatDateTime(currentForecastRows[0].time_slot)} -> ${formatDateTime(
      currentForecastRows[currentForecastRows.length - 1].time_slot
    )}`;
  }, [currentForecastRows]);

  const pipelineStages = useMemo(
    () => [
      {
        step: "01",
        title: "Collector health",
        summary: formatStatusLabel(collectorStatus?.status || "unknown"),
        tone: healthTone,
        details: [
          { label: "Latest run", value: formatStatusLabel(collectorStatus?.latest_run?.status || "unknown") },
          { label: "Inserted rows", value: formatNumber(collectorStatus?.latest_run?.rows_inserted, 0) },
          { label: "Data freshness", value: formatDurationSeconds(collectorStatus?.age_seconds) },
        ],
      },
      {
        step: "02",
        title: "Training window",
        summary: formatStatusLabel(mlLatestRun?.status || mlStatus?.status || "unknown"),
        tone: mlHealthTone,
        details: [
          { label: "Training rows", value: formatNumber(mlLatestRun?.train_rows, 0) },
          { label: "Training slots", value: formatNumber(mlLatestRun?.train_slots, 0) },
          {
            label: "Window",
            value: `${formatDateTime(mlLatestRun?.window_start)} -> ${formatDateTime(mlLatestRun?.window_end)}`,
          },
        ],
      },
      {
        step: "03",
        title: "Candidate model",
        summary: mlLatestRun?.candidate_model_name ? "Ready" : "Missing",
        tone: candidateBeatsBaseline ? "good" : "warn",
        details: [
          { label: "Model", value: mlLatestRun?.candidate_model_name || "--" },
          { label: "Candidate MAE", value: formatNumber(mlMetrics?.candidate_mae_final) },
          { label: "Finished at", value: formatDateTime(mlLatestRun?.finished_at) },
        ],
      },
      {
        step: "04",
        title: "Strategy decision",
        summary: formatStrategyLabel(selectedStrategy),
        tone: strategyTone,
        details: [
          { label: "Baseline MAE", value: formatNumber(mlMetrics?.baseline_mae_final) },
          { label: "MAE delta", value: formatSignedNumber(mlMetrics?.mae_improvement_vs_baseline) },
          { label: "Decision", value: candidateBeatsBaseline ? "ML is active" : "Baseline stays active" },
        ],
      },
      {
        step: "05",
        title: "Active forecast",
        summary: mlPredictionRows.length > 0 ? `${formatNumber(mlPredictionRows.length, 0)} slots` : "No data",
        tone: mlPredictionRows.length > 0 ? "good" : "neutral",
        details: [
          { label: "Target metric", value: selectedMetricLabel },
          { label: "Generated at", value: formatDateTime(mlPredictions?.prediction_generated_at_utc) },
          { label: "Forecast horizon", value: `${lookaheadHours} h ahead` },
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
      mlStatus?.status,
      selectedMetricLabel,
      selectedStrategy,
      strategyTone,
    ]
  );

  return {
    autoRefresh,
    candidateBeatsBaseline,
    collectorRuns,
    collectorStatus,
    currentChartRows,
    currentForecastRows,
    currentWindowLabel,
    error,
    healthTone,
    historyLimit,
    historyRows,
    lastRefreshAt,
    latestHistoryCapture,
    latestSourceUpdate,
    loading,
    lookaheadHours,
    lookbackHours,
    meta,
    metricOptions,
    mlCorrelations,
    mlError,
    mlHealthTone,
    mlImportances,
    mlLatestRun,
    mlMetrics,
    mlPredictionChartRows,
    mlPredictionRows,
    mlPredictions,
    mlRunChartRows,
    mlRuns,
    mlRunsLimit,
    mlStatus,
    mostRevisedSlot,
    pipelineStages,
    refreshSeconds,
    runsLimit,
    selectedMetric,
    selectedMetricLabel,
    selectedSlot,
    selectedSlotDelta,
    selectedStrategy,
    selectedTable,
    selectedTableLabel,
    slotChartRows,
    slotOptions,
    slotRows,
    strategyTone,
    tableNames,
    uniqueChangedSlots,
    versionsChartRows,
    versionsDays,
    loadMainData,
    setAutoRefresh: (value) => updateParams({ autoRefresh: value ? "true" : "false" }),
    setHistoryLimit: (value) => updateParams({ historyLimit: value }),
    setLookaheadHours: (value) => updateParams({ lookahead: value }),
    setLookbackHours: (value) => updateParams({ lookback: value }),
    setMlRunsLimit: (value) => updateParams({ mlRunsLimit: value }),
    setRefreshSeconds: (value) => updateParams({ refreshSeconds: value }),
    setRunsLimit: (value) => updateParams({ runsLimit: value }),
    setSelectedMetric: (value) => updateParams({ metric: value, slot: "" }),
    setSelectedSlot: (value) => updateParams({ slot: value }),
    setSelectedTable: (value) => updateParams({ table: value, metric: "", slot: "" }),
    setVersionsDays: (value) => updateParams({ versionsDays: value }),
  };
}

function AppLayout({ dashboard }) {
  const {
    autoRefresh,
    currentForecastRows,
    error,
    lastRefreshAt,
    loading,
    lookaheadHours,
    lookbackHours,
    meta,
    metricOptions,
    mlError,
    refreshSeconds,
    selectedMetric,
    selectedMetricLabel,
    selectedTable,
    selectedTableLabel,
    tableNames,
    setAutoRefresh,
    setLookaheadHours,
    setLookbackHours,
    setRefreshSeconds,
    setSelectedMetric,
    setSelectedTable,
  } = dashboard;

  return (
    <div className="app-frame">
      <aside className="sidebar">
        <div className="brand-card">
          <p className="eyebrow">IBEX Forecast Monitor</p>
          <h1>Decision-ready market monitoring</h1>
          <p>Separate pages for current state, ML logic, revisions, slot history and operational health.</p>
        </div>

        <nav className="nav-stack">
          {NAV_ITEMS.map((item) => (
            <NavLink key={item.path} to={item.path} end={item.path === "/"} className={({ isActive }) => (isActive ? "nav-card active" : "nav-card")}>
              <span className="nav-card-label">{item.label}</span>
              <span className="nav-card-description">{item.description}</span>
            </NavLink>
          ))}
        </nav>

        <div className="sidebar-note">
          <span>Current market</span>
          <strong>{selectedTableLabel}</strong>
          <span>Metric</span>
          <strong>{selectedMetricLabel}</strong>
        </div>
      </aside>

      <div className="app-shell">
        <header className="topbar">
          <div>
            <p className="eyebrow">Operator Workspace</p>
            <h2>Clearer navigation, cleaner monitoring flow, English UI copy</h2>
            <p className="hero-text">Use one shared filter bar, then move between pages without losing context.</p>
          </div>

          <div className="hero-actions">
            <button className="primary-btn" onClick={() => dashboard.loadMainData()} disabled={loading}>
              {loading ? "Refreshing..." : "Refresh data"}
            </button>
            <div className="refresh-stack">
              <div className="refresh-badge">Last refresh: {lastRefreshAt ? formatDateTime(lastRefreshAt) : "--"}</div>
              <div className="refresh-badge">UI build: {BUILD_TAG}</div>
            </div>
          </div>
        </header>

        <section className="section-card filter-card">
          <div className="section-head">
            <div className="section-title-group">
              <h2>Shared filters</h2>
              <p>These controls persist across every page, so you keep one consistent analysis context.</p>
            </div>
          </div>

          <div className="controls-grid">
            <label>
              Market
              <select value={selectedTable} onChange={(event) => setSelectedTable(event.target.value)}>
                {tableNames.map((tableName) => (
                  <option key={tableName} value={tableName}>
                    {formatTableLabel(tableName)}
                  </option>
                ))}
              </select>
            </label>

            <label>
              Metric
              <select value={selectedMetric} onChange={(event) => setSelectedMetric(event.target.value)}>
                {metricOptions.map((metricName) => (
                  <option key={metricName} value={metricName}>
                    {formatFieldLabel(metricName)}
                  </option>
                ))}
              </select>
            </label>

            <label>
              Lookback hours
              <input
                type="number"
                min={1}
                max={240}
                value={lookbackHours}
                onChange={(event) => setLookbackHours(coerceNumber(event.target.value, lookbackHours))}
              />
            </label>

            <label>
              Lookahead hours
              <input
                type="number"
                min={1}
                max={240}
                value={lookaheadHours}
                onChange={(event) => setLookaheadHours(coerceNumber(event.target.value, lookaheadHours))}
              />
            </label>

            <label>
              Refresh every, sec
              <input
                type="number"
                min={5}
                max={300}
                value={refreshSeconds}
                onChange={(event) => setRefreshSeconds(coerceNumber(event.target.value, refreshSeconds))}
              />
            </label>

            <label className="toggle-card">
              <span>Auto refresh</span>
              <input type="checkbox" checked={autoRefresh} onChange={(event) => setAutoRefresh(event.target.checked)} />
            </label>
          </div>

          <div className="context-chips">
            <span className="context-chip">Market: {selectedTableLabel}</span>
            <span className="context-chip">Metric: {selectedMetricLabel}</span>
            <span className="context-chip">Window: {lookbackHours}h back / {lookaheadHours}h ahead</span>
            <span className="context-chip">Visible rows: {formatNumber(currentForecastRows.length, 0)}</span>
            {!meta ? <span className="context-chip">Loading metadata…</span> : null}
          </div>
        </section>

        {error ? <p className="error-banner">Error: {error}</p> : null}
        {loading ? <p className="loading-banner">Fetching the latest data…</p> : null}
        {mlError && !error ? <p className="info-banner">ML note: {mlError}</p> : null}

        <Outlet context={dashboard} />
      </div>
    </div>
  );
}

function OverviewPage() {
  const dashboard = useOutletContext();
  const {
    candidateBeatsBaseline,
    collectorStatus,
    currentChartRows,
    currentForecastRows,
    currentWindowLabel,
    healthTone,
    latestSourceUpdate,
    lookaheadHours,
    metricOptions,
    mlHealthTone,
    mlLatestRun,
    mlMetrics,
    mlStatus,
    selectedMetric,
    selectedMetricLabel,
    selectedStrategy,
    selectedTableLabel,
    strategyTone,
  } = dashboard;

  return (
    <div className="page-stack">
      <section className="metrics-row">
        <MetricCard
          title="Collector health"
          value={formatStatusLabel(collectorStatus?.status || "unknown")}
          tone={healthTone}
          note={`Latest run: ${formatStatusLabel(collectorStatus?.latest_run?.status || "unknown")}`}
        />
        <MetricCard
          title="Data freshness"
          value={formatDurationSeconds(collectorStatus?.age_seconds)}
          tone={collectorStatus?.is_stale ? "warn" : "neutral"}
          note={`Inserted rows: ${formatNumber(collectorStatus?.latest_run?.rows_inserted, 0)}`}
        />
        <MetricCard title="Market focus" value={selectedTableLabel} tone="neutral" note={`Metric: ${selectedMetricLabel}`} />
        <MetricCard
          title="ML module"
          value={formatStatusLabel(mlStatus?.status || "unknown")}
          tone={mlHealthTone}
          note={mlLatestRun?.candidate_model_name || "No trained candidate yet"}
        />
        <MetricCard
          title="Active strategy"
          value={formatStrategyLabel(selectedStrategy)}
          tone={strategyTone}
          note={`Forecast horizon: ${lookaheadHours} h`}
        />
        <MetricCard
          title="MAE delta"
          value={formatSignedNumber(mlMetrics?.mae_improvement_vs_baseline)}
          tone={candidateBeatsBaseline ? "good" : "warn"}
          note={`Baseline: ${formatNumber(mlMetrics?.baseline_mae_final)} | ML: ${formatNumber(mlMetrics?.candidate_mae_final)}`}
        />
      </section>

      <SectionCard title="Current forecast" description="Start here when you need the latest market picture for the selected metric.">
        <div className="facts-grid">
          <QuickFact label="Slots in range" value={formatNumber(currentForecastRows.length, 0)} />
          <QuickFact label="Visible window" value={currentWindowLabel} />
          <QuickFact label="Latest source update" value={formatDateTime(latestSourceUpdate)} note={selectedMetricLabel} />
        </div>

        <div className="chart-wrap">
          <ResponsiveContainer width="100%" height={320}>
            <LineChart data={currentChartRows}>
              <CartesianGrid strokeDasharray="3 3" stroke={CHART_GRID_COLOR} />
              <XAxis dataKey="time_slot_label" angle={-30} height={70} textAnchor="end" tick={{ fill: CHART_TICK_COLOR, fontSize: 12 }} />
              <YAxis tick={{ fill: CHART_TICK_COLOR, fontSize: 12 }} />
              <Tooltip />
              <Legend />
              <Line type="monotone" dataKey={selectedMetric} name={selectedMetricLabel} stroke={COLOR_TEAL} strokeWidth={2.5} dot={false} />
            </LineChart>
          </ResponsiveContainer>
        </div>

        <DataTable
          columns={[
            { key: "time_slot", label: formatFieldLabel("time_slot"), render: (value) => formatDateTime(value) },
            ...metricOptions.map((metricName) => ({
              key: metricName,
              label: formatFieldLabel(metricName),
              render: (value) => formatNumber(value),
            })),
            { key: "updated_at", label: formatFieldLabel("updated_at"), render: (value) => formatDateTime(value) },
            { key: "created_at", label: formatFieldLabel("created_at"), render: (value) => formatDateTime(value) },
          ]}
          rows={currentForecastRows}
          emptyText="No rows found for the selected time window."
        />
      </SectionCard>
    </div>
  );
}

function MlInsightsPage() {
  const dashboard = useOutletContext();
  const {
    candidateBeatsBaseline,
    lookaheadHours,
    mlCorrelations,
    mlImportances,
    mlLatestRun,
    mlMetrics,
    mlPredictionChartRows,
    mlPredictionRows,
    mlPredictions,
    mlRunChartRows,
    mlRuns,
    pipelineStages,
    selectedMetricLabel,
    selectedStrategy,
  } = dashboard;

  return (
    <div className="page-stack">
      <SectionCard title="How the ML decision is made" description="This page explains the path from collected history to the active forecast.">
        <div className="pipeline-grid">
          {pipelineStages.map((stage) => (
            <PipelineStageCard key={stage.step} {...stage} />
          ))}
        </div>
      </SectionCard>

      <SectionCard title="Latest evaluation summary" description="Use this block to judge whether the candidate model deserves to be active.">
        <div className="decision-banner">
          <div>
            <p className="decision-title">
              {candidateBeatsBaseline
                ? "The ML candidate outperformed the baseline in the latest evaluation window."
                : "The baseline is still more reliable, so it remains the active option."}
            </p>
            <p className="decision-text">
              Active strategy: <strong>{formatStrategyLabel(selectedStrategy)}</strong>. Evaluation window:{" "}
              <strong>{formatDateTime(mlLatestRun?.evaluation_start)}</strong>
              {" -> "}
              <strong>{formatDateTime(mlLatestRun?.evaluation_end)}</strong>.
            </p>
          </div>
          <div className="decision-stats">
            <div>
              <span>MAE delta</span>
              <strong>{formatSignedNumber(mlMetrics?.mae_improvement_vs_baseline)}</strong>
            </div>
            <div>
              <span>RMSE delta</span>
              <strong>{formatSignedNumber(mlMetrics?.rmse_improvement_vs_baseline)}</strong>
            </div>
          </div>
        </div>
      </SectionCard>

      <div className="split-grid">
        <SectionCard title="Quality trend" description="Track baseline vs ML error over recent training runs.">
          <div className="chart-wrap chart-wrap-compact">
            <ResponsiveContainer width="100%" height={300}>
              <LineChart data={mlRunChartRows}>
                <CartesianGrid strokeDasharray="3 3" stroke={CHART_GRID_COLOR} />
                <XAxis dataKey="started_at_label" angle={-30} height={70} textAnchor="end" tick={{ fill: CHART_TICK_COLOR, fontSize: 12 }} />
                <YAxis tick={{ fill: CHART_TICK_COLOR, fontSize: 12 }} />
                <Tooltip />
                <Legend />
                <Line type="monotone" dataKey="baseline_mae_final" name="Baseline MAE" stroke={COLOR_ORANGE} strokeWidth={2} dot />
                <Line type="monotone" dataKey="candidate_mae_final" name="ML MAE" stroke={COLOR_TEAL} strokeWidth={2} dot />
              </LineChart>
            </ResponsiveContainer>
          </div>
        </SectionCard>

        <SectionCard title="ML runs" description="A compact run history for quick comparisons across training jobs.">
          <DataTable
            columns={[
              { key: "started_at", label: formatFieldLabel("started_at"), render: (value) => formatDateTime(value) },
              {
                key: "status",
                label: formatFieldLabel("status"),
                render: (value) => <StatusPill label={formatStatusLabel(value)} tone={toneFromStatus(value)} />,
              },
              {
                key: "selected_strategy",
                label: formatFieldLabel("selected_strategy"),
                render: (value) => formatStrategyLabel(value),
              },
              { key: "train_rows", label: "Training rows", render: (value) => formatNumber(value, 0) },
              {
                key: "metrics_json",
                label: "MAE: baseline / ML",
                render: (value) => `${formatNumber(value?.baseline_mae_final)} / ${formatNumber(value?.candidate_mae_final)}`,
              },
            ]}
            rows={mlRuns}
            emptyText="No ML runs yet."
          />
        </SectionCard>
      </div>

      <div className="split-grid">
        <SectionCard title="Top correlations" description="Features that move most closely with the selected target metric.">
          <InsightBars rows={mlCorrelations} valueKey="abs_correlation" labelKey="feature" color={COLOR_ORANGE} emptyText="Correlation data is not available yet." />
        </SectionCard>

        <SectionCard title="Feature importance" description="Higher bars indicate stronger influence on the model output.">
          <InsightBars rows={mlImportances} valueKey="importance_mean" labelKey="feature" color={COLOR_TEAL} emptyText="Feature importance data is not available yet." />
        </SectionCard>
      </div>

      <SectionCard title="Selected forecast comparison" description="Compare baseline, ML candidate and final selected forecast side by side.">
        <div className="facts-grid">
          <QuickFact label="Current strategy" value={formatStrategyLabel(selectedStrategy)} />
          <QuickFact label="Forecasted slots" value={formatNumber(mlPredictionRows.length, 0)} />
          <QuickFact label="Generated at" value={formatDateTime(mlPredictions?.prediction_generated_at_utc)} note={`${selectedMetricLabel} | ${lookaheadHours} h horizon`} />
        </div>

        <div className="chart-wrap">
          <ResponsiveContainer width="100%" height={360}>
            <LineChart data={mlPredictionChartRows}>
              <CartesianGrid strokeDasharray="3 3" stroke={CHART_GRID_COLOR} />
              <XAxis dataKey="time_slot_label" angle={-30} height={74} textAnchor="end" tick={{ fill: CHART_TICK_COLOR, fontSize: 12 }} />
              <YAxis tick={{ fill: CHART_TICK_COLOR, fontSize: 12 }} />
              <Tooltip />
              <Legend />
              <Line type="monotone" dataKey="baseline_predicted_final_value" name="Baseline forecast" stroke={COLOR_ORANGE} strokeWidth={2} dot={false} />
              <Line type="monotone" dataKey="model_predicted_final_value" name="ML candidate" stroke={COLOR_TEAL} strokeWidth={2} dot={false} />
              <Line type="monotone" dataKey="selected_predicted_final_value" name="Selected forecast" stroke={COLOR_CORAL} strokeWidth={3} dot={false} />
            </LineChart>
          </ResponsiveContainer>
        </div>

        <DataTable
          columns={[
            { key: "time_slot", label: formatFieldLabel("time_slot"), render: (value) => formatDateTime(value) },
            { key: "current_target_value", label: formatFieldLabel("current_target_value"), render: (value) => formatNumber(value) },
            { key: "baseline_predicted_final_value", label: formatFieldLabel("baseline_predicted_final_value"), render: (value) => formatNumber(value) },
            { key: "model_predicted_final_value", label: formatFieldLabel("model_predicted_final_value"), render: (value) => formatNumber(value) },
            { key: "selected_predicted_final_value", label: formatFieldLabel("selected_predicted_final_value"), render: (value) => formatNumber(value) },
            { key: "selected_predicted_delta", label: formatFieldLabel("selected_predicted_delta"), render: (value) => formatSignedNumber(value) },
            { key: "hours_to_delivery", label: formatFieldLabel("hours_to_delivery"), render: (value) => formatNumber(value) },
            { key: "revision_number", label: formatFieldLabel("revision_number"), render: (value) => formatNumber(value, 0) },
          ]}
          rows={mlPredictionRows}
          emptyText="No ML predictions available yet."
        />
      </SectionCard>
    </div>
  );
}

function MarketChangesPage() {
  const dashboard = useOutletContext();
  const { historyLimit, historyRows, mostRevisedSlot, selectedMetric, selectedMetricLabel, setHistoryLimit, uniqueChangedSlots, versionsChartRows } =
    dashboard;

  return (
    <SectionCard
      title="Market change feed"
      description="Review the slots that changed and the fields that moved the most within the selected window."
      extra={
        <label className="inline-control">
          <span>Feed limit</span>
          <input type="number" min={100} max={50000} value={historyLimit} onChange={(event) => setHistoryLimit(coerceNumber(event.target.value, historyLimit))} />
        </label>
      }
    >
      <div className="facts-grid">
        <QuickFact label="Changes in window" value={formatNumber(historyRows.length, 0)} />
        <QuickFact label="Changed slots" value={formatNumber(uniqueChangedSlots, 0)} />
        <QuickFact label="Most revised slot" value={mostRevisedSlot ? formatDateTime(mostRevisedSlot.time_slot) : "--"} note={mostRevisedSlot ? `${formatNumber(mostRevisedSlot.versions, 0)} versions` : null} />
      </div>

      <div className="chart-wrap">
        <ResponsiveContainer width="100%" height={320}>
          <BarChart data={versionsChartRows}>
            <CartesianGrid strokeDasharray="3 3" stroke={CHART_GRID_COLOR} />
            <XAxis dataKey="time_slot_label" angle={-30} height={70} textAnchor="end" tick={{ fill: CHART_TICK_COLOR, fontSize: 12 }} />
            <YAxis tick={{ fill: CHART_TICK_COLOR, fontSize: 12 }} />
            <Tooltip />
            <Legend />
            <Bar dataKey="versions" name="Version count" fill={COLOR_ORANGE} radius={[10, 10, 0, 0]} />
          </BarChart>
        </ResponsiveContainer>
      </div>

      <DataTable
        columns={[
          { key: "captured_at", label: formatFieldLabel("captured_at"), render: (value) => formatDateTime(value) },
          { key: "time_slot", label: formatFieldLabel("time_slot"), render: (value) => formatDateTime(value) },
          { key: selectedMetric, label: selectedMetricLabel, render: (value) => formatNumber(value) },
          { key: "changed_fields", label: formatFieldLabel("changed_fields"), render: (value) => formatList(value, formatFieldLabel) },
          { key: "change_details", label: formatFieldLabel("change_details"), render: (value) => formatChangeDetails(value) },
        ]}
        rows={historyRows}
        emptyText="No changes found for the selected window."
      />
    </SectionCard>
  );
}

function SlotExplorerPage() {
  const dashboard = useOutletContext();
  const { latestHistoryCapture, selectedMetric, selectedMetricLabel, selectedSlot, selectedSlotDelta, setSelectedSlot, slotChartRows, slotOptions, slotRows } =
    dashboard;

  return (
    <SectionCard
      title="Slot explorer"
      description="Use this page to inspect one delivery slot and track how the forecast shifted over time."
      extra={
        <select value={selectedSlot} onChange={(event) => setSelectedSlot(event.target.value)}>
          <option value="">Select a delivery slot</option>
          {slotOptions.map((slot) => (
            <option key={slot} value={slot}>
              {formatDateTime(slot)}
            </option>
          ))}
        </select>
      }
    >
      <div className="facts-grid">
        <QuickFact label="Selected slot" value={selectedSlot ? formatDateTime(selectedSlot) : "--"} />
        <QuickFact label="Version count" value={formatNumber(slotRows.length, 0)} />
        <QuickFact label={`Delta for ${selectedMetricLabel}`} value={selectedSlotDelta === null ? "--" : formatSignedNumber(selectedSlotDelta)} note={`Latest history capture: ${formatDateTime(latestHistoryCapture)}`} />
      </div>

      <div className="chart-wrap">
        <ResponsiveContainer width="100%" height={320}>
          <LineChart data={slotChartRows}>
            <CartesianGrid strokeDasharray="3 3" stroke={CHART_GRID_COLOR} />
            <XAxis dataKey="captured_at_label" angle={-30} height={70} textAnchor="end" tick={{ fill: CHART_TICK_COLOR, fontSize: 12 }} />
            <YAxis tick={{ fill: CHART_TICK_COLOR, fontSize: 12 }} />
            <Tooltip />
            <Legend />
            <Line type="monotone" dataKey={selectedMetric} name={selectedMetricLabel} stroke={COLOR_CORAL} strokeWidth={2.5} dot />
          </LineChart>
        </ResponsiveContainer>
      </div>

      <DataTable
        columns={[
          { key: "captured_at", label: formatFieldLabel("captured_at"), render: (value) => formatDateTime(value) },
          { key: selectedMetric, label: selectedMetricLabel, render: (value) => formatNumber(value) },
          { key: "changed_fields", label: formatFieldLabel("changed_fields"), render: (value) => formatList(value, formatFieldLabel) },
          { key: "change_details", label: formatFieldLabel("change_details"), render: (value) => formatChangeDetails(value) },
        ]}
        rows={slotRows}
        emptyText="Select a slot to inspect its full revision history."
      />
    </SectionCard>
  );
}

function ActionControlPanel() {
  const dashboard = useOutletContext();
  const { loadMainData, lookaheadHours, selectedMetric, selectedMetricLabel, selectedTable, selectedTableLabel } = dashboard;
  const [tasks, setTasks] = useState([]);
  const [actionError, setActionError] = useState("");
  const [busyAction, setBusyAction] = useState("");

  const loadTasks = useCallback(async () => {
    const payload = await fetchJson("/api/actions", { limit: 12 });
    setTasks(payload.rows || []);
  }, []);

  useEffect(() => {
    loadTasks().catch(() => {});
  }, [loadTasks]);

  useEffect(() => {
    const hasRunning = tasks.some((task) => task.status === "running");
    if (!hasRunning) {
      return;
    }
    const timerId = setInterval(() => {
      loadTasks().catch(() => {});
    }, 2500);
    return () => clearInterval(timerId);
  }, [loadTasks, tasks]);

  const runAction = useCallback(
    async (actionName, path, body) => {
      setBusyAction(actionName);
      setActionError("");
      try {
        await postJson(path, body);
        await loadTasks();
        await loadMainData();
      } catch (requestError) {
        setActionError(requestError.message || "Failed to start action.");
      } finally {
        setBusyAction("");
      }
    },
    [loadMainData, loadTasks]
  );

  return (
    <SectionCard
      title="Manual controls"
      description="Trigger one-off collector, training and forecast actions directly from the UI."
    >
      <div className="action-grid">
        <button
          className="primary-btn"
          onClick={() => runAction("collector", "/api/actions/collector/run-once", {})}
          disabled={busyAction !== ""}
        >
          {busyAction === "collector" ? "Starting collector..." : "Run collector cycle"}
        </button>
        <button
          className="primary-btn secondary-btn"
          onClick={() =>
            runAction("training", "/api/actions/ml/train-once", {
              table: selectedTable,
              target_field: selectedMetric,
            })
          }
          disabled={busyAction !== ""}
        >
          {busyAction === "training" ? "Starting training..." : "Train ML model"}
        </button>
        <button
          className="primary-btn secondary-btn"
          onClick={() =>
            runAction("forecast", "/api/actions/ml/predict-current", {
              table: selectedTable,
              target_field: selectedMetric,
              lookback_hours: 0,
              lookahead_hours: lookaheadHours,
            })
          }
          disabled={busyAction !== ""}
        >
          {busyAction === "forecast" ? "Generating..." : "Generate current forecast"}
        </button>
      </div>

      <div className="context-chips">
        <span className="context-chip">Target market: {selectedTableLabel}</span>
        <span className="context-chip">Target metric: {selectedMetricLabel}</span>
        <span className="context-chip">Forecast horizon: {lookaheadHours}h</span>
      </div>

      {actionError ? <p className="error-banner">Action error: {actionError}</p> : null}

      <div className="action-history">
        {tasks.length === 0 ? (
          <p className="empty-text">No manual actions yet.</p>
        ) : (
          tasks.map((task) => (
            <article key={task.task_id} className="action-card">
              <div className="action-card-head">
                <div>
                  <p className="action-card-title">{task.label}</p>
                  <p className="action-card-meta">
                    {formatDateTime(task.started_at)} {task.finished_at ? `-> ${formatDateTime(task.finished_at)}` : ""}
                  </p>
                </div>
                <StatusPill label={formatStatusLabel(task.status)} tone={toneFromStatus(task.status)} />
              </div>
              <p className="action-card-copy">
                {task.params?.table ? `${formatTableLabel(task.params.table)} / ${formatFieldLabel(task.params.target_field)}` : "System-wide action"}
              </p>
              {task.result?.message ? <p className="action-card-copy">{task.result.message}</p> : null}
              {task.result?.details ? <p className="action-card-copy">{task.result.details}</p> : null}
              {task.error_message ? <p className="action-card-copy action-error-copy">{task.error_message}</p> : null}
            </article>
          ))
        )}
      </div>
    </SectionCard>
  );
}

function OperationsPage() {
  const dashboard = useOutletContext();
  const { collectorRuns, collectorStatus, latestHistoryCapture, mlRunsLimit, runsLimit, setMlRunsLimit, setRunsLimit, versionsDays, setVersionsDays } = dashboard;

  return (
    <div className="page-stack">
      <ActionControlPanel />
      <SectionCard
        title="Operations"
        description="Monitor collector runs, freshness and operational failures from one place."
        extra={
          <div className="inline-controls">
            <label className="inline-control">
              <span>Run limit</span>
              <input type="number" min={10} max={1000} value={runsLimit} onChange={(event) => setRunsLimit(coerceNumber(event.target.value, runsLimit))} />
            </label>
            <label className="inline-control">
              <span>ML run limit</span>
              <input type="number" min={5} max={200} value={mlRunsLimit} onChange={(event) => setMlRunsLimit(coerceNumber(event.target.value, mlRunsLimit))} />
            </label>
            <label className="inline-control">
              <span>Revision depth, days</span>
              <input type="number" min={1} max={120} value={versionsDays} onChange={(event) => setVersionsDays(coerceNumber(event.target.value, versionsDays))} />
            </label>
          </div>
        }
      >
        <div className="facts-grid">
          <QuickFact label="Latest status" value={formatStatusLabel(collectorRuns[0]?.status || collectorStatus?.latest_run?.status || "unknown")} />
          <QuickFact label="Inserted rows in latest run" value={formatNumber(collectorRuns[0]?.rows_inserted ?? collectorStatus?.latest_run?.rows_inserted, 0)} />
          <QuickFact label="Latest completion" value={formatDateTime(collectorRuns[0]?.finished_at || collectorStatus?.latest_run?.finished_at)} note={`Latest history capture: ${formatDateTime(latestHistoryCapture)}`} />
        </div>

        <DataTable
          columns={[
            { key: "started_at", label: formatFieldLabel("started_at"), render: (value) => formatDateTime(value) },
            { key: "finished_at", label: formatFieldLabel("finished_at"), render: (value) => formatDateTime(value) },
            { key: "status", label: formatFieldLabel("status"), render: (value) => <StatusPill label={formatStatusLabel(value)} tone={toneFromStatus(value)} /> },
            { key: "rows_inserted", label: formatFieldLabel("rows_inserted"), render: (value) => formatNumber(value, 0) },
            { key: "error_message", label: formatFieldLabel("error_message") },
          ]}
          rows={collectorRuns}
          emptyText="No collector runs yet."
        />
      </SectionCard>
    </div>
  );
}

function AppContent() {
  const [searchParams, setSearchParams] = useSearchParams();
  const dashboard = useDashboardData(searchParams, setSearchParams);

  return (
    <Routes>
      <Route element={<AppLayout dashboard={dashboard} />}>
        <Route index element={<OverviewPage />} />
        <Route path="/ml-insights" element={<MlInsightsPage />} />
        <Route path="/market-changes" element={<MarketChangesPage />} />
        <Route path="/slot-explorer" element={<SlotExplorerPage />} />
        <Route path="/operations" element={<OperationsPage />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  );
}

export default function App() {
  return (
    <BrowserRouter>
      <AppContent />
    </BrowserRouter>
  );
}
