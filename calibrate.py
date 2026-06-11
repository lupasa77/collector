#!/usr/bin/env python3
"""
IBEX Forecast — Calibration Script

Полный цикл диагностики:
  1. Проверка покрытия данных (история + актуальные цены)
  2. Dataset preview (feature engineering, размеры train/test)
  3. Training run
  4. Replay evaluation (последние N дней)
  5. Summary + рекомендации

Использование:
  python calibrate.py                        # полный цикл
  python calibrate.py --coverage            # только покрытие
  python calibrate.py --train               # только обучение
  python calibrate.py --replay              # только replay
  python calibrate.py --replay-days 14      # replay за 14 дней
  python calibrate.py --method huber        # другой метод
  python calibrate.py --fast                # меньше bootstrap (быстрее)
  python calibrate.py --table ibex_dayahead # другая таблица
"""

from __future__ import annotations

import argparse
import sys
import traceback
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from config import load_local_env, setup_logging
from ml_config import load_ml_config, MLConfig
from ml_pipeline import (
    preview_training_dataset,
    replay_historical_range,
    run_training_cycle,
)


# ─── Formatting ──────────────────────────────────────────────────────────────

def fmt(v, d=2):
    if v is None:
        return "—"
    if isinstance(v, bool):
        return "да" if v else "нет"
    if isinstance(v, (int, float)):
        return f"{float(v):.{d}f}"
    return str(v)


def fmtpct(v):
    if v is None:
        return "—"
    return f"{float(v):.1%}"


def kv(label, value, width=44):
    print(f"  {label:<{width}} {value}")


def section(title):
    print(f"\n{'─' * 64}")
    print(f"  {title}")
    print(f"{'─' * 64}")


# ─── Phase 1: Coverage ────────────────────────────────────────────────────────

def phase_coverage(config: MLConfig) -> tuple[bool, dict]:
    section("1 / ПОКРЫТИЕ ДАННЫХ")

    preview = preview_training_dataset(
        config,
        table_name=config.table_name,
        target_field=config.target_field,
        sample_limit=1,
    )

    s = preview.get("summary", {}) or {}
    ca = preview.get("coverage_audit", {}) or {}

    print(f"\n  Таблица:   {preview.get('table')}")
    print(f"  Target:    {preview.get('target_field')}")
    print(f"  Статус:    {preview.get('status')} — {preview.get('message')}")

    print("\n  ── History ──")
    kv("history_rows:", s.get("available_rows"))
    kv("history_unique_slots:", s.get("available_slots"))
    kv("filtered_rows:", s.get("filtered_rows"))
    kv("window_start:", s.get("filtered_window_start_utc", "")[:19] if s.get("filtered_window_start_utc") else "—")
    kv("window_end:", s.get("filtered_window_end_utc", "")[:19] if s.get("filtered_window_end_utc") else "—")

    if ca:
        print("\n  ── Actuals ──")
        kv("actuals_rows:", ca.get("actuals_rows"))
        kv("actuals_unique_slots:", ca.get("actuals_unique_slots"))
        kv("intersection_unique_slots:", ca.get("intersection_unique_slots"))
        kv("completed_delivery_days:", ca.get("completed_delivery_days"))
        kv("avg_history_rows_per_slot:", fmt(ca.get("average_history_rows_per_slot")))
        kv("median_history_rows_per_slot:", fmt(ca.get("median_history_rows_per_slot")))
        kv("p90_history_rows_per_slot:", fmt(ca.get("p90_history_rows_per_slot")))

        completed = ca.get("completed_delivery_days", 0) or 0
        needed = (
            config.min_train_delivery_days
            + config.min_validation_delivery_days
            + config.min_holdout_delivery_days
        )
        print(f"\n  Дней пересечения (history ∩ actuals): {completed}")
        print(f"  Минимум для обучения (train+val+holdout): {needed}")
        if completed < needed:
            print(f"  ✗  Данных мало. Нужно ещё {needed - completed} дней.")
        else:
            print(f"  ✓  Данных достаточно.")

    print("\n  ── Train / Test split ──")
    kv("train_rows:", s.get("train_rows"))
    kv("test_rows:", s.get("test_rows"))
    kv("train_slots:", s.get("train_slots"))
    kv("test_slots:", s.get("test_slots"))
    kv("evaluation_days:", s.get("evaluation_days"))
    kv("target_delta_mean:", fmt(s.get("target_delta_mean")))
    kv("target_delta_abs_mean:", fmt(s.get("target_delta_abs_mean")))

    ready = bool(preview.get("ready_for_training"))
    print(f"\n  → Ready for training: {'✓  ДА' if ready else '✗  НЕТ'}")

    return ready, preview


# ─── Phase 2: Training ────────────────────────────────────────────────────────

