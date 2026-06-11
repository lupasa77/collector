export const BUILD_TAG = "forecast-studio-mvp1-2026-05-14";

export const CHART_GRID_COLOR = "rgba(85, 98, 112, 0.14)";
export const CHART_TICK_COLOR = "#5f6c7a";
export const COLOR_OWN = "#0f766e";
export const COLOR_ACTIVE = "#c45e2f";
export const COLOR_EXCHANGE = "#315d8b";
export const COLOR_BASELINE = "#826046";
export const COLOR_ACTUAL = "#161f28";
export const COLOR_ALERT = "#b1492f";

export const TABLE_LABELS = {
  ibex_dayahead: "ibex_dayahead",
  ibex_during: "ibex_during",
  ibex_during_15: "ibex_during_15",
};

export const FIELD_LABELS = {
  price: "price",
  average_price: "average_price",
  last_price: "last_price",
  max_price: "max_price",
  min_price: "min_price",
  traded_energy: "traded_energy",
};

export const SOURCE_TYPE_LABELS = {
  actual: "Actual",
  exchange_dayahead: "Exchange dayahead",
  exchange_intraday: "Exchange intraday",
  exchange_intraday_15: "Exchange intraday 15 min",
  own_model_forecast: "Own model forecast",
  active_forecast: "Active forecast",
  seasonal_baseline: "Seasonal baseline",
  blend_baseline: "Blend baseline",
  current_baseline: "Current baseline",
  manual_override: "Manual override",
};

export const STRATEGY_LABELS = {
  baseline_router: "Baseline router",
  ml_correction: "ML correction",
  fallback_baseline: "Fallback baseline",
  current: "Current baseline",
  seasonal: "Seasonal baseline",
  blend: "Blend baseline",
  ml_delta_model: "ML candidate",
};

export const STATUS_LABELS = {
  ok: "OK",
  healthy: "Healthy",
  success: "Successful",
  running: "Running",
  queued: "Queued",
  failed: "Failed",
  warning: "Needs attention",
  stale: "Stale",
  degraded: "Degraded",
  skipped: "Skipped",
  skipped_lock: "Skipped: lock busy",
  experiment_only: "Experiment only",
  rejected: "Rejected",
  active: "Active",
  open: "Open",
  acknowledged: "Acknowledged",
  resolved: "Resolved",
  reopened: "Reopened",
  unknown: "Unknown",
};

export const BASIC_ADVANCED_EXPERT = [
  { value: "basic", label: "Basic" },
  { value: "advanced", label: "Advanced" },
  { value: "expert", label: "Expert" },
];

export const APP_PAGES = [
  {
    path: "/",
    label: "Cockpit",
    description: "Executive and operator overview",
  },
  {
    path: "/market-explorer",
    label: "Market Explorer",
    description: "Delivery Timeline, Slot Forensics, Forecast Surface",
  },
  {
    path: "/dataset-studio",
    label: "Dataset Studio",
    description: "Versioned dataset scope, validation, preview",
  },
  {
    path: "/training-studio",
    label: "Training Studio",
    description: "Method cards, resources, one Train button",
  },
  {
    path: "/model-registry",
    label: "Model Registry",
    description: "Artifacts, assignments, compatibility checks",
  },
];

export const EXPLORER_MODES = [
  { value: "timeline", label: "Delivery Timeline" },
  { value: "forensics", label: "Slot Forensics" },
  { value: "surface", label: "Forecast Surface" },
];

export const FORENSICS_METRICS = [
  { value: "value", label: "value" },
  { value: "value_minus_actual", label: "value minus actual" },
  { value: "forecast_error", label: "forecast error" },
  { value: "own_minus_exchange", label: "own minus exchange" },
];

export const SURFACE_MODES = [
  { value: "forecast_value", label: "Forecast value" },
  { value: "forecast_error", label: "Forecast error" },
  { value: "own_minus_exchange", label: "Own minus exchange" },
  { value: "winner_map", label: "Winner map" },
  { value: "missing_data", label: "Missing data" },
];

