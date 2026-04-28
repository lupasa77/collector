from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import logging
import math
import pickle
from typing import Any

import numpy as np
import pandas as pd
from psycopg2 import Binary, sql
from psycopg2.extras import Json, RealDictCursor
from sklearn.ensemble import GradientBoostingRegressor
from sklearn.impute import SimpleImputer
from sklearn.inspection import permutation_importance
from sklearn.metrics import mean_absolute_error, mean_squared_error
from sklearn.pipeline import Pipeline

from db import create_connection, release_advisory_lock, try_acquire_advisory_lock
from ml_config import MLConfig

LOGGER = logging.getLogger("ibex-self-learning")


@dataclass(frozen=True)
class ModelTableSpec:
    source_table: str
    history_table: str
    business_fields: list[str]
    default_target_field: str


TABLE_SPECS: dict[str, ModelTableSpec] = {
    "ibex_dayahead": ModelTableSpec(
        source_table="ibex_dayahead",
        history_table="ibex_dayahead_history",
        business_fields=["price"],
        default_target_field="price",
    ),
    "ibex_during": ModelTableSpec(
        source_table="ibex_during",
        history_table="ibex_during_history",
        business_fields=["average_price", "last_price", "max_price", "min_price", "traded_energy"],
        default_target_field="last_price",
    ),
    "ibex_during_15": ModelTableSpec(
        source_table="ibex_during_15",
        history_table="ibex_during_15_history",
        business_fields=["average_price", "last_price", "max_price", "min_price", "traded_energy"],
        default_target_field="last_price",
    ),
}


class InsufficientTrainingDataError(RuntimeError):
    pass


def _serialize_value(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _serialize_value(inner) for key, inner in value.items()}
    if isinstance(value, list):
        return [_serialize_value(item) for item in value]
    if isinstance(value, tuple):
        return [_serialize_value(item) for item in value]
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).isoformat()
    if isinstance(value, pd.Timestamp):
        return value.tz_convert("UTC").isoformat() if value.tzinfo else value.isoformat()
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return None
        return value
    return value


def _to_float_series(series: pd.Series) -> pd.Series:
    return pd.to_numeric(series, errors="coerce").astype(float)


def _fetch_dataframe(conn, query: sql.SQL | str, params: tuple[Any, ...] = ()) -> pd.DataFrame:
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(query, params)
        rows = list(cur.fetchall())
        columns = [desc[0] for desc in cur.description] if cur.description else []
    return pd.DataFrame(rows, columns=columns)


def _metric_rmse(y_true: np.ndarray, y_pred: np.ndarray) -> float:
    return float(np.sqrt(mean_squared_error(y_true, y_pred)))


def get_table_spec(table_name: str) -> ModelTableSpec:
    spec = TABLE_SPECS.get(table_name)
    if spec is None:
        raise ValueError(f"Unsupported ML table: {table_name}")
    return spec


def resolve_target_field(table_name: str, requested_field: str | None) -> str:
    spec = get_table_spec(table_name)
    target_field = requested_field or spec.default_target_field
    if target_field not in spec.business_fields:
        raise ValueError(
            f"Unsupported target field {target_field!r} for table {table_name}. "
            f"Allowed: {', '.join(spec.business_fields)}"
        )
    return target_field


def _qualified_columns(alias: str, columns: list[str]) -> sql.SQL:
    return sql.SQL(", ").join(
        sql.SQL("{}.{}").format(sql.Identifier(alias), sql.Identifier(column))
        for column in columns
    )


def _dayahead_lookup(alias: str, table_name: str) -> tuple[sql.SQL, sql.SQL]:
    if table_name == "ibex_dayahead":
        return sql.SQL("NULL::INTEGER AS dayahead_price"), sql.SQL("")

    return (
        sql.SQL("d.price AS dayahead_price"),
        sql.SQL(
            """
            LEFT JOIN LATERAL (
                SELECT d.price
                FROM ibex_dayahead_history d
                WHERE d.time_slot = {alias}.time_slot
                  AND d.captured_at <= {alias}.captured_at
                ORDER BY d.captured_at DESC, d.id DESC
                LIMIT 1
            ) d ON TRUE
            """
        ).format(alias=sql.Identifier(alias)),
    )


