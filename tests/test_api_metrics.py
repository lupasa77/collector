from __future__ import annotations

import unittest

from training_metrics import normalize_training_run_metrics


class ApiMetricNormalizationTests(unittest.TestCase):
    def test_normalize_training_run_metrics_uses_release_a_baseline_and_effect_size(self) -> None:
        run = {
            "selected_strategy": "baseline_router",
            "metrics_json": {
                "effect_size_relative": 0.1,
                "selection_metadata": {"global_router_choice": "current", "baseline_bucket_overrides": {}},
                "baseline_audit": {
                    "global": {
                        "current_exchange_baseline": {"mae": 100.0},
                    }
                },
            },
        }

        normalized = normalize_training_run_metrics(run)

        self.assertIsNotNone(normalized)
        self.assertEqual(normalized["metrics_json"]["baseline_mae_final"], 100.0)
        self.assertEqual(normalized["metrics_json"]["candidate_mae_final"], 90.0)
        self.assertEqual(normalized["metrics_json"]["mae_improvement_vs_baseline"], 10.0)
        self.assertEqual(normalized["metrics_json"]["metrics_source"], "derived_release_a_summary")
        self.assertEqual(normalized["ml_metrics_state"], "available")

    def test_normalize_training_run_metrics_marks_fallback_baseline_as_not_active(self) -> None:
        run = {
            "selected_strategy": "fallback_baseline",
            "metrics_json": {
                "baseline_audit": {
                    "global": {
                        "current_exchange_baseline": {"mae": 42.0},
                    }
                },
                "selection_metadata": {"global_router_choice": "current", "baseline_bucket_overrides": {}},
            },
        }

        normalized = normalize_training_run_metrics(run)

        self.assertIsNotNone(normalized)
        self.assertEqual(normalized["metrics_json"]["baseline_mae_final"], 42.0)
        self.assertEqual(normalized["ml_metrics_state"], "ml_not_active")


if __name__ == "__main__":
    unittest.main()
