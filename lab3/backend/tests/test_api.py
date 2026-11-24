"""API, ML quote signer, oracle idempotency, retry, and file integrity tests (12 tests)."""
from pathlib import Path
import tempfile
from fastapi.testclient import TestClient

from backend.main import app
from backend.oracle_service import OracleRelayer, sign_eip712_quote

client = TestClient(app)


def test_health_endpoint():
    r = client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert "policy_manager" in body["contracts"]


def test_openapi_docs_available():
    r = client.get("/openapi.json")
    assert r.status_code == 200
    assert "/api/quote" in r.json()["paths"]


def test_quote_valid_returns_eip712_and_factors():
    payload = {
        "flight_code": "UA101",
        "origin": "JFK",
        "carrier": "UA",
        "month": 12,
        "day_of_week": 4,
        "sched_dep_hour": 19,
        "distance": 2475.0,
        "temp": 34.0,
        "wind_speed": 18.0,
        "precip": 0.1,
        "visib": 6.0,
        "payout_eth": 0.01,
    }
    r = client.post("/api/quote", json=payload)
    assert r.status_code == 200
    data = r.json()
    assert 0.0 <= data["probability"] <= 1.0
    assert data["signature"].startswith("0x")
    assert len(data["top_factors"]) >= 1
    assert data["quote"]["payout"] == 10**16


def test_quote_rejects_anomalous_distance():
    r = client.post(
        "/api/quote",
        json={
            "flight_code": "UA999",
            "origin": "JFK",
            "carrier": "UA",
            "month": 12,
            "day_of_week": 1,
            "sched_dep_hour": 10,
            "distance": 999999.0,
        },
    )
    assert r.status_code == 422


def test_quote_rejects_invalid_origin():
    r = client.post(
        "/api/quote",
        json={
            "flight_code": "UA999",
            "origin": "KBP",
            "carrier": "UA",
            "month": 6,
            "day_of_week": 1,
            "sched_dep_hour": 10,
            "distance": 500.0,
        },
    )
    assert r.status_code == 422


def test_eip712_signature_deterministic_signer():
    res = sign_eip712_quote(
        chain_id=11155111,
        verifying_contract="0x669f802931c2800B29026112a8D3AA4844039450",
        flight_id="0x" + "11" * 32,
        payout_wei=10**15,
        premium_wei=10**14,
        deadline=1800000000,
        model_hash="0x" + "22" * 32,
    )
    assert res["signer"] == "0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266"
    assert len(res["signature"]) == 132


def test_oracle_relayer_idempotency(tmp_path):
    rel = OracleRelayer(db_path=tmp_path / "test.db")
    fid = "0x" + "ab" * 32
    r1 = rel.process_flight_observation(fid, 85, "v2.0.0", "0x" + "cd" * 32)
    assert r1["status"] == "submitted"

    # Second call for the same flightId must NOT submit twice
    r2 = rel.process_flight_observation(fid, 85, "v2.0.0", "0x" + "cd" * 32)
    assert r2["status"] == "already_processed"
    assert r2["tx_hash"] == r1["tx_hash"]


def test_oracle_relayer_retries_on_transient_failure(tmp_path):
    rel = OracleRelayer(db_path=tmp_path / "retry.db")
    attempts = {"n": 0}

    def flaky_submit(flight_id, delay_min, model_version, input_hash):
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise ConnectionError("RPC timeout")
        return "0x" + "ef" * 32

    res = rel.process_flight_observation("0x" + "33" * 32, 95, "v2.0.0", "0x" + "44" * 32, submit_fn=flaky_submit)
    assert attempts["n"] == 3
    assert res["status"] == "submitted"


def test_oracle_status_and_observe_endpoints():
    fid = "0x" + "55" * 32
    r = client.post("/api/oracle/observe", json={"flight_id": fid, "delay_min": 75, "input_hash": "0x" + "66" * 32})
    assert r.status_code == 200
    assert r.json()["status"] in ("submitted", "already_processed")

    st = client.get("/api/oracle/status")
    assert st.status_code == 200
    assert st.json()["status"] == "running"


def test_verify_integrity_genuine_and_tampered():
    content = b'{"model":"v2","weights":[1,2,3]}'
    import hashlib

    expected = "0x" + hashlib.sha256(content).hexdigest()
    r_ok = client.post(
        "/api/verify-integrity",
        params={"expected_hash": expected},
        files={"file": ("model.json", content, "application/json")},
    )
    assert r_ok.status_code == 200
    assert r_ok.json()["integrity_valid"] is True

    r_bad = client.post(
        "/api/verify-integrity",
        params={"expected_hash": expected},
        files={"file": ("model.json", b'{"model":"v2","weights":[1,2,4]}', "application/json")},
    )
    assert r_bad.status_code == 200
    assert r_bad.json()["integrity_valid"] is False


def test_verify_integrity_rejects_empty_file():
    r = client.post("/api/verify-integrity", files={"file": ("empty.bin", b"", "application/octet-stream")})
    assert r.status_code == 400


def test_audit_decisions_endpoint():
    r = client.get("/api/audit/decisions")
    assert r.status_code == 200
    assert "registry_address" in r.json()
