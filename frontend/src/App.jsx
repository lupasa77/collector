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

const TAB_CONFIG = [
  {
    key: TAB_KEYS.CURRENT,
    label: "Текущие прогнозы",
    description: "Что система видит прямо сейчас",
  },
  {
    key: TAB_KEYS.ML,
    label: "Решение ML",
    description: "Как модель выбрала рабочий прогноз",
  },
  {
    key: TAB_KEYS.CHANGES,
    label: "Лента изменений",
    description: "Какие часы пересчитывались чаще всего",
  },
  {
    key: TAB_KEYS.SLOT,
    label: "История часа",
    description: "Как менялся один выбранный слот",
  },
  {
    key: TAB_KEYS.RUNS,
    label: "Запуски сбора",
    description: "Журнал работы коллектора и ошибки",
  },
];

const TABLE_LABELS = {
  ibex_dayahead: "Day-ahead рынок",
  ibex_during: "Intraday рынок",
  ibex_during_15: "Intraday 15 минут",
};

const FIELD_LABELS = {
  price: "Цена",
  average_price: "Средняя цена",
  last_price: "Последняя цена",
  max_price: "Максимум",
  min_price: "Минимум",
  traded_energy: "Объем энергии",
  time_slot: "Час поставки",
  created_at: "Создано",
  updated_at: "Обновлено",
  captured_at: "Зафиксировано",
  source_created_at: "Источник: создано",
  source_updated_at: "Источник: обновлено",
  changed_fields: "Измененные поля",
  change_details: "Что изменилось",
  started_at: "Старт",
  finished_at: "Завершение",
  status: "Статус",
  rows_inserted: "Новых строк",
  error_message: "Ошибка",
  selected_strategy: "Выбранная стратегия",
  current_target_value: "Текущее значение",
  baseline_predicted_final_value: "Базовый прогноз",
  model_predicted_final_value: "ML-прогноз",
  selected_predicted_final_value: "Итоговый прогноз",
  selected_predicted_delta: "Изменение",
  hours_to_delivery: "Часов до поставки",
  revision_number: "Номер ревизии",
  initial_snapshot: "Первичный снимок",
};

const STATUS_LABELS = {
  healthy: "Все в порядке",
  success: "Успешно",
  failed: "Ошибка",
  stale: "Данные устарели",
  warning: "Нужно внимание",
  unknown: "Нет данных",
  skipped: "Пропущено",
  skipped_lock: "Пропущено: занят лок",
  ok: "ОК",
  degraded: "Есть проблема",
};

const STRATEGY_LABELS = {
  ml_delta_model: "ML-модель",
  naive_current_value: "Текущее значение",
  unknown: "Нет данных",
};

const BUILD_TAG = "ui-clarity-rus-2026-04-28";
const CHART_GRID_COLOR = "#d7dee3";
const CHART_TICK_COLOR = "#5f7380";
const COLOR_TEAL = "#157a6e";
const COLOR_ORANGE = "#d97745";
const COLOR_CORAL = "#cc5a3f";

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

function coerceNumber(value, fallback) {
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : fallback;
}

function titleCase(value) {
  if (!value) {
    return "--";
  }
  const normalized = String(value).replace(/_/g, " ").trim();
  if (!normalized) {
    return "--";
  }
  return normalized.charAt(0).toUpperCase() + normalized.slice(1);
}

