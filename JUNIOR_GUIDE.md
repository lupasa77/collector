# Гайд для джуна: IBEX Forecast History Platform

Этот документ объясняет что за сервис мы строим, из чего он состоит, какие функции есть в каждом файле и как всем этим пользоваться.

---

## Что это за проект

Сервис следит за рыночными данными IBEX (испанский электроэнергетический рынок):

- собирает историю изменений цен из внешней PostgreSQL-базы
- сохраняет только реальные изменения (не дублирует одинаковые строки)
- обучает ML-модель предсказывать финальное значение цены
- отдаёт всё это через HTTP API и веб-интерфейс

Проще говоря: рыночная цена на конкретный час торгуется и пересматривается много раз до момента поставки. Мы пишем каждое изменение в историю и обучаем модель угадывать, каким будет финальное значение.

---

## Структура файлов

```
predict_batery/
│
│  # Конфигурация
├── config.py            — общие настройки (БД, collector, logging)
├── ml_config.py         — настройки ML (80+ параметров)
├── .env.example         — шаблон переменных окружения
│
│  # Сбор данных
├── collector.py         — polling loop: читает source tables, пишет историю
├── db.py                — SQL-функции для collector
│
│  # ML
├── ml_pipeline.py       — основной ML: датасет, обучение, replay, прогноз
├── ml_release_a.py      — ML release A: расширенная версия пайплайна
├── ml_trainer.py        — периодический runner для переобучения
├── calibrate.py         — диагностика и калибровка модели
│
│  # API
├── api.py               — FastAPI: все HTTP endpoints
│
│  # База данных
├── init.sql             — схема таблиц и индексы
│
│  # Docker
├── docker-compose.yml   — оркестрация 4 сервисов
│
│  # Тесты
├── tests/
│   ├── test_config_env.py      — тесты конфигурации
│   └── test_ml_release_a.py    — тесты ML release A
│
│  # Фронтенд
└── frontend/
    ├── src/App.jsx              — главное приложение, все вкладки
    ├── src/components/dashboard-ui.jsx  — UI-компоненты
    ├── src/lib/dashboard.js     — утилиты, константы, форматирование
    └── vite.config.js           — Vite: proxy /api/* → localhost:8015
```

---

## Компоненты сервиса

### 1. Collector (`collector.py` + `db.py`)

Работает как бесконечный цикл: каждые `POLL_INTERVAL_SECONDS` секунд (по умолчанию 60) он:

1. читает строки из исходных таблиц `ibex_dayahead`, `ibex_during`, `ibex_during_15`
2. для каждого `time_slot` смотрит: изменилось ли значение с последней записи
3. если изменилось — пишет новую строку в `*_history` таблицу
4. записывает результат цикла в `collector_runs`

**Важно:** collector никогда не изменяет исходные таблицы — только читает их.

**Как понять, что collector жив:** открыть `/api/collector/status` или вкладку `System` в UI.

---

### 2. API (`api.py`)

FastAPI-сервис на порту 8015. Отдаёт данные фронтенду и принимает команды на запуск задач.

Все endpoints начинаются с `/api/`. Swagger с описанием всех маршрутов: `http://localhost:8015/docs`.

---

### 3. ML Trainer (`ml_trainer.py` + `ml_pipeline.py` + `ml_release_a.py`)

Периодически (каждые `ML_RETRAIN_INTERVAL_SECONDS` секунд) запускает полный цикл обучения:

1. берёт историю ревизий как датасет
2. вычисляет признаки (часы до поставки, номер ревизии и т.д.)
3. обучает модель предсказывать **дельту** — разницу между текущим и финальным значением
4. сравнивает с baseline (просто взять текущее значение как прогноз)
5. если ML лучше baseline — сохраняет модель в БД как `artifact`

**`ml_pipeline.py`** — основная реализация всего этого.

**`ml_release_a.py`** — расширенная версия того же пайплайна. Использует три стратегии:
- `ml_correction` — применить ML-поправку к текущему значению
- `baseline_router` — интеллектуально выбрать: ML или baseline
- `fallback_baseline` — взять текущее значение как прогноз (запасной вариант)

---

### 4. Frontend (`frontend/`)

React-приложение на Vite. Порт 3015. Состоит из 5 вкладок:

| Вкладка | Что показывает |
|---|---|
| `Workflow` | Общий сценарий работы с системой по шагам |
| `Live View` | Текущие рыночные значения и активный прогноз |
| `Training Details` | Результаты обучения, метрики, важность признаков |
| `Accuracy Lab` | Historical replay: проверка прогноза на прошлых датах |
| `System` | Статус collector, ручные кнопки запуска |

