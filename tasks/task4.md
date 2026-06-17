# ТЗ — Сравнение профитабельности стратегий + вкладка Profitability

## Зависимости
- Использует ГОТОВЫЙ battery_optimizer.py (optimize_schedule, evaluate_schedule, BatterySpec,
  ScheduleResult) из предыдущей задачи. НЕ переписывать его.
- НЕ трогать ml_release_a.py, profile_pipeline.py, plan_pipeline.py — только читать их публичные
  функции (ML replay, профиль-прогноз).

## Изоляция
- Новые файлы: profitability_backtest.py, mladen_reader.py, profitability_scheduler.py (опц.).
- Новые таблицы: profitability_results, profitability_runs. Без правок чужих схем.
- Lock key: 9042030 (следующий свободный после 9042029).

=========================== ЧАСТЬ 1 — СЛОЙ ДАННЫХ ===========================

## 1. mladen_reader.py — восстановление реального расписания Младена
Отдельное подключение к БД iec104_main2 (НЕ grid_one_web_db2). Параметры — отдельные env
(MLADEN_DB_HOST/PORT/NAME/USER/PASSWORD), дефолты НЕ хардкодить.

def read_mladen_schedule(day_utc: date) -> ScheduleResult | None
  - Источник: public.archive, prefix 'P0001H01/CMU001/%', фильтр quality = 0, tmstamp как UTC.
  - Сигнал мощности: Ptot (приоритет), ChargePower (fallback если Ptot отсутствует).
  - 96 слотов по 15 мин. На слот интегрировать раздельно:
      charge_kwh  = ∫ max(Ptot,0) dt   (kWh)
      discharge_kwh = ∫ max(-Ptot,0) dt
    (5-мин сэмплы → energy = value_kw * sample_minutes / 60, как в discovery; день 2026-06-09
     должен дать charge≈192.0, discharge≈192.4 kWh — это тест корректности ридера).
  - Вернуть ScheduleResult с charge_kw[t] = charge_kwh[t]/Δt, discharge_kw[t] = discharge_kwh[t]/Δt
    (средняя мощность слота), slot_minutes=15. soc_kwh можно из StorageSOC (опц., не критично).
  - День неполный (есть слоты без quality=0 покрытия) → вернуть None, такой день в бэктест НЕ берём.

## 2. profitability_backtest.py — движок
@dataclass
class StrategyResult: name; daily: dict[date, float]  # revenue по дням, лева
                      total; daily_mean; pct_of_perfect; days_won_vs_mladen;
                      worst_day_diff; best_day_diff

Канонические цены исполнения (settlement) — ОДНА серия для всех:
  get_settlement_prices(day) -> list[float] (96 слотов)
  Источник: ibex_dayahead_history, DISTINCT ON (time_slot) ORDER BY captured_at DESC, почасовая,
  развернуть ×4 до 15-мин. (price_scale вынести в env, дефолт 1.0 — см. развилку про единицы.)

Прогнозные кривые на день (тоже 96 слотов, развёртка ×4 где почасовые):
  - perfect:   prices = settlement (оптимизируем прямо на факте → верхняя граница)
  - ml:        ML replay через ml_release_a с as_of = cutoff дня (look-ahead запрещён!)
  - profile:   profile_pipeline прогноз на день
  - yesterday: фактическая settlement-кривая предыдущего дня как «прогноз»
  - random:    случайное валидное расписание (seed фиксируется в run для воспроизводимости)

Расчёт стратегии за день (кроме mladen и random):
  sched = optimize_schedule(forecast_prices, battery=SPEC_120_50, initial_soc=soc_carry,
                            final_soc=None, mode="lp")
  revenue = evaluate_schedule(sched, settlement_prices)   # план по прогнозу, исполнен по факту
  soc_carry = sched.soc_kwh[-1]                            # sequential: переносим в след. день
mladen:
  sched = read_mladen_schedule(day); revenue = evaluate_schedule(sched, settlement_prices)
  (батарея Младена в оптимизатор НЕ идёт — у него фактический профиль; sequential к нему неприменим)
perfect: optimize на settlement → revenue = его же objective (это и есть планка 100%).