def build_training_dataset(conn, table_name: str, target_field: str) -> pd.DataFrame:
    spec = get_table_spec(table_name)
    target_field = resolve_target_field(table_name, target_field)
    dayahead_select, dayahead_join = _dayahead_lookup("s", table_name)

    query = sql.SQL(
        """
        WITH final_rows AS (
            SELECT DISTINCT ON (time_slot)
                time_slot,
                captured_at AS final_captured_at,
                {target_field} AS final_target_value
            FROM {history_table}
            WHERE captured_at <= time_slot
            ORDER BY time_slot, captured_at DESC, id DESC
        ),
        snapshots AS (
            SELECT
                h.id,
                h.captured_at,
                h.source_created_at,
                h.source_updated_at,
                h.time_slot,
                {business_columns},
                h.{target_field} AS current_target_value,
                f.final_captured_at,
                f.final_target_value,
                ROW_NUMBER() OVER (PARTITION BY h.time_slot ORDER BY h.captured_at ASC, h.id ASC) AS revision_number,
                COUNT(*) OVER (PARTITION BY h.time_slot) AS revisions_before_delivery,
                LAG(h.{target_field}) OVER (
                    PARTITION BY h.time_slot
                    ORDER BY h.captured_at ASC, h.id ASC
                ) AS prev_target_value,
                LAG(h.captured_at) OVER (
                    PARTITION BY h.time_slot
                    ORDER BY h.captured_at ASC, h.id ASC
                ) AS prev_captured_at
            FROM {history_table} h
            JOIN final_rows f ON f.time_slot = h.time_slot
            WHERE h.captured_at <= f.final_captured_at
        )
        SELECT
            s.*,
            {dayahead_select}
        FROM snapshots s
        {dayahead_join}
        ORDER BY s.captured_at ASC, s.time_slot ASC, s.id ASC;
        """
    ).format(
        target_field=sql.Identifier(target_field),
        history_table=sql.Identifier(spec.history_table),
        business_columns=_qualified_columns("h", spec.business_fields),
        dayahead_select=dayahead_select,
        dayahead_join=dayahead_join,
    )

    return _fetch_dataframe(conn, query)


def build_current_snapshot_dataset(
    conn,
    table_name: str,
    target_field: str,
    window_start: datetime,
    window_end: datetime,
) -> pd.DataFrame:
    spec = get_table_spec(table_name)
    target_field = resolve_target_field(table_name, target_field)
    dayahead_select, dayahead_join = _dayahead_lookup("o", table_name)

    query = sql.SQL(
        """
        WITH ordered AS (
            SELECT
                h.id,
                h.captured_at,
                h.source_created_at,
                h.source_updated_at,
                h.time_slot,
                {business_columns},
                h.{target_field} AS current_target_value,
                ROW_NUMBER() OVER (PARTITION BY h.time_slot ORDER BY h.captured_at ASC, h.id ASC) AS revision_number,
                COUNT(*) OVER (PARTITION BY h.time_slot) AS revisions_before_delivery,
                LAG(h.{target_field}) OVER (
                    PARTITION BY h.time_slot
                    ORDER BY h.captured_at ASC, h.id ASC
                ) AS prev_target_value,
                LAG(h.captured_at) OVER (
                    PARTITION BY h.time_slot
                    ORDER BY h.captured_at ASC, h.id ASC
                ) AS prev_captured_at,
                ROW_NUMBER() OVER (
                    PARTITION BY h.time_slot
                    ORDER BY h.captured_at DESC, h.id DESC
                ) AS latest_rank
            FROM {history_table} h
            WHERE h.time_slot >= %s
              AND h.time_slot <= %s
        )
        SELECT
            o.*,
            {dayahead_select}
        FROM ordered o
        {dayahead_join}
        WHERE o.latest_rank = 1
        ORDER BY o.time_slot ASC;
        """
    ).format(
        business_columns=_qualified_columns("h", spec.business_fields),
        target_field=sql.Identifier(target_field),
        history_table=sql.Identifier(spec.history_table),
        dayahead_select=dayahead_select,
        dayahead_join=dayahead_join,
    )

    return _fetch_dataframe(conn, query, (window_start, window_end))


