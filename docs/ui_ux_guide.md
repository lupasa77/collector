# UI/UX Guide

Документ описывает пользовательский интерфейс React-приложения `GridPredition` из `frontend/src/App.jsx`: как устроена навигация, что означает каждая вкладка, какие данные загружаются, как читать графики, таблицы, статусы и управляющие элементы.

## 1. Общая идея интерфейса

UI сделан как операционная панель для мониторинга и управления прогнозами рынка IBEX, ML-моделью, историей изменений, прибыльностью батареи и day-ahead планированием.

Основная задача интерфейса - быстро ответить на вопросы:

- живы ли база, схема, collector и ML;
- какие текущие рыночные значения доступны;
- как менялись прогнозы во времени;
- готов ли датасет для обучения;
- какая модель активна и насколько она лучше baseline;
- как прогнозы сравниваются с фактическими ценами;
- какие часы выгодны для заряда/разряда;
- какие фоновые задачи выполнялись или выполняются.

Приложение одностраничное: переключение вкладок происходит внутри React, без смены URL. Вся активная логика находится в `frontend/src/App.jsx`.

## 2. Верхняя панель

### Бренд

Слева в шапке показано название `GridPredition`. Это постоянный якорь интерфейса: пользователь всегда понимает, что находится в главной панели прогнозирования.

### Навигация по вкладкам

Верхнее меню содержит вкладки:

- `Overview`
- `Forecast`
- `History`
- `Dataset`
- `Training`
- `Model`
- `Comparison`
- `Profitability`
- `Plan ahead`
- `Day-ahead`
- `System`

Активная вкладка подсвечивается светлой нижней линией. Остальные вкладки остаются приглушенными, но при наведении становятся заметнее.

### Индикаторы состояния

Справа в шапке есть компактные индикаторы:

- `DB` - доступность базы данных;
- `Collector` - состояние процесса сбора истории;
- `ML` - состояние последней ML-модели;
- круглая кнопка refresh.

Цветовые состояния:

- зеленый - работает штатно;
- желто-коричневый - есть предупреждение, процесс идет или состояние промежуточное;
- красный - ошибка, degraded/stale/failed/offline;
- серый - состояние неизвестно.

Кнопка refresh вручную обновляет глобальные данные: health, collector status, ML status и список фоновых задач.

## 3. Выбор рынка

Для вкладок `Forecast`, `History`, `Dataset`, `Training`, `Model`, `Comparison` под шапкой появляется market picker.

Доступные рынки:

| UI label | Таблица | Поля | Поле по умолчанию |
|---|---|---|---|
| `Day-Ahead` | `ibex_dayahead` | `price` | `price` |
| `Intraday 1h` | `ibex_during` | `last_price`, `average_price`, `max_price`, `min_price`, `traded_energy` | `last_price` |
| `Intraday 15m` | `ibex_during_15` | `last_price`, `average_price`, `max_price`, `min_price`, `traded_energy` | `last_price` |

UX-логика: выбор рынка задает контекст для всех данных внутри вкладки. Например, на `Forecast` он меняет текущую таблицу истории, на `Training` - продукт обучения, на `Comparison` - набор сравниваемых рядов.

## 4. Общие UI-паттерны

### Карточки

Основной контент разложен по карточкам. Карточка обычно имеет:

- заголовок;
- optional subtitle;
- optional action справа;
- тело с формой, графиком, таблицей или summary.

### Toolbar

Фильтры и кнопки загрузки расположены в toolbar:

- `Select` для выбора поля, диапазона или режима;
- `Input` для дат, часов lookback/lookahead, числовых порогов;
- `Btn` для `Load`, `Refresh`, `Train`, `Generate`.

### Таблицы

Таблицы используются для детальных данных: версии, runs, daily totals, tasks. Заголовки таблиц короткие и uppercase, строки подсвечиваются при наведении.

### Графики

Для графиков используется `recharts`. Основные типы:

- line chart для цен, прогнозов, replay и cumulative revenue;
- composed chart для charge/discharge + SoC;
- bar-like visual timeline для gaps;
- small line charts в планах D+1/D+2/D+3.

### Empty state

Если данных нет, UI показывает текст вместо пустой области:

- `No data for the selected window.`
- `No changes in the selected period.`
- `The model has not been trained yet.`
- `Run a backtest or select a saved run.`

