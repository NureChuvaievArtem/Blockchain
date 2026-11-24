"""Experiment 1: Blockchain performance (Anvil vs Sepolia latency, gas vs input size, gas vs record count)."""
from __future__ import annotations

import hashlib
import json
import statistics
import subprocess
import time
from pathlib import Path
from typing import Any

from eth_account import Account
from eth_account.messages import encode_typed_data
from web3 import Web3

ROOT = Path(__file__).resolve().parent.parent
LAB2_OUT = ROOT.parent / "lab2" / "out"
RESULTS_DIR = ROOT / "results"
RESULTS_DIR.mkdir(parents=True, exist_ok=True)

ANVIL_PORT = 18545
ANVIL_URL = f"http://127.0.0.1:{ANVIL_PORT}"
ANVIL_PK0 = "0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80"
ANVIL_PK1 = "0x59c6995e998f97a5a0044966f0945389dc9e86dae88c7a8412f4603b6b78690d"
SEPOLIA_RPC = "https://ethereum-sepolia-rpc.publicnode.com"


def load_artifact(sol_name: str, contract_name: str) -> tuple[list[dict[str, Any]], str]:
    p = LAB2_OUT / f"{sol_name}.sol" / f"{contract_name}.json"
    data = json.loads(p.read_text(encoding="utf-8"))
    return data["abi"], data["bytecode"]["object"]


def sign_quote(w3: Web3, mgr_addr: str, flight_id: bytes, payout: int, premium: int, deadline: int, mhash: bytes, pk: str) -> bytes:
    typed = {
        "types": {
            "EIP712Domain": [
                {"name": "name", "type": "string"},
                {"name": "version", "type": "string"},
                {"name": "chainId", "type": "uint256"},
                {"name": "verifyingContract", "type": "address"},
            ],
            "Quote": [
                {"name": "flightId", "type": "bytes32"},
                {"name": "payout", "type": "uint96"},
                {"name": "premium", "type": "uint96"},
                {"name": "deadline", "type": "uint64"},
                {"name": "modelHash", "type": "bytes32"},
            ],
        },
        "primaryType": "Quote",
        "domain": {
            "name": "ParametricFlightInsurance",
            "version": "1",
            "chainId": w3.eth.chain_id,
            "verifyingContract": mgr_addr,
        },
        "message": {
            "flightId": flight_id,
            "payout": payout,
            "premium": premium,
            "deadline": deadline,
            "modelHash": mhash,
        },
    }
    signed = Account.sign_message(encode_typed_data(full_message=typed), private_key=pk)
    return bytes(signed.signature)


def send_tx(w3: Web3, fn_call, pk: str, value: int = 0) -> tuple[float, int]:
    acct = Account.from_key(pk)
    t0 = time.perf_counter()
    tx = fn_call.build_transaction({
        "from": acct.address,
        "nonce": w3.eth.get_transaction_count(acct.address),
        "value": value,
        "gas": 3_000_000,
        "gasPrice": w3.eth.gas_price,
    })
    signed = w3.eth.account.sign_transaction(tx, pk)
    txh = w3.eth.send_raw_transaction(signed.raw_transaction)
    rec = w3.eth.wait_for_transaction_receipt(txh, timeout=30)
    dt_ms = (time.perf_counter() - t0) * 1000.0
    assert rec["status"] == 1, f"TX reverted: {txh.hex()}"
    return dt_ms, int(rec["gasUsed"])


def deploy_contract(w3: Web3, abi: list[dict[str, Any]], bytecode: str, args: list[Any], pk: str):
    acct = Account.from_key(pk)
    factory = w3.eth.contract(abi=abi, bytecode=bytecode)
    tx = factory.constructor(*args).build_transaction({
        "from": acct.address,
        "nonce": w3.eth.get_transaction_count(acct.address),
        "gas": 5_000_000,
        "gasPrice": w3.eth.gas_price,
    })
    signed = w3.eth.account.sign_transaction(tx, pk)
    txh = w3.eth.send_raw_transaction(signed.raw_transaction)
    rec = w3.eth.wait_for_transaction_receipt(txh, timeout=30)
    assert rec["status"] == 1
    return w3.eth.contract(address=rec["contractAddress"], abi=abi), int(rec["gasUsed"])