def prepare_feature_frame(
    df: pd.DataFrame,
    table_name: str,
    target_field: str,
) -> tuple[pd.DataFrame, list[str]]:
    spec = get_table_spec(table_name)
    working = df.copy()

    datetime_columns = [
        "captured_at",
        "source_created_at",
        "source_updated_at",
        "time_slot",
        "final_captured_at",
        "prev_captured_at",
    ]
    for column in datetime_columns:
        if column in working.columns:
            working[column] = pd.to_datetime(working[column], utc=True, errors="coerce")

    numeric_columns = [
        *spec.business_fields,
        "current_target_value",
        "final_target_value",
        "dayahead_price",
        "prev_target_value",
        "revision_number",
        "revisions_before_delivery",
    ]
    for column in numeric_columns:
        if column in working.columns:
            working[column] = _to_float_series(working[column])

    if "captured_at" not in working.columns or "time_slot" not in working.columns:
        raise ValueError("Feature frame requires captured_at and time_slot columns.")

    working["hours_to_delivery"] = (working["time_slot"] - working["captured_at"]).dt.total_seconds() / 3600.0
    working["minutes_since_source_update"] = (
        working["captured_at"] - working["source_updated_at"]
    ).dt.total_seconds() / 60.0
    working["minutes_since_source_create"] = (
        working["captured_at"] - working["source_created_at"]
    ).dt.total_seconds() / 60.0
    working["minutes_since_prev_capture"] = (
        working["captured_at"] - working["prev_captured_at"]
    ).dt.total_seconds() / 60.0
    working["delta_from_prev_target"] = working["current_target_value"] - working["prev_target_value"]
    working["delta_vs_dayahead"] = working["current_target_value"] - working["dayahead_price"]
    working["spread"] = np.nan
    if "max_price" in working.columns and "min_price" in working.columns:
        working["spread"] = working["max_price"] - working["min_price"]

    working["hour_utc"] = working["time_slot"].dt.hour.astype(float)
    working["weekday"] = working["time_slot"].dt.weekday.astype(float)
    working["month"] = working["time_slot"].dt.month.astype(float)
    working["is_weekend"] = (working["weekday"] >= 5).astype(float)

    if "final_target_value" in working.columns:
        working["target_delta"] = working["final_target_value"] - working["current_target_value"]

    feature_columns = [
        *spec.business_fields,
        "dayahead_price",
        "delta_vs_dayahead",
        "spread",
        "hours_to_delivery",
        "minutes_since_source_update",
        "minutes_since_source_create",
        "minutes_since_prev_capture",
        "revision_number",
        "revisions_before_delivery",
        "prev_target_value",
        "delta_from_prev_target",
        "hour_utc",
        "weekday",
        "month",
        "is_weekend",
    ]

    for column in feature_columns:
        if column not in working.columns:
            working[column] = np.nan

    return working, feature_columns


def _split_train_test(
    dataset: pd.DataFrame,
    evaluation_days: int,
) -> tuple[pd.DataFrame, pd.DataFrame, datetime, datetime, datetime, datetime]:
    if dataset.empty:
        raise InsufficientTrainingDataError("Training dataset is empty.")

    window_start = dataset["time_slot"].min().to_pydatetime()
    window_end = dataset["time_slot"].max().to_pydatetime()
    evaluation_start = (dataset["time_slot"].max() - pd.Timedelta(days=evaluation_days)).to_pydatetime()
    evaluation_end = dataset["time_slot"].max().to_pydatetime()

    evaluation_cutoff = pd.Timestamp(evaluation_start)
    train_df = dataset[dataset["time_slot"] < evaluation_cutoff].copy()
    test_df = dataset[dataset["time_slot"] >= evaluation_cutoff].copy()

    return train_df, test_df, window_start, window_end, evaluation_start, evaluation_end