def phase_train(config: MLConfig) -> dict:
    section("2 / ОБУЧЕНИЕ")

    print(f"\n  Метод:          {config.candidate_model_key}")
    print(f"  Dataset scope:  {config.dataset_scope}")
    print(f"  Evaluation days:{config.evaluation_days}")
    print(f"  Bootstrap rounds:{config.block_bootstrap_rounds}")
    print()

    result = run_training_cycle(config)
    status = result.get("status", "unknown")
    print(f"  Статус: {status}")

    if status == "success":
        m = result.get("metrics", {}) or {}
        print("\n  ── Метрики ──")
        kv("candidate_mae_final:", fmt(m.get("candidate_mae_final")))
        kv("baseline_mae_final:", fmt(m.get("baseline_mae_final")))
        kv("mae_improvement_vs_baseline:", fmt(m.get("mae_improvement_vs_baseline")))
        kv("candidate_beats_baseline:", fmt(m.get("candidate_beats_baseline")))
        kv("candidate_rmse_final:", fmt(m.get("candidate_rmse_final")))
        kv("baseline_rmse_final:", fmt(m.get("baseline_rmse_final")))
        kv("selected_strategy:", result.get("selected_strategy"))
        kv("train_rows:", result.get("train_rows"))
        kv("test_rows:", result.get("test_rows"))

        imps = result.get("feature_importances", []) or []
        if imps:
            print("\n  ── Feature importances (top-10) ──")
            for imp in imps[:10]:
                bar = "█" * int(max(0, min(imp["importance_mean"] * 100, 20)))
                print(f"  {imp['feature']:<38} {imp['importance_mean']:+.4f}  {bar}")

        corrs = result.get("top_correlations", []) or []
        if corrs:
            print("\n  ── Top correlations с target_delta ──")
            for c in corrs[:8]:
                bar = "█" * int(abs(c["correlation"]) * 20)
                sign = "+" if c["correlation"] > 0 else "−"
                print(f"  {c['feature']:<38} {sign}{abs(c['correlation']):.3f}  {bar}")

    elif status in ("skipped", "skipped_lock"):
        print(f"  Причина: {result.get('message', '')}")

    return result


# ─── Phase 3: Replay ──────────────────────────────────────────────────────────

def phase_replay(config: MLConfig, days_back: int = 7) -> dict:
    section(f"3 / REPLAY EVALUATION (последние {days_back} дней)")

    now = datetime.now(timezone.utc)
    range_end = now - timedelta(hours=2)
    range_start = range_end - timedelta(days=days_back)

    print(f"\n  Range:  {range_start.date()} → {range_end.date()}")
    print(f"  Step:   6h")
    print(f"  Lookahead: 72h")
    print()

    result = replay_historical_range(
        config=config,
        range_start=range_start,
        range_end=range_end,
        step_hours=6,
        table_name=config.table_name,
        target_field=config.target_field,
        lookback_hours=0,
        lookahead_hours=72,
    )

    summary = result.get("summary") or {}
    rows = result.get("rows", []) or []

    kv("Replay checkpoints:", len(rows))
    kv("Checkpoints with actuals:", summary.get("points_with_actuals", "—"))
    kv("avg_preliminary_mae:", fmt(summary.get("avg_preliminary_mae_final")))
    kv("avg_baseline_mae:", fmt(summary.get("avg_baseline_mae_final")))
    kv("avg_selected_mae:", fmt(summary.get("avg_selected_mae_final")))
    kv("avg_model_mae:", fmt(summary.get("avg_model_mae_final")))
    kv("avg_improvement_vs_baseline:", fmt(summary.get("avg_mae_improvement_vs_baseline")))
    kv("selected_beats_baseline:", f"{summary.get('selected_beats_baseline_count', 0)} / {summary.get('points_with_actuals', '?')}")
    kv("selected_beats_preliminary:", f"{summary.get('selected_beats_preliminary_count', 0)} / {summary.get('points_with_actuals', '?')}")

    # Strategy distribution
    strategies: dict[str, int] = {}
    for row in rows:
        s = row.get("selected_strategy") or "unknown"
        strategies[s] = strategies.get(s, 0) + 1

    if strategies:
        print("\n  ── Распределение стратегий ──")
        for strat, cnt in sorted(strategies.items(), key=lambda x: -x[1]):
            pct = 100 * cnt / len(rows)
            bar = "█" * int(pct / 5)
            print(f"  {strat:<35} {cnt:3d}  ({pct:.0f}%)  {bar}")

    # MAE by checkpoint — print outliers
    checkpoint_maes = [
        (r.get("as_of_utc", "")[:16], r.get("selected_mae_final"))
        for r in rows
        if r.get("selected_mae_final") is not None
    ]
    if checkpoint_maes:
        worst = sorted(checkpoint_maes, key=lambda x: x[1] or 0, reverse=True)[:5]
        print("\n  ── Хуже всего прогноз в ──")
        for ts, mae in worst:
            print(f"  {ts}   MAE selected = {fmt(mae)}")

    return result