def run_backtest(from_date, to_date, battery: BatterySpec = SPEC_120_50, seed=42) -> list[StrategyResult]
  - День пропускается ЦЕЛИКОМ для всех стратегий, если: нет 96 settlement-слотов, ИЛИ
    mladen_reader вернул None, ИЛИ ML replay недоступен. Список пропущенных дней — в run-лог.
  - sequential SoC ведётся НЕЗАВИСИМО для каждой прогнозной стратегии (своя цепочка soc_carry).
  - Метрики per StrategyResult по benchmark §7: total, daily_mean, pct_of_perfect (=total/perfect_total),
    days_won_vs_mladen, worst/best_day_diff (relative to mladen).
  - Пишет в profitability_results (по строке на день×стратегию) и profitability_runs (метаданные прогона:
    from/to, battery params, price_scale, seed, skipped_days_json, created_at).

## 3. Таблицы (DDL в init.sql, НОВЫЕ)
profitability_runs(id, from_date, to_date, battery_json, price_scale, seed,
                   skipped_days_json, created_at)
profitability_results(id, run_id FK, strategy text, delivery_date date, revenue float8,
                      soc_start_kwh float8, soc_end_kwh float8, full_cycles float8,
                      UNIQUE(run_id, strategy, delivery_date))

## 4. API (новые роуты в api.py)
POST /api/actions/profitability/run   body: {from_date, to_date}  → enqueue run_backtest, верни run_id
GET  /api/profitability/runs          → список прогонов (id, период, created_at)
GET  /api/profitability/summary?run_id=  → per-strategy агрегаты (StrategyResult минус daily) +
                                           headline-строка (benchmark §7)
GET  /api/profitability/daily?run_id=    → day-by-day: {date: {strategy: revenue}} для графика

======================= ТОЧКА РАЗРЕЗА (часть 2 отдельно) =======================

=========================== ЧАСТЬ 2 — ВКЛАДКА UI ===========================

## 5. frontend/src/App.jsx — новая вкладка Profitability
Навигация: добавить пункт "Profitability" (рядом с Plan ahead / Day-ahead).
Компонент ProfitabilityTab:
  - Селектор периода (from/to) + кнопка "Run backtest" (POST .../run, поллинг task как в TrainingTab),
    либо выбор существующего run_id из /runs.
  - HEADLINE-блок наверху (крупно): одна строка вывода benchmark §7 —
    «За период X ML-стратегия принесла Y лева, это Z% от Младена и N% от Perfect».
  - Сводная таблица: строки = стратегии (Perfect, ML, Profile, Yesterday, Mladen, Random),
    колонки = Total revenue | Daily mean | % of Perfect | Days won vs Mladen | Worst/Best day diff.
    Perfect = 100% эталон (выделить), Mladen — выделить другим цветом (с ним сравниваем).
  - График день-за-днём: recharts, ось X = дата, линии/бары по стратегиям (revenue/день).
    Дать тумблер «cumulative» (накопленным итогом) — так разрыв ML vs Mladen виден нагляднее.
  - Пропущенные дни показать как пометку под графиком (из skipped_days_json).
  - Цвета стратегий консистентны таблице и графику.

## Тесты (обязательны)
1. mladen_reader на 2026-06-09: charge≈192.0, discharge≈192.4 kWh (±1%).
2. evaluate расписания Младена на плоских ценах → revenue 0 (sanity).
3. Свойство потолка: revenue любой стратегии ≤ revenue Perfect на каждом дне И за период.
4. Sequential: soc_end дня D == soc_start дня D+1 для каждой прогнозной стратегии.
5. No look-ahead: ML replay вызывается строго с as_of=cutoff; тест, что прогноз дня D
   не использует данные с published_at > cutoff (или time_slot >= D).
6. Один полный прогон на реальном окне (≈2026-05-17 … 2026-06-13): summary считается,
   таблица и daily не пустые, pct_of_perfect ∈ (0,1] для всех кроме Perfect.
7. Идемпотентность: повторный run с тем же seed даёт те же random-revenue.

## Что НЕ делать
- НЕ исполнять разные стратегии на разных ценовых сериях (только единая settlement).
- НЕ оптимизировать прогнозные стратегии на батарее 215/100 (только спека Младена 120/50).
- НЕ использовать текущую ML-модель «задним числом» без replay (look-ahead).
- НЕ брать неполные дни (пропускать целиком для всех).
- НЕ хардкодить креды второй БД (iec104_main2) — только env.

## Отчет о выполненной работе — 2026-06-16, пункт 4 API

