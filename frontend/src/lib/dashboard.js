export const BUILD_TAG = "ui-pages-en-2026-04-28";
export const CHART_GRID_COLOR = "#d7dee3";
export const CHART_TICK_COLOR = "#5f7380";
export const COLOR_TEAL = "#157a6e";
export const COLOR_ORANGE = "#d97745";
export const COLOR_CORAL = "#cc5a3f";

export const TABLE_LABELS = {
  ibex_dayahead: "Day-ahead market",
  ibex_during: "Intraday market",
  ibex_during_15: "Intraday 15 min market",
};

export const FIELD_LABELS = {
  price: "Price",
  average_price: "Average price",
  last_price: "Last price",
  max_price: "Maximum",
  min_price: "Minimum",
  traded_energy: "Traded energy",
  time_slot: "Delivery hour",
  created_at: "Created at",
  updated_at: "Updated at",
  captured_at: "Captured at",
  source_created_at: "Source created at",
  source_updated_at: "Source updated at",
  changed_fields: "Changed fields",
  change_details: "Change details",
  started_at: "Started at",
  finished_at: "Finished at",
  status: "Status",
  rows_inserted: "Inserted rows",
  error_message: "Error",
  selected_strategy: "Selected strategy",
  current_target_value: "Current value",
  baseline_predicted_final_value: "Baseline forecast",
  model_predicted_final_value: "ML forecast",
  selected_predicted_final_value: "Selected forecast",
  selected_predicted_delta: "Delta",
  hours_to_delivery: "Hours to delivery",
  revision_number: "Revision",
  initial_snapshot: "Initial snapshot",
};

export const STATUS_LABELS = {
  healthy: "Healthy",
  success: "Successful",
  failed: "Failed",
  stale: "Stale",
  warning: "Needs attention",
  unknown: "Unknown",
  skipped: "Skipped",
  skipped_lock: "Skipped: lock busy",
  ok: "OK",
  degraded: "Degraded",
};

export const STRATEGY_LABELS = {
  ml_delta_model: "ML model",
  naive_current_value: "Current value",
  unknown: "Unknown",
};

export const NAV_ITEMS = [
  {
    path: "/",
    label: "Overview",
    description: "Current forecast and health signals",
  },
  {
    path: "/ml-insights",
    label: "ML Insights",
    description: "How the model makes the active call",
  },
  {
    path: "/market-changes",
    label: "Market Changes",
    description: "Revision activity across slots",
  },
  {
    path: "/slot-explorer",
    label: "Slot Explorer",
    description: "Deep dive into one delivery slot",
  },
  {
    path: "/operations",
    label: "Operations",
    description: "Collector runs and operational checks",
  },
];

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
  const response = await fetch(buildUrl(path, params));
  return handleJsonResponse(response);
}

export async function postJson(path, body = {}) {
  const response = await fetch(path, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify(body),
  });
  return handleJsonResponse(response);
}

async function handleJsonResponse(response) {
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

export function coerceNumber(value, fallback) {
  if (value === undefined || value === null || value === "") {
    return fallback;
  }
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : fallback;
}

export function titleCase(value) {
  if (!value) {
    return "--";
  }
  const normalized = String(value).replace(/_/g, " ").trim();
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
  return parsed > 0 ? `+${formatNumber(parsed, maximumFractionDigits)}` : formatNumber(parsed, maximumFractionDigits);
}

export function formatDurationSeconds(value) {
  if (value === undefined || value === null || value === "") {
    return "--";
  }
  const seconds = Number(value);
  if (!Number.isFinite(seconds)) {
    return String(value);
  }
  if (seconds < 60) {
    return `${formatNumber(seconds, 0)} sec`;
  }
  if (seconds < 3600) {
    return `${formatNumber(seconds / 60, 0)} min`;
  }
  return `${formatNumber(seconds / 3600, 1)} h`;
}

export function formatFieldLabel(value) {
  if (!value) {
    return "--";
  }
  return FIELD_LABELS[value] || titleCase(value);
}

export function formatTableLabel(value) {
  if (!value) {
    return "--";
  }
  return TABLE_LABELS[value] || titleCase(value);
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

export function formatList(values, itemFormatter = (item) => String(item)) {
  if (!Array.isArray(values) || values.length === 0) {
    return "--";
  }
  return values.map((item) => itemFormatter(item)).join(", ");
}

export function formatCellValue(value) {
  if (value === undefined || value === null || value === "") {
    return "--";
  }
  if (typeof value === "number") {
    return formatNumber(value);
  }
  if (typeof value === "boolean") {
    return value ? "Yes" : "No";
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

export function formatChangeDetails(details) {
  if (!Array.isArray(details) || details.length === 0) {
    return "--";
  }
  return details
    .map((item) => `${formatFieldLabel(item.field)}: ${formatCellValue(item.old)} -> ${formatCellValue(item.new)}`)
    .join(" | ");
}

export function toneFromStatus(status) {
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

export function pickLatestDate(rows, key) {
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
