# Как производится прогноз

Документ описывает текущую логику прогноза в проекте: какие даты подаются на вход, какие таблицы читаются, как строятся признаки и как система защищается от использования будущих данных.

## Коротко

В системе есть три связанных уровня:

1. ML-прогноз по слотам: строится в `ml_release_a.py` через point-in-time датасет.
2. Day-ahead профиль: строится в `profile_pipeline.py` как часовой профиль для даты поставки.
3. План на сутки вперед: строится в `plan_pipeline.py`, объединяя ML-прогноз, профиль, вчерашний baseline и day-ahead цену, видимую на момент cutoff.

Основной активный ML-прогноз по умолчанию работает с:

- таблицей истории: `ibex_during_15_history`;
- исходной рыночной таблицей: `ibex_during_15`;
- целевым полем текущей цены: `last_price`;
- таблицей финальных фактов: `ibex_actual_prices`;
- фактическим target-полем: `price`;
- горизонтами прогноза в минутах: `2880, 1440, 720, 360, 180, 60, 30, 15`.

## Основные даты и поля времени

`time_slot` - слот поставки/рынка, для которого прогнозируется финальная цена. Для `ibex_during_15` это 15-минутный слот, для `ibex_dayahead` - часовой слот.

`as_of_utc` - момент времени, как будто мы находимся именно в нем. При построении признаков система берет только те версии history, у которых `captured_at <= as_of_utc`, и только те факты, которые уже доступны на этот момент.

`horizon_minutes` - расстояние от `as_of_utc` до `time_slot` в минутах.

Для обучения:

```text
as_of_utc = time_slot - horizon_minutes
```

То есть для каждого исторического `time_slot` создается несколько обучающих примеров: за 2 дня, за 1 день, за 12 часов, за 6 часов, за 3 часа, за 1 час, за 30 минут и за 15 минут до слота.

Для текущего прогноза:

```text
as_of_utc = now UTC
horizon_minutes = max(time_slot - as_of_utc, 0)
```

Для replay-прогноза:

```text
as_of_utc = дата/время из API-параметра as_of_utc
horizon_minutes = max(time_slot - as_of_utc, 0)
```

`delivery_day` - календарная дата `time_slot` в UTC. Она используется как единица честной валидации: train/validation/holdout делятся по дням поставки, а не по отдельным слотам.

`captured_at` - когда collector увидел конкретную версию рыночной строки и записал ее в history.

`published_at` или `availability_time` - когда финальный факт считается доступным для признаков. Если есть `ML_ACTUALS_AVAILABLE_AT_FIELD`, берется он. Если его нет, но разрешен safe-lag fallback, доступность считается как:

```text
availability_time = time_slot + safe_lag_minutes
```

## Что подается на вход ML

На вход ML-пайплайна подается не одна дата, а набор параметров:

- `table_name`: рынок, например `ibex_during_15` или `ibex_dayahead`;
- `target_field`: поле текущей цены в history, например `last_price` или `price`;
- `as_of_utc`: момент, относительно которого строим прогноз;
- `lookback_hours`: сколько часов назад от `as_of_utc` включить в окно слотов;
- `lookahead_hours`: сколько часов вперед от `as_of_utc` включить в окно слотов;
- `training_run_id`: опционально, конкретный artifact модели;
- `forecast_mode`: опционально, режим выбора прогноза.

API для текущего прогноза:

```text
GET /api/ml/predictions/current
```

В этом случае `as_of_utc` внутри системы равен текущему времени UTC.

API для исторического replay:

```text
GET /api/ml/predictions/replay?as_of_utc=2026-06-10T12:00:00Z
```

В replay модель и признаки выбираются так, как будто сейчас `2026-06-10T12:00:00Z`.

## Как строится обучающий датасет

1. Загружаем history по выбранному рынку.
   Для `ibex_during_15` это версии строк из `ibex_during_15_history`: `time_slot`, `captured_at`, `source_created_at`, `source_updated_at`, `last_price`, `average_price`, `min_price`, `max_price`, `traded_energy`.

2. Загружаем финальные факты из `ibex_actual_prices`: `time_slot`, `price` как `actual_final_value`, плюс время доступности факта.

3. Берем только слоты, которые есть и в history, и в actuals.

4. Для каждого `time_slot` и каждого горизонта из `ML_FORECAST_HORIZONS_MINUTES` считаем `as_of_utc = time_slot - horizon_minutes`.

5. Для этого `as_of_utc` строим feature row:

- текущая видимая цена: последняя версия history с `captured_at <= as_of_utc`;
- признаки времени: минута дня, день недели, месяц, weekend, sin/cos времени;
- признаки горизонта: `horizon_minutes`, `horizon_bucket`;
- признаки ревизий: сколько раз менялся слот, последний delta, средний/максимальный delta, возраст состояния;
- доступные на `as_of_utc` факты: last completed actual, rolling mean/median/std, same time yesterday, same time last week;
- seasonal baseline по прошлым доступным фактам;
- label: `actual_final_value`;
- цель residual-модели: `target_delta_current = actual_final_value - current_value`.