Это важно для UX: пустой экран не выглядит как поломка.

### Ошибки и предупреждения

Ошибки API выводятся через alert-блоки. Красный alert означает ошибку, желтый - предупреждение, зеленый - успешное состояние или locked plan.

## 5. Автообновление

При загрузке приложения глобально запрашиваются:

- `/api/health`
- `/api/collector/status`
- `/api/ml/status`
- `/api/actions`

Если есть running/queued задачи, глобальный статус обновляется чаще, примерно каждые 5 секунд. Если активных задач нет, обновление идет реже, примерно каждые 30 секунд.

## 6. Вкладка Overview

Назначение: главная проверка состояния системы.

### Status strip

Верхний блок содержит 4 status cards:

- `Database` - подключена ли база;
- `Schema` - совместима ли схема БД с ожиданиями API;
- `Collector` - последний статус collector;
- `ML model` - есть ли активная ML-модель и когда она обучалась.

UX-смысл: пользователь за несколько секунд понимает, можно ли доверять остальным вкладкам.

### Latest collector run

Показывает последний запуск collector:

- статус;
- время старта;
- время завершения;
- сколько строк добавлено;
- текст ошибки, если есть.

Если collector ни разу не запускался, отображается empty state с подсказкой проверить `DB_HOST` и переменные окружения.

### ML model status

Показывает последнюю ML-модель:

- статус run;
- таблица;
- целевое поле;
- выбранная стратегия;
- время завершения обучения;
- MAE ML;
- MAE baseline.

Если модель не обучалась, UI направляет пользователя во вкладку `Model`.

### What blocks data loading

Появляется только если healthcheck нашел schema issues. Каждый blocking issue отображается отдельным error box.

### Recent background tasks

Таблица последних фоновых задач:

- task label;
- status;
- started;
- finished;
- details.

Кнопка `Refresh` обновляет глобальное состояние.

## 7. Вкладка Forecast

Назначение: показать текущие рыночные значения в выбранном окне времени.

### Current market values

Контролы:

- `Field` - какое поле рисовать на графике;
- `Lookback (h)` - сколько часов назад включить;
- `Lookahead (h)` - сколько часов вперед включить;
- `Load` - загрузить данные.

Данные приходят из `/api/forecasts/current`.

### График

График показывает выбранное поле по `time_slot`. На нем есть reference line `Now`, чтобы отделить прошлые и будущие значения.

Как читать:

- X-axis - временные слоты UTC;
- Y-axis - значение выбранного поля;
- зеленая линия - текущий ряд значений;
- разрывы соединяются, если данные частично отсутствуют.

### Values table

Ниже графика находится таблица всех строк:

- `Slot`;
- все поля выбранного рынка;
- `Updated` - насколько давно обновлялась запись.

UX-смысл: график нужен для формы кривой, таблица - для точных чисел.

## 8. Вкладка History

Назначение: показать, как прогнозы менялись и какие конкретно поля были изменены.

### Change history

Контролы:

- `Lookback (h)`;
- `Lookahead (h)`;
- `Load`.

Данные приходят из `/api/history/changes`.

Сверху показывается:

- total rows;
- количество реальных изменений.

Таблица содержит:

- `Slot` - delivery slot;
- `Captured` - когда collector зафиксировал версию;
- `Changed fields` - какие поля изменились;
- `Details` - old -> new.

Initial snapshots скрываются из основной таблицы изменений, чтобы пользователь видел именно изменения, а не первичную загрузку.

### Slot evolution

Позволяет выбрать конкретный `time_slot` в UTC и увидеть все версии этого слота.

Контролы:

- `Slot (UTC, example: 2026-05-21T12:00)`;
- `Show`.

Данные приходят из `/api/history/slot`.

Внутри:

- количество versions;
- выбранное default field;
- step chart по `captured_at`;
- таблица всех captured versions.

Измененные ячейки подсвечиваются, чтобы визуально отделить стабильные поля от измененных.

## 9. Вкладка Dataset

Назначение: проверить качество и готовность данных перед обучением.

### Dataset setup

Контролы:

- `Target field` - поле, которое будет прогнозироваться;
- `Range` - `Full history`, `Last N days`, `Custom range`;
- `Days` - появляется только для `Last N days`;
- `From (UTC)` и `To (UTC)` - появляются для `Custom range`;
- `Refresh`.

Данные запрашиваются из:

- `/api/dataset/gaps`;
- `/api/dataset/preview`.

### Gap timeline

Показывает периоды, где сбор данных был прерывистым.

Цветовая логика:

- красный - gap найден и по runs, и по history;
- желтый/оранжевый - gap найден одним из источников;
- зеленое empty-сообщение - gaps не найдены.

Под timeline есть таблица:

- gap start;
- gap end;
- duration;
- source.

### Slot classification

Показывает, сколько слотов пригодны для обучения:

- `Clean`;
- `Target inside gap`;
- `History corrupted`;
- total slots;
- usable;
- excluded;
- estimated lost rows;
- estimated usable rows.

UX-смысл: пользователь видит не просто “ready/not ready”, а причину качества датасета.

### Schedule coverage

Показывает покрытие:

- по дням недели;
- по часам UTC.

Это помогает увидеть перекосы данных, например если не хватает ночных часов или выходных.

### Summary: training readiness

Главный verdict:

- `Dataset is ready for training`;
- или `Dataset is not ready: ...`.

Ниже summary:

- total rows;
- unique slots;
- train rows;
- test rows;
- минимальные требования;
- data window from/to.

## 10. Вкладка Training

Назначение: подготовить и запустить обучение модели, затем сравнить training runs.

### Start training

Контролы:

- `Method` - `Gradient Boosting`, `Random Forest`, `Ridge regression`;
- `Range` - `Full history`, `Last N days`, `Custom range`;
- `Days` - для режима last N days;
- `Train`.

Перед запуском UI автоматически проверяет dataset readiness через `/api/dataset/preview`. Если датасет не готов, кнопка `Train` disabled.

Обучение запускается через POST `/api/actions/ml/train-once`. После старта UI poll-ит `/api/actions/{task_id}` примерно каждые 3 секунды, пока задача не завершится.

### Active model

Показывает текущую активную модель:

- strategy;
- method;
- trained at;
- MAE ML;
- MAE baseline;
- improvement.

Если текущий run работал в fallback baseline режиме, UI может показывать `ML not active` вместо ML-метрик.

### Result

Появляется после запуска task. Показывает:

- статус task;
- strategy;
- объяснение strategy;
- ошибки task;
- основные метрики;
- top feature importance.

### Training history

Таблица последних training runs:

- checkbox для сравнения;
- id;
- status;
- strategy;
- method;
- train/test rows;
- MAE ML;
- MAE baseline;
- improvement;
- finished.

Можно выбрать до двух runs. Выбранные строки подсвечиваются.

### Comparison panel

Появляется, когда выбраны две runs. Показывает side-by-side:

- status;
- strategy;
- method;
- train rows;
- test rows;
- MAE;
- improvement;
- finished.

UX-смысл: быстро понять, какой run лучше и за счет чего.

## 11. Вкладка Model

Назначение: управлять текущей моделью и смотреть текущие/исторические прогнозы.

### Model status

Показывает последний ML run:

- status;
- strategy;
- training method;
- training rows;
- test rows;
- MAE ML;
- MAE baseline;
- improvement;
- finished.

### Model training

Упрощенный запуск обучения на полной накопленной истории. Метод в этой карточке фиксирован как Ridge regression.

Кнопка:

- `Train now`.

Запускает POST `/api/actions/ml/train-once`, затем обновляет глобальные статусы. Подсказка объясняет, что task появится в `Overview`.

### Current forecast

Данные приходят из `/api/ml/predictions/current`.

График показывает:

- `Baseline` - пунктирная коричневая линия;
- `ML forecast` - синяя линия;
- `Active forecast` - зеленая более толстая линия.

Active forecast - это прогноз, который система фактически считает выбранным после стратегии/fallback logic.

### Quality check (Replay)

Позволяет выбрать timestamp UTC и проверить, что модель предсказала бы на тот момент.

Контролы:

- `Timestamp (UTC)`;
- `Run`.

Данные приходят из `/api/ml/predictions/replay`.

UI показывает:

- rows with actuals;
- MAE baseline;
- MAE ML;
- improvement;
- график actual vs baseline vs ML.

UX-смысл: replay помогает проверять качество без look-ahead bias: прогноз строится как будто пользователь находился в выбранной точке времени.

## 12. Вкладка Comparison

Назначение: сравнить прогнозы с фактическими ценами за конкретный delivery date.

### Forecast vs actual comparison

