"""FastAPI backend for ML quotes, EIP-712 signing, oracle monitoring, blockchain audit, and file integrity."""
from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from web3 import Web3

from backend.oracle_service import (
    ART_DIR,
    DEFAULT_MANAGER_ADDR,
    DEFAULT_POOL_ADDR,
    DEFAULT_REGISTRY_ADDR,
    DEFAULT_RPC_URL,
    ModelPredictor,
    OracleRelayer,
    REGISTRY_ABI,
    sign_eip712_quote,
)

app = FastAPI(
    title="Parametric Flight Insurance API (Lab 3)",
    description="ML Risk Pricing, EIP-712 Quote Signer, Oracle Relayer & Blockchain Audit API",
    version="3.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

predictor = ModelPredictor()
relayer = OracleRelayer()


class QuoteRequest(BaseModel):
    flight_code: str = Field(..., min_length=2, max_length=24, examples=["UA101"])
    origin: str = Field(..., pattern="^(JFK|LGA|EWR)$")
    carrier: str = Field(..., min_length=2, max_length=3, examples=["UA"])
    month: int = Field(..., ge=1, le=12)
    day_of_week: int = Field(..., ge=0, le=6)
    sched_dep_hour: int = Field(..., ge=0, le=23)
    distance: float = Field(..., gt=50.0, le=6000.0)
    temp: float = Field(default=55.0, ge=-40.0, le=130.0)
    wind_speed: float = Field(default=10.0, ge=0.0, le=100.0)
    precip: float = Field(default=0.0, ge=0.0, le=10.0)
    visib: float = Field(default=10.0, ge=0.0, le=20.0)
    pressure: float = Field(default=1015.0, ge=900.0, le=1060.0)
    hourly_congestion: float = Field(default=30.0, ge=1.0, le=150.0)
    payout_eth: float = Field(default=0.001, gt=0.0, le=10.0)
    chain_id: int = Field(default=11155111)
    verifying_contract: str = Field(default=DEFAULT_MANAGER_ADDR)


class ObserveRequest(BaseModel):
    flight_id: str = Field(..., pattern="^0x[0-9a-fA-F]{64}$")
    delay_min: int = Field(..., ge=0, le=3000)
    input_hash: str = Field(..., pattern="^0x[0-9a-fA-F]{64}$")


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "model_version": predictor.model_version,
        "model_sha256": predictor.model_sha256,
        "contracts": {
            "pool": DEFAULT_POOL_ADDR,
            "oracle_registry": DEFAULT_REGISTRY_ADDR,
            "policy_manager": DEFAULT_MANAGER_ADDR,
        },
    }


@app.post("/api/quote")
def create_quote(req: QuoteRequest) -> dict[str, Any]:
    features = {
        "origin": req.origin,
        "carrier": req.carrier.upper(),
        "month": req.month,
        "day_of_week": req.day_of_week,
        "sched_dep_hour": req.sched_dep_hour,
        "distance": req.distance,
        "temp": req.temp,
        "wind_speed": req.wind_speed,
        "precip": req.precip,
        "visib": req.visib,
        "pressure": req.pressure,
        "hourly_congestion": req.hourly_congestion,
    }
    p_cal, factors = predictor.predict_and_explain(features)

    # Actuarial formula: P = max(P_min, p_cal * L * (1 + 0.15))
    payout_wei = int(req.payout_eth * 10**18)
    min_prem_wei = int(payout_wei * 0.03)
    premium_wei = max(min_prem_wei, int(payout_wei * p_cal * 1.15))

    flight_id = "0x" + hashlib.sha256(f"{req.flight_code}-{req.origin}-{req.month}-{req.sched_dep_hour}".encode()).hexdigest()
    input_hash = "0x" + hashlib.sha256(json.dumps(features, sort_keys=True).encode()).hexdigest()
    deadline = int(time.time()) + 600
    model_hash = predictor.model_sha256

    signed = sign_eip712_quote(
        chain_id=req.chain_id,
        verifying_contract=req.verifying_contract,
        flight_id=flight_id,
        payout_wei=payout_wei,
        premium_wei=premium_wei,
        deadline=deadline,
        model_hash=model_hash,
    )

    relayer.log_event(
        "ML_QUOTE_ISSUED",
        {
            "flight_code": req.flight_code,
            "flight_id": flight_id,
            "probability": round(p_cal, 4),
            "premium_wei": str(premium_wei),
            "model_version": predictor.model_version,
        },
    )

    return {
        "flight_code": req.flight_code,
        "flight_id": flight_id,
        "input_hash": input_hash,
        "probability": round(p_cal, 4),
        "confidence_label": "Високий ризик" if p_cal >= 0.15 else ("Помірний ризик" if p_cal >= 0.08 else "Низький ризик"),
        "premium_eth": round(premium_wei / 10**18, 6),
        "model_version": predictor.model_version,
        "model_hash": model_hash,
        "top_factors": factors,
        **signed,
    }


