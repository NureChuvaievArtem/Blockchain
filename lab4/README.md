# ЛР 4 — Експерименти, аналіз результатів і фінальний захист

Підсумкова робота з курсу «Технології блокчейн» (ХНУРЕ, ПЗПІ-23-3, Чуваєв А. О., тема № 14: *«Параметричне страхування з ML-оцінкою ризику»*).

## Структура проєкту
- `blockchain/lab1/` — Аналіз предметної області, STRIDE, НФВ, EDA `nycflights13`
- `blockchain/lab2/` — Смарт-контракти Solidity (`InsurancePool`, `FlightOracleRegistry`, `PolicyManager`), тести Foundry (40 тестів, 98.81% рядків), деплой у Sepolia
- `blockchain/lab3/` — ML-конвеєр (`LightGBM + Isotonic`, `LogisticRegression`, `MLP`), FastAPI + EIP-712 + `OracleRelayer`, React + TypeScript + ethers v6 dApp, Docker Compose
- `blockchain/lab4/` — Експериментальні стенди, сирі результати (`results/*.json`), 12 графіків (`docs/figures/`), підсумковий звіт (`docs/Чуваєв_А_О_тбмн_лб4.pdf`) та план презентації (`docs/presentation_outline.md`)

## Відтворення експериментів ЛР 4
```powershell
cd blockchain/lab4
$env:PYTHONPATH="."
python experiments/exp1_blockchain_perf.py
python experiments/exp2_load_and_e2e.py
python experiments/exp3_ml_robustness.py
python experiments/exp4_security_and_failures.py
python experiments/generate_charts.py
```

## Збірка фінального звіту
```powershell
cd blockchain/lab4/docs
typst compile report.typ report.pdf
```