Важно: label может быть финальным фактом будущего относительно `as_of_utc`, потому что это обучающая цель. Но признаки строятся только из того, что было видно на `as_of_utc`.

## Как строится прогноз по слотам

Для текущего прогноза система:

1. Ставит `as_of_utc = datetime.now(timezone.utc)`.
2. Берет окно:

```text
window_start = as_of_utc - lookback_hours
window_end = as_of_utc + lookahead_hours
```

3. Находит `time_slot` внутри окна.
4. Для каждого слота берет видимую history-версию: `captured_at <= as_of_utc`.
5. Считает `horizon_minutes = max(time_slot - as_of_utc, 0)`.
6. Собирает те же признаки, что и при обучении.
7. Загружает последний успешный artifact из `ml_training_runs`.
8. Возвращает строки прогноза и пишет audit в `ml_prediction_audit`.

Если artifact недоступен, схема признаков не совпала или ML не активирован по качеству/количеству данных, система использует baseline fallback. В текущей release-A логике baseline обычно начинается с `current_value`, а активная стратегия может быть `baseline_router`, `ml_correction` или fallback.

## Как работает replay

Replay отличается от текущего прогноза только тем, что `as_of_utc` приходит снаружи.

Дополнительно artifact модели ограничивается по времени:

```text
ml_training_runs.finished_at <= as_of_utc
```

Так replay не может взять модель, обученную после момента, который мы симулируем.

## Как строится day-ahead профиль

Профильный прогноз строится для `delivery_date`.

Вход:

- `delivery_date`: дата поставки;
- `as_of_cutoff`: момент отсечения, если нужно построить честный план на момент cutoff.

Логика:

1. Берется окно исторических дней до `delivery_date`, по умолчанию 56 дней.
2. Используются только дни раньше `delivery_date`.
3. Если задан `as_of_cutoff`, дополнительно используются только факты с `published_at <= as_of_cutoff`.
4. День делится на 24 часа, по каждому часу считается профильная цена по похожим дням.

Защита от утечки:

- `as_of_cutoff.date()` не может быть равен или позже `delivery_date`;
- строки с `row_date >= delivery_date` запрещены;
- строки с `published_at > as_of_cutoff` запрещены.

## Как строится план на D+1, D+2, D+3

`generate_plan(conn, cutoff_utc, horizons=[1, 2, 3])` строит план для дат:

```text
delivery_date = cutoff_utc.date() + horizon_days
```

Для каждой даты создаются 24 часовых `time_slot`.

В одну строку плана записываются:

- `cutoff_utc`: момент генерации/отсечения;
- `delivery_date`: дата поставки;
- `horizon_days`: 1, 2 или 3;
- `time_slot`: конкретный час поставки;
- `profile_forecast`: прогноз из day-ahead профиля;
- `ml_forecast`: ML replay на `as_of=cutoff_utc`;
- `yesterday_baseline`: фактическая кривая предыдущего дня;
- `dayahead_at_cutoff`: последняя day-ahead цена, видимая в history на `captured_at <= cutoff_utc`.

Для ML-компонента план использует:

```text
predict_historical_slots(
    as_of=cutoff_utc,
    table_name="ibex_dayahead",
    target_field="price",
    lookback_hours=0,
    lookahead_hours=до конца максимальной delivery_date
)
```

Для day-ahead snapshots используется:

```text
ibex_dayahead_history
WHERE captured_at <= cutoff_utc
```

## Главные правила против заглядывания в будущее

1. History видна только до `captured_at <= as_of_utc`.
2. Actuals для признаков видны только до `availability_time <= as_of_utc`.
3. Actuals будущих слотов могут быть label при обучении, но не могут попасть в признаки.
4. Replay берет только модель, которая была обучена до replay-момента.
5. План берет day-ahead цену только из history-снимка до `cutoff_utc`.
6. Валидация делится по `delivery_day`, чтобы соседние слоты одного дня не протекали между train и holdout.

## Пример

Пусть нужно спрогнозировать слот:

```text
time_slot = 2026-06-12T15:00:00Z
```

Для обучающего примера с горизонтом 60 минут:

```text
horizon_minutes = 60
as_of_utc = 2026-06-12T14:00:00Z
```

Признаки будут построены из:

- последней версии history для `15:00`, которая была captured не позже `14:00`;
- всех actuals, которые были доступны не позже `14:00`;
- календарных признаков самого `time_slot`;
- ревизий слота, видимых до `14:00`.

Цель обучения:

```text
actual_final_value = ibex_actual_prices.price для 2026-06-12T15:00:00Z
target_delta_current = actual_final_value - current_value
```

Для реального прогноза в `2026-06-12T14:00:00Z` эта финальная цена еще не используется как признак. Она появится только позже как факт для оценки качества и будущего обучения.