def _train_candidate_model(train_df: pd.DataFrame, feature_columns: list[str]) -> Pipeline:
    model = Pipeline(
        [
            ("imputer", SimpleImputer(strategy="median")),
            (
                "model",
                GradientBoostingRegressor(
                    random_state=42,
                    n_estimators=300,
                    learning_rate=0.03,
                    max_depth=3,
                    subsample=0.9,
                ),
            ),
        ]
    )
    model.fit(train_df[feature_columns], train_df["target_delta"])
    return model


def _evaluate_candidate(
    model: Pipeline,
    test_df: pd.DataFrame,
    feature_columns: list[str],
) -> tuple[dict[str, Any], str]:
    actual_final = test_df["final_target_value"].to_numpy(dtype=float)
    baseline_final = test_df["current_target_value"].to_numpy(dtype=float)
    predicted_delta = model.predict(test_df[feature_columns])
    predicted_final = baseline_final + predicted_delta

    metrics = {
        "candidate_mae_final": float(mean_absolute_error(actual_final, predicted_final)),
        "candidate_rmse_final": _metric_rmse(actual_final, predicted_final),
        "baseline_mae_final": float(mean_absolute_error(actual_final, baseline_final)),
        "baseline_rmse_final": _metric_rmse(actual_final, baseline_final),
        "candidate_mean_delta": float(np.mean(predicted_delta)),
        "actual_mean_delta": float(np.mean(test_df["target_delta"].to_numpy(dtype=float))),
    }
    metrics["candidate_beats_baseline"] = bool(
        metrics["candidate_mae_final"] < metrics["baseline_mae_final"]
        and metrics["candidate_rmse_final"] < metrics["baseline_rmse_final"]
    )
    metrics["mae_improvement_vs_baseline"] = float(
        metrics["baseline_mae_final"] - metrics["candidate_mae_final"]
    )
    metrics["rmse_improvement_vs_baseline"] = float(
        metrics["baseline_rmse_final"] - metrics["candidate_rmse_final"]
    )

    selected_strategy = "ml_delta_model" if metrics["candidate_beats_baseline"] else "naive_current_value"
    return metrics, selected_strategy


def _compute_top_correlations(
    train_df: pd.DataFrame,
    feature_columns: list[str],
    limit: int = 10,
) -> list[dict[str, Any]]:
    candidate_columns = [column for column in feature_columns if column in train_df.columns]
    if not candidate_columns:
        return []

    correlation_frame = train_df[candidate_columns + ["target_delta"]].corr(numeric_only=True)
    if "target_delta" not in correlation_frame:
        return []

    series = correlation_frame["target_delta"].drop(labels=["target_delta"], errors="ignore").dropna()
    if series.empty:
        return []

    ranked = series.reindex(series.abs().sort_values(ascending=False).index).head(limit)
    return [
        {
            "feature": feature,
            "correlation": float(value),
            "abs_correlation": float(abs(value)),
        }
        for feature, value in ranked.items()
    ]


def _compute_feature_importances(
    model: Pipeline,
    test_df: pd.DataFrame,
    feature_columns: list[str],
    limit: int = 10,
) -> list[dict[str, Any]]:
    if test_df.empty:
        return []

    try:
        result = permutation_importance(
            model,
            test_df[feature_columns],
            test_df["target_delta"],
            n_repeats=5,
            random_state=42,
            n_jobs=1,
            scoring="neg_mean_absolute_error",
        )
    except Exception:
        LOGGER.exception("Failed to compute permutation importances.")
        return []

    ranked_indexes = np.argsort(result.importances_mean)[::-1]
    payload: list[dict[str, Any]] = []
    for index in ranked_indexes[:limit]:
        payload.append(
            {
                "feature": feature_columns[index],
                "importance_mean": float(result.importances_mean[index]),
                "importance_std": float(result.importances_std[index]),
            }
        )
    return payload


