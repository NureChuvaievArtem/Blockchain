# Технології блокчейн — ПЗ 1–2 та ЛР 1–4

Репозиторій робіт із дисципліни **«Технології блокчейн»** (ХНУРЕ, гр. ПЗПІ-23-3, Чуваєв А. О.).

## Структура репозиторію

| Каталог | Робота | Основний зміст | Документація |
| :--- | :--- | :--- | :--- |
| [`pz1/`](pz1/) | **ПЗ 1 — Власний блокчейн з нуля** | Python 3.12, Ed25519, канонічний JSON, дерево Меркла + SPV, PoW, мемпул (4 перевірки + пріоритет комісій), P2P-мережа (3+ вузли, розв'язання форків за сумарною роботою), 16 тестів | [pz1/README.md](pz1/README.md) · [Звіт](pz1/docs/Чуваєв_А_О_тбмн_пз1.pdf) |
| [`pz2/`](pz2/) | **ПЗ 2 — Смарт-контракти та dApp (Краудфандинг)** | Solidity `0.8.24`, Foundry, OpenZeppelin v5 (`RewardToken`, `CreatorRegistry`, `CrowdfundingPlatform`), Pull Refund, демо reentrancy-атаки, 32 тести (fuzz + invariant), React + `ethers v6` dApp, CI | [pz2/README.md](pz2/README.md) · [Звіт](pz2/docs/Чуваєв_А_О_тбмн_пз2.pdf) |
| [`lab1/`](lab1/) | **ЛР 1 — Аналіз і проєктування** | Параметричне страхування авіарейсів із ML-оцінкою ризику (тема № 14): вимоги, C4/UML-діаграми, ADR, STRIDE, EDA `nycflights13` (327 346 рейсів), базові моделі | [lab1/README.md](lab1/README.md) · [Звіт](lab1/docs/Чуваєв_А_О_тбмн_лб1.pdf) |
| [`lab2/`](lab2/) | **ЛР 2 — Блокчейн-частина системи** | `InsurancePool`, `FlightOracleRegistry` (кворум `2 з 3`, реєстр SHA-256 ML-моделей), `PolicyManager` (EIP-712, FSM), 40 тестів Foundry (fuzz + invariant), оптимізація газу, Sepolia | [lab2/README.md](lab2/README.md) · [Звіт](lab2/docs/Чуваєв_А_О_тбмн_лб2.pdf) |
| [`lab3/`](lab3/) | **ЛР 3 — Машинне навчання та інтеграція** | Конвеєр `nycflights13` (`LightGBM + Isotonic`, `LogisticRegression`, `MLP`), `model_card.md`, FastAPI + EIP-712 + `OracleRelayer`, 12 API-тестів, React dApp, `docker-compose.yml` | [lab3/README.md](lab3/README.md) · [Звіт](lab3/docs/Чуваєв_А_О_тбмн_лб3.pdf) |
| [`lab4/`](lab4/) | **ЛР 4 — Експерименти та фінальний захист** | 4 експериментальні стенди (продуктивність L1/L2, навантаження, стійкість ML і змагальний захист, безпека та відмови), сирі результати (`results/*.json`), 12 графіків, презентація | [lab4/README.md](lab4/README.md) · [Звіт](lab4/docs/Чуваєв_А_О_тбмн_лб4.pdf) · [Презентація](lab4/docs/presentation.pdf) |

## Архітектура підсумкового проєкту (ЛР 1–4)

1. **Позаланцюговий ML-сервіс і оракул (`lab3/ml/`, `lab3/backend/`):**
   - Модель `LightGBM + Isotonic` (`v2.0.0-lgbm`, `RANDOM_SEED = 42`), навчена на часовому розбитті `nycflights13` без витоку даних (`Jan–Jul` Train, `Aug–Sep` Val, `Oct–Dec` Test).
   - FastAPI-сервіс видає котирування з підписом **EIP-712**, пояснення топ-5 факторів і моніторинг дрейфу (PSI), а ідемпотентний `OracleRelayer` із повторними спробами передає спостереження затримок.
2. **Блокчейн-рівень Ethereum Sepolia (`lab2/src/`):**
   - `InsurancePool` (`0x74684591eCd604b39386123FB9e47748A4298122`) — пул ліквідності LP з лімітом завантаження 80% і виплатами Pull Payments (`claimPayout`).
   - `FlightOracleRegistry` (`0x963e8F79262c057D7Bb89A81753bAECe13cF0F86`) — реєстр хешів ML-моделей, кворум оракулів `2 з 3` і механізм оскарження.
   - `PolicyManager` (`0x669f802931c2800B29026112a8D3AA4844039450`) — оформлення полісів із перевіркою EIP-712, захист `MIN_LEAD_TIME` та розрахунок виплат.
3. **Клієнтський dApp (`lab3/frontend/`):** React + TypeScript + `ethers v6` (MetaMask, клієнтська валідація, аудит історії рішень із блокчейну, звірка SHA-256 моделі).

## Швидкий запуск

### ПЗ 1 (3 вузли P2P)
```powershell
cd pz1
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pytest -v
.\scripts\run_3_nodes.ps1
```

### ПЗ 2 та ЛР 2 (Foundry, Solidity `0.8.24`)
```powershell
git submodule update --init --recursive
cd pz2 && forge test -vv --gas-report
cd ../lab2 && forge install foundry-rs/forge-std@v1.17.0 OpenZeppelin/openzeppelin-contracts@v5.7.0 --no-git && forge test -vv --gas-report
```

### ЛР 3 (повний стек: ML + FastAPI + React dApp)
```powershell
cd lab3
cp .env.example .env   # заповніть ORACLE_PRIVATE_KEY для підпису котирувань
docker compose up      # або локально: python ml/train.py -> uvicorn backend.main:app --port 8000 -> cd frontend && npm run dev
```

### ЛР 4 (відтворення експериментів)
```powershell
cd lab4
$env:PYTHONPATH="."
python experiments/exp1_blockchain_perf.py
python experiments/exp2_load_and_e2e.py
python experiments/exp3_ml_robustness.py
python experiments/exp4_security_and_failures.py
python experiments/generate_charts.py
```

## Приватні ключі та безпека
Приватні ключі та секрети не зберігаються в репозиторії: для налаштування використовуйте `.env.example` у відповідних каталогах (`pz2/`, `lab1/`, `lab2/`, `lab3/`).
