"""Oracle service: EIP-712 quote signing, ML inference + explanations, idempotent relayer with retries."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import joblib
import pandas as pd
from eth_account import Account
from eth_account.messages import encode_typed_data
from web3 import Web3

BASE_DIR = Path(__file__).resolve().parent.parent
ART_DIR = BASE_DIR / "ml" / "artifacts"
DATA_DIR = BASE_DIR / "backend" / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)

DEFAULT_SIGNER_KEY = "0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80"
DEFAULT_RPC_URL = os.getenv("SEPOLIA_RPC_URL", "https://ethereum-sepolia-rpc.publicnode.com")
DEFAULT_POOL_ADDR = os.getenv("INSURANCE_POOL_ADDRESS", "0x74684591eCd604b39386123FB9e47748A4298122")
DEFAULT_REGISTRY_ADDR = os.getenv("ORACLE_REGISTRY_ADDRESS", "0x963e8F79262c057D7Bb89A81753bAECe13cF0F86")
DEFAULT_MANAGER_ADDR = os.getenv("POLICY_MANAGER_ADDRESS", "0x669f802931c2800B29026112a8D3AA4844039450")

logger = logging.getLogger("oracle_service")
if not logger.handlers:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

REGISTRY_ABI = [
    {
        "inputs": [{"name": "modelHash", "type": "bytes32"}],
        "name": "isModelActive",
        "outputs": [{"name": "", "type": "bool"}],
        "stateMutability": "view",
        "type": "function",
    },
    {
        "inputs": [
            {"name": "flightId", "type": "bytes32"},
            {"name": "delayMin", "type": "uint16"},
            {"name": "modelVersion", "type": "string"},
            {"name": "inputHash", "type": "bytes32"},
        ],
        "name": "submitObservation",
        "outputs": [],
        "stateMutability": "nonpayable",
        "type": "function",
    },
    {
        "anonymous": False,
        "inputs": [
            {"indexed": True, "name": "modelHash", "type": "bytes32"},
            {"indexed": False, "name": "version", "type": "string"},
            {"indexed": False, "name": "ipfsCid", "type": "string"},
        ],
        "name": "ModelRegistered",
        "type": "event",
    },
    {
        "anonymous": False,
        "inputs": [
            {"indexed": True, "name": "flightId", "type": "bytes32"},
            {"indexed": True, "name": "oracle", "type": "address"},
            {"indexed": False, "name": "delayMin", "type": "uint16"},
            {"indexed": False, "name": "modelVersion", "type": "string"},
            {"indexed": False, "name": "inputHash", "type": "bytes32"},
        ],
        "name": "ObservationSubmitted",
        "type": "event",
    },
]


class ModelPredictor:
    """Loads calibrated ML pipeline and provides probability + local factor explanations."""

    def __init__(self) -> None:
        self.model_path = ART_DIR / "model_v2.joblib"
        self.metrics_path = ART_DIR / "metrics.json"
        self._model = None
        self._metrics: dict[str, Any] = {}

    def load(self) -> None:
        if self._model is None and self.model_path.exists():
            self._model = joblib.load(self.model_path)
        if not self._metrics and self.metrics_path.exists():
            self._metrics = json.loads(self.metrics_path.read_text(encoding="utf-8"))

    @property
    def model_sha256(self) -> str:
        if self.model_path.exists():
            return "0x" + hashlib.sha256(self.model_path.read_bytes()).hexdigest()
        return "0x" + "0" * 64

    @property
    def model_version(self) -> str:
        self.load()
        return self._metrics.get("model_version", "v2.0.0-lgbm")

    def predict_and_explain(self, features: dict[str, Any]) -> tuple[float, list[dict[str, Any]]]:
        self.load()
        if self._model is None:
            # Fallback if called before training
            base_p = 0.09 + (0.04 if features.get("sched_dep_hour", 12) >= 17 else 0.0)
            return min(0.85, base_p), [{"feature": "fallback_rule", "impact": "+0.04", "value": features.get("sched_dep_hour")}]

        row = pd.DataFrame([features])
        p_cal = float(self._model.predict_proba(row)[0, 1])

        # Local sensitivity / perturbation explanation against neutral baseline
        baseline = {
            "origin": "LGA",
            "carrier": "DL",
            "month": 5,
            "day_of_week": 2,
            "sched_dep_hour": 9,
            "distance": 750.0,
            "temp": 60.0,
            "wind_speed": 8.0,
            "precip": 0.0,
            "visib": 10.0,
            "pressure": 1015.0,
            "hourly_congestion": 25.0,
        }
        factors = []
        for k in ("sched_dep_hour", "precip", "wind_speed", "visib", "month", "origin", "carrier", "hourly_congestion"):
            probe = dict(features)
            probe[k] = baseline[k]
            p_without = float(self._model.predict_proba(pd.DataFrame([probe]))[0, 1])
            diff = p_cal - p_without
            factors.append({
                "feature": k,
                "value": features[k],
                "delta_prob": round(diff, 4),
                "impact": f"{diff:+.2%}",
            })
        factors.sort(key=lambda x: abs(x["delta_prob"]), reverse=True)
        return p_cal, factors[:5]


def sign_eip712_quote(
    chain_id: int,
    verifying_contract: str,
    flight_id: str,
    payout_wei: int,
    premium_wei: int,
    deadline: int,
    model_hash: str,
    private_key: str | None = None,
) -> dict[str, Any]:
    key = private_key or os.getenv("ORACLE_PRIVATE_KEY", DEFAULT_SIGNER_KEY)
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
            "chainId": chain_id,
            "verifyingContract": Web3.to_checksum_address(verifying_contract),
        },
        "message": {
            "flightId": flight_id,
            "payout": payout_wei,
            "premium": premium_wei,
            "deadline": deadline,
            "modelHash": model_hash,
        },
    }
    signed = Account.sign_message(encode_typed_data(full_message=typed), private_key=key)
    return {
        "quote": typed["message"],
        "signature": "0x" + signed.signature.hex(),
        "signer": Account.from_key(key).address,
    }


class OracleRelayer:
    """Idempotent oracle relayer with SQLite persistence, retry logic, and audit log."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = db_path or (DATA_DIR / "oracle_state.db")
        self._init_db()

    def _init_db(self) -> None:
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS processed_observations (
                    flight_id TEXT PRIMARY KEY,
                    delay_min INTEGER NOT NULL,
                    model_version TEXT NOT NULL,
                    input_hash TEXT NOT NULL,
                    tx_hash TEXT,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS operation_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_type TEXT NOT NULL,
                    details TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )

    def log_event(self, event_type: str, details: dict[str, Any]) -> None:
        ts = datetime.now(timezone.utc).isoformat()
        logger.info("%s: %s", event_type, json.dumps(details, ensure_ascii=False))
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "INSERT INTO operation_logs(event_type, details, created_at) VALUES (?, ?, ?)",
                (event_type, json.dumps(details, ensure_ascii=False), ts),
            )

    def get_logs(self, limit: int = 30) -> list[dict[str, Any]]:
        with sqlite3.connect(self.db_path) as conn:
            rows = conn.execute(
                "SELECT id, event_type, details, created_at FROM operation_logs ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [
            {"id": r[0], "event_type": r[1], "details": json.loads(r[2]), "created_at": r[3]}
            for r in rows
        ]

    def process_flight_observation(
        self,
        flight_id: str,
        delay_min: int,
        model_version: str,
        input_hash: str,
        submit_fn=None,
        max_retries: int = 3,
    ) -> dict[str, Any]:
        """Idempotently submits observation with exponential-backoff retries."""
        with sqlite3.connect(self.db_path) as conn:
            existing = conn.execute(
                "SELECT flight_id, delay_min, model_version, input_hash, tx_hash, status, created_at "
                "FROM processed_observations WHERE flight_id = ?",
                (flight_id,),
            ).fetchone()
        if existing:
            self.log_event("ORACLE_DUPLICATE_SKIPPED", {"flight_id": flight_id})
            return {
                "flight_id": existing[0],
                "delay_min": existing[1],
                "model_version": existing[2],
                "input_hash": existing[3],
                "tx_hash": existing[4],
                "status": "already_processed",
                "created_at": existing[6],
            }

        last_err = None
        tx_hash = None
        for attempt in range(1, max_retries + 1):
            try:
                if submit_fn is not None:
                    tx_hash = submit_fn(flight_id, delay_min, model_version, input_hash)
                else:
                    # Simulated relay hash when running without live broadcast key
                    tx_hash = "0x" + hashlib.sha256(f"{flight_id}:{delay_min}:{attempt}".encode()).hexdigest()
                break
            except Exception as exc:  # noqa: BLE001
                last_err = str(exc)
                self.log_event("ORACLE_RETRY", {"flight_id": flight_id, "attempt": attempt, "error": last_err})
                if attempt < max_retries:
                    time.sleep(0.05 * attempt)
        else:
            self.log_event("ORACLE_FAILED", {"flight_id": flight_id, "error": last_err})
            raise RuntimeError(f"Oracle submission failed after {max_retries} attempts: {last_err}")

        ts = datetime.now(timezone.utc).isoformat()
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "INSERT INTO processed_observations VALUES (?, ?, ?, ?, ?, ?, ?)",
                (flight_id, delay_min, model_version, input_hash, tx_hash, "submitted", ts),
            )
        self.log_event("ORACLE_SUBMITTED", {"flight_id": flight_id, "delay_min": delay_min, "tx_hash": tx_hash})
        return {
            "flight_id": flight_id,
            "delay_min": delay_min,
            "model_version": model_version,
            "input_hash": input_hash,
            "tx_hash": tx_hash,
            "status": "submitted",
            "created_at": ts,
        }
