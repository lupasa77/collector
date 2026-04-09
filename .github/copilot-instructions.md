# Battery Forecasting System - Development Instructions

This project develops a battery charge/discharge forecasting and optimization system for energy traders operating in EPEX markets.

## Project Overview

The system predicts:
1. **Energy prices** for the next 7 days (based on EPEX data)
2. **Optimal battery charging/discharging schedule** to maximize profits
3. **Real system deviations** (failures, anomalies) from planned operation
4. **Actual battery behavior** accounting for system uncertainties

## Key Modules

- `src/forecasting/` - Price and battery behavior prediction models
- `src/optimization/` - Schedule optimization algorithms
- `src/data/` - Data ingestion from EPEX and system sensors
- `src/models/` - ML models for time series forecasting
- `tests/` - Unit tests
- `notebooks/` - Analysis and experimentation notebooks

## Development Setup

1. Configure Python environment (venv or conda)
2. Install dependencies: `pip install -r requirements.txt`
3. Run tests: `pytest tests/`

## Current Status

- Project structure initialized
- Core modules to be implemented
- Data pipeline configuration needed
