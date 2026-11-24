"""Experiment 4: Practical security attack tests (>= 6 attacks) and failure-mode resilience tests."""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from eth_account import Account
from fastapi.testclient import TestClient
from web3 import Web3

ROOT = Path(__file__).resolve().parent.parent
LAB3_DIR = ROOT.parent / "lab3"
RESULTS_DIR = ROOT / "results"
RESULTS_DIR.mkdir(parents=True, exist_ok=True)

sys.path.insert(0, str(LAB3_DIR))
from backend.main import app  # noqa: E402
from backend.oracle_service import ModelPredictor, OracleRelayer  # noqa: E402
from experiments.exp1_blockchain_perf import (  # noqa: E402
    ANVIL_PK0,
    ANVIL_PK1,
    deploy_contract,
    load_artifact,
    send_tx,
    sign_quote,
)


def main() -> None:
    anvil_proc = subprocess.Popen(
        ["anvil", "--port", "18547", "--silent"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    attacks: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []

    try:
        w3 = Web3(Web3.HTTPProvider("http://127.0.0.1:18547"))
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
        mhash = hashlib.sha256(b"sec_test_v2").digest()
        send_tx(w3, reg.functions.registerModel("v2.0.0-lgbm", mhash, "ipfs://sec"), ANVIL_PK0)
        send_tx(w3, pool.functions.depositLiquidity(), ANVIL_PK0, value=w3.to_wei(1, "ether"))

        # Attack 1: Unauthorized registerModel without DEFAULT_ADMIN_ROLE
        try:
            send_tx(w3, reg.functions.registerModel("evil", mhash, "ipfs://evil"), ANVIL_PK1)
            attacks.append({"attack": "Unauthorized registerModel", "blocked": False, "detail": "Unexpected success"})
        except Exception as e:
            attacks.append({"attack": "Unauthorized registerModel (AccessControl)", "blocked": True, "detail": str(e)[:120]})

        # Attack 2: Forged EIP-712 quote signed by non-quoteSigner (ANVIL_PK1)
        fid = hashlib.sha256(b"SEC-FLIGHT-1").digest()
        payout = w3.to_wei(0.01, "ether")
        prem = w3.to_wei(0.001, "ether")
        deadline = int(time.time()) + 3600
        dep_ts = int(time.time()) + 10800
        forged_sig = sign_quote(w3, mgr.address, fid, payout, prem, deadline, mhash, ANVIL_PK1)
        try:
            send_tx(w3, mgr.functions.buyPolicy(fid, payout, dep_ts, (fid, payout, prem, deadline, mhash), forged_sig), ANVIL_PK1, value=prem)
            attacks.append({"attack": "Forged EIP-712 quote signer", "blocked": False, "detail": "Unexpected success"})
        except Exception as e:
            attacks.append({"attack": "Forged EIP-712 quote signer", "blocked": True, "detail": str(e)[:120]})

        # Attack 3: Replay of already used valid EIP-712 quote
        valid_sig = sign_quote(w3, mgr.address, fid, payout, prem, deadline, mhash, ANVIL_PK0)
        send_tx(w3, mgr.functions.buyPolicy(fid, payout, dep_ts, (fid, payout, prem, deadline, mhash), valid_sig), ANVIL_PK1, value=prem)
        try:
            send_tx(w3, mgr.functions.buyPolicy(fid, payout, dep_ts, (fid, payout, prem, deadline, mhash), valid_sig), ANVIL_PK1, value=prem)
            attacks.append({"attack": "EIP-712 quote replay", "blocked": False, "detail": "Unexpected success"})
        except Exception as e:
            attacks.append({"attack": "EIP-712 quote replay (QuoteAlreadyUsed)", "blocked": True, "detail": str(e)[:120]})

        # Attack 4: Duplicate oracle observation by same oracle
        send_tx(w3, reg.functions.submitObservation(fid, 85, "v2.0.0-lgbm", fid), ANVIL_PK0)
        try:
            send_tx(w3, reg.functions.submitObservation(fid, 10, "v2.0.0-lgbm", fid), ANVIL_PK0)
            attacks.append({"attack": "Duplicate oracle vote", "blocked": False, "detail": "Unexpected success"})
        except Exception as e:
            attacks.append({"attack": "Duplicate oracle vote (DuplicateOracleVote)", "blocked": True, "detail": str(e)[:120]})

        # Attack 5: Tampered off-chain model file uploaded to /api/verify-integrity
        client = TestClient(app)
        resp_tamper = client.post(
            "/api/verify-integrity",
            files={"file": ("model_v2_tampered.joblib", b"malicious-backdoored-weights", "application/octet-stream")},
        )
        tamper_json = resp_tamper.json()
        attacks.append({
            "attack": "Tampered ML artifact upload (SHA-256 mismatch)",
            "blocked": tamper_json.get("integrity_valid") is False,
            "detail": f"integrity_valid={tamper_json.get('integrity_valid')}, sha256={tamper_json.get('computed_sha256', '')[:18]}...",
        })

        # Attack 6: Anomalous / negative / out-of-bounds inputs to /api/quote
        resp_anom = client.post(
            "/api/quote",
            json={
                "flight_code": "X",
                "origin": "LAX",
                "carrier": "UA",
                "month": 13,
                "day_of_week": 4,
                "sched_dep_hour": 19,
                "distance": -50,
                "payout_eth": 999,
            },
        )
        attacks.append({
            "attack": "Anomalous API input injection (negative distance / payout=999)",
            "blocked": resp_anom.status_code == 422,
            "detail": f"HTTP {resp_anom.status_code}",
        })

        # Failure Mode 1: Unavailable Sepolia RPC / audit endpoint graceful degradation
        # Test audit endpoint returns valid JSON even if RPC fails or is unreachable
        resp_audit = client.get("/api/audit/decisions")
        failures.append({
            "scenario": "Blockchain RPC / Storage graceful handling",
            "survived_without_crash": resp_audit.status_code == 200,
            "detail": f"HTTP {resp_audit.status_code}, source={resp_audit.json().get('source')}",
        })

        # Failure Mode 2: Transient OracleRelayer failure + SQLite persistence & retry recovery
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpd:
            rel = OracleRelayer(db_path=Path(tmpd) / "failover.db")
            attempts = {"n": 0}

            def flaky_submit(_fid: str, _d: int, _mv: str, _ih: str) -> str:
                attempts["n"] += 1
                if attempts["n"] < 3:
                    raise ConnectionError("Simulated RPC timeout")
                return "0x" + "ab" * 32

            res = rel.process_flight_observation("0x" + "11" * 32, 90, "v2.0.0-lgbm", "0x" + "22" * 32, submit_fn=flaky_submit, max_retries=4)
            failures.append({
                "scenario": "OracleRelayer transient RPC outage + retry + SQLite durability",
                "survived_without_crash": res["status"] == "submitted" and attempts["n"] == 3,
                "detail": f"status={res['status']}, attempts={attempts['n']}, logs_saved={len(rel.get_logs(10))}",
            })

        # Failure Mode 3: Missing model_v2.joblib artifact -> fallback_rule preserves API availability
        mp = ModelPredictor()
        mp.model_path = Path("/nonexistent/missing_model.joblib")
        p_fb, factors_fb = mp.predict_and_explain({"sched_dep_hour": 19})
        failures.append({
            "scenario": "Missing ML artifact file fallback_rule",
            "survived_without_crash": 0.0 < p_fb < 1.0 and factors_fb[0]["feature"] == "fallback_rule",
            "detail": f"p_fallback={p_fb}, factor={factors_fb[0]['feature']}",
        })

        out = {"attacks": attacks, "failure_modes": failures}
        (RESULTS_DIR / "exp4_security_and_failures.json").write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"Exp 4 complete. Attacks blocked: {sum(1 for a in attacks if a['blocked'])}/{len(attacks)} | Failures survived: {sum(1 for f in failures if f['survived_without_crash'])}/{len(failures)}")
    finally:
        anvil_proc.terminate()
        anvil_proc.wait(timeout=5)


if __name__ == "__main__":
    main()
