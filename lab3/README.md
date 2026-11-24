# ЛР 3 — Машинне навчання, сервіс-оракул та вебінтерфейс dApp

Проєкт із дисципліни «Технології блокчейн» (ХНУРЕ, ПЗПІ-23-3, Чуваєв А. О.).

## Запуск однією командою (Docker)
```powershell
docker compose up
```

## Локальний запуск (без Docker)
1. Навчити моделі та згенерувати артефакти / графіки:
   ```powershell
   python ml/train.py
   ```
2. Запустити FastAPI бекенд та сервіс-оракул (`http://127.0.0.1:8000/docs`):
   ```powershell
   python -m uvicorn backend.main:app --reload --port 8000
   ```
3. Запустити тести бекенду (`12` тестів):
   ```powershell
   python -m pytest backend/tests/test_api.py -v
   ```
4. Запустити вебінтерфейс (`http://localhost:5174`):
   ```powershell
   cd frontend && npm install && npm run dev
   ```

## Підключені контракти Sepolia (ЛР 2)
- `InsurancePool`: `0x74684591eCd604b39386123FB9e47748A4298122`
- `FlightOracleRegistry`: `0x963e8F79262c057D7Bb89A81753bAECe13cF0F86`
- `PolicyManager`: `0x669f802931c2800B29026112a8D3AA4844039450`