---

## База данных

### Таблицы, которые создаёт `init.sql`

#### History-таблицы (три штуки)

```sql
ibex_dayahead_history    -- day-ahead рынок
ibex_during_history      -- intraday рынок
ibex_during_15_history   -- intraday 15-минутный рынок
```

Каждая хранит: `captured_at`, `time_slot`, бизнес-поля цены, `row_fingerprint`.

#### Служебные таблицы

```sql
collector_runs      -- лог каждого цикла collector
ml_training_runs    -- лог каждого обучения: метрики, artifact модели
ml_alerts           -- предупреждения о деградации модели
ml_prediction_audit -- аудит прогнозов с фактическими значениями
```

---

## Рынки и поля

| Таблица | Поля | Target по умолчанию |
|---|---|---|
| `ibex_dayahead` | `price` | `price` |
| `ibex_during` | `average_price`, `last_price`, `max_price`, `min_price`, `traded_energy` | `last_price` |
| `ibex_during_15` | `average_price`, `last_price`, `max_price`, `min_price`, `traded_energy` | `last_price` |

---

## Все API endpoints

### Здоровье и мета

```http
GET /api/health
```
Проверяет доступность БД. Возвращает `db_ok`, время сервера, статус схемы.

```http
GET /api/meta
```
Список поддерживаемых таблиц, ML-методов, dataset scopes, дефолтные значения.

---

### Collector

```http
GET /api/collector/status
```
Последний запуск, staleness check, статус.

```http
GET /api/collector/runs?limit=50
```
История запусков collector.

```http
POST /api/actions/collector/run-once
```
Запустить один цикл сбора вручную.

---

### Текущие рыночные значения

```http
GET /api/forecasts/current?table=ibex_during_15&lookback_hours=24&lookahead_hours=72
```
Текущее состояние всех time_slot в окне.

---

### История изменений

```http
GET /api/history/changes?table=ibex_during_15&lookback_hours=24&lookahead_hours=72&limit=5000
```
Лог изменений: что поменялось, старое → новое значение.

```http
GET /api/history/versions?table=ibex_during_15&lookback_hours=24&lookahead_hours=72
```
Количество версий на каждый time_slot.

```http
GET /api/history/slot?table=ibex_during_15&time_slot=2026-05-13T12:00:00Z
```
Полная эволюция одного слота от первой версии до последней.

---

### ML: статус и обучение

```http
GET /api/ml/status?table=ibex_during_15&target_field=last_price
```
Последний успешный run, выбранная стратегия, основные метрики.

```http
GET /api/ml/runs?table=ibex_during_15&target_field=last_price&limit=30
```
История обучений.

```http
GET /api/ml/dataset/preview?table=ibex_during_15&target_field=last_price&dataset_scope=all_history
```
Проверка готовности датасета: сколько строк, пересечение с actuals, размер окна.

```http
GET /api/ml/alerts?table=ibex_during_15&target_field=last_price
```
Предупреждения о деградации модели.

```http
GET /api/ml/monitoring?table=ibex_during_15&target_field=last_price
```
Текущие метрики мониторинга модели.

```http
POST /api/actions/ml/train-once
Content-Type: application/json

{
  "table": "ibex_during_15",
  "target_field": "last_price",
  "dataset_scope": "all_history",
  "training_method": "gradient_boosting"
}
```
Запустить обучение вручную с выбранными параметрами.

---

### ML: прогнозы

```http
GET /api/ml/predictions/current?table=ibex_during_15&target_field=last_price&lookahead_hours=72
```
Текущий прогноз: baseline + ML + активный выбранный.

```http
GET /api/ml/predictions/replay?table=ibex_during_15&target_field=last_price&as_of_utc=2026-05-10T12:00:00Z&lookahead_hours=72
```
Прогноз "как будто сейчас тот момент времени": использует только данные, доступные на `as_of_utc`.

```http
GET /api/ml/predictions/replay-range?table=ibex_during_15&target_field=last_price&range_start_utc=2026-05-01T00:00:00Z&range_end_utc=2026-05-07T00:00:00Z&step_hours=6&lookahead_hours=72
```
Много replays на диапазоне дат: средняя ошибка, процент побед над baseline.

```http
POST /api/actions/ml/predict-current
Content-Type: application/json

{
  "table": "ibex_during_15",
  "target_field": "last_price",
  "lookahead_hours": 72,
  "forecast_mode": "artifact_selected"
}
```
Запустить генерацию прогноза вручную.