export const RESOURCE_PROFILES = [
  {
    id: "cpu_small",
    label: "CPU small",
    description: "Fast preview profile for smoke checks.",
    details: {
      workers: "auto",
      gpu: "off",
      parallelFolds: "limited",
      bootstrap: "off",
      importance: "off",
    },
  },
  {
    id: "cpu_full",
    label: "CPU full",
    description: "Default production-safe training profile.",
    details: {
      workers: "auto",
      gpu: "off",
      parallelFolds: "yes",
      bootstrap: "yes",
      importance: "yes",
    },
  },
  {
    id: "gpu_experiment",
    label: "GPU experiment",
    description: "For GPU-capable experimental methods only.",
    details: {
      workers: "auto",
      gpu: "on",
      parallelFolds: "yes",
      bootstrap: "yes",
      importance: "yes",
    },
  },
  {
    id: "background_low",
    label: "Background low priority",
    description: "Long-running training with minimal operator pressure.",
    details: {
      workers: "conservative",
      gpu: "off",
      parallelFolds: "limited",
      bootstrap: "yes",
      importance: "optional",
    },
  },
];

export const DATASET_PRESETS = [
  {
    id: "intraday15_correction",
    label: "Intraday 15-min correction dataset",
    description: "Best fit for IBEX intraday 15-minute correction work.",
  },
  {
    id: "dayahead_market",
    label: "Day-ahead market price dataset",
    description: "Focused setup for ibex_dayahead / price.",
  },
  {
    id: "baseline_only",
    label: "Baseline-only dataset",
    description: "Small and safe setup for baseline audits.",
  },
  {
    id: "debug_small",
    label: "Debug small dataset",
    description: "Compact preview-friendly dataset for fast iteration.",
  },
];

export const VALIDATION_PRESETS = [
  {
    id: "walk_forward_nested",
    label: "Walk-forward nested",
    description: "Production-like validation with nested walk-forward splits.",
  },
  {
    id: "baseline_audit",
    label: "Baseline audit only",
    description: "Baseline and readiness checks without deep model comparison.",
  },
  {
    id: "fast_smoke",
    label: "Fast smoke test",
    description: "Quick validation for early dataset or UI iteration.",
  },
];

export const FEATURE_GROUPS = [
  { key: "calendar", label: "Calendar features", defaultState: "included" },
  { key: "exchange_state", label: "Current exchange state", defaultState: "included" },
  { key: "revision_dynamics", label: "Revision dynamics", defaultState: "included" },
  { key: "lagged_actuals", label: "Lagged actuals", defaultState: "included" },
  { key: "seasonal_feature", label: "Seasonal as feature", defaultState: "excluded" },
];

export const TRAINING_METHOD_ORDER = [
  "baseline_router",
  "ridge",
  "huber",
  "elastic_net",
  "gradient_boosting",
  "random_forest",
];

export const STORAGE_KEYS = {
  datasetVersions: "ibex-forecast-studio.dataset-versions",
  defaultAssignments: "ibex-forecast-studio.default-assignments",
  uiJobs: "ibex-forecast-studio.ui-jobs",
};

export function buildUrl(path, params = {}) {
  const search = new URLSearchParams();
  Object.entries(params).forEach(([key, value]) => {
    if (value !== undefined && value !== null && value !== "") {
      search.set(key, String(value));
    }
  });
  const query = search.toString();
  return query ? `${path}?${query}` : path;
}

export async function fetchJson(path, params = {}) {
  return requestJson(buildUrl(path, params));
}

export async function postJson(path, body = {}) {
  return requestJson(path, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify(body),
  });
}

