# Краткая инструкция - С чего начать

## Что покупателю нужно от этой системы?

> Я разрабатываю систему прогнозов заряда/разряда батарей для торговцев.
> На EPEX появляется цена на день, т.е. планирует оптимальный график заряда/разряда. 
> Цена в дальнейшем может отличаться. У нас реальная система с возможными сбоями.
> **Задача: предсказывать на неделю как будет заряжаться/разряжаться батареи.**

## Решение: Два главных модуля

### 1️⃣ FORECASTING MODULE (`src/forecasting/` + `src/main.py`)

**Что делает**: Прогнозирует на неделю
- ✅ Цены на электроэнергию
- ✅ Оптимальный график батареи
- ✅ Реальное поведение батареи (с учетом сбоев системы)
- ✅ Аномалии и отклонения

**Как использовать**:

```python
from src.main import BatteryForecastingSystem

system = BatteryForecastingSystem()
result = system.run_weekly_forecast(initial_soc=50.0)

# Результаты:
print(f"Прогноз цен: {result['price_forecast']}")  # 7 дней по часам
print(f"Опт. график: {result['optimal_schedule']}")  # Оптимальная мощность
print(f"Реальное поведение: {result['actual_forecast']}")  # С учетом сбоев
print(f"Аномалии: {result['system_insights']}")  # Прогноз сбоев
```

**Для быстрого теста**:

```bash
python test_system.py
```

---

### 2️⃣ ANALYSIS MODULE (`src/analytics/` + `analysis_pipeline.py`)

**Что делает**: Анализирует исторические данные для поиска факторов влияния

**У вас появился новый датасет?** Запустите анализ:

```bash
python analysis_pipeline.py
```

Это автоматически найдет:
1. **Главные факторы** влияющие на цену
2. **Лучшие времена** для торговли  
3. **Оптимальные интервалы заглядывания** (лаги)
4. **Качество прогноза** на ваших данных
5. **Потенциальную прибыль**

---

## Сценарии использования

### Сценарий 1: "У меня есть исторические данные - хочу понять что влияет на цены"

```python
from src.datasets import DatasetManager
from src.analytics import PriceAnalysis

dm = DatasetManager()
df = dm.load_dataset("my_epex_data.csv")

pa = PriceAnalysis()
report = pa.generate_report(df)
print(report)
```

**Что вы получите**:
- Топ факторы (корреляция)
- Временные паттерны 
- Лучшие часы/дни для торговли

---

### Сценарий 2: "Хочу использовать разные модели - какая лучше?"

```python
from src.backtesting import BacktestEngine
from sklearn.linear_model import LinearRegression
from sklearn.ensemble import RandomForestRegressor

engine = BacktestEngine()

# Протестировать обе модели
comparison = engine.model_comparison(df_engineered, features)
print(comparison)
# Выведет R2, RMSE для каждой
```

---

### Сценарий 3: "Как бы я заработал с этими прогнозами?"

```python
from src.backtesting import ProfitSimulation
import numpy as np

ps = ProfitSimulation(battery_capacity=1000, max_power=100)

profit = ps.simulate_trading(
    np.array(predictions),  # из backtesting
    np.array(actuals)       # реальные цены
)

print(f"Годовая прибыль: EUR {profit['total_profit_predicted']:,.0f}")
print(f"Эффективность: {profit['profit_ratio']:.1%}")
```

---

### Сценарий 4: "Мне нужно найти оптимальные lagen зависимостей"

```python
from src.analytics import PriceAnalysis

pa = PriceAnalysis()

# Какой лаг ветра предсказывает цену лучше всего?
wind_lags = pa.causality_lag_analysis(df, "wind_generation", max_lag=48)
optimal_lag = max(wind_lags, key=wind_lags.get)
print(f"Ветер предсказывает цену лучше всего на лаге {optimal_lag} часов")
```

---

### Сценарий 5: "Мне нужны признаки для своей модели"

```python
from src.feature_engineering import FeatureEngineer

fe = FeatureEngineer()
df_engineered = fe.engineer_features(df)  # Создаст 500+ признаков

# Вот эти признаки можно скормить своей модели:
features = fe.get_feature_list()
X = df_engineered[features]
y = df_engineered['price']

# Тренируй свою модель:
model.fit(X, y)
```

---

## Быстрый старт для разных целей