def _build_artifact(
    config: MLConfig,
    table_name: str,
    target_field: str,
    feature_columns: list[str],
    model: Pipeline,
    metrics: dict[str, Any],
    top_correlations: list[dict[str, Any]],
    feature_importances: list[dict[str, Any]],
    selected_strategy: str,
) -> tuple[bytes, str]:
    payload = {
        "artifact_version": 1,
        "model_name": config.model_name,
        "candidate_model_name": "gradient_boosting_delta_v1",
        "table_name": table_name,
        "target_field": target_field,
        "feature_columns": feature_columns,
        "selected_strategy": selected_strategy,
        "trained_at_utc": datetime.now(timezone.utc).isoformat(),
        "metrics": _serialize_value(metrics),
        "top_correlations": _serialize_value(top_correlations),
        "feature_importances": _serialize_value(feature_importances),
        "model": model,
    }
    artifact = pickle.dumps(payload, protocol=pickle.HIGHEST_PROTOCOL)
    digest = hashlib.sha256(artifact).hexdigest()
    return artifact, digest


def _create_training_run(
    conn,
    model_name: str,
    table_name: str,
    target_field: str,
    started_at: datetime,
) -> int:
    query = """
        INSERT INTO ml_training_runs (
            model_name,
            table_name,
            target_field,
            started_at,
            status
        )
        VALUES (%s, %s, %s, %s, %s)
        RETURNING id;
    """
    with conn.cursor() as cur:
        cur.execute(query, (model_name, table_name, target_field, started_at, "running"))
        return int(cur.fetchone()[0])


def _finish_training_run(
    conn,
    run_id: int,
    *,
    finished_at: datetime,
    status: str,
    selected_strategy: str | None,
    candidate_model_name: str | None,
    train_rows: int,
    test_rows: int,
    train_slots: int,
    test_slots: int,
    window_start: datetime | None,
    window_end: datetime | None,
    evaluation_start: datetime | None,
    evaluation_end: datetime | None,
    metrics: dict[str, Any] | None,
    top_correlations: list[dict[str, Any]] | None,
    feature_importances: list[dict[str, Any]] | None,
    feature_columns: list[str] | None,
    artifact_sha256: str | None,
    artifact: bytes | None,
    error_message: str | None,
) -> None:
    query = """
        UPDATE ml_training_runs
        SET finished_at = %s,
            status = %s,
            selected_strategy = %s,
            candidate_model_name = %s,
            train_rows = %s,
            test_rows = %s,
            train_slots = %s,
            test_slots = %s,
            window_start = %s,
            window_end = %s,
            evaluation_start = %s,
            evaluation_end = %s,
            metrics_json = %s,
            top_correlations_json = %s,
            feature_importances_json = %s,
            feature_columns_json = %s,
            artifact_sha256 = %s,
            artifact = %s,
            error_message = %s
        WHERE id = %s;
    """
    with conn.cursor() as cur:
        cur.execute(
            query,
            (
                finished_at,
                status,
                selected_strategy,
                candidate_model_name,
                train_rows,
                test_rows,
                train_slots,
                test_slots,
                window_start,
                window_end,
                evaluation_start,
                evaluation_end,
                Json(_serialize_value(metrics)) if metrics is not None else None,
                Json(_serialize_value(top_correlations)) if top_correlations is not None else None,
                Json(_serialize_value(feature_importances)) if feature_importances is not None else None,
                Json(_serialize_value(feature_columns)) if feature_columns is not None else None,
                artifact_sha256,
                Binary(artifact) if artifact is not None else None,
                error_message,
                run_id,
            ),
        )


def get_latest_training_summary(
    config: MLConfig,
    table_name: str,
    target_field: str,
) -> dict[str, Any] | None:
    table_name = table_name or config.table_name
    target_field = resolve_target_field(table_name, target_field or config.target_field)

    with create_connection(config.base_config) as conn:
        query = """
            SELECT
                id,
                model_name,
                table_name,
                target_field,
                selected_strategy,
                candidate_model_name,
                started_at,
                finished_at,
                status,
                train_rows,
                test_rows,
                train_slots,
                test_slots,
                window_start,
                window_end,
                evaluation_start,
                evaluation_end,
                metrics_json,
                top_correlations_json,
                feature_importances_json,
                feature_columns_json,
                artifact_sha256,
                error_message
            FROM ml_training_runs
            WHERE table_name = %s
              AND target_field = %s
            ORDER BY started_at DESC
            LIMIT 1;
        """
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(query, (table_name, target_field))
            row = cur.fetchone()
            return _serialize_value(dict(row)) if row else None


