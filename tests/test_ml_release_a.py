from __future__ import annotations

import unittest
from datetime import datetime, timezone

import pandas as pd

from config import Config
from ml_config import MLConfig
from ml_release_a import (
    MARKET_SPECS,
    build_feature_row,
    build_walk_forward_folds,
    compute_sample_weights_for_fold,
    optimize_blend_weight,
    _filter_available_actuals,
    _prepare_actuals_frame,
    _schema_mismatch_details,
)


def make_config(**overrides) -> MLConfig:
    base = Config(
        db_host="localhost",
        db_port=5432,
        db_name="test",
        db_user="test",
        db_password="test",
        poll_interval_seconds=60,
        lookback_days=1,
        lookahead_days=3,
        log_level="INFO",
        collector_name="collector",
        source_timezone="UTC",
        collector_lock_key=1,
    )
    payload = {
        "base_config": base,
        "model_name": "test_model",
        "table_name": "ibex_during_15",
        "target_field": "last_price",
        "retrain_interval_seconds": 60,
        "evaluation_days": 1,
        "min_train_rows": 10,
        "min_unique_slots": 10,
        "advisory_lock_key": 1,
    }
    payload.update(overrides)
    return MLConfig(**payload)


def empty_actuals_frame() -> pd.DataFrame:
    return pd.DataFrame(
        columns=[
            "time_slot",
            "actual_final_value",
            "actual_available_at",
            "availability_time",
            "delivery_day",
            "minutes_since_midnight",
            "day_of_week",
        ]
    )


