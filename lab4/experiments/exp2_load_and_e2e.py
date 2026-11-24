"""Experiment 2: Load testing (10, 50, 100, 150 concurrent users), E2E component breakdown, and Centralized baseline."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from eth_account import Account
from web3 import Web3

ROOT = Path(__file__).resolve().parent.parent
LAB3_DIR = ROOT.parent / "lab3"
RESULTS_DIR = ROOT / "results"
RESULTS_DIR.mkdir(parents=True, exist_ok=True)

sys.path.insert(0, str(LAB3_DIR))
from backend.oracle_service import ModelPredictor, sign_eip712_quote  # noqa: E402
from experiments.exp1_blockchain_perf import (  # noqa: E402
    ANVIL_PK0,
    ANVIL_PK1,
    deploy_contract,
    load_artifact,
    send_tx,
    sign_quote,
    summarize,
)

SAMPLE_FEATURES = {
    "origin": "EWR",
    "carrier": "UA",
    "month": 12,
    "day_of_week": 4,
    "sched_dep_hour": 19,
    "distance": 719.0,
    "temp": 28.0,
    "wind_speed": 18.0,
    "precip": 0.05,
    "visib": 4.0,
    "pressure": 1006.0,
    "hourly_congestion": 42.0,
}

QUOTE_PAYLOAD = {
    "flight_code": "UA123",
    "origin": "EWR",
    "carrier": "UA",
    "month": 12,
    "day_of_week": 4,
    "sched_dep_hour": 19,
    "distance": 719,
    "temp": 28.0,
    "wind_speed": 18.0,
    "precip": 0.05,
    "visib": 4.0,
    "pressure": 1006.0,
    "hourly_congestion": 42,
    "payout_eth": 0.01,
}


def percentile(vals: list[float], p: float) -> float:
    s = sorted(vals)
    if not s:
        return 0.0
    k = (len(s) - 1) * p
    f = int(k)
    c = min(f + 1, len(s) - 1)
    return round(s[f] + (s[c] - s[f]) * (k - f), 3)


def post_quote_http(url: str) -> float:
    t0 = time.perf_counter()
    req = urllib.request.Request(
        url,
        data=json.dumps(QUOTE_PAYLOAD).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        assert resp.status == 200
        resp.read()
    return (time.perf_counter() - t0) * 1000.0


def run_centralized_scenario(db_path: Path, predictor: ModelPredictor, idx: int) -> dict[str, float]:
    """Equivalent centralized insurance flow (ML + SQLite ACID transaction, no blockchain)."""
    t0 = time.perf_counter()
    p_cal, _ = predictor.predict_and_explain(SAMPLE_FEATURES)
    t_ml = (time.perf_counter() - t0) * 1000.0

    t1 = time.perf_counter()
    conn = sqlite3.connect(db_path, timeout=10.0)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS cent_policies (id INTEGER PRIMARY KEY AUTOINCREMENT, flight TEXT, holder TEXT, payout REAL, premium REAL, delay INTEGER, state TEXT)"
    )
    prem = max(0.0003, 0.01 * p_cal * 1.15)
    cur = conn.execute(
        "INSERT INTO cent_policies(flight, holder, payout, premium, delay, state) VALUES (?,?,?,?,?,?)",
        (f"UA123-{idx}", "user_1", 0.01, prem, 0, "Active"),
    )
    pid = cur.lastrowid
    conn.commit()
    t_buy = (time.perf_counter() - t1) * 1000.0

    t2 = time.perf_counter()
    conn.execute("UPDATE cent_policies SET delay=? WHERE id=?", (85, pid))
    conn.commit()
    t_obs = (time.perf_counter() - t2) * 1000.0

    t3 = time.perf_counter()
    conn.execute("UPDATE cent_policies SET state=? WHERE id=?", ("PaidOut", pid))
    conn.commit()
    conn.close()
    t_settle = (time.perf_counter() - t3) * 1000.0

    return {
        "ml_ms": t_ml,
        "buy_ms": t_buy,
        "observe_ms": t_obs,
        "settle_claim_ms": t_settle,
        "total_ms": t_ml + t_buy + t_obs + t_settle,
    }


def main() -> None:
    predictor = ModelPredictor()
    predictor.load()

    # 1. Start live FastAPI uvicorn server on port 18000 for real HTTP concurrency load tests
    api_proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "backend.main:app", "--host", "127.0.0.1", "--port", "18000", "--log-level", "warning"],
        cwd=str(LAB3_DIR),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    anvil_proc = subprocess.Popen(
        ["anvil", "--port", "18546", "--silent"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        # Wait for API
        for _ in range(40):
            try:
                if urllib.request.urlopen("http://127.0.0.1:18000/api/health", timeout=2).status == 200:
                    break
            except Exception:
                time.sleep(0.25)

        # Warmup
        post_quote_http("http://127.0.0.1:18000/api/quote")

        # Exp 2A: Load test at 10, 50, 100, 150 concurrent users (5 repeats per concurrency level)
        load_levels = [10, 50, 100, 150]
        load_results: list[dict[str, Any]] = []
        for n_users in load_levels:
            rps_runs, p50_runs, p95_runs, err_runs = [], [], [], []
            for _ in range(5):
                t_start = time.perf_counter()
                lats = []
                errs = 0
                with ThreadPoolExecutor(max_workers=min(n_users, 64)) as ex:
                    futs = [ex.submit(post_quote_http, "http://127.0.0.1:18000/api/quote") for _ in range(n_users)]
                    for f in as_completed(futs):
                        try:
                            lats.append(f.result())
                        except Exception:
                            errs += 1
                total_s = time.perf_counter() - t_start
                rps_runs.append(n_users / total_s)
                p50_runs.append(percentile(lats, 0.50))
                p95_runs.append(percentile(lats, 0.95))
                err_runs.append(float(errs))
            load_results.append({
                "concurrent_users": n_users,
                "throughput_rps": summarize(rps_runs),
                "p50_ms": summarize(p50_runs),
                "p95_ms": summarize(p95_runs),
                "errors": summarize(err_runs),
            })

        # Exp 2B: E2E Component breakdown (5 repeats): Decentralized vs Centralized
        w3 = Web3(Web3.HTTPProvider("http://127.0.0.1:18546"))
        for _ in range(30):
            if w3.is_connected():
                break
            time.sleep(0.2)
        acct0 = Account.from_key(ANVIL_PK0).address
        pool_abi, pool_bin = load_artifact("InsurancePool", "InsurancePool")
        reg_abi, reg_bin = load_artifact("FlightOracleRegistry", "FlightOracleRegistry")
        mgr_abi, mgr_bin = load_artifact("PolicyManager", "PolicyManager")
        pool, _ = deploy_contract(w3, pool_abi, pool_bin, [acct0, 8000], ANVIL_PK0)
        reg, _ = deploy_contract(w3, reg_abi, reg_bin, [acct0, 1, 0, 10**15, 5 * 10**14], ANVIL_PK0)
        mgr, _ = deploy_contract(w3, mgr_abi, mgr_bin, [acct0, pool.address, reg.address, acct0, 7200], ANVIL_PK0)
        send_tx(w3, pool.functions.grantRole(pool.functions.POLICY_MANAGER_ROLE().call(), mgr.address), ANVIL_PK0)
        send_tx(w3, reg.functions.grantRole(reg.functions.ORACLE_ROLE().call(), acct0), ANVIL_PK0)
        mhash = hashlib.sha256(b"e2e_v2").digest()
        send_tx(w3, reg.functions.registerModel("v2.0.0-lgbm", mhash, "ipfs://e2e"), ANVIL_PK0)
        send_tx(w3, pool.functions.depositLiquidity(), ANVIL_PK0, value=w3.to_wei(5, "ether"))

        decent_parts: dict[str, list[float]] = {k: [] for k in ["ml_infer_explain_ms", "eip712_sign_ms", "buyPolicy_ms", "submitObservation_ms", "settlePolicy_ms", "claimPayout_ms", "total_anvil_ms"]}
        cent_parts: dict[str, list[float]] = {k: [] for k in ["ml_ms", "buy_ms", "observe_ms", "settle_claim_ms", "total_ms"]}

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpd:
            cent_db = Path(tmpd) / "centralized.db"
            for i in range(7):
                t0 = time.perf_counter()
                p_cal, _ = predictor.predict_and_explain(SAMPLE_FEATURES)
                t_ml = (time.perf_counter() - t0) * 1000.0

                fid_hex = "0x" + hashlib.sha256(f"E2E-{i}".encode()).hexdigest()
                fid = bytes.fromhex(fid_hex[2:])
                payout = w3.to_wei(0.01, "ether")
                prem = max(int(payout * 0.03), int(payout * p_cal * 1.15))
                deadline = int(time.time()) + 3600
                dep_ts = int(time.time()) + 10800

                t1 = time.perf_counter()
                signed = sign_eip712_quote(w3.eth.chain_id, mgr.address, fid_hex, payout, prem, deadline, "0x" + mhash.hex(), ANVIL_PK0)
                t_sig = (time.perf_counter() - t1) * 1000.0

                sig_bytes = bytes.fromhex(signed["signature"][2:])
                dt_buy, _ = send_tx(w3, mgr.functions.buyPolicy(fid, payout, dep_ts, (fid, payout, prem, deadline, mhash), sig_bytes), ANVIL_PK1, value=prem)
                pid = mgr.functions.nextPolicyId().call() - 1
                dt_obs, _ = send_tx(w3, reg.functions.submitObservation(fid, 85, "v2.0.0-lgbm", fid), ANVIL_PK0)
                dt_set, _ = send_tx(w3, mgr.functions.settlePolicy(pid), ANVIL_PK1)
                dt_clm, _ = send_tx(w3, pool.functions.claimPayout(), ANVIL_PK1)

                decent_parts["ml_infer_explain_ms"].append(t_ml)
                decent_parts["eip712_sign_ms"].append(t_sig)
                decent_parts["buyPolicy_ms"].append(dt_buy)
                decent_parts["submitObservation_ms"].append(dt_obs)
                decent_parts["settlePolicy_ms"].append(dt_set)
                decent_parts["claimPayout_ms"].append(dt_clm)
                decent_parts["total_anvil_ms"].append(t_ml + t_sig + dt_buy + dt_obs + dt_set + dt_clm)

                c_res = run_centralized_scenario(cent_db, predictor, i)
                for k, v in c_res.items():
                    cent_parts[k].append(v)

            # Exp 2C: Centralized load test (10, 50, 100, 150) for direct comparison
            cent_load: list[dict[str, Any]] = []
            for n_users in load_levels:
                t_s = time.perf_counter()
                lats = []
                for u in range(n_users):
                    r = run_centralized_scenario(cent_db, predictor, 1000 + u)
                    lats.append(r["total_ms"])
                total_s = time.perf_counter() - t_s
                cent_load.append({
                    "concurrent_users": n_users,
                    "throughput_ops_s": round(n_users / total_s, 2),
                    "p50_ms": percentile(lats, 0.50),
                    "p95_ms": percentile(lats, 0.95),
                })

        out = {
            "api_load_test": load_results,
            "e2e_decentralized_anvil": {k: summarize(v) for k, v in decent_parts.items()},
            "e2e_centralized_sqlite": {k: summarize(v) for k, v in cent_parts.items()},
            "centralized_load_comparison": cent_load,
        }
        (RESULTS_DIR / "exp2_load_and_e2e.json").write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
        print("Exp 2 complete. Peak API RPS:", max(r["throughput_rps"]["mean"] for r in load_results), "| E2E Anvil mean(ms):", out["e2e_decentralized_anvil"]["total_anvil_ms"]["mean"], "| Centralized mean(ms):", out["e2e_centralized_sqlite"]["total_ms"]["mean"])
    finally:
        api_proc.terminate()
        anvil_proc.terminate()
        api_proc.wait(timeout=5)
        anvil_proc.wait(timeout=5)


if __name__ == "__main__":
    main()
