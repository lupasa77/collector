# ТЗ — LP-оптимизатор заряда/разряда батареи (командный шаг 15 мин)

## Цель
Чистая функция: по вектору цен (прогнозных ИЛИ фактических) выдать оптимальное
расписание заряд/разряд по 15-мин слотам, максимизируя арбитражную прибыль при
физических ограничениях батареи. Метод — линейное программирование (симплекс).
Никакого ML внутри. ML только поставляет цены на вход.

## Изоляция
- Новый модуль `battery_optimizer.py`. НЕ трогать ml_release_a.py, profile_pipeline.py,
  plan_pipeline.py.
- Оптимизатор НЕ ходит в БД — принимает списки на вход, возвращает объект. Чтение цен
  из ibex_dayahead* / ibex_actual_prices — задача вызывающего кода (бэктест), не этого модуля.
- Зависимость: PuLP (дефолт) либо scipy.optimize.linprog (опционально).
- Без правок схемы БД.

## Публичный API

@dataclass(frozen=True)
class BatterySpec:
    energy_nominal_kwh: float        # E_nom
    power_max_kw: float              # P_max (по умолч. симметрично для заряда/разряда)
    soc_min_kwh: float               # нижняя граница SoC
    soc_max_kwh: float               # верхняя граница SoC
    eta_roundtrip: float             # 0..1, дефолт 0.88; eta_c = eta_d = sqrt(eta_roundtrip)
    cycle_cost_per_kwh: float = 0.0  # опц. штраф за деградацию (на оборот энергии)

@dataclass
class ScheduleResult:
    charge_kw: list[float]           # мощность заряда по слотам, kW
    discharge_kw: list[float]        # мощность разряда по слотам, kW
    soc_kwh: list[float]             # SoC после каждого слота, kWh
    slot_minutes: int
    objective_value: float           # значение целевой на входных ценах
    total_charge_kwh: float
    total_discharge_kwh: float
    full_cycles: float               # total_discharge_kwh / usable_kwh (usable = soc_max - soc_min)
    status: str                      # "optimal" | "infeasible" | ...

def optimize_schedule(
    prices: list[float],
    spec: BatterySpec,
    slot_minutes: int = 15,
    soc_initial_kwh: float | None = None,   # default: soc_min_kwh
    soc_final_kwh: float | None = None,     # default: unconstrained
) -> ScheduleResult: ...

## Отчёт о выполненной работе — 2026-06-16

### Реализованные файлы

| Файл | Что содержит |
|------|-------------|
| `battery_optimizer.py` | Публичный API (`BatterySpec`, `ScheduleResult`, `optimize_schedule`) + два солвера |
| `tests/test_battery_optimizer.py` | 11 юнит-тестов без зависимостей от БД |

### Архитектура солверов

`optimize_schedule` пробует PuLP (если установлен), при `ImportError` — `scipy.optimize.linprog` с методом `highs`.

**LP-формулировка (scipy-солвер):**

Переменные на каждый слот `t`:
- `c[t]` ≥ 0, kW — мощность заряда (на шинах сети)
- `d[t]` ≥ 0, kW — мощность разряда (на шинах сети)
- `soc[t]` ∈ [soc_min, soc_max], kWh — SoC после слота

Целевая функция (максимизация):
```
Σ_t  (d[t] − c[t]) × price[t] × dt  −  cycle_cost_per_kwh × d[t] × dt
```

Ограничения SoC-динамики:
```
soc[t] = soc[t−1]  +  c[t] × η_c × dt  −  d[t] × dt / η_d

где  η_c = η_d = √(eta_roundtrip)
```

`soc[-1] = soc_initial_kwh` (по умолчанию `soc_min_kwh`).

Если задан `soc_final_kwh` — добавляется equality-ограничение на `soc[T-1]`.

### Размерность задачи
- 96 слотов (типичный день) → 288 переменных, 96 уравнений, 288 bound-ограничений.
- Время решения < 10 мс.

### Соответствие ТЗ

| Требование | Статус |
|---|---|
| Новый модуль `battery_optimizer.py`, не трогать другие | ✅ |
| Не ходит в БД | ✅ |
| Публичный API совпадает с ТЗ | ✅ |
| PuLP default, scipy fallback | ✅ (PuLP не установлен → scipy активен) |
| Без правок схемы БД | ✅ |

### Результаты тестов

```
pytest tests/test_battery_optimizer.py -v
11 passed  (0.60 s)

pytest (полный пакет)
41 passed  (1.76 s)
```

Покрытые сценарии:
- Пустой список цен → пустой результат
- Длина выходных векторов = длине входных цен
- «Купи дёшево / продай дорого» → заряд в дешёвый слот, разряд в дорогой
- Все цены равны → ноль торговли (потери делают разворот убыточным)
- SoC не выходит за [soc_min, soc_max]
- Мощность не выходит за [0, power_max_kw]
- Ограничение конечного SoC соблюдается
- `total_charge_kwh` / `total_discharge_kwh` считаются корректно
- `full_cycles = total_discharge_kwh / usable_kwh`
- Высокий `cycle_cost_per_kwh` подавляет торговлю
- Потери КПД снижают прибыль по сравнению с lossless-батареей