from __future__ import annotations

from typing import Any


def _metric_float(value: Any) -> float | None:
    try:
        if value is None:
            return None
        result = float(value)
    except (TypeError, ValueError):
        return None
    if result != result:
        return None
    return result


def _selected_release_a_baseline_mae(metrics: dict[str, Any]) -> float | None:
    baseline_audit = metrics.get("baseline_audit") or {}
    global_audit = baseline_audit.get("global") or {}
    selection_metadata = metrics.get("selection_metadata") or {}
    selected_baseline = (
        selection_metadata.get("global_router_choice")
        or metrics.get("baseline_router_choice")
        or "current"
    )
    baseline_key = {
        "current": "current_exchange_baseline",
        "seasonal": "seasonal_actuals_baseline",
        "blend": "blend_current_seasonal_baseline",
    }.get(str(selected_baseline), "current_exchange_baseline")
    baseline_entry = global_audit.get(baseline_key) or {}
    baseline_mae = _metric_float(baseline_entry.get("mae"))
    if baseline_mae is not None:
        return baseline_mae
    fallback_entry = global_audit.get("current_exchange_baseline") or {}
    return _metric_float(fallback_entry.get("mae"))


def normalize_training_run_metrics(run: dict[str, Any] | None) -> dict[str, Any] | None:
    if run is None:
        return None

    payload = dict(run)
    metrics = dict(payload.get("metrics_json") or {})
    baseline_mae = _metric_float(metrics.get("baseline_mae_final"))
    candidate_mae = _metric_float(metrics.get("candidate_mae_final"))
    improvement = _metric_float(metrics.get("mae_improvement_vs_baseline"))

    derived = False
    if baseline_mae is None:
        baseline_mae = _selected_release_a_baseline_mae(metrics)
        derived = derived or baseline_mae is not None

    if improvement is None and baseline_mae is not None and candidate_mae is not None:
        improvement = float(baseline_mae - candidate_mae)
        derived = True

    if candidate_mae is None and baseline_mae is not None:
        if improvement is None:
            effect_size = _metric_float(metrics.get("effect_size_relative"))
            if effect_size is not None:
                improvement = float(baseline_mae * effect_size)
                derived = True
            elif str(metrics.get("final_decision") or "") == "baseline_only":
                improvement = 0.0
                derived = True
        if improvement is not None:
            candidate_mae = float(baseline_mae - improvement)
            derived = True

    if improvement is None and baseline_mae is not None and candidate_mae is not None:
        improvement = float(baseline_mae - candidate_mae)
        derived = True

    if baseline_mae is not None:
        metrics["baseline_mae_final"] = baseline_mae
    if candidate_mae is not None:
        metrics["candidate_mae_final"] = candidate_mae
    if improvement is not None:
        metrics["mae_improvement_vs_baseline"] = improvement
    if derived:
        metrics.setdefault("metrics_source", "derived_release_a_summary")

    payload["metrics_json"] = metrics
    payload["ml_metrics_state"] = (
        "ml_not_active"
        if str(payload.get("selected_strategy") or "") == "fallback_baseline"
        else "available"
        if baseline_mae is not None or candidate_mae is not None or improvement is not None
        else "unavailable"
    )
    return payload