def _load_latest_artifact(conn, table_name: str, target_field: str) -> dict[str, Any] | None:
    query = """
        SELECT artifact
        FROM ml_training_runs
        WHERE table_name = %s
          AND target_field = %s
          AND status = 'success'
          AND artifact IS NOT NULL
        ORDER BY started_at DESC
        LIMIT 1;
    """
    with conn.cursor() as cur:
        cur.execute(query, (table_name, target_field))
        row = cur.fetchone()
        if row is None or row[0] is None:
            return None
        return pickle.loads(bytes(row[0]))


def run_training_cycle(config: MLConfig) -> dict[str, Any]:
    cycle_started_at = datetime.now(timezone.utc)
    table_name = config.table_name
    target_field = resolve_target_field(table_name, config.target_field)

    LOGGER.info(
        "Self-learning cycle started. table=%s target=%s evaluation_days=%s",
        table_name,
        target_field,
        config.evaluation_days,
    )

    with create_connection(config.base_config) as conn:
        lock_acquired = try_acquire_advisory_lock(conn, config.advisory_lock_key)
        if not lock_acquired:
            LOGGER.info(
                "Self-learning cycle skipped: advisory lock %s is held by another trainer.",
                config.advisory_lock_key,
            )
            return {"status": "skipped_lock", "table_name": table_name, "target_field": target_field}

        try:
            run_id = _create_training_run(
                conn=conn,
                model_name=config.model_name,
                table_name=table_name,
                target_field=target_field,
                started_at=cycle_started_at,
            )
            conn.commit()

            try:
                raw_dataset = build_training_dataset(conn=conn, table_name=table_name, target_field=target_field)
                dataset, feature_columns = prepare_feature_frame(
                    df=raw_dataset,
                    table_name=table_name,
                    target_field=target_field,
                )

                total_rows = int(len(dataset))
                total_slots = int(dataset["time_slot"].nunique()) if not dataset.empty else 0
                if total_rows < config.min_train_rows or total_slots < config.min_unique_slots:
                    raise InsufficientTrainingDataError(
                        "Not enough completed snapshots yet. "
                        f"rows={total_rows}, unique_slots={total_slots}, "
                        f"required_rows={config.min_train_rows}, required_slots={config.min_unique_slots}"
                    )

                train_df, test_df, window_start, window_end, evaluation_start, evaluation_end = _split_train_test(
                    dataset=dataset,
                    evaluation_days=config.evaluation_days,
                )
                if train_df.empty or test_df.empty:
                    raise InsufficientTrainingDataError(
                        "Training or evaluation slice is empty after time-based split."
                    )

                train_rows = int(len(train_df))
                test_rows = int(len(test_df))
                train_slots = int(train_df["time_slot"].nunique())
                test_slots = int(test_df["time_slot"].nunique())
                if train_rows < config.min_train_rows or train_slots < config.min_unique_slots:
                    raise InsufficientTrainingDataError(
                        "Training slice is still too small after time-based split. "
                        f"train_rows={train_rows}, train_slots={train_slots}"
                    )

                model = _train_candidate_model(train_df=train_df, feature_columns=feature_columns)
                metrics, selected_strategy = _evaluate_candidate(
                    model=model,
                    test_df=test_df,
                    feature_columns=feature_columns,
                )
                top_correlations = _compute_top_correlations(train_df, feature_columns)
                feature_importances = _compute_feature_importances(model, test_df, feature_columns)
                artifact, artifact_sha256 = _build_artifact(
                    config=config,
                    table_name=table_name,
                    target_field=target_field,
                    feature_columns=feature_columns,
                    model=model,
                    metrics=metrics,
                    top_correlations=top_correlations,
                    feature_importances=feature_importances,
                    selected_strategy=selected_strategy,
                )

                _finish_training_run(
                    conn=conn,
                    run_id=run_id,
                    finished_at=datetime.now(timezone.utc),
                    status="success",
                    selected_strategy=selected_strategy,
                    candidate_model_name="gradient_boosting_delta_v1",
                    train_rows=train_rows,
                    test_rows=test_rows,
                    train_slots=train_slots,
                    test_slots=test_slots,
                    window_start=window_start,
                    window_end=window_end,
                    evaluation_start=evaluation_start,
                    evaluation_end=evaluation_end,
                    metrics=metrics,
                    top_correlations=top_correlations,
                    feature_importances=feature_importances,
                    feature_columns=feature_columns,
                    artifact_sha256=artifact_sha256,
                    artifact=artifact,
                    error_message=None,
                )
                conn.commit()

                LOGGER.info(
                    "Self-learning cycle finished. selected_strategy=%s baseline_mae=%.2f candidate_mae=%.2f",
                    selected_strategy,
                    metrics["baseline_mae_final"],
                    metrics["candidate_mae_final"],
                )
                return {
                    "status": "success",
                    "table_name": table_name,
                    "target_field": target_field,
                    "selected_strategy": selected_strategy,
                    "metrics": _serialize_value(metrics),
                    "top_correlations": _serialize_value(top_correlations),
                    "feature_importances": _serialize_value(feature_importances),
                    "train_rows": train_rows,
                    "test_rows": test_rows,
                }
            except InsufficientTrainingDataError as exc:
                conn.rollback()
                error_text = str(exc)[:4000]
                _finish_training_run(
                    conn=conn,
                    run_id=run_id,
                    finished_at=datetime.now(timezone.utc),
                    status="skipped",
                    selected_strategy=None,
                    candidate_model_name=None,
                    train_rows=0,
                    test_rows=0,
                    train_slots=0,
                    test_slots=0,
                    window_start=None,
                    window_end=None,
                    evaluation_start=None,
                    evaluation_end=None,
                    metrics=None,
                    top_correlations=None,
                    feature_importances=None,
                    feature_columns=None,
                    artifact_sha256=None,
                    artifact=None,
                    error_message=error_text,
                )
                conn.commit()
                LOGGER.warning("Self-learning cycle skipped: %s", error_text)
                return {"status": "skipped", "table_name": table_name, "target_field": target_field, "message": error_text}
            except Exception as exc:
                conn.rollback()
                error_text = str(exc)[:4000]
                try:
                    _finish_training_run(
                        conn=conn,
                        run_id=run_id,
                        finished_at=datetime.now(timezone.utc),
                        status="failed",
                        selected_strategy=None,
                        candidate_model_name=None,
                        train_rows=0,
                        test_rows=0,
                        train_slots=0,
                        test_slots=0,
                        window_start=None,
                        window_end=None,
                        evaluation_start=None,
                        evaluation_end=None,
                        metrics=None,
                        top_correlations=None,
                        feature_importances=None,
                        feature_columns=None,
                        artifact_sha256=None,
                        artifact=None,
                        error_message=error_text,
                    )
                    conn.commit()
                except Exception:
                    LOGGER.exception("Failed to update ml_training_runs after training error.")
                raise
        finally:
            try:
                release_advisory_lock(conn, config.advisory_lock_key)
                conn.commit()
            except Exception:
                LOGGER.exception(
                    "Failed to release self-learning advisory lock key=%s.",
                    config.advisory_lock_key,
                )