@app.post("/api/oracle/observe")
def oracle_observe(req: ObserveRequest) -> dict[str, Any]:
    res = relayer.process_flight_observation(
        flight_id=req.flight_id,
        delay_min=req.delay_min,
        model_version=predictor.model_version,
        input_hash=req.input_hash,
    )
    return res


@app.get("/api/oracle/status")
def oracle_status() -> dict[str, Any]:
    return {
        "status": "running",
        "model_version": predictor.model_version,
        "model_sha256": predictor.model_sha256,
        "logs": relayer.get_logs(25),
    }


@app.get("/api/metrics")
def get_metrics() -> dict[str, Any]:
    metrics_path = ART_DIR / "metrics.json"
    if not metrics_path.exists():
        raise HTTPException(status_code=404, detail="metrics.json not found; run python ml/train.py")
    return json.loads(metrics_path.read_text(encoding="utf-8"))


@app.get("/api/audit/decisions")
def audit_decisions() -> dict[str, Any]:
    """Reads ModelRegistered & ObservationSubmitted events directly from Sepolia FlightOracleRegistry."""
    events_out: list[dict[str, Any]] = []
    source = "sepolia_rpc"
    try:
        w3 = Web3(Web3.HTTPProvider(DEFAULT_RPC_URL, request_kwargs={"timeout": 6}))
        if w3.is_connected():
            reg = w3.eth.contract(address=Web3.to_checksum_address(DEFAULT_REGISTRY_ADDR), abi=REGISTRY_ABI)
            latest = w3.eth.block_number
            from_blk = max(0, latest - 5_000)
            obs_logs = reg.events.ObservationSubmitted().get_logs(from_block=from_blk, to_block=latest)
            mod_logs = reg.events.ModelRegistered().get_logs(from_block=from_blk, to_block=latest)
            for ev in mod_logs:
                events_out.append({
                    "type": "ModelRegistered",
                    "block": ev["blockNumber"],
                    "tx_hash": ev["transactionHash"].hex(),
                    "model_hash": "0x" + ev["args"]["modelHash"].hex(),
                    "version": ev["args"]["version"],
                    "ipfs_cid": ev["args"]["ipfsCid"],
                })
            for ev in obs_logs:
                events_out.append({
                    "type": "ObservationSubmitted",
                    "block": ev["blockNumber"],
                    "tx_hash": ev["transactionHash"].hex(),
                    "flight_id": "0x" + ev["args"]["flightId"].hex(),
                    "oracle": ev["args"]["oracle"],
                    "delay_min": int(ev["args"]["delayMin"]),
                    "model_version": ev["args"]["modelVersion"],
                    "input_hash": "0x" + ev["args"]["inputHash"].hex(),
                })
    except Exception as exc:  # noqa: BLE001
        source = f"offline_fallback ({exc})"

    return {
        "source": source,
        "registry_address": DEFAULT_REGISTRY_ADDR,
        "onchain_events": events_out,
        "relayer_logs": relayer.get_logs(15),
    }


@app.post("/api/verify-integrity")
async def verify_integrity(
    file: UploadFile = File(...),
    expected_hash: str | None = None,
) -> dict[str, Any]:
    """Computes SHA-256 of uploaded off-chain artifact and checks against on-chain / registered hash."""
    raw = await file.read()
    if len(raw) == 0:
        raise HTTPException(status_code=400, detail="Empty file")
    computed = "0x" + hashlib.sha256(raw).hexdigest()
    target = (expected_hash or predictor.model_sha256).lower()

    onchain_active = None
    try:
        w3 = Web3(Web3.HTTPProvider(DEFAULT_RPC_URL, request_kwargs={"timeout": 4}))
        if w3.is_connected():
            reg = w3.eth.contract(address=Web3.to_checksum_address(DEFAULT_REGISTRY_ADDR), abi=REGISTRY_ABI)
            onchain_active = bool(reg.functions.isModelActive(bytes.fromhex(computed[2:])).call())
    except Exception:  # noqa: BLE001
        onchain_active = None

    matched = (computed.lower() == target) or (onchain_active is True)
    return {
        "filename": file.filename,
        "size_bytes": len(raw),
        "computed_sha256": computed,
        "expected_sha256": target,
        "onchain_model_active": onchain_active,
        "integrity_valid": matched,
    }