Контролы:

- `Delivery date`;
- `Field`;
- `Load`.

Данные приходят из `/api/comparison/day`.

Для `Day-Ahead` можно смотреть текущий/будущий режим до D+3. Для intraday рынков дата ограничивается прошлым, потому что нужны actuals.

### График сравнения

Возможные ряды:

- `Actual` - фактическая цена;
- `Baseline` - baseline replay;
- `ML forecast` - прогноз модели;
- `Day-ahead` - day-ahead рыночная цена;
- `Profile forecast` - профильный day-ahead forecast;
- `Yesterday baseline` - вчерашняя кривая как naive baseline.

Легенда интерактивная:

- клик по элементу скрывает/показывает ряд;
- при hover/focus появляется tooltip с объяснением ряда.

Для today mode может появляться вертикальная линия `Now`, отделяющая прошедшие слоты от будущих.

### Day metrics

Появляется, когда есть actuals и это не future mode.

Метрики:

- `MAE`;
- `Shape Corr.`;
- `Cheap slots`;
- `Peak slots`.

Лучшее значение в каждом столбце подсвечивается. Ниже может быть summary text и информация о количестве actual slots.

## 13. Вкладка Profitability

Назначение: оценить фактическую прибыльность батареи и сравнить стратегии на backtest.

Вкладка имеет внутренний переключатель:

- `Actual Elhim`;
- `Strategy backtest`.

### Режим Actual Elhim

Контролы:

- `From`;
- `To`;
- `Idle kW`;
- `Chart`: `Period` или `Day`;
- `Day` - появляется только в режиме `Day`;
- `Load`.

Данные приходят из `/api/profitability/elhim`.

Summary metrics:

- total charge kWh;
- total discharge kWh;
- revenue BGN;
- battery capacity/power.

Если часть слотов не имеет actual intraday price, UI показывает warning, что revenue для них равен 0.

### Charge and discharge

Composed chart:

- charge kWh отображается отрицательными bar values;
- discharge kWh - положительными bar values;
- SoC % - линия по правой оси.

Это позволяет видеть не только прибыль, но и физическое поведение батареи.

### Cumulative revenue

Line chart:

- cumulative BGN;
- daily BGN.

### Daily totals

Таблица:

- date;
- charge kWh;
- discharge kWh;
- cycles;
- revenue BGN.

### Режим Strategy backtest

Контролы:

- `From`;
- `To`;
- `Saved run`;
- `Chart`: `Cumulative` или `Daily`;
- `Run backtest`;
- `Refresh`.

Backtest запускается через POST `/api/actions/profitability/run`. UI poll-ит task до завершения, затем загружает:

- `/api/profitability/summary`;
- `/api/profitability/daily`.

Стратегии на графике:

- `Perfect`;
- `ML`;
- `Profile`;
- `Yesterday`;
- `Mladen`;
- `Random`.

### Strategy summary

Таблица сравнения стратегий:

- total BGN;
- daily mean;
- percent of perfect;
- days won vs Mladen;
- worst diff;
- best diff.

Если есть skipped days, UI показывает warning со списком дат и причин.

## 14. Вкладка Plan ahead

Назначение: сгенерировать и посмотреть locked план на D+1, D+2, D+3.

### Plan ahead

Главная кнопка:

- `Generate plan now`.

Запускает POST `/api/actions/plan/generate`, затем перезагружает планы через `/api/plan/`.

Если план уже есть, UI показывает зеленый alert:

- когда plan locked;
- что он не изменится при reload.

Если плана нет, показывает warning.

### D+1 / D+2 / D+3 cards

Каждая карточка показывает:

- маленький график прогнозных рядов;
- выбор basis: `ML` или `Profile`;
- cheap hours;
- peak hours.

Ряды на графике:

- profile forecast;
- ML forecast, если доступен;
- yesterday baseline;
- day-ahead at cutoff, если доступен.

Если ML недоступен, basis автоматически переключается на profile.

### Schedule summary

Copy-ready таблица:

- day;
- date;
- cheap hours;
- peak hours.

UX-смысл: оператор может быстро перенести часы в рабочий процесс.

## 15. Вкладка Day-ahead

Назначение: управлять профильным day-ahead прогнозом и сравнивать его с actuals.

### Day-ahead profile forecast

Контролы:

- `Delivery date`;
- `Load`;
- `Rebuild profiles`;
- `Run forecast`.

