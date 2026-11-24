"""Demonstrates off-chain storage integrity verification against on-chain SHA-256 hash."""
import hashlib
import json
import tempfile
from pathlib import Path


def sha256_bytes32(data: bytes) -> str:
    return "0x" + hashlib.sha256(data).hexdigest()


def main() -> None:
    artifact_payload = {
        "model_version": "v1.0.0-baseline",
        "algorithm": "LogisticRegression+Laplace",
        "features": ["origin", "carrier", "month", "day_of_week", "sched_dep_hour", "distance"],
        "metrics": {"roc_auc": 0.6788, "brier": 0.0609},
    }
    raw_bytes = json.dumps(artifact_payload, sort_keys=True).encode("utf-8")
    onchain_hash = sha256_bytes32(raw_bytes)

    with tempfile.TemporaryDirectory() as tmp:
        genuine_file = Path(tmp) / "model_v1.json"
        tampered_file = Path(tmp) / "model_v1_tampered.json"

        genuine_file.write_bytes(raw_bytes)
        tampered_payload = dict(artifact_payload)
        tampered_payload["metrics"] = {"roc_auc": 0.9999, "brier": 0.0001}
        tampered_file.write_bytes(json.dumps(tampered_payload, sort_keys=True).encode("utf-8"))

        genuine_hash = sha256_bytes32(genuine_file.read_bytes())
        tampered_hash = sha256_bytes32(tampered_file.read_bytes())

        print(f"On-chain registered hash: {onchain_hash}")
        print(f"Genuine file hash:        {genuine_hash} -> MATCH={genuine_hash == onchain_hash}")
        print(f"Tampered file hash:       {tampered_hash} -> MATCH={tampered_hash == onchain_hash}")


if __name__ == "__main__":
    main()