async function requestJson(url, options = {}) {
  let response;
  try {
    response = await fetch(url, {
      ...options,
      headers: {
        Accept: "application/json",
        ...(options.headers || {}),
      },
    });
  } catch (error) {
    const detail = error instanceof Error && error.message ? error.message : "network request failed";
    throw new Error(`Cannot reach API endpoint ${url}. Check that the API is running and that /api is proxied correctly. Original error: ${detail}`);
  }

  return handleJsonResponse(response);
}

async function handleJsonResponse(response) {
  const contentType = response.headers.get("content-type") || "";

  if (!response.ok) {
    let message = `${response.status} ${response.statusText}`;
    try {
      if (contentType.includes("application/json")) {
        const errorPayload = await response.json();
        if (errorPayload?.detail) {
          message = typeof errorPayload.detail === "string" ? errorPayload.detail : JSON.stringify(errorPayload.detail);
        }
      } else {
        const errorText = (await response.text()).trim();
        if (errorText) {
          const compact = errorText.replace(/\s+/g, " ").slice(0, 220);
          message = compact;
        }
      }
    } catch {
      // Keep default message.
    }
    if (response.status === 404 && response.url?.includes("/api/")) {
      message = `API route ${response.url} returned 404. If you run the frontend with Vite, make sure the dev proxy points to the backend API.`;
    }
    throw new Error(message);
  }

  if (!contentType.includes("application/json")) {
    throw new Error(`API endpoint ${response.url || "unknown"} returned ${contentType || "a non-JSON response"} instead of JSON.`);
  }

  return response.json();
}

export function coerceNumber(value, fallback) {
  if (value === undefined || value === null || value === "") {
    return fallback;
  }
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : fallback;
}

export function clamp(value, min, max) {
  return Math.min(Math.max(value, min), max);
}

export function titleCase(value) {
  if (!value) {
    return "--";
  }
  const normalized = String(value).replace(/[_./-]+/g, " ").trim();
  if (!normalized) {
    return "--";
  }
  return normalized.charAt(0).toUpperCase() + normalized.slice(1);
}

export function formatDateTime(value) {
  if (!value) {
    return "--";
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return String(value);
  }
  return date.toLocaleString("en-GB", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
    timeZone: "UTC",
  }) + " UTC";
}

export function formatShortTime(value) {
  if (!value) {
    return "--";
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return String(value);
  }
  return date.toLocaleString("en-GB", {
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
    timeZone: "UTC",
  });
}

export function formatDate(value) {
  if (!value) {
    return "--";
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return String(value);
  }
  return date.toLocaleDateString("en-GB", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    timeZone: "UTC",
  });
}

export function formatNumber(value, maximumFractionDigits = 2) {
  if (value === undefined || value === null || value === "") {
    return "--";
  }
  const parsed = Number(value);
  if (!Number.isFinite(parsed)) {
    return String(value);
  }
  return new Intl.NumberFormat("en-GB", {
    maximumFractionDigits,
  }).format(parsed);
}

export function formatSignedNumber(value, maximumFractionDigits = 2) {
  if (value === undefined || value === null || value === "") {
    return "--";
  }
  const parsed = Number(value);
  if (!Number.isFinite(parsed)) {
    return String(value);
  }
  if (parsed > 0) {
    return `+${formatNumber(parsed, maximumFractionDigits)}`;
  }
  return formatNumber(parsed, maximumFractionDigits);
}

export function formatPercent(value, maximumFractionDigits = 1) {
  if (value === undefined || value === null || value === "") {
    return "--";
  }
  const parsed = Number(value);
  if (!Number.isFinite(parsed)) {
    return String(value);
  }
  return `${formatNumber(parsed * 100, maximumFractionDigits)}%`;
}

export function formatStatusLabel(value) {
  if (!value) {
    return "--";
  }
  return STATUS_LABELS[value] || titleCase(value);
}

export function formatStrategyLabel(value) {
  if (!value) {
    return "--";
  }
  return STRATEGY_LABELS[value] || titleCase(value);
}