Данные приходят из `/api/profile/forecast`. Действия:

- POST `/api/actions/profile/rebuild`;
- POST `/api/actions/profile/forecast-once`.

Возможные состояния:

- `not_found` - forecast для даты не найден;
- `no_profile` - профили еще не построены;
- `ok` - прогноз доступен.

### Forecast chart

График показывает median forecast по часам.

Точки:

- зеленые - cheap hours, предполагаемые часы заряда;
- красные - peak hours, предполагаемые часы разряда;
- синие маленькие точки - остальные часы.

Под графиком текстом перечислены cheap/peak hours.

### Comparison with actuals

Контролы:

- `Date`;
- `Load`.

Дата ограничена вчерашним днем, потому что сравнение требует фактических данных.

График:

- `Actual`;
- `Profile`;
- `Yesterday's prices`.

Таблица метрик:

- MAE;
- Spearman;
- Cheap hit rate;
- Peak hit rate.

Лучший Spearman подсвечивается.

### Available profiles

Таблица профилей:

- group;
- days;
- average price;
- updated;
- complete.

Если профилей нет, UI предлагает нажать `Rebuild profiles`.

## 16. Вкладка System

Назначение: ручные операции и диагностика сервисных запусков.

### Manual actions

Две action cards:

1. `Run collector cycle`
   - запускает POST `/api/actions/collector/run-once`;
   - делает один принудительный цикл collector;
   - пишет history из source tables.

2. `Generate forecast`
   - запускает POST `/api/actions/ml/predict-current`;
   - фиксированно использует `ibex_during_15 | last_price`;
   - генерирует current predictions на 72 часа.

После запуска UI показывает task id или ошибку.

### Collector run history

Данные приходят из `/api/collector/runs`.

Таблица:

- run id;
- status;
- started;
- finished;
- rows added;
- error.

Кнопка `Refresh` обновляет только историю collector runs.

### Background tasks

Использует глобальный список actions.

Таблица:

- task;
- status;
- started;
- finished;
- result.

Важно: background tasks хранятся в памяти API-процесса, а не в постоянной таблице. После перезапуска API список может очиститься.

## 17. Временные зоны

UI в большинстве мест отображает даты как UTC:

- `fmtDt()` добавляет `UTC`;
- slot input в History и replay input в Model интерпретируются как UTC;
- custom range в Dataset конвертируется в ISO через `Z`.

Это снижает риск путаницы между локальным временем оператора и временем хранения данных.

## 18. Как читать цвета

Основная смысловая палитра:

- зеленый - штатное/выгодное/активное/готовое;
- красный - ошибка, negative revenue, missing data, failed;
- желтый/коричневый - предупреждение, running/queued, fallback;
- синий - ML/profile/forecast context;
- темный почти черный - actual values;
- серый - вторичные подписи и неизвестные состояния.

## 19. UX-ограничения текущей версии

- Приложение не использует роутинг URL: нельзя открыть прямую ссылку на конкретную вкладку.
- Часть задач хранится in-memory на стороне API, поэтому task history не является долговечной.
- Вкладка `Model` имеет отдельный упрощенный train flow, который частично дублирует вкладку `Training`.
- `System -> Generate forecast` фиксирован на `ibex_during_15 | last_price`, независимо от market picker.
- Вкладка `Plan ahead` работает только с D+1/D+2/D+3 относительно текущей даты браузера.
- Вкладка `Day-ahead` зависит от построенных profile tables; если профилей нет, пользователь увидит `no_profile`.

## 20. Быстрый операторский сценарий

1. Открыть `Overview` и проверить `DB`, `Schema`, `Collector`, `ML model`.
2. Перейти в `Forecast`, выбрать рынок и посмотреть текущую кривую.
3. Если значения выглядят странно, открыть `History` и проверить изменения по slot.
4. Перед обучением открыть `Dataset`, проверить gaps и readiness.
5. В `Training` запустить обучение и сравнить новый run с предыдущим.
6. В `Model` проверить current forecast и replay quality.
7. В `Comparison` сравнить прогнозы с actuals за день.
8. В `Profitability` проверить фактическую прибыльность или запустить strategy backtest.
9. В `Plan ahead` сгенерировать D+1/D+2/D+3 план и взять cheap/peak hours.
10. В `System` при необходимости вручную запустить collector или prediction task.

