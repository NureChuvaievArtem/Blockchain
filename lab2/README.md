# ЛР 2 — Блокчейн-частина системи параметричного страхування

Проєкт із дисципліни «Технології блокчейн» (ХНУРЕ, ПЗПІ-23-3, Чуваєв А. О.).

## Архітектура контрактів (`src/`)
- `InsurancePool.sol` — пул ліквідності (LP), контроль ліміту завантаження (`maxUtilizationBps = 8000` = 80%) та виплати за патерном Pull Payments (`claimPayout`).
- `FlightOracleRegistry.sol` — мультиджерельний оракул (кворум `2 з 3`), приймання результату з версією моделі та хешем вхідних даних, оскарження із заставою/штрафом і реєстр хешів ML-моделей.
- `PolicyManager.sol` — скінченний автомат станів поліса (`Active -> Disputed -> PaidOut | Expired`), перевірка криптографічного підпису котирувань EIP-712 та захист від інсайдерської купівлі.

## Команди
```powershell
forge build
forge test -vv --gas-report
forge coverage --no-match-coverage "(script|test)"
python scripts/verify_integrity.py
python scripts/oracle_stub.py
forge script script/Deploy.s.sol --rpc-url sepolia --broadcast --verify -vvvv
```

## Тестові адреси (Sepolia)
- `InsurancePool`: [`0x74684591eCd604b39386123FB9e47748A4298122`](https://sepolia.etherscan.io/address/0x74684591eCd604b39386123FB9e47748A4298122)
- `FlightOracleRegistry`: [`0x963e8F79262c057D7Bb89A81753bAECe13cF0F86`](https://sepolia.etherscan.io/address/0x963e8F79262c057D7Bb89A81753bAECe13cF0F86)
- `PolicyManager`: [`0x669f802931c2800B29026112a8D3AA4844039450`](https://sepolia.etherscan.io/address/0x669f802931c2800B29026112a8D3AA4844039450)
