# Custom Blockchain from Scratch (ПЗ 1)

A minimal cryptocurrency and P2P blockchain implemented from scratch in Python 3.12 (Ed25519 wallets, deterministic canonical JSON, SHA-256 Merkle tree + SPV proofs, Proof-of-Work with dynamic difficulty adjustment, fee-prioritized mempool, full chain validation, and multi-node HTTP gossip with greatest-work fork resolution).

## Setup

```powershell
cd blockchain/pz1
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Launch 3 Nodes (1 Command)

```powershell
.\scripts\run_3_nodes.ps1
```

This starts three independent node processes on `http://127.0.0.1:5001`, `http://127.0.0.1:5002`, and `http://127.0.0.1:5003` with peer discovery preconfigured.

## CLI Usage

```powershell
.\.venv\Scripts\python.exe -m src.cli --node http://127.0.0.1:5001 wallet-new
.\.venv\Scripts\python.exe -m src.cli --node http://127.0.0.1:5001 mine --miner <ADDRESS>
.\.venv\Scripts\python.exe -m src.cli --node http://127.0.0.1:5001 send --private-key <PRIV> --public-key <PUB> --to <ADDR> --amount 10 --fee 1
.\.venv\Scripts\python.exe -m src.cli --node http://127.0.0.1:5001 balance --address <ADDR>
.\.venv\Scripts\python.exe -m src.cli --node http://127.0.0.1:5001 chain
.\.venv\Scripts\python.exe -m src.cli --node http://127.0.0.1:5001 validate
.\.venv\Scripts\python.exe -m src.cli --node http://127.0.0.1:5001 sync
```

## Tests, Demos & Experiment

```powershell
.\.venv\Scripts\python.exe -m pytest -v
.\.venv\Scripts\python.exe -m scripts.demo_attacks
.\.venv\Scripts\python.exe -m scripts.demo_fork
.\.venv\Scripts\python.exe -m scripts.experiment
```
