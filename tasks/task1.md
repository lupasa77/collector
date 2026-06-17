ТЗ: Прибыльность Elhim — расчёт денег + API + вкладка в UI

## Цель
Впервые показать в интерфейсе РЕАЛЬНУЮ работу батареи Elhim в деньгах:
графики заряда/разряда по 15-мин слотам + накопленный заработок + итоговая
сумма за период. Только Elhim (идеал и ML — следующие ТЗ, не здесь).

## Предпосылки (что уже есть)
- `mladen_reader.py` — reader из внешней БД `iec104_main2` отдаёт 96 слотов/день
  (charge_kwh, discharge_kwh, soc_pct, quality_ok), время в UTC. НЕ переписывать,
  только использовать (+ доработка порога шума, см. ниже).
- Цены day-ahead 15-мин лежат в source-таблице `ibex_dayahead_15`
  (БД grid_one_web_db2): time_slot, price, created_at. Аукционная цена,
  не пересматривается.
- FastAPI в `api.py`, фронтенд React в `frontend/src/App.jsx` (Recharts).

## ВАЖНО: семантика цен
Заработок day-ahead считается ТОЛЬКО по `ibex_dayahead_15`.
НЕ использовать `ibex_actual_prices` — там intraday, другая биржа, другой товар.

## Часть A — Доработка reader: порог шума
В дискавери виден паразитный разряд ~0.07 kWh/слот почти круглосуточно
(шум Ptot около нуля / собственные нужды PCS). Это НЕ торговая операция.
- Добавить параметр `idle_threshold_kw` (по умолчанию подобрать по данным,
  ориентир ~1–2 kW средней мощности в слоте).
- Если средняя |мощность| в слоте ниже порога → charge_kwh=discharge_kwh=0
  (простой). Иначе — как есть.
- Зафиксировать выбранный порог в коде комментарием + проверить на дне
  2026-06-09: пустые слоты должны обнулиться, реальные циклы остаться.

## Часть B — Функция расчёта прибыли
Новый файл `profitability.py` (репозиторий grid_one_web_db2).

    def compute_mladen_revenue(
        ibex_conn,              # grid_one_web_db2 (цены)
        slots: list[SlotRecord],# выход mladen_reader за период
    ) -> RevenueResult

Логика на каждый 15-мин слот:
    revenue_slot = (discharge_kwh − charge_kwh) × price_slot
где price_slot — цена из ibex_dayahead_15 для time_slot слота (по UTC).
Деньги: разряд приносит (+), заряд тратит (−). Единица цены — как в таблице
(зафиксировать: лева/MWh → привести kWh×price корректно по множителю).

RevenueResult:
    - per_slot: list[{slot_start_utc, charge_kwh, discharge_kwh,
                      price, revenue_slot, soc_pct}]
    - per_day:  list[{date, charge_kwh, discharge_kwh, revenue_day, cycles}]
    - total_revenue, total_charge_kwh, total_discharge_kwh
    - days_count, slots_missing_price (сколько слотов без цены)
Слот без цены в ibex_dayahead_15 → revenue_slot=0, счётчик slots_missing_price++.

## Часть C — Параметры батареи (развилка, НЕ выбирать молча)
Документы проекта говорят 215 kWh / 100 kW, но discovery нашёл реальный
объект P0001H01/CMU001 с RatedCapacity=120, RatedPower=50.
Решение для ЭТОГО ТЗ: для расчёта денег параметры батареи НЕ НУЖНЫ вообще
(деньги = энергия × цена, ёмкость не участвует). Поэтому:
- НЕ хардкодить ёмкость/мощность в расчёт прибыли.
- `cycles` в per_day считать как discharge_kwh / RatedCapacity, где
  RatedCapacity берётся из канала RatedCapacity батареи (=120), НЕ из 215.
- В ответе API вернуть использованные rated_capacity/rated_power как поля,
  чтобы на UI было видно, какая батарея посчитана.

## Часть D — API endpoint
В `api.py`:
    GET /api/profitability/elhim?from_date=YYYY-MM-DD&to_date=YYYY-MM-DD
    [&idle_threshold_kw=...]
