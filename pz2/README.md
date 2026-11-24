# Crowdfunding dApp (ПЗ 2 — Scenario A)

Decentralized crowdfunding platform with pull-payment refunds, ERC-20 reward tokens (`RewardToken`), and role-based creator verification (`CreatorRegistry`), built with **Foundry**, **OpenZeppelin v5**, **Slither**, and **React + TypeScript + ethers v6**.

## Prerequisites
- [Foundry](https://getfoundry.sh/) (`forge`, `anvil`, `cast`)
- Python 3.12+ (for Slither)
- Node.js 22+ (for the React dApp)

## Contracts & Tests

```powershell
# Run all 32 unit, fuzz, and invariant tests + gas report
forge test -vv --gas-report

# Check line & branch coverage (>= 90%)
forge coverage --no-match-coverage "(script|test|security)"

# Run Slither static analysis
.\.venv\Scripts\slither.exe . --exclude-dependencies --filter-paths "lib|test|script|src/security"
```

## Local Deployment (Anvil)

1. Start local node:
```powershell
anvil
```
2. Deploy contracts (uses default Anvil account #0 if `PRIVATE_KEY` is not set):
```powershell
forge script script/Deploy.s.sol --rpc-url http://127.0.0.1:8545 --broadcast
```

## Sepolia Deployment & Verification

1. Copy `.env.example` to `.env` and fill in `SEPOLIA_RPC_URL`, `PRIVATE_KEY`, and `ETHERSCAN_API_KEY`.
2. Deploy and verify on Etherscan:
```powershell
forge script script/Deploy.s.sol --rpc-url sepolia --broadcast --verify -vvvv
```

## Frontend dApp

```powershell
cd frontend
npm install
npm run dev
```
Connect MetaMask to **Anvil (31337)** or **Sepolia (11155111)**, paste the deployed contract addresses (or set `VITE_*` in `frontend/.env`), and interact using two accounts (Creator & Backer).