export function formatTableLabel(value) {
  if (!value) {
    return "--";
  }
  return TABLE_LABELS[value] || value;
}

export function formatFieldLabel(value) {
  if (!value) {
    return "--";
  }
  return FIELD_LABELS[value] || value;
}

export function makeForecastProductId(table, targetField) {
  return `${table}.${targetField}`;
}

export function parseForecastProductId(forecastProductId) {
  if (!forecastProductId || !forecastProductId.includes(".")) {
    return { table: "ibex_during_15", targetField: "last_price" };
  }
  const [table, targetField] = forecastProductId.split(".");
  return { table, targetField };
}

export function buildForecastProducts(tables = {}) {
  return Object.entries(tables).flatMap(([tableName, spec]) =>
    (spec?.fields || []).map((field) => ({
      id: makeForecastProductId(tableName, field),
      table: tableName,
      targetField: field,
      label: `${formatTableLabel(tableName)} / ${formatFieldLabel(field)}`,
      compactLabel: `${tableName} / ${field}`,
    }))
  );
}

export function formatForecastProductLabel(forecastProductId) {
  const { table, targetField } = parseForecastProductId(forecastProductId);
  return `${formatTableLabel(table)} / ${formatFieldLabel(targetField)}`;
}

export function formatSourceTypeLabel(value) {
  if (!value) {
    return "--";
  }
  return SOURCE_TYPE_LABELS[value] || titleCase(value);
}

export function resolveHorizonClass(horizonMinutes) {
  const minutes = Number(horizonMinutes);
  if (!Number.isFinite(minutes)) {
    return "unknown";
  }
  if (minutes <= 60) {
    return "short_term";
  }
  if (minutes <= 12 * 60) {
    return "medium_term";
  }
  if (minutes <= 48 * 60) {
    return "long_term";
  }
  return "day_ahead_horizon";
}

export function formatHorizonClass(value) {
  if (value === "short_term") {
    return "short_term 0-1h";
  }
  if (value === "medium_term") {
    return "medium_term 1-12h";
  }
  if (value === "long_term") {
    return "long_term 12-48h";
  }
  if (value === "day_ahead_horizon") {
    return "day_ahead_horizon 24h+";
  }
  return "--";
}

export function toneFromStatus(status) {
  if (["ok", "healthy", "success", "active", "resolved"].includes(status)) {
    return "good";
  }
  if (["failed", "open", "reopened"].includes(status)) {
    return "bad";
  }
  if (["running", "queued", "warning", "stale", "degraded", "acknowledged", "skipped", "skipped_lock", "rejected"].includes(status)) {
    return "warn";
  }
  return "neutral";
}

export function toneFromNumericComparison(value, threshold = 0.001) {
  const parsed = Number(value);
  if (!Number.isFinite(parsed)) {
    return "neutral";
  }
  if (parsed > threshold) {
    return "good";
  }
  if (parsed < -threshold) {
    return "bad";
  }
  return "neutral";
}

export function deriveEvidenceStatus(completedDeliveryDays, requiredDeliveryDays) {
  const completed = Number(completedDeliveryDays) || 0;
  const required = Number(requiredDeliveryDays) || 0;
  if (!required) {
    return "solid";
  }
  const ratio = completed / required;
  if (ratio < 0.5) {
    return "warm-up";
  }
  if (ratio < 1) {
    return "weak";
  }
  return "solid";
}

export function deriveImprovementStatus(effectSizeRelative, hasEvidence = true) {
  const value = Number(effectSizeRelative);
  if (!hasEvidence || !Number.isFinite(value)) {
    return "Not enough evidence";
  }
  if (value > 0.01) {
    return "Improving";
  }
  if (value < -0.01) {
    return "Worse";
  }
  return "Stable";
}

export function safeArray(value) {
  return Array.isArray(value) ? value : [];
}