def predict_current_slots(
    config: MLConfig,
    *,
    table_name: str | None = None,
    target_field: str | None = None,
    lookback_hours: int = 0,
    lookahead_hours: int = 72,
) -> dict[str, Any]:
    resolved_table = table_name or config.table_name
    resolved_target = resolve_target_field(resolved_table, target_field or config.target_field)
    prediction_generated_at = datetime.now(timezone.utc)
    window_start = prediction_generated_at - timedelta(hours=lookback_hours)
    window_end = prediction_generated_at + timedelta(hours=lookahead_hours)

    with create_connection(config.base_config) as conn:
        artifact = _load_latest_artifact(conn, resolved_table, resolved_target)
        current_raw = build_current_snapshot_dataset(
            conn=conn,
            table_name=resolved_table,
            target_field=resolved_target,
            window_start=window_start,
            window_end=window_end,
        )

    current_df, generated_features = prepare_feature_frame(
        df=current_raw,
        table_name=resolved_table,
        target_field=resolved_target,
    )
    fallback_to_baseline = artifact is None
    fallback_message = None
    if fallback_to_baseline:
        artifact = {
            "selected_strategy": "naive_current_value",
            "feature_columns": generated_features,
            "model": None,
            "model_name": None,
            "candidate_model_name": None,
            "metrics": None,
            "top_correlations": [],
            "feature_importances": [],
        }
        fallback_message = (
            f"No successful ML artifact found yet for table={resolved_table}, "
            f"target_field={resolved_target}. Baseline forecast is used instead."
        )

    if current_df.empty:
        return {
            "table": resolved_table,
            "target_field": resolved_target,
            "selected_strategy": artifact.get("selected_strategy", "naive_current_value"),
            "prediction_generated_at_utc": prediction_generated_at.isoformat(),
            "artifact_available": not fallback_to_baseline,
            "message": fallback_message,
            "rows": [],
        }

    feature_columns = list(artifact.get("feature_columns") or generated_features)
    for column in feature_columns:
        if column not in current_df.columns:
            current_df[column] = np.nan

    baseline_final = current_df["current_target_value"].to_numpy(dtype=float)
    model_predicted_final = baseline_final.copy()
    model = artifact.get("model")
    if model is not None:
        predicted_delta = model.predict(current_df[feature_columns])
        model_predicted_final = baseline_final + predicted_delta
    else:
        predicted_delta = np.zeros_like(baseline_final)

    selected_strategy = str(artifact.get("selected_strategy") or "naive_current_value")
    if selected_strategy == "ml_delta_model":
        selected_final = model_predicted_final
    else:
        selected_final = baseline_final

    rows: list[dict[str, Any]] = []
    for index, row in current_df.reset_index(drop=True).iterrows():
        payload = {
            "time_slot": row["time_slot"],
            "snapshot_captured_at": row["captured_at"],
            "prediction_generated_at": prediction_generated_at,
            "target_field": resolved_target,
            "current_target_value": float(baseline_final[index]),
            "baseline_predicted_final_value": float(baseline_final[index]),
            "model_predicted_final_value": float(model_predicted_final[index]),
            "selected_predicted_final_value": float(selected_final[index]),
            "selected_predicted_delta": float(selected_final[index] - baseline_final[index]),
            "hours_to_delivery": _serialize_value(row.get("hours_to_delivery")),
            "revision_number": _serialize_value(row.get("revision_number")),
            "revisions_before_delivery": _serialize_value(row.get("revisions_before_delivery")),
            "dayahead_price": _serialize_value(row.get("dayahead_price")),
        }
        for field in get_table_spec(resolved_table).business_fields:
            payload[field] = _serialize_value(row.get(field))
        rows.append(_serialize_value(payload))

    return {
        "table": resolved_table,
        "target_field": resolved_target,
        "selected_strategy": selected_strategy,
        "artifact_model_name": artifact.get("model_name"),
        "candidate_model_name": artifact.get("candidate_model_name"),
        "artifact_available": not fallback_to_baseline,
        "message": fallback_message,
        "prediction_generated_at_utc": prediction_generated_at.isoformat(),
        "window_start_utc": window_start.isoformat(),
        "window_end_utc": window_end.isoformat(),
        "metrics": _serialize_value(artifact.get("metrics")),
        "top_correlations": _serialize_value(artifact.get("top_correlations")),
        "feature_importances": _serialize_value(artifact.get("feature_importances")),
        "rows": rows,
    }