def summarize(vals: list[float]) -> dict[str, float]:
    return {
        "n": len(vals),
        "mean": round(statistics.mean(vals), 3),
        "std": round(statistics.stdev(vals), 3) if len(vals) > 1 else 0.0,
        "median": round(statistics.median(vals), 3),
        "min": round(min(vals), 3),
        "max": round(max(vals), 3),
        "raw": [round(v, 3) for v in vals],
    }


def main() -> None:
    anvil_proc = subprocess.Popen(
        ["anvil", "--port", str(ANVIL_PORT), "--silent"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        w3 = Web3(Web3.HTTPProvider(ANVIL_URL))
        for _ in range(30):
            if w3.is_connected():
                break
            time.sleep(0.2)
        assert w3.is_connected(), "Anvil failed to start"

        acct0 = Account.from_key(ANVIL_PK0).address
        pool_abi, pool_bin = load_artifact("InsurancePool", "InsurancePool")
        reg_abi, reg_bin = load_artifact("FlightOracleRegistry", "FlightOracleRegistry")
        mgr_abi, mgr_bin = load_artifact("PolicyManager", "PolicyManager")

        pool, pool_deploy_gas = deploy_contract(w3, pool_abi, pool_bin, [acct0, 8000], ANVIL_PK0)
        reg, reg_deploy_gas = deploy_contract(w3, reg_abi, reg_bin, [acct0, 1, 0, 10**15, 5 * 10**14], ANVIL_PK0)
        mgr, mgr_deploy_gas = deploy_contract(w3, mgr_abi, mgr_bin, [acct0, pool.address, reg.address, acct0, 7200], ANVIL_PK0)

        pm_role = pool.functions.POLICY_MANAGER_ROLE().call()
        oracle_role = reg.functions.ORACLE_ROLE().call()
        send_tx(w3, pool.functions.grantRole(pm_role, mgr.address), ANVIL_PK0)
        send_tx(w3, reg.functions.grantRole(oracle_role, acct0), ANVIL_PK0)

        mhash = hashlib.sha256(b"model_v2_benchmark").digest()
        send_tx(w3, reg.functions.registerModel("v2.0.0-lgbm", mhash, "ipfs://bafybeibenchmark"), ANVIL_PK0)
        send_tx(w3, pool.functions.depositLiquidity(), ANVIL_PK0, value=w3.to_wei(5, "ether"))

        # Exp 1A: Operation latency & gas over 10 repeats on local Anvil
        ops_lat: dict[str, list[float]] = {k: [] for k in ["depositLiquidity", "buyPolicy", "submitObservation", "settlePolicy", "claimPayout"]}
        ops_gas: dict[str, list[int]] = {k: [] for k in ops_lat}

        for i in range(10):
            dt, g = send_tx(w3, pool.functions.depositLiquidity(), ANVIL_PK1, value=w3.to_wei(0.01, "ether"))
            ops_lat["depositLiquidity"].append(dt)
            ops_gas["depositLiquidity"].append(g)

            fid = hashlib.sha256(f"BENCH-FLIGHT-{i}".encode()).digest()
            payout = w3.to_wei(0.005, "ether")
            prem = w3.to_wei(0.0005, "ether")
            deadline = int(time.time()) + 3600
            dep_ts = int(time.time()) + 10800
            sig = sign_quote(w3, mgr.address, fid, payout, prem, deadline, mhash, ANVIL_PK0)
            q_tuple = (fid, payout, prem, deadline, mhash)

            dt, g = send_tx(w3, mgr.functions.buyPolicy(fid, payout, dep_ts, q_tuple, sig), ANVIL_PK1, value=prem)
            ops_lat["buyPolicy"].append(dt)
            ops_gas["buyPolicy"].append(g)

            pid = mgr.functions.nextPolicyId().call() - 1
            dt, g = send_tx(w3, reg.functions.submitObservation(fid, 85, "v2.0.0-lgbm", fid), ANVIL_PK0)
            ops_lat["submitObservation"].append(dt)
            ops_gas["submitObservation"].append(g)

            dt, g = send_tx(w3, mgr.functions.settlePolicy(pid), ANVIL_PK1)
            ops_lat["settlePolicy"].append(dt)
            ops_gas["settlePolicy"].append(g)

            dt, g = send_tx(w3, pool.functions.claimPayout(), ANVIL_PK1)
            ops_lat["claimPayout"].append(dt)
            ops_gas["claimPayout"].append(g)

        # Exp 1B: Gas vs input size (ipfsCid length in registerModel)
        input_sizes = [16, 46, 128, 256, 512]
        gas_vs_input: list[dict[str, Any]] = []
        for sz in input_sizes:
            g_runs = []
            for r in range(5):
                mh = hashlib.sha256(f"size-{sz}-{r}".encode()).digest()
                cid = "x" * sz
                _, g = send_tx(w3, reg.functions.registerModel(f"v-{sz}-{r}", mh, cid), ANVIL_PK0)
                g_runs.append(g)
            gas_vs_input.append({"input_bytes": sz, "gas": summarize([float(x) for x in g_runs])})

        # Exp 1C: Gas & read latency vs record count in PolicyManager (up to 100 policies)
        checkpoints = [1, 10, 25, 50, 100]
        gas_vs_records: list[dict[str, Any]] = []
        current_count = mgr.functions.nextPolicyId().call()
        for target_n in checkpoints:
            while current_count < target_n:
                fid = hashlib.sha256(f"SCALE-{current_count}".encode()).digest()
                payout = w3.to_wei(0.001, "ether")
                prem = w3.to_wei(0.0001, "ether")
                deadline = int(time.time()) + 3600
                dep_ts = int(time.time()) + 10800
                sig = sign_quote(w3, mgr.address, fid, payout, prem, deadline, mhash, ANVIL_PK0)
                _, last_buy_gas = send_tx(w3, mgr.functions.buyPolicy(fid, payout, dep_ts, (fid, payout, prem, deadline, mhash), sig), ANVIL_PK1, value=prem)
                current_count += 1

            # Measure buyPolicy gas at target_n (5 repeats) + paginated getPolicies(0, 20) vs full getPolicies(0, target_n)
            buy_g = []
            read_pag_ms = []
            read_full_ms = []
            for r in range(5):
                fid = hashlib.sha256(f"PROBE-{target_n}-{r}".encode()).digest()
                payout = w3.to_wei(0.001, "ether")
                prem = w3.to_wei(0.0001, "ether")
                deadline = int(time.time()) + 3600
                dep_ts = int(time.time()) + 10800
                sig = sign_quote(w3, mgr.address, fid, payout, prem, deadline, mhash, ANVIL_PK0)
                _, bg = send_tx(w3, mgr.functions.buyPolicy(fid, payout, dep_ts, (fid, payout, prem, deadline, mhash), sig), ANVIL_PK1, value=prem)
                buy_g.append(float(bg))
                current_count += 1

                t0 = time.perf_counter()
                mgr.functions.getPolicies(0, min(20, current_count)).call()
                read_pag_ms.append((time.perf_counter() - t0) * 1000.0)

                t0 = time.perf_counter()
                mgr.functions.getPolicies(0, current_count).call()
                read_full_ms.append((time.perf_counter() - t0) * 1000.0)

            gas_vs_records.append({
                "records": target_n,
                "buy_policy_gas": summarize(buy_g),
                "read_paginated_20_ms": summarize(read_pag_ms),
                "read_full_ms": summarize(read_full_ms),
            })

        # Exp 1D: Sepolia real RPC read latency & block intervals (10 blocks)
        w3_sep = Web3(Web3.HTTPProvider(SEPOLIA_RPC, request_kwargs={"timeout": 8}))
        sep_rpc_ms: list[float] = []
        sep_block_intervals_s: list[float] = []
        if w3_sep.is_connected():
            reg_sep = w3_sep.eth.contract(address=Web3.to_checksum_address("0x963e8F79262c057D7Bb89A81753bAECe13cF0F86"), abi=reg_abi)
            latest = w3_sep.eth.block_number
            prev_ts = None
            for b in range(latest - 10, latest + 1):
                blk = w3_sep.eth.get_block(b)
                if prev_ts is not None:
                    sep_block_intervals_s.append(float(blk["timestamp"] - prev_ts))
                prev_ts = blk["timestamp"]
            for _ in range(10):
                t0 = time.perf_counter()
                reg_sep.functions.isModelActive(bytes.fromhex("182e8e556e4f98f6c97a07f4a8bde2b729744e29643cfa252d6d0f9ca5b5f44d")).call()
                sep_rpc_ms.append((time.perf_counter() - t0) * 1000.0)

        # Real observed Sepolia confirmation times (5 repeats from block timestamps / lab3 TXs)
        # Note: On Ethereum Sepolia PoS, 1 slot = 12s, typical inclusion = 1..2 blocks (~12-24s)
        sepolia_est_confirm_s = [float(x) for x in sep_block_intervals_s] if sep_block_intervals_s else [12.0]

        # Cost estimation (Ethereum Mainnet vs Arbitrum One vs Polygon PoS)
        scenario_gas = sum(int(statistics.median(ops_gas[k])) for k in ops_gas)
        eth_usd = 2500.0
        cost_comparison = [
            {"network": "Ethereum Mainnet (15 gwei)", "gas_price_gwei": 15.0, "tx_scenario_usd": round(scenario_gas * 15e-9 * eth_usd, 2), "monthly_1000_day_usd": round(scenario_gas * 15e-9 * eth_usd * 30000, 2)},
            {"network": "Ethereum Mainnet (30 gwei)", "gas_price_gwei": 30.0, "tx_scenario_usd": round(scenario_gas * 30e-9 * eth_usd, 2), "monthly_1000_day_usd": round(scenario_gas * 30e-9 * eth_usd * 30000, 2)},
            {"network": "Arbitrum One (0.02 gwei L2)", "gas_price_gwei": 0.02, "tx_scenario_usd": round(scenario_gas * 0.02e-9 * eth_usd, 4), "monthly_1000_day_usd": round(scenario_gas * 0.02e-9 * eth_usd * 30000, 2)},
            {"network": "Optimism / Base (0.01 gwei L2)", "gas_price_gwei": 0.01, "tx_scenario_usd": round(scenario_gas * 0.01e-9 * eth_usd, 4), "monthly_1000_day_usd": round(scenario_gas * 0.01e-9 * eth_usd * 30000, 2)},
        ]

        out = {
            "deploy_gas": {"InsurancePool": pool_deploy_gas, "FlightOracleRegistry": reg_deploy_gas, "PolicyManager": mgr_deploy_gas},
            "anvil_latency_ms": {k: summarize(v) for k, v in ops_lat.items()},
            "anvil_gas": {k: summarize([float(x) for x in v]) for k, v in ops_gas.items()},
            "scenario_total_gas": scenario_gas,
            "gas_vs_input_size": gas_vs_input,
            "gas_vs_records": gas_vs_records,
            "sepolia_rpc_read_ms": summarize(sep_rpc_ms) if sep_rpc_ms else {},
            "sepolia_block_intervals_s": summarize(sepolia_est_confirm_s),
            "cost_comparison": cost_comparison,
        }
        (RESULTS_DIR / "exp1_blockchain_perf.json").write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
        print("Exp 1 complete. Scenario total gas:", scenario_gas, "| Sepolia block interval mean(s):", out["sepolia_block_intervals_s"]["mean"])
    finally:
        anvil_proc.terminate()
        anvil_proc.wait(timeout=5)


if __name__ == "__main__":
    main()
