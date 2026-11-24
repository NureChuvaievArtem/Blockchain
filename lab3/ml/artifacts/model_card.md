# Model Card: Flight Delay Parametric Insurance (`v2.0.0-lgbm`)

- **Model File**: `ml/artifacts/model_v2.joblib`
- **SHA-256 Hash**: `0xe86bc9e33259bf231e0ffaddaa9cb5c1bffcbaf91a69ccd01a1e9dd46f934412`
- **Algorithm**: `LGBMClassifier` + `CalibratedClassifierCV(method='isotonic')`
- **Features**: `origin, carrier, month, day_of_week, sched_dep_hour, distance, temp, wind_speed, precip, visib, pressure, hourly_congestion` (strictly pre-departure; zero leakage)
- **Validation / Split**: Temporal split (`Jan-Jul` Train: 188971, `Aug-Sep` Val: 55766, `Oct-Dec` Test: 82609)
- **Test Metrics**: ROC-AUC = `0.7333`, PR-AUC = `0.1793`, Brier = `0.0584`
- **Seed**: `42`