function formatDateTime(value) {
  if (!value) {
    return "--";
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return String(value);
  }
  return date.toLocaleString("ru-RU", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function formatNumber(value, maximumFractionDigits = 2) {
  if (value === undefined || value === null || value === "") {
    return "--";
  }
  const parsed = Number(value);
  if (!Number.isFinite(parsed)) {
    return String(value);
  }
  return new Intl.NumberFormat("ru-RU", {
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

function formatDurationSeconds(value) {
  if (value === undefined || value === null || value === "") {
    return "--";
  }
  const seconds = Number(value);
  if (!Number.isFinite(seconds)) {
    return String(value);
  }
  if (seconds < 60) {
    return `${formatNumber(seconds, 0)} сек`;
  }
  if (seconds < 3600) {
    return `${formatNumber(seconds / 60, 0)} мин`;
  }
  return `${formatNumber(seconds / 3600, 1)} ч`;
}

function formatFieldLabel(value) {
  if (!value) {
    return "--";
  }
  return FIELD_LABELS[value] || titleCase(value);
}

function formatTableLabel(value) {
  if (!value) {
    return "--";
  }
  return TABLE_LABELS[value] || titleCase(value);
}

function formatStatusLabel(value) {
  if (!value) {
    return "--";
  }
  return STATUS_LABELS[value] || titleCase(value);
}

function formatStrategyLabel(value) {
  if (!value) {
    return "--";
  }
  return STRATEGY_LABELS[value] || titleCase(value);
}

function formatList(values, itemFormatter = (item) => String(item)) {
  if (!Array.isArray(values) || values.length === 0) {
    return "--";
  }
  return values.map((item) => itemFormatter(item)).join(", ");
}

function formatCellValue(value) {
  if (value === undefined || value === null || value === "") {
    return "--";
  }
  if (typeof value === "number") {
    return formatNumber(value);
  }
  if (typeof value === "boolean") {
    return value ? "Да" : "Нет";
  }
  if (Array.isArray(value)) {
    return formatList(value);
  }
  if (typeof value === "object") {
    return JSON.stringify(value);
  }
  if (typeof value === "string") {
    return /^\d{4}-\d{2}-\d{2}/.test(value) ? formatDateTime(value) : value;
  }
  return String(value);
}

function formatChangeDetails(details) {
  if (!Array.isArray(details) || details.length === 0) {
    return "--";
  }
  return details
    .map((item) => `${formatFieldLabel(item.field)}: ${formatCellValue(item.old)} -> ${formatCellValue(item.new)}`)
    .join(" | ");
}

function toneFromStatus(status) {
  if (status === "healthy" || status === "success" || status === "ok") {
    return "good";
  }
  if (status === "failed") {
    return "bad";
  }
  if (status === "stale" || status === "skipped" || status === "skipped_lock" || status === "warning" || status === "degraded") {
    return "warn";
  }
  return "neutral";
}

function pickLatestDate(rows, key) {
  let latestValue = null;
  let latestTime = Number.NEGATIVE_INFINITY;

  (rows || []).forEach((row) => {
    const candidate = row?.[key];
    if (!candidate) {
      return;
    }
    const parsed = new Date(candidate).getTime();
    if (!Number.isNaN(parsed) && parsed > latestTime) {
      latestValue = candidate;
      latestTime = parsed;
    }
  });

  return latestValue;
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

function QuickFact({ label, value, note }) {
  return (
    <article className="quick-fact">
      <p className="quick-fact-label">{label}</p>
      <p className="quick-fact-value">{value}</p>
      {note ? <p className="quick-fact-note">{note}</p> : null}
    </article>
  );
}

function SectionCard({ title, description, children, extra }) {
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

function TabButton({ tab, active, onClick }) {
  return (
    <button className={active ? "tab-card active" : "tab-card"} onClick={onClick}>
      <span className="tab-card-label">{tab.label}</span>
      <span className="tab-card-description">{tab.description}</span>
    </button>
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

function DataTable({ columns, rows, emptyText = "Нет данных" }) {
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
        mlMessages.push(`Статус ML: ${mlStatusResult.reason?.message || "не удалось загрузить"}`);
      }

      if (mlRunsResult.status === "fulfilled") {
        setMlRuns(mlRunsResult.value.rows || []);
      } else {
        setMlRuns([]);
        mlMessages.push(`Запуски ML: ${mlRunsResult.reason?.message || "не удалось загрузить"}`);
      }

      if (mlPredictionsResult.status === "fulfilled") {
        setMlPredictions(mlPredictionsResult.value);
      } else {
        setMlPredictions(null);
        mlMessages.push(`Прогноз ML: ${mlPredictionsResult.reason?.message || "пока недоступен"}`);
      }

      setMlError(mlMessages.join(" | "));
      setLastRefreshAt(new Date());
    } catch (requestError) {
      setError(requestError.message || "Не удалось загрузить данные.");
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
      setError(requestError.message || "Не удалось загрузить историю выбранного часа.");
    }
  }, [selectedSlot, selectedTable]);

  useEffect(() => {
    loadMeta().catch((requestError) => {
      setError(requestError.message || "Не удалось загрузить метаданные.");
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
      setError(requestError.message || "Не удалось загрузить данные.");
    });
  }, [loadMainData]);

  useEffect(() => {
    if (slotOptions.length === 0) {
      setSelectedSlot("");
      return;
    }
    if (!selectedSlot || !slotOptions.includes(selectedSlot)) {
      setSelectedSlot(slotOptions[0]);
    }
  }, [selectedSlot, slotOptions]);

  useEffect(() => {
    loadSlotData().catch((requestError) => {
      setError(requestError.message || "Не удалось загрузить историю выбранного часа.");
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
  const strategyTone =
    selectedStrategy === "ml_delta_model" ? "good" : selectedStrategy === "unknown" ? "neutral" : "warn";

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

  const selectedTableLabel = formatTableLabel(selectedTable);
  const selectedMetricLabel = formatFieldLabel(selectedMetric);
  const latestSourceUpdate = pickLatestDate(currentForecastRows, "updated_at");
  const latestHistoryCapture = pickLatestDate(historyRows, "captured_at");

  const uniqueChangedSlots = useMemo(
    () => new Set((historyRows || []).map((row) => row.time_slot).filter(Boolean)).size,
    [historyRows]
  );

  const mostRevisedSlot = useMemo(() => {
    if (!versionsRows || versionsRows.length === 0) {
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
    if (!slotRows || slotRows.length < 2 || !selectedMetric) {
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
    if (!currentForecastRows || currentForecastRows.length === 0) {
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
        title: "Сбор истории",
        summary: formatStatusLabel(collectorStatus?.status || "unknown"),
        tone: healthTone,
        details: [
          { label: "Последний запуск", value: formatStatusLabel(collectorStatus?.latest_run?.status || "unknown") },
          { label: "Новых строк", value: formatNumber(collectorStatus?.latest_run?.rows_inserted, 0) },
          { label: "Возраст данных", value: formatDurationSeconds(collectorStatus?.age_seconds) },
        ],
      },
      {
        step: "02",
        title: "Подготовка выборки",
        summary: formatStatusLabel(mlLatestRun?.status || mlStatus?.status || "unknown"),
        tone: mlHealthTone,
        details: [
          { label: "Строк обучения", value: formatNumber(mlLatestRun?.train_rows, 0) },
          { label: "Слотов обучения", value: formatNumber(mlLatestRun?.train_slots, 0) },
          {
            label: "Окно",
            value: `${formatDateTime(mlLatestRun?.window_start)} -> ${formatDateTime(mlLatestRun?.window_end)}`,
          },
        ],
      },
      {
        step: "03",
        title: "Обучение кандидата",
        summary: mlLatestRun?.candidate_model_name ? "Модель готова" : "Нет модели",
        tone: candidateBeatsBaseline ? "good" : "warn",
        details: [
          { label: "Модель", value: mlLatestRun?.candidate_model_name || "--" },
          { label: "MAE модели", value: formatNumber(mlMetrics?.candidate_mae_final) },
          { label: "Завершено", value: formatDateTime(mlLatestRun?.finished_at) },
        ],
      },
      {
        step: "04",
        title: "Выбор стратегии",
        summary: formatStrategyLabel(selectedStrategy),
        tone: strategyTone,
        details: [
          { label: "MAE базы", value: formatNumber(mlMetrics?.baseline_mae_final) },
          { label: "Разница MAE", value: formatSignedNumber(mlMetrics?.mae_improvement_vs_baseline) },
          { label: "Решение", value: candidateBeatsBaseline ? "ML включен" : "База остается активной" },
        ],
      },
      {
        step: "05",
        title: "Рабочий прогноз",
        summary: mlPredictionRows.length > 0 ? `${formatNumber(mlPredictionRows.length, 0)} слотов` : "Нет данных",
        tone: mlPredictionRows.length > 0 ? "good" : "neutral",
        details: [
          { label: "Целевой показатель", value: selectedMetricLabel },
          { label: "Сформировано", value: formatDateTime(mlPredictions?.prediction_generated_at_utc) },
          { label: "Горизонт", value: `${lookaheadHours} ч вперед` },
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

  return (
    <div className="app-shell">
      <header className="hero">
        <div className="hero-copy">
          <p className="eyebrow">Мониторинг прогнозов IBEX</p>
          <h1>Понятная картина по изменениям, качеству и рабочему прогнозу</h1>
          <p className="hero-text">
            Интерфейс собран вокруг главных вопросов: жив ли сбор данных, что актуально сейчас, где прогноз дергался
            сильнее всего и какой вариант в итоге выбрала ML-модель.
          </p>
          <div className="context-chips">
            <span className="context-chip">Источник: {selectedTableLabel}</span>
            <span className="context-chip">Показатель: {selectedMetricLabel}</span>
            <span className="context-chip">
              {autoRefresh ? `Автообновление каждые ${refreshSeconds} сек` : "Автообновление выключено"}
            </span>
          </div>
        </div>

        <div className="hero-actions">
          <button className="primary-btn" onClick={() => loadMainData()} disabled={loading}>
            {loading ? "Обновляем..." : "Обновить данные"}
          </button>
          <div className="refresh-stack">
            <div className="refresh-badge">Последнее обновление: {lastRefreshAt ? formatDateTime(lastRefreshAt) : "--"}</div>
            <div className="refresh-badge">Версия интерфейса: {BUILD_TAG}</div>
          </div>
        </div>
      </header>

      <SectionCard
        title="Что отслеживаем"
        description="Обычно достаточно выбрать рынок, показатель и окно по времени. Остальные параметры нужны только для более глубокого разбора."
      >
        <div className="controls-layout">
          <div className="controls-main">
            <div className="controls-grid controls-grid-primary">
              <label>
                Рынок
                <select value={selectedTable} onChange={(event) => setSelectedTable(event.target.value)}>
                  {tableNames.map((tableName) => (
                    <option key={tableName} value={tableName}>
                      {formatTableLabel(tableName)}
                    </option>
                  ))}
                </select>
              </label>

              <label>
                Показатель
                <select value={selectedMetric} onChange={(event) => setSelectedMetric(event.target.value)}>
                  {metricOptions.map((metricName) => (
                    <option key={metricName} value={metricName}>
                      {formatFieldLabel(metricName)}
                    </option>
                  ))}
                </select>
              </label>

              <label>
                Сколько часов назад смотреть
                <input
                  type="number"
                  min={1}
                  max={240}
                  value={lookbackHours}
                  onChange={(event) => setLookbackHours(coerceNumber(event.target.value, lookbackHours))}
                />
              </label>

              <label>
                Сколько часов вперед смотреть
                <input
                  type="number"
                  min={1}
                  max={240}
                  value={lookaheadHours}
                  onChange={(event) => setLookaheadHours(coerceNumber(event.target.value, lookaheadHours))}
                />
              </label>

              <label className="toggle-card">
                <span>Автообновление</span>
                <input
                  type="checkbox"
                  checked={autoRefresh}
                  onChange={(event) => setAutoRefresh(event.target.checked)}
                />
              </label>
            </div>

            <details className="advanced-settings">
              <summary>Расширенные настройки</summary>
              <div className="controls-grid controls-grid-advanced">
                <label>
                  Частота обновления, сек
                  <input
                    type="number"
                    min={5}
                    max={300}
                    value={refreshSeconds}
                    onChange={(event) => setRefreshSeconds(coerceNumber(event.target.value, refreshSeconds))}
                  />
                </label>

                <label>
                  Строк в ленте изменений
                  <input
                    type="number"
                    min={100}
                    max={50000}
                    value={historyLimit}
                    onChange={(event) => setHistoryLimit(coerceNumber(event.target.value, historyLimit))}
                  />
                </label>

                <label>
                  Глубина графика ревизий, дней
                  <input
                    type="number"
                    min={1}
                    max={120}
                    value={versionsDays}
                    onChange={(event) => setVersionsDays(coerceNumber(event.target.value, versionsDays))}
                  />
                </label>

                <label>
                  Сколько запусков коллектора показать
                  <input
                    type="number"
                    min={10}
                    max={1000}
                    value={runsLimit}
                    onChange={(event) => setRunsLimit(coerceNumber(event.target.value, runsLimit))}
                  />
                </label>

                <label>
                  Сколько запусков ML показать
                  <input
                    type="number"
                    min={5}
                    max={200}
                    value={mlRunsLimit}
                    onChange={(event) => setMlRunsLimit(coerceNumber(event.target.value, mlRunsLimit))}
                  />
                </label>
              </div>
            </details>
          </div>

          <aside className="selection-panel">
            <p className="selection-panel-title">Текущий контекст</p>
            <div className="selection-panel-list">
              <p>
                <span>Источник</span>
                <strong>{selectedTableLabel}</strong>
              </p>
              <p>
                <span>Показатель</span>
                <strong>{selectedMetricLabel}</strong>
              </p>
              <p>
                <span>Окно анализа</span>
                <strong>
                  {lookbackHours} ч назад / {lookaheadHours} ч вперед
                </strong>
              </p>
              <p>
                <span>Актуальные слоты</span>
                <strong>{formatNumber(currentForecastRows.length, 0)}</strong>
              </p>
            </div>
          </aside>
        </div>
      </SectionCard>

      <section className="metrics-row">
        <MetricCard
          title="Сбор истории"
          value={formatStatusLabel(collectorStatus?.status || "unknown")}
          tone={healthTone}
          note={`Последний запуск: ${formatStatusLabel(collectorStatus?.latest_run?.status || "unknown")}`}
        />
        <MetricCard
          title="Свежесть данных"
          value={formatDurationSeconds(collectorStatus?.age_seconds)}
          tone={collectorStatus?.is_stale ? "warn" : "neutral"}
          note={`Новых строк: ${formatNumber(collectorStatus?.latest_run?.rows_inserted, 0)}`}
        />
        <MetricCard
          title="Выбранный срез"
          value={selectedTableLabel}
          tone="neutral"
          note={`Показатель: ${selectedMetricLabel}`}
        />
        <MetricCard
          title="ML-модуль"
          value={formatStatusLabel(mlStatus?.status || "unknown")}
          tone={mlHealthTone}
          note={mlLatestRun?.candidate_model_name || "Пока нет обученного кандидата"}
        />
        <MetricCard
          title="Активная стратегия"
          value={formatStrategyLabel(selectedStrategy)}
          tone={strategyTone}
          note={`Горизонт прогноза: ${lookaheadHours} ч`}
        />
        <MetricCard
          title="Разница по MAE"
          value={formatSignedNumber(mlMetrics?.mae_improvement_vs_baseline)}
          tone={candidateBeatsBaseline ? "good" : "warn"}
          note={`База: ${formatNumber(mlMetrics?.baseline_mae_final)} | ML: ${formatNumber(mlMetrics?.candidate_mae_final)}`}
        />
      </section>

      {error && <p className="error-banner">Ошибка: {error}</p>}
      {loading && <p className="loading-banner">Данные обновляются...</p>}
      {mlError && !error && <p className="info-banner">ML: {mlError}</p>}

      <nav className="tabs-grid">
        {TAB_CONFIG.map((tab) => (
          <TabButton
            key={tab.key}
            tab={tab}
            active={activeTab === tab.key}
            onClick={() => setActiveTab(tab.key)}
          />
        ))}
      </nav>

      {activeTab === TAB_KEYS.CURRENT && (
        <SectionCard
          title="Текущие прогнозы"
          description="Верхний график показывает выбранный показатель по окну времени, а таблица ниже дает полную расшифровку строк."
        >
          <div className="facts-grid">
            <QuickFact label="Сколько слотов в окне" value={formatNumber(currentForecastRows.length, 0)} />
            <QuickFact label="Период на графике" value={currentWindowLabel} />
            <QuickFact
              label="Последнее обновление источника"
              value={formatDateTime(latestSourceUpdate)}
              note={selectedMetricLabel}
            />
          </div>

          <div className="chart-wrap">
            <ResponsiveContainer width="100%" height={320}>
              <LineChart data={currentChartRows}>
                <CartesianGrid strokeDasharray="3 3" stroke={CHART_GRID_COLOR} />
                <XAxis
                  dataKey="time_slot_label"
                  angle={-30}
                  height={70}
                  textAnchor="end"
                  tick={{ fill: CHART_TICK_COLOR, fontSize: 12 }}
                />
                <YAxis tick={{ fill: CHART_TICK_COLOR, fontSize: 12 }} />
                <Tooltip />
                <Legend />
                <Line
                  type="monotone"
                  dataKey={selectedMetric}
                  name={selectedMetricLabel}
                  stroke={COLOR_TEAL}
                  strokeWidth={2.5}
                  dot={false}
                />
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
            emptyText="В выбранном окне нет строк из источника."
          />
        </SectionCard>
      )}

      {activeTab === TAB_KEYS.ML && (
        <div className="section-stack">
          <SectionCard
            title="Как ML принимает решение"
            description="Пять шагов ниже показывают путь от сбора истории до итогового прогноза, который сейчас используется."
          >
            <div className="pipeline-grid">
              {pipelineStages.map((stage) => (
                <PipelineStageCard key={stage.step} {...stage} />
              ))}
            </div>
          </SectionCard>

          <SectionCard
            title="Итог последней проверки"
            description="Этот блок отвечает на главный вопрос: стоит ли доверять ML-кандидату сейчас или лучше оставить базовый прогноз."
          >
            <div className="decision-banner">
              <div>
                <p className="decision-title">
                  {candidateBeatsBaseline
                    ? "ML-кандидат оказался лучше базового прогноза на последнем окне проверки."
                    : "Базовый прогноз пока надежнее, поэтому он остается рабочим."}
                </p>
                <p className="decision-text">
                  Активная стратегия: <strong>{formatStrategyLabel(selectedStrategy)}</strong>. Окно проверки:{" "}
                  <strong>{formatDateTime(mlLatestRun?.evaluation_start)}</strong>
                  {" -> "}
                  <strong>{formatDateTime(mlLatestRun?.evaluation_end)}</strong>.
                </p>
              </div>
              <div className="decision-stats">
                <div>
                  <span>Изменение MAE</span>
                  <strong>{formatSignedNumber(mlMetrics?.mae_improvement_vs_baseline)}</strong>
                </div>
                <div>
                  <span>Изменение RMSE</span>
                  <strong>{formatSignedNumber(mlMetrics?.rmse_improvement_vs_baseline)}</strong>
                </div>
              </div>
            </div>
          </SectionCard>

          <div className="split-grid">
            <SectionCard
              title="Динамика качества"
              description="Линии показывают, как менялась ошибка базового прогноза и ML-кандидата от запуска к запуску."
            >
              <div className="chart-wrap chart-wrap-compact">
                <ResponsiveContainer width="100%" height={300}>
                  <LineChart data={mlRunChartRows}>
                    <CartesianGrid strokeDasharray="3 3" stroke={CHART_GRID_COLOR} />
                    <XAxis
                      dataKey="started_at_label"
                      angle={-30}
                      height={70}
                      textAnchor="end"
                      tick={{ fill: CHART_TICK_COLOR, fontSize: 12 }}
                    />
                    <YAxis tick={{ fill: CHART_TICK_COLOR, fontSize: 12 }} />
                    <Tooltip />
                    <Legend />
                    <Line
                      type="monotone"
                      dataKey="baseline_mae_final"
                      name="Базовый MAE"
                      stroke={COLOR_ORANGE}
                      strokeWidth={2}
                      dot
                    />
                    <Line
                      type="monotone"
                      dataKey="candidate_mae_final"
                      name="ML MAE"
                      stroke={COLOR_TEAL}
                      strokeWidth={2}
                      dot
                    />
                  </LineChart>
                </ResponsiveContainer>
              </div>
            </SectionCard>

            <SectionCard
              title="История запусков ML"
              description="Таблица нужна, когда хочется увидеть статус каждого обучения и быстро сравнить качество базы и кандидата."
            >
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
                  { key: "train_rows", label: "Строк обучения", render: (value) => formatNumber(value, 0) },
                  {
                    key: "metrics_json",
                    label: "MAE: база / ML",
                    render: (value) =>
                      `${formatNumber(value?.baseline_mae_final)} / ${formatNumber(value?.candidate_mae_final)}`,
                  },
                ]}
                rows={mlRuns}
                emptyText="Запусков ML пока нет."
              />
            </SectionCard>
          </div>

          <div className="split-grid">
            <SectionCard
              title="Что сильнее связано с целевым показателем"
              description="Быстрая подсказка по признакам, которые ведут себя наиболее похоже на выбранную метрику."
            >
              <InsightBars
                rows={mlCorrelations}
                valueKey="abs_correlation"
                labelKey="feature"
                color={COLOR_ORANGE}
                emptyText="Корреляции пока не рассчитаны."
              />
            </SectionCard>

            <SectionCard
              title="Какие признаки сильнее влияют на модель"
              description="Чем выше столбец, тем заметнее вклад признака в итоговый ML-прогноз."
            >
              <InsightBars
                rows={mlImportances}
                valueKey="importance_mean"
                labelKey="feature"
                color={COLOR_TEAL}
                emptyText="Важности признаков пока не рассчитаны."
              />
            </SectionCard>
          </div>

          <SectionCard
            title="Сравнение рабочего прогноза"
            description="Ниже видно, как расходятся базовый вариант, ML-кандидат и итоговый прогноз, который система решила использовать."
          >
            <div className="facts-grid">
              <QuickFact label="Стратегия сейчас" value={formatStrategyLabel(selectedStrategy)} />
              <QuickFact label="Слотов с прогнозом" value={formatNumber(mlPredictionRows.length, 0)} />
              <QuickFact
                label="Когда рассчитан прогноз"
                value={formatDateTime(mlPredictions?.prediction_generated_at_utc)}
                note={selectedMetricLabel}
              />
            </div>

            <div className="chart-wrap">
              <ResponsiveContainer width="100%" height={360}>
                <LineChart data={mlPredictionChartRows}>
                  <CartesianGrid strokeDasharray="3 3" stroke={CHART_GRID_COLOR} />
                  <XAxis
                    dataKey="time_slot_label"
                    angle={-30}
                    height={74}
                    textAnchor="end"
                    tick={{ fill: CHART_TICK_COLOR, fontSize: 12 }}
                  />
                  <YAxis tick={{ fill: CHART_TICK_COLOR, fontSize: 12 }} />
                  <Tooltip />
                  <Legend />
                  <Line
                    type="monotone"
                    dataKey="baseline_predicted_final_value"
                    name="Базовый прогноз"
                    stroke={COLOR_ORANGE}
                    strokeWidth={2}
                    dot={false}
                  />
                  <Line
                    type="monotone"
                    dataKey="model_predicted_final_value"
                    name="ML-кандидат"
                    stroke={COLOR_TEAL}
                    strokeWidth={2}
                    dot={false}
                  />
                  <Line
                    type="monotone"
                    dataKey="selected_predicted_final_value"
                    name="Итоговый прогноз"
                    stroke={COLOR_CORAL}
                    strokeWidth={3}
                    dot={false}
                  />
                </LineChart>
              </ResponsiveContainer>
            </div>

            <DataTable
              columns={[
                { key: "time_slot", label: formatFieldLabel("time_slot"), render: (value) => formatDateTime(value) },
                { key: "current_target_value", label: formatFieldLabel("current_target_value"), render: (value) => formatNumber(value) },
                {
                  key: "baseline_predicted_final_value",
                  label: formatFieldLabel("baseline_predicted_final_value"),
                  render: (value) => formatNumber(value),
                },
                {
                  key: "model_predicted_final_value",
                  label: formatFieldLabel("model_predicted_final_value"),
                  render: (value) => formatNumber(value),
                },
                {
                  key: "selected_predicted_final_value",
                  label: formatFieldLabel("selected_predicted_final_value"),
                  render: (value) => formatNumber(value),
                },
                {
                  key: "selected_predicted_delta",
                  label: formatFieldLabel("selected_predicted_delta"),
                  render: (value) => formatSignedNumber(value),
                },
                {
                  key: "hours_to_delivery",
                  label: formatFieldLabel("hours_to_delivery"),
                  render: (value) => formatNumber(value),
                },
                {
                  key: "revision_number",
                  label: formatFieldLabel("revision_number"),
                  render: (value) => formatNumber(value, 0),
                },
              ]}
              rows={mlPredictionRows}
              emptyText="ML-прогнозов пока нет."
            />
          </SectionCard>
        </div>
      )}

      {activeTab === TAB_KEYS.CHANGES && (
        <SectionCard
          title="Лента изменений"
          description="Каждая строка ниже — это новый снимок, в котором выбранный час действительно изменился по сравнению с предыдущей версией."
        >
          <div className="facts-grid">
            <QuickFact label="Всего изменений в окне" value={formatNumber(historyRows.length, 0)} />
            <QuickFact label="Сколько слотов менялось" value={formatNumber(uniqueChangedSlots, 0)} />
            <QuickFact
              label="Самый пересчитываемый слот"
              value={mostRevisedSlot ? formatDateTime(mostRevisedSlot.time_slot) : "--"}
              note={mostRevisedSlot ? `${formatNumber(mostRevisedSlot.versions, 0)} версий` : null}
            />
          </div>

          <div className="chart-wrap">
            <ResponsiveContainer width="100%" height={320}>
              <BarChart data={versionsChartRows}>
                <CartesianGrid strokeDasharray="3 3" stroke={CHART_GRID_COLOR} />
                <XAxis
                  dataKey="time_slot_label"
                  angle={-30}
                  height={70}
                  textAnchor="end"
                  tick={{ fill: CHART_TICK_COLOR, fontSize: 12 }}
                />
                <YAxis tick={{ fill: CHART_TICK_COLOR, fontSize: 12 }} />
                <Tooltip />
                <Legend />
                <Bar dataKey="versions" name="Количество версий" fill={COLOR_ORANGE} radius={[10, 10, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>

          <DataTable
            columns={[
              { key: "captured_at", label: formatFieldLabel("captured_at"), render: (value) => formatDateTime(value) },
              { key: "time_slot", label: formatFieldLabel("time_slot"), render: (value) => formatDateTime(value) },
              { key: selectedMetric, label: selectedMetricLabel, render: (value) => formatNumber(value) },
              {
                key: "changed_fields",
                label: formatFieldLabel("changed_fields"),
                render: (value) => formatList(value, formatFieldLabel),
              },
              {
                key: "change_details",
                label: formatFieldLabel("change_details"),
                render: (value) => formatChangeDetails(value),
              },
            ]}
            rows={historyRows}
            emptyText="В выбранном окне изменений не найдено."
          />
        </SectionCard>
      )}

      {activeTab === TAB_KEYS.SLOT && (
        <SectionCard
          title="История выбранного часа"
          description="Здесь удобно разбирать один конкретный слот: как часто он менялся, куда сдвигался прогноз и какие поля правились."
          extra={
            <select value={selectedSlot} onChange={(event) => setSelectedSlot(event.target.value)}>
              <option value="">Выберите час поставки</option>
              {slotOptions.map((slot) => (
                <option key={slot} value={slot}>
                  {formatDateTime(slot)}
                </option>
              ))}
            </select>
          }
        >
          <div className="facts-grid">
            <QuickFact label="Выбранный слот" value={selectedSlot ? formatDateTime(selectedSlot) : "--"} />
            <QuickFact label="Сколько версий по слоту" value={formatNumber(slotRows.length, 0)} />
            <QuickFact
              label={`Смещение по метрике "${selectedMetricLabel}"`}
              value={selectedSlotDelta === null ? "--" : formatSignedNumber(selectedSlotDelta)}
              note={`Последняя фиксация: ${formatDateTime(pickLatestDate(slotRows, "captured_at"))}`}
            />
          </div>

          <div className="chart-wrap">
            <ResponsiveContainer width="100%" height={320}>
              <LineChart data={slotChartRows}>
                <CartesianGrid strokeDasharray="3 3" stroke={CHART_GRID_COLOR} />
                <XAxis
                  dataKey="captured_at_label"
                  angle={-30}
                  height={70}
                  textAnchor="end"
                  tick={{ fill: CHART_TICK_COLOR, fontSize: 12 }}
                />
                <YAxis tick={{ fill: CHART_TICK_COLOR, fontSize: 12 }} />
                <Tooltip />
                <Legend />
                <Line
                  type="monotone"
                  dataKey={selectedMetric}
                  name={selectedMetricLabel}
                  stroke={COLOR_CORAL}
                  strokeWidth={2.5}
                  dot
                />
              </LineChart>
            </ResponsiveContainer>
          </div>

          <DataTable
            columns={[
              { key: "captured_at", label: formatFieldLabel("captured_at"), render: (value) => formatDateTime(value) },
              { key: selectedMetric, label: selectedMetricLabel, render: (value) => formatNumber(value) },
              {
                key: "changed_fields",
                label: formatFieldLabel("changed_fields"),
                render: (value) => formatList(value, formatFieldLabel),
              },
              {
                key: "change_details",
                label: formatFieldLabel("change_details"),
                render: (value) => formatChangeDetails(value),
              },
            ]}
            rows={slotRows}
            emptyText="Выберите час поставки, чтобы посмотреть его историю."
          />
        </SectionCard>
      )}

      {activeTab === TAB_KEYS.RUNS && (
        <SectionCard
          title="Запуски сборщика"
          description="Если есть пробелы в истории или устаревшие данные, обычно ответ находится именно здесь."
        >
          <div className="facts-grid">
            <QuickFact
              label="Последний статус"
              value={formatStatusLabel(collectorRuns[0]?.status || collectorStatus?.latest_run?.status || "unknown")}
            />
            <QuickFact
              label="Новых строк в последнем запуске"
              value={formatNumber(collectorRuns[0]?.rows_inserted ?? collectorStatus?.latest_run?.rows_inserted, 0)}
            />
            <QuickFact
              label="Последнее завершение"
              value={formatDateTime(collectorRuns[0]?.finished_at || collectorStatus?.latest_run?.finished_at)}
              note={`Последняя фиксация истории: ${formatDateTime(latestHistoryCapture)}`}
            />
          </div>

          <DataTable
            columns={[
              { key: "started_at", label: formatFieldLabel("started_at"), render: (value) => formatDateTime(value) },
              { key: "finished_at", label: formatFieldLabel("finished_at"), render: (value) => formatDateTime(value) },
              {
                key: "status",
                label: formatFieldLabel("status"),
                render: (value) => <StatusPill label={formatStatusLabel(value)} tone={toneFromStatus(value)} />,
              },
              { key: "rows_inserted", label: formatFieldLabel("rows_inserted"), render: (value) => formatNumber(value, 0) },
              { key: "error_message", label: formatFieldLabel("error_message") },
            ]}
            rows={collectorRuns}
            emptyText="Запусков коллектора пока нет."
          />
        </SectionCard>
      )}
    </div>
  );
}