# ─── Summary ──────────────────────────────────────────────────────────────────

def print_summary(
    config: MLConfig,
    coverage_ready: bool,
    train_result: dict,
    replay_result: dict,
):
    section("ИТОГ КАЛИБРОВКИ")

    train_ok = train_result.get("status") == "success"
    s = replay_result.get("summary") or {}
    beats = s.get("selected_beats_baseline_count", 0) or 0
    total = s.get("points_with_actuals", 0) or 0
    win_rate = beats / total if total > 0 else None
    avg_impr = s.get("avg_mae_improvement_vs_baseline")

    print()
    print(f"  Данные готовы:        {'✓' if coverage_ready else '✗'}")
    print(f"  Обучение:             {'✓  success' if train_ok else '✗  ' + train_result.get('status', '—')}")

    if win_rate is not None:
        sym = "✓" if win_rate >= 0.6 else "⚠" if win_rate >= 0.4 else "✗"
        print(f"  Win rate (replay):    {sym}  {win_rate:.0%}  ({beats}/{total})")

    if avg_impr is not None:
        sym = "✓" if avg_impr > 0.5 else "⚠" if avg_impr > 0 else "✗"
        print(f"  Avg MAE improve:      {sym}  {avg_impr:.2f}")

    print()
    if train_ok and win_rate is not None:
        if win_rate >= 0.6 and (avg_impr or 0) > 0:
            print("  ✓  МОДЕЛЬ РАБОТАЕТ. Рекомендации:")
            print("     • Повысьте ML_BLOCK_BOOTSTRAP_ROUNDS до 2000+ для надёжности")
            print("     • Запустите replay --replay-days 30 для долгосрочной проверки")
            print("     • Попробуйте huber (меньше влияние выбросов)")
        elif win_rate >= 0.4:
            print("  ⚠  МОДЕЛЬ МАРГИНАЛЬНАЯ. Попробуйте:")
            print("     • Больше данных (дождитесь ещё 2-3 недель)")
            print("     • ML_CANDIDATE_MODEL_KEY=huber  (устойчив к выбросам IBEX)")
            print("     • ML_USE_SEASONAL_AS_FEATURE=true  (сезонность как признак)")
            print("     • ML_MIN_RELATIVE_MAE_IMPROVEMENT=0.03  (мягче порог активации)")
        else:
            print("  ✗  МОДЕЛЬ ХУЖЕ BASELINE. Диагностика:")
            print("     1. Проверьте ML_ACTUALS_SAFE_LAG_MINUTES_* — не утекают ли будущие данные?")
            print("     2. Уменьшите ML_EVALUATION_DAYS до 2 (если мало данных для теста)")
            print("     3. Попробуйте ML_DATASET_SCOPE=last_n_days ML_DATASET_DAYS=45")
            print("     4. Посмотрите feature importances — нет ли \"слишком хороших\" признаков")
    elif not coverage_ready:
        print("  Данных пока недостаточно:")
        print("  • Дождитесь накопления intersection (history ∩ actuals) ≥ 30 дней")
        print("  • Проверьте ML_ACTUALS_TABLE, ML_ACTUALS_TIME_SLOT_FIELD, ML_ACTUALS_TARGET_FIELD")
        completed_days = 0
        print(f"  • Сейчас completed_delivery_days ≈ {completed_days}")

    print("\n  ── Текущая конфигурация ML ──")
    kv("ML_TABLE_NAME:", config.table_name)
    kv("ML_TARGET_FIELD:", config.target_field)
    kv("ML_CANDIDATE_MODEL_KEY:", config.candidate_model_key)
    kv("ML_DATASET_MODE:", config.dataset_mode)
    kv("ML_FINAL_VALUE_SOURCE:", config.final_value_source)
    kv("ML_ACTUALS_TABLE:", config.actuals_table)
    kv("ML_ACTUALS_AVAILABLE_AT_FIELD:", config.actuals_available_at_field or "(не задан)")
    kv("ML_ALLOW_ACTUALS_SAFE_LAG_FALLBACK:", config.allow_actuals_safe_lag_fallback)
    kv("ML_ACTUALS_SAFE_LAG_MINUTES_INTRADAY_15:", config.actuals_safe_lag_minutes_intraday_15)
    kv("ML_ACTUALS_SAFE_LAG_MINUTES_INTRADAY:", config.actuals_safe_lag_minutes_intraday)
    kv("ML_ACTUALS_SAFE_LAG_MINUTES_DAYAHEAD:", config.actuals_safe_lag_minutes_dayahead)
    kv("ML_MIN_RELATIVE_MAE_IMPROVEMENT:", config.min_relative_mae_improvement)
    kv("ML_EVALUATION_DAYS:", config.evaluation_days)
    kv("ML_MIN_TRAIN_DELIVERY_DAYS:", config.min_train_delivery_days)
    kv("ML_BLOCK_BOOTSTRAP_ROUNDS:", config.block_bootstrap_rounds)