class ReleaseATests(unittest.TestCase):
    def test_point_in_time_reconstruction_uses_latest_visible_state(self) -> None:
        spec = MARKET_SPECS["ibex_during_15"]
        time_slot = pd.Timestamp("2026-05-10T12:00:00Z")
        slot_history = pd.DataFrame(
            [
                {
                    "id": 1,
                    "captured_at": pd.Timestamp("2026-05-10T10:00:00Z"),
                    "source_created_at": pd.Timestamp("2026-05-10T10:00:00Z"),
                    "source_updated_at": pd.Timestamp("2026-05-10T10:00:00Z"),
                    "time_slot": time_slot,
                    "last_price": 100.0,
                },
                {
                    "id": 2,
                    "captured_at": pd.Timestamp("2026-05-10T11:00:00Z"),
                    "source_created_at": pd.Timestamp("2026-05-10T11:00:00Z"),
                    "source_updated_at": pd.Timestamp("2026-05-10T11:00:00Z"),
                    "time_slot": time_slot,
                    "last_price": 110.0,
                },
            ]
        )

        row_1030 = build_feature_row(
            slot_history=slot_history,
            all_actuals_df=empty_actuals_frame(),
            actual_lookup={},
            target_field="last_price",
            spec=spec,
            horizon_minutes=90,
            as_of_utc=pd.Timestamp("2026-05-10T10:30:00Z"),
            time_slot=time_slot,
            config=make_config(),
            include_label=False,
        )
        row_1130 = build_feature_row(
            slot_history=slot_history,
            all_actuals_df=empty_actuals_frame(),
            actual_lookup={},
            target_field="last_price",
            spec=spec,
            horizon_minutes=30,
            as_of_utc=pd.Timestamp("2026-05-10T11:30:00Z"),
            time_slot=time_slot,
            config=make_config(),
            include_label=False,
        )

        self.assertEqual(row_1030["current_value"], 100.0)
        self.assertEqual(row_1130["current_value"], 110.0)

    def test_walk_forward_folds_do_not_mix_slots_or_delivery_days(self) -> None:
        dataset = pd.DataFrame(
            [
                {"time_slot": pd.Timestamp("2026-05-10T00:00:00Z"), "delivery_day": datetime(2026, 5, 10, tzinfo=timezone.utc).date(), "horizon_minutes": 60},
                {"time_slot": pd.Timestamp("2026-05-10T00:00:00Z"), "delivery_day": datetime(2026, 5, 10, tzinfo=timezone.utc).date(), "horizon_minutes": 30},
                {"time_slot": pd.Timestamp("2026-05-11T00:00:00Z"), "delivery_day": datetime(2026, 5, 11, tzinfo=timezone.utc).date(), "horizon_minutes": 60},
                {"time_slot": pd.Timestamp("2026-05-11T00:00:00Z"), "delivery_day": datetime(2026, 5, 11, tzinfo=timezone.utc).date(), "horizon_minutes": 30},
                {"time_slot": pd.Timestamp("2026-05-12T00:00:00Z"), "delivery_day": datetime(2026, 5, 12, tzinfo=timezone.utc).date(), "horizon_minutes": 60},
            ]
        )
        folds = build_walk_forward_folds(dataset, min_train_delivery_days=1, min_holdout_delivery_days=1)
        self.assertGreaterEqual(len(folds), 1)
        for fold in folds:
            train_slots = set(fold["train_df"]["time_slot"])
            validation_slots = set(fold["validation_df"]["time_slot"])
            train_days = set(fold["train_df"]["delivery_day"])
            validation_days = set(fold["validation_df"]["delivery_day"])
            self.assertTrue(train_slots.isdisjoint(validation_slots))
            self.assertTrue(train_days.isdisjoint(validation_days))

    def test_sample_weights_sum_to_one_per_slot_inside_fold(self) -> None:
        fold_df = pd.DataFrame(
            [
                {"time_slot": pd.Timestamp("2026-05-10T00:00:00Z"), "delivery_day": datetime(2026, 5, 10, tzinfo=timezone.utc).date()},
                {"time_slot": pd.Timestamp("2026-05-10T00:00:00Z"), "delivery_day": datetime(2026, 5, 10, tzinfo=timezone.utc).date()},
                {"time_slot": pd.Timestamp("2026-05-10T00:15:00Z"), "delivery_day": datetime(2026, 5, 10, tzinfo=timezone.utc).date()},
                {"time_slot": pd.Timestamp("2026-05-10T00:15:00Z"), "delivery_day": datetime(2026, 5, 10, tzinfo=timezone.utc).date()},
                {"time_slot": pd.Timestamp("2026-05-10T00:15:00Z"), "delivery_day": datetime(2026, 5, 10, tzinfo=timezone.utc).date()},
            ]
        )
        weights = compute_sample_weights_for_fold(fold_df)
        grouped = weights.groupby(fold_df["time_slot"]).sum()
        for value in grouped.tolist():
            self.assertAlmostEqual(value, 1.0, places=9)

    def test_actual_final_value_changes_label_but_not_features(self) -> None:
        spec = MARKET_SPECS["ibex_during_15"]
        time_slot = pd.Timestamp("2026-05-10T12:00:00Z")
        slot_history = pd.DataFrame(
            [
                {
                    "id": 1,
                    "captured_at": pd.Timestamp("2026-05-10T10:00:00Z"),
                    "source_created_at": pd.Timestamp("2026-05-10T10:00:00Z"),
                    "source_updated_at": pd.Timestamp("2026-05-10T10:00:00Z"),
                    "time_slot": time_slot,
                    "last_price": 100.0,
                }
            ]
        )
        base_actuals = empty_actuals_frame()
        row_a = build_feature_row(
            slot_history=slot_history,
            all_actuals_df=base_actuals,
            actual_lookup={time_slot: {"actual_final_value": 125.0, "actual_available_at": None}},
            target_field="last_price",
            spec=spec,
            horizon_minutes=60,
            as_of_utc=pd.Timestamp("2026-05-10T11:00:00Z"),
            time_slot=time_slot,
            config=make_config(),
            include_label=True,
        )
        row_b = build_feature_row(
            slot_history=slot_history,
            all_actuals_df=base_actuals,
            actual_lookup={time_slot: {"actual_final_value": 130.0, "actual_available_at": None}},
            target_field="last_price",
            spec=spec,
            horizon_minutes=60,
            as_of_utc=pd.Timestamp("2026-05-10T11:00:00Z"),
            time_slot=time_slot,
            config=make_config(),
            include_label=True,
        )

        self.assertEqual(row_a["current_value"], row_b["current_value"])
        self.assertEqual(row_a["seasonal_baseline_prediction"], row_b["seasonal_baseline_prediction"])
        self.assertNotEqual(row_a["actual_final_value"], row_b["actual_final_value"])
        self.assertNotEqual(row_a["target_delta_current"], row_b["target_delta_current"])

    def test_future_actual_permutation_does_not_change_features(self) -> None:
        spec = MARKET_SPECS["ibex_during_15"]
        time_slot = pd.Timestamp("2026-05-10T12:00:00Z")
        slot_history = pd.DataFrame(
            [
                {
                    "id": 1,
                    "captured_at": pd.Timestamp("2026-05-10T10:00:00Z"),
                    "source_created_at": pd.Timestamp("2026-05-10T10:00:00Z"),
                    "source_updated_at": pd.Timestamp("2026-05-10T10:00:00Z"),
                    "time_slot": time_slot,
                    "last_price": 100.0,
                }
            ]
        )
        actuals_before = pd.DataFrame(
            [
                {
                    "time_slot": pd.Timestamp("2026-05-10T09:00:00Z"),
                    "actual_final_value": 90.0,
                    "actual_available_at": pd.Timestamp("2026-05-10T09:30:00Z"),
                    "availability_time": pd.Timestamp("2026-05-10T09:30:00Z"),
                    "delivery_day": datetime(2026, 5, 10, tzinfo=timezone.utc).date(),
                    "minutes_since_midnight": 540,
                    "day_of_week": 6.0,
                },
                {
                    "time_slot": pd.Timestamp("2026-05-10T13:00:00Z"),
                    "actual_final_value": 999.0,
                    "actual_available_at": pd.Timestamp("2026-05-10T13:30:00Z"),
                    "availability_time": pd.Timestamp("2026-05-10T13:30:00Z"),
                    "delivery_day": datetime(2026, 5, 10, tzinfo=timezone.utc).date(),
                    "minutes_since_midnight": 780,
                    "day_of_week": 6.0,
                },
            ]
        )
        actuals_after = actuals_before.copy()
        actuals_after.loc[actuals_after["time_slot"] == pd.Timestamp("2026-05-10T13:00:00Z"), "actual_final_value"] = 1.0

        row_before = build_feature_row(
            slot_history=slot_history,
            all_actuals_df=actuals_before,
            actual_lookup={},
            target_field="last_price",
            spec=spec,
            horizon_minutes=60,
            as_of_utc=pd.Timestamp("2026-05-10T11:00:00Z"),
            time_slot=time_slot,
            config=make_config(),
            include_label=False,
        )
        row_after = build_feature_row(
            slot_history=slot_history,
            all_actuals_df=actuals_after,
            actual_lookup={},
            target_field="last_price",
            spec=spec,
            horizon_minutes=60,
            as_of_utc=pd.Timestamp("2026-05-10T11:00:00Z"),
            time_slot=time_slot,
            config=make_config(),
            include_label=False,
        )

        self.assertEqual(row_before["last_completed_actual_price"], row_after["last_completed_actual_price"])
        self.assertEqual(row_before["actual_rolling_mean_24h"], row_after["actual_rolling_mean_24h"])

    def test_safe_lag_boundary_is_exact(self) -> None:
        config = make_config(
            actuals_available_at_field=None,
            allow_actuals_safe_lag_fallback=True,
            actuals_safe_lag_minutes_intraday_15=60,
        )
        spec = MARKET_SPECS["ibex_during_15"]
        raw = pd.DataFrame(
            [
                {"time_slot": "2026-05-10T11:00:00Z", "actual_final_value": 123.0, "actual_available_at": None},
            ]
        )
        prepared = _prepare_actuals_frame(raw, config, spec)
        allowed = _filter_available_actuals(prepared, pd.Timestamp("2026-05-10T12:00:00Z"))
        blocked = _filter_available_actuals(prepared, pd.Timestamp("2026-05-10T11:59:00Z"))
        self.assertEqual(len(allowed), 1)
        self.assertEqual(len(blocked), 0)

    def test_blend_optimization_prefers_better_baseline(self) -> None:
        dataset = pd.DataFrame(
            [
                {"baseline_current_prediction": 10.0, "seasonal_baseline_prediction": 20.0, "actual_final_value": 10.0},
                {"baseline_current_prediction": 10.0, "seasonal_baseline_prediction": 20.0, "actual_final_value": 11.0},
                {"baseline_current_prediction": 10.0, "seasonal_baseline_prediction": 20.0, "actual_final_value": 9.0},
            ]
        )
        weight = optimize_blend_weight(dataset)
        self.assertIsNotNone(weight)
        self.assertGreaterEqual(weight, 0.9)

    def test_schema_mismatch_ignores_extra_features_but_detects_missing_and_target_mismatch(self) -> None:
        artifact = {
            "feature_columns": ["current_value", "horizon_minutes"],
            "target_field": "last_price",
            "baseline_current_value_field": "last_price",
        }
        details = _schema_mismatch_details(artifact, ["current_value", "seasonal_baseline_feature"], "average_price")
        self.assertEqual(details["schema_status"], "mismatch")
        self.assertIn("horizon_minutes", details["missing_features"])
        self.assertIn("seasonal_baseline_feature", details["extra_features"])
        self.assertTrue(details["target_mismatch"])

    def test_schema_mismatch_allows_extra_features_when_required_schema_is_present(self) -> None:
        artifact = {
            "feature_columns": ["current_value", "horizon_minutes"],
            "target_field": "last_price",
            "baseline_current_value_field": "last_price",
        }
        details = _schema_mismatch_details(
            artifact,
            ["current_value", "horizon_minutes", "seasonal_baseline_feature"],
            "last_price",
        )
        self.assertEqual(details["schema_status"], "ok")
        self.assertEqual(details["missing_features"], [])
        self.assertIn("seasonal_baseline_feature", details["extra_features"])
        self.assertFalse(details["target_mismatch"])


if __name__ == "__main__":
    unittest.main()