---

### Фоновые задачи

```http
GET /api/actions
```
Очередь всех фоновых задач с их статусами.

```http
GET /api/actions/{task_id}
```
Статус конкретной задачи.

---

## Параметры ML: какие бывают

### Методы обучения (`training_method`)

| Метод | Когда использовать |
|---|---|
| `gradient_boosting` | По умолчанию. Хорошо на нелинейных зависимостях |
| `random_forest` | Стабильнее, но медленнее |
| `ridge` | Быстрый, хорош при малом датасете |

### Dataset scope (`dataset_scope`)

| Значение | Что означает |
|---|---|
| `all_history` | Весь накопленный датасет |
| `last_n_days` | Только последние N дней (задаётся `ML_DATASET_DAYS`) |
| `custom_range` | Произвольный диапазон дат |

### Режимы прогноза (`forecast_mode`)

| Значение | Что означает |
|---|---|
| `artifact_selected` | Использовать стратегию, сохранённую при обучении |
| `ml_candidate` | Принудительно использовать ML |
| `naive_current_value` | Принудительно использовать baseline (текущее значение) |

---

## Конфигурация `.env`

Скопировать шаблон:
```powershell
Copy-Item .env.example .env
```

### Обязательные переменные

```env
DB_HOST=...
DB_PORT=5432
DB_NAME=...
DB_USER=...
DB_PASSWORD=...
```

### Базовые настройки collector

```env
POLL_INTERVAL_SECONDS=60      # как часто читать source tables
LOOKBACK_DAYS=1               # сколько дней назад смотреть
LOOKAHEAD_DAYS=3              # сколько дней вперёд смотреть
LOG_LEVEL=INFO
SOURCE_TIMEZONE=UTC
COLLECTOR_LOCK_KEY=9042026    # advisory lock key в PostgreSQL
```

### Базовые настройки API

```env
API_PORT=8015
FRONTEND_PORT=3015
API_CORS_ORIGINS=http://localhost:3015
```

### ML

```env
ML_MODEL_NAME=ibex_final_price_delta_v1
ML_TABLE_NAME=ibex_during_15
ML_TARGET_FIELD=last_price
ML_RETRAIN_INTERVAL_SECONDS=21600   # каждые 6 часов
ML_CANDIDATE_MODEL_KEY=gradient_boosting
ML_DATASET_SCOPE=all_history
ML_EVALUATION_DAYS=3
ML_MIN_TRAIN_ROWS=2000
ML_MIN_UNIQUE_SLOTS=200
ML_LOCK_KEY=9042027
```

---

## Запуск сервиса

### Через Docker (рекомендуется)

```powershell
# 1. Настроить .env
Copy-Item .env.example .env
# Заполнить DB_HOST, DB_PORT, DB_NAME, DB_USER, DB_PASSWORD

# 2. Применить схему БД (один раз)
psql "host=... port=5432 dbname=... user=... password=..." -f init.sql

# 3. Поднять все сервисы
docker compose up -d --build

# 4. Проверить
# UI:  http://localhost:3015
# API: http://localhost:8015/api/health
# Swagger: http://localhost:8015/docs
```

### Локально для разработки

```powershell
# Python-зависимости
pip install -r requirements.txt

# API
uvicorn api:app --host 0.0.0.0 --port 8015 --reload

# Фронтенд (в другом терминале)
cd frontend
npm install
npm run dev
# открывает http://localhost:5173, /api/* проксируется на :8015

# Collector (в третьем терминале)
python collector.py

# ML trainer (в четвёртом терминале)
python ml_trainer.py
```

---

## Инструмент калибровки: `calibrate.py`

Это скрипт диагностики. Запускается вручную и показывает подробный отчёт.

```powershell
python calibrate.py
```

Отчёт состоит из 4 фаз:

1. **Coverage** — проверяет, достаточно ли данных: сколько строк в history, есть ли actuals, сколько уникальных дней поставки.

2. **Training** — запускает полный цикл обучения и показывает:
   - размеры train/test
   - метрики MAE, RMSE vs baseline
   - топ признаков по важности
   - корреляции признаков с target

3. **Replay** — прогоняет 7-дневный исторический replay:
   - distribution стратегий
   - средняя ошибка
   - worst cases

4. **Summary** — итоговые рекомендации по настройке параметров