# ─── Main ─────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="IBEX Forecast Calibration",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument("--coverage", action="store_true", help="Только проверка покрытия")
    parser.add_argument("--train", action="store_true", help="Только обучение")
    parser.add_argument("--replay", action="store_true", help="Только replay диагностика")
    parser.add_argument("--replay-days", type=int, default=7, metavar="N", help="Дней для replay (default 7)")
    parser.add_argument("--table", default=None, metavar="TABLE", help="Переопределить ML_TABLE_NAME")
    parser.add_argument("--method", default=None, metavar="METHOD", help="Переопределить метод (ridge/huber/elastic_net/gradient_boosting)")
    parser.add_argument("--scope", default=None, metavar="SCOPE", help="Переопределить dataset_scope (all_history/last_n_days)")
    parser.add_argument("--days", type=int, default=None, metavar="DAYS", help="Переопределить dataset_days (для last_n_days)")
    parser.add_argument("--fast", action="store_true", help="Быстрый режим: bootstrap=200, permutation_repeats=10")
    parser.add_argument("--verbose", action="store_true", help="Подробные логи")
    args = parser.parse_args()

    load_local_env()
    setup_logging("INFO" if args.verbose else "WARNING")

    try:
        config = load_ml_config()
    except Exception as e:
        print(f"\n✗ Ошибка загрузки конфигурации: {e}")
        print("\nПроверьте .env — в нём должны быть DB_HOST, DB_NAME, DB_USER, DB_PASSWORD.")
        sys.exit(1)

    if args.table:
        config = replace(config, table_name=args.table)
    if args.method:
        config = replace(config, candidate_model_key=args.method)
    if args.scope:
        config = replace(config, dataset_scope=args.scope)
    if args.days:
        config = replace(config, dataset_days=args.days)
    if args.fast:
        config = replace(config, block_bootstrap_rounds=200, permutation_importance_repeats=10)

    run_all = not (args.coverage or args.train or args.replay)

    print(f"\n{'═'*64}")
    print(f"  IBEX FORECAST CALIBRATION")
    print(f"{'═'*64}")
    print(f"  table:  {config.table_name}  |  target: {config.target_field}")
    print(f"  method: {config.candidate_model_key}  |  scope: {config.dataset_scope}")

    coverage_ready = False
    train_result: dict = {}
    replay_result: dict = {}

    # ── Phase 1: Coverage ──
    if run_all or args.coverage:
        try:
            coverage_ready, _ = phase_coverage(config)
        except Exception as exc:
            msg = str(exc)
            print(f"\n  ✗ Coverage check failed: {msg}")
            if "Actuals availability" in msg:
                print("""
  ═══ БЛОКЕР: не настроен источник фактических цен ═══

  Добавьте в .env один из вариантов:

  Вариант A — задать лаг доступности по рынку (рекомендуется):
    ML_ALLOW_ACTUALS_SAFE_LAG_FALLBACK=true
    ML_ACTUALS_SAFE_LAG_MINUTES_INTRADAY_15=30   # intraday_15: факт доступен через 30 мин
    ML_ACTUALS_SAFE_LAG_MINUTES_INTRADAY=60       # intraday: через 60 мин
    ML_ACTUALS_SAFE_LAG_MINUTES_DAYAHEAD=120      # day-ahead: через 2 ч

  Вариант B — если у вас есть поле available_at / published_at:
    ML_ACTUALS_AVAILABLE_AT_FIELD=published_at

  Вариант C — отключить production-policy (только для исследований):
    ML_REQUIRE_ACTUALS_AVAILABLE_AT_FOR_PRODUCTION=false
""")
                sys.exit(1)
            elif args.verbose:
                traceback.print_exc()
            else:
                print("  Запустите с --verbose для подробного traceback.")

    # ── Phase 2: Training ──
    if run_all or args.train:
        if run_all and not coverage_ready:
            print("\n  Пропускаем обучение — данные не готовы.")
        else:
            try:
                train_result = phase_train(config)
            except Exception as exc:
                print(f"\n  ✗ Training failed: {exc}")
                if args.verbose:
                    traceback.print_exc()

    # ── Phase 3: Replay ──
    if run_all or args.replay:
        try:
            replay_result = phase_replay(config, days_back=args.replay_days)
        except Exception as exc:
            print(f"\n  ✗ Replay failed: {exc}")
            if args.verbose:
                traceback.print_exc()

    if run_all:
        print_summary(config, coverage_ready, train_result, replay_result)

    print()


if __name__ == "__main__":
    main()