export function readJsonStorage(key, fallback) {
  if (typeof window === "undefined") {
    return fallback;
  }
  try {
    const raw = window.localStorage.getItem(key);
    if (!raw) {
      return fallback;
    }
    return JSON.parse(raw);
  } catch {
    return fallback;
  }
}

export function writeJsonStorage(key, value) {
  if (typeof window === "undefined") {
    return;
  }
  window.localStorage.setItem(key, JSON.stringify(value));
}

export function uniqueBy(items, keySelector) {
  const seen = new Set();
  const output = [];
  items.forEach((item) => {
    const key = keySelector(item);
    if (seen.has(key)) {
      return;
    }
    seen.add(key);
    output.push(item);
  });
  return output;
}

export function sortByDate(items, key, direction = "asc") {
  const copy = [...items];
  copy.sort((left, right) => {
    const leftTime = new Date(left?.[key] || 0).getTime();
    const rightTime = new Date(right?.[key] || 0).getTime();
    return direction === "desc" ? rightTime - leftTime : leftTime - rightTime;
  });
  return copy;
}

export function toIsoMinuteInput(value) {
  const date = value ? new Date(value) : new Date();
  const safeDate = Number.isNaN(date.getTime()) ? new Date() : date;
  const year = safeDate.getUTCFullYear();
  const month = String(safeDate.getUTCMonth() + 1).padStart(2, "0");
  const day = String(safeDate.getUTCDate()).padStart(2, "0");
  const hours = String(safeDate.getUTCHours()).padStart(2, "0");
  const minutes = String(safeDate.getUTCMinutes()).padStart(2, "0");
  return `${year}-${month}-${day}T${hours}:${minutes}`;
}

export function fromIsoMinuteInput(value) {
  if (!value) {
    return null;
  }
  return new Date(`${value}:00Z`).toISOString();
}

export function buildDatasetVersionId(forecastProductId) {
  const { table, targetField } = parseForecastProductId(forecastProductId);
  return `ds_${table}_${targetField}_${Date.now()}`;
}

export function buildModelArtifactLabel(run) {
  if (!run) {
    return "--";
  }
  if (run.model_name) {
    return run.model_name;
  }
  if (run.candidate_model_name) {
    return run.candidate_model_name;
  }
  return `artifact_${run.id}`;
}

export function deriveExperimentDecision(run) {
  if (!run) {
    return "failed";
  }
  if (run.status !== "success") {
    return run.status === "skipped" ? "rejected" : "failed";
  }
  const metrics = run.metrics_json || {};
  const decision = metrics.final_decision;
  const selectedStrategy = run.selected_strategy;
  if (selectedStrategy === "baseline_router") {
    if (decision === "accepted") {
      return "baseline-router-only";
    }
    if (metrics.rejection_reason === "insufficient_delivery_days") {
      return "experiment-only";
    }
  }
  if (selectedStrategy === "ml_correction" || decision === "accepted") {
    return "eligible-for-default";
  }
  if (decision === "rejected") {
    return "rejected";
  }
  return "experiment-only";
}

export function deriveDatasetStatus(preview) {
  if (!preview) {
    return "invalid";
  }
  if (!preview.ready_for_training) {
    return "invalid";
  }
  if (preview.correction_active_eligible) {
    return "eligible_for_correction";
  }
  if (preview.warm_up_mode) {
    return "ready_for_baseline";
  }
  return "experiment_only";
}

export function formatDatasetStatus(value) {
  if (value === "ready_for_baseline") {
    return "ready_for_baseline";
  }
  if (value === "experiment_only") {
    return "experiment_only";
  }
  if (value === "eligible_for_correction") {
    return "eligible_for_correction";
  }
  if (value === "invalid") {
    return "invalid";
  }
  return titleCase(value);
}

export function getSeriesToneFromWinner(value) {
  if (value === "own") {
    return "good";
  }
  if (value === "exchange") {
    return "bad";
  }
  return "neutral";
}