Выполнено:
- Добавлен новый модуль `profitability_backtest.py`:
  - `ensure_schema` создает новые таблицы `profitability_runs` и `profitability_results`;
  - `run_backtest` считает стратегии `perfect`, `ml`, `profile`, `yesterday`, `mladen`, `random`;
  - `evaluate_schedule` использует формулу `(discharge_kw - charge_kw) * dt * settlement_price / price_scale`;
  - `read_mladen_schedule` адаптирует фактический профиль Младена из `mladen_reader.read_mladen_operation` в `ScheduleResult`;
  - `get_settlement_prices` читает единую settlement-серию из `ibex_dayahead_history` через `DISTINCT ON (time_slot)` и разворачивает 24 часа в 96 15-минутных слотов;
  - `create_pending_run`, `list_runs`, `get_summary`, `get_daily` обслуживают API-слой.
- Добавлен DDL в `init.sql` для `profitability_runs` и `profitability_results` с индексами и `UNIQUE(run_id, strategy, delivery_date)`.
- В `api.py` добавлены новые endpoint-ы:
  - `POST /api/actions/profitability/run` с body `{from_date, to_date, seed}`. Endpoint заранее создает `profitability_runs`, сразу возвращает `run_id` вместе с `task_id`, а фоновая задача заполняет результаты.
  - `GET /api/profitability/runs`.
  - `GET /api/profitability/summary?run_id=...`.
  - `GET /api/profitability/daily?run_id=...`.
- Добавлены тесты `tests/test_profitability_backtest.py` на revenue-формулу и агрегаты `StrategyResult`.

Принятые технические решения:
- `PROFITABILITY_PRICE_SCALE` по умолчанию равен `1000`, чтобы цены `BGN/MWh` корректно применялись к энергии в `kWh`, как в уже исправленном `profitability.py`.
- Если у дня нет 24 settlement-часов, полного расписания Младена, ML replay, profile forecast или yesterday baseline, день пропускается целиком для всех стратегий и попадает в `skipped_days_json`.
- Sequential SoC ведется отдельно для прогнозных стратегий `perfect`, `ml`, `profile`, `yesterday`, `random`; для `mladen` используется фактический профиль без передачи его через оптимизатор.
- ML replay вызывается через `predict_historical_slots(..., as_of=cutoff)`; если artifact/replay недоступен, день пропускается, чтобы не использовать look-ahead fallback.

Проверки:
- `python -m py_compile profitability_backtest.py api.py` — успешно.
- `python -m pytest tests\test_profitability_backtest.py tests\test_profitability.py tests\test_mladen_reader.py tests\test_battery_optimizer.py` — 18 passed.
- `python -m pytest` — 43 passed.

## Отчет о выполненной работе — 2026-06-16, UI для пункта 4

Выполнено:
- Во вкладку `Profitability` добавлен переключатель режимов:
  - `Actual Elhim` — существующий экран фактической работы батареи;
  - `Strategy backtest` — новый экран сравнения стратегий.
- В режиме `Strategy backtest` добавлены:
  - выбор периода `From` / `To`;
  - кнопка `Run backtest`, которая вызывает `POST /api/actions/profitability/run`;
  - выбор сохраненного run из `GET /api/profitability/runs`;
  - автоматический polling фоновой задачи через `GET /api/actions/{task_id}`;
  - загрузка summary через `GET /api/profitability/summary`;
  - загрузка daily-графика через `GET /api/profitability/daily`;
  - headline-строка по результату;
  - график стратегий с переключением `Cumulative` / `Daily`;
  - таблица `Strategy summary` с `Total revenue`, `Daily mean`, `% Perfect`, `Days won vs Mladen`, `Worst/Best diff`;
  - отображение количества и списка пропущенных дней.
- Цвета стратегий сделаны консистентными между графиком и таблицей:
  `Perfect`, `ML`, `Profile`, `Yesterday`, `Mladen`, `Random`.

Как пользоваться в интерфейсе:
1. Открыть вкладку `Profitability`.
2. Переключиться с `Actual Elhim` на `Strategy backtest`.
3. Выбрать даты `From` и `To`.
4. Нажать `Run backtest`.
5. Дождаться завершения фоновой задачи; после этого появятся headline, график и таблица.
6. Для старых прогонов выбрать нужный `Saved run`.

Проверки:
- `cmd /c npm run build` — сборка Vite успешна; осталось только стандартное предупреждение о chunk > 500 kB.