Используй `calibrate.py` когда:
- только запустил сервис и хочешь понять, нормально ли работает ML
- модель вдруг стала хуже
- хочешь проверить, стоит ли менять `ML_CANDIDATE_MODEL_KEY` или `ML_DATASET_SCOPE`

---

## Тесты

```powershell
# Запустить все тесты
python -m pytest tests/ -v

# Только конфигурация
python -m pytest tests/test_config_env.py -v

# Только ML release A
python -m pytest tests/test_ml_release_a.py -v
```

---

## Как работает change detection (дедупликация)

Collector вычисляет `row_fingerprint` — хэш бизнес-полей + временны́х меток строки. Перед записью он берёт последний сохранённый fingerprint для данного `time_slot`. Если совпадает — не пишет. Если отличается — пишет новую строку.

Это значит:
- одинаковое значение не создаёт дубли
- если значение вернулось к предыдущему — это всё равно новая версия (потому что предыдущая актуальная была другой)
- изменение `source_updated_at` при неизменных бизнес-полях тоже считается изменением

---

## Как работает ML (кратко)

**Что предсказываем:** не абсолютную цену, а **дельту** — разницу между текущим значением и финальным.

**Признаки:**
- `hours_to_delivery` — сколько часов до поставки
- `revision_number` — какая по счёту это ревизия
- `delta_from_prev_target` — насколько изменилось с прошлой версии
- `hour_utc`, `weekday`, `month` — временны́е признаки
- `dayahead_price` — для intraday рынков: цена day-ahead как контекст

**Как выбирается стратегия:**
- Обучаем candidate-модель
- Сравниваем её MAE и RMSE с baseline (взять текущее как финальное)
- Если ML лучше по обеим метрикам — сохраняем стратегию `ml_correction`
- Если хуже — сохраняем `fallback_baseline`
- При `forecast_mode=artifact_selected` API использует ту стратегию, что была выбрана при обучении

**Что хранится в БД:** бинарный pickle артефакта (модель + метаданные), sha256, метрики, список признаков.

---

## Базовый рабочий сценарий

1. Настроить `.env` с параметрами БД.
2. Применить `init.sql`.
3. Запустить `docker compose up -d --build`.
4. Открыть `http://localhost:3015`.
5. Вкладка `System` — убедиться, что collector пишет строки.
6. Подождать накопления истории (минимум `ML_MIN_TRAIN_ROWS=2000` строк).
7. Запустить обучение: кнопка `Train` в UI или `POST /api/actions/ml/train-once`.
8. Вкладка `Training Details` — проверить метрики.
9. Вкладка `Live View` — посмотреть активный прогноз.
10. Вкладка `Accuracy Lab` — проверить прогноз на исторических датах.

---

## Признаки того, что всё работает

| Компонент | Что проверять |
|---|---|
| DB | `GET /api/health` → `"db_ok": true` |
| Collector | `GET /api/collector/status` → `"status": "healthy"` |
| History | В `*_history` таблицах растёт число строк |
| ML | `GET /api/ml/status` → есть `success` run с `artifact_sha256` |
| Прогноз | `GET /api/ml/predictions/current` возвращает строки |

---

## Часто задаваемые вопросы

**Q: Где swagger?**
`http://localhost:8015/docs`

**Q: ML выдаёт только baseline, хотя модель обучена. Почему?**
Посмотри на выбранную стратегию в `ml_training_runs`. Если там `fallback_baseline` — модель проиграла baseline на тестовом периоде. Нужно больше данных или другие параметры.

**Q: Collector пишет `rows_inserted=0` долгое время. Это нормально?**
Может быть нормально: если рыночные данные не менялись. Но если рынок активен, а rows_inserted=0 — проверь, попадают ли строки в окно `LOOKBACK_DAYS..LOOKAHEAD_DAYS`.

**Q: Как запустить одно обучение с другими параметрами не меняя `.env`?**
`POST /api/actions/ml/train-once` с нужными полями в JSON-теле. Параметры из тела переопределяют `.env` для этого запуска.

**Q: Что такое advisory lock?**
Механизм PostgreSQL, который не даёт двум экземплярам collector или trainer работать одновременно. Настраивается через `COLLECTOR_LOCK_KEY` и `ML_LOCK_KEY`.

**Q: Где хранится обученная модель?**
В таблице `ml_training_runs` как бинарное поле `artifact` (pickle) с проверочным полем `artifact_sha256`.

**Q: Почему нет PostgreSQL в docker-compose?**
База данных внешняя — проект подключается к существующей БД. Нужно только заполнить DB_* переменные в `.env`.