- Открывает подключение к iec104_main2 (отдельное от основного пула,
  read-only), вызывает mladen_reader → compute_mladen_revenue.
- Конфиг внешней БД — через env (ELHIM_DB_HOST/PORT/NAME/USER/PASSWORD),
  по аналогии с основным config. НЕ хардкодить креды.
- Ответ — RevenueResult в JSON.
- Ошибку подключения к внешней БД отдавать как 503 с понятным message,
  не 500 без текста.

## Часть E — Вкладка в UI
Новая вкладка `Profitability` в `App.jsx` (по образцу существующих вкладок):
- Выбор периода (from/to), по умолчанию последние 14 дней с данными.
- График 1: заряд/разряд по слотам (Recharts BarChart) — заряд вниз/red,
  разряд вверх/green, ось X — время, переключатель день/период.
- График 2: накопленный заработок линией (cumulative revenue) по дням.
- Линия SoC (опционально, второй Y) — если соберёшь без перегруза.
- Таблица per_day: дата, заряд kWh, разряд kWh, циклы, заработок.
- Главная строка вверху: «За период {from–to}: заряд X kWh, разряд Y kWh,
  заработок Z лева, батарея {rated_capacity} kWh / {rated_power} kW».
- Если slots_missing_price > 0 — показать предупреждение
  «N слотов без цены, заработок по ним = 0».

## Не делать
- Не считать идеал (Perfect foresight) и ML — это следующие ТЗ.
- Не использовать ibex_actual_prices для day-ahead денег.
- Не хардкодить 215/100 в расчёт; параметры — из данных батареи.
- Не писать ничего во внешнюю БД iec104_main2 (только SELECT).
- Не смешивать подключения двух баз.
- Не трогать ml_release_a и profile_pipeline.

## Критерий готовности
- Вкладка Profitability показывает графики заряда/разряда и накопленный
  заработок Elhim за выбранный период.
- compute_mladen_revenue на дне 2026-06-09: суммы заряда/разряда совпадают
  с reader (за вычетом отсечённого шума), деньги посчитаны по ibex_dayahead_15.
- Слоты без цены корректно дают 0 и считаются в slots_missing_price.
- Параметры батареи в ответе = реальные из БД (120/50), не из документов.

## Отчет о выполненной работе — 2026-06-15

Выполнено:
- Доработан `mladen_reader.py`: добавлен параметр `idle_threshold_kw` с дефолтом `1.0`, который обнуляет слоты с near-zero средней мощностью и оставляет реальные циклы заряда/разряда.
- Добавлено чтение metadata батареи из IEC104 archive: `RatedCapacity` и `RatedPower` через `read_mladen_battery_metadata`.
- Добавлен новый модуль `profitability.py` с `compute_mladen_revenue`: расчет per-slot/per-day дохода по `ibex_dayahead_15`, конвертация цены `BGN/MWh` в расчет по kWh через `/ 1000`, счетчик `slots_missing_price`, totals и cycles через реальную `rated_capacity`.
- Добавлен API endpoint `GET /api/profitability/elhim?from_date=YYYY-MM-DD&to_date=YYYY-MM-DD&idle_threshold_kw=...`.
- Подключение к внешней базе Elhim вынесено в отдельное read-only соединение через env `ELHIM_DB_HOST/PORT/NAME/USER/PASSWORD`; пример добавлен в `.env.example`.
- Добавлена вкладка `Profitability` во фронтенд: выбор периода, idle threshold, график charge/discharge + SoC, график cumulative/daily revenue, таблица per_day и предупреждение о слотах без цены.
- Добавлены тесты `tests/test_profitability.py` и расширены `tests/test_mladen_reader.py`.

Проверки:
- `python -m pytest tests\test_mladen_reader.py tests\test_profitability.py` — 4 passed.
- `python -m pytest` — 29 passed.
- `cmd /c npm run build` — сборка Vite успешна, есть только стандартное предупреждение о размере chunk.