| Цель | Команда | Результат |
|------|---------|-----------|
| **Базовый анализ** | `python analysis_pipeline.py` | Все 6 этапов автоматически |
| **Примеры кода** | `python examples.py` | 7 практических примеров |
| **Интерактивный анализ** | `jupyter notebook` | Notebook с графиками |
| **Еженедельный прогноз** | `python test_system.py` | Прогноз батареи на 7 дней |
| **Свой датасет** | `python analysis_pipeline.py` (модифицировать) | Анализ вашего CSV |

---

## Данные: Какой формат CSV?

```csv
timestamp,price,wind_generation,solar_generation,net_load,temperature
2024-01-01 00:00:00,45.23,30.5,0.0,65.3,10.2
2024-01-01 01:00:00,42.15,32.1,0.0,63.8,9.8
2024-01-01 02:00:00,39.87,35.2,0.0,62.1,9.5
...
```

Минимум нужен столбец `price` и `timestamp`.
Опционально: `wind_generation`, `solar_generation`, `net_load`, `temperature`.

---

## Если вы хотите...

### ...найти главные факторы цены

```python
# Вариант 1: Авто-анализ
python analysis_pipeline.py

# Вариант 2: Программно
from src.analytics import PriceAnalysis
pa = PriceAnalysis()
corr = pa.correlation_analysis(df)  # Вот топ факторы
```

### ...прогнозировать на неделю

```python
from src.main import BatteryForecastingSystem
system = BatteryForecastingSystem()
result = system.run_weekly_forecast()
```

### ...протестировать модель на данных

```python
from src.backtesting import BacktestEngine
engine = BacktestEngine()
result = engine.walk_forward_test(df, model, features)
```

### ...создать свои признаки

```python
from src.feature_engineering import FeatureEngineer
fe = FeatureEngineer()
df_eng = fe.engineer_features(df)
# Теперь в df_eng 500+ признаков для модели
```

### ...симулировать торговлю

```python
from src.backtesting import ProfitSimulation
ps = ProfitSimulation()
profit = ps.simulate_trading(predictions, actual)
```

---

## Что система еще не делает?

- ❌ Подключение к реальному EPEX API (нужна интеграция)
- ❌ Real-time обновления цен (нужен scheduler)
- ❌ Отправка команд в реальную батарею (нужна интеграция с железом)
- ❌ Web UI (только Python API + Jupyter)

Но структура позволяет легко это добавить!

---

## Основные функции по файлам

| Файл | Функция | Использование |
|------|---------|---------------|
| `src/datasets/__init__.py` | Загрузка/валидация данных | `DatasetManager()` |
| `src/feature_engineering/__init__.py` | 500+ признаков | `FeatureEngineer()` |
| `src/analytics/__init__.py` | Анализ факторов | `PriceAnalysis()` |
| `src/backtesting/__init__.py` | Тестирование моделей | `BacktestEngine()` |
| `src/forecasting/__init__.py` | ARIMA, LSTM прогнозы | `PriceForecaster()` |
| `src/optimization/__init__.py` | Оптимизация расписания | `BatteryScheduleOptimizer()` |
| `analysis_pipeline.py` | **Full 6-step analysis** | `python analysis_pipeline.py` |
| `examples.py` | 7 готовых примеров | `python examples.py` |

---

## Путь от нуля к решению

```
1. Установить зависимости
   pip install -r requirements.txt

2. Загрузить свои данные
   dm.load_dataset("my_data.csv")

3. Запустить анализ
   python analysis_pipeline.py

4. Получить insights
   → Главные факторы цены
   → Лучшие времена торговли
   → Точность модели на вашем датасете

5. Использовать для прогнозов
   from src.main import BatteryForecastingSystem
   system.run_weekly_forecast()

6. Оптимизировать батарею
   optimizer.optimize_schedule(prices, initial_soc)
```

---

## Следующие шаги

1. **Запусти тест**: `python test_system.py`
2. **Посмотри примеры**: `python examples.py`
3. **Загрузи свои данные**: `dm.load_dataset("your.csv")`
4. **Анализируй**: `python analysis_pipeline.py`
5. **Разработай интеграцию с EPEX API**
6. **Разработай интеграцию с батареей**

**Вопросы?** Смотри docstrings в коде: `help(DatasetManager)`, `help(FeatureEngineer)`, etc.
