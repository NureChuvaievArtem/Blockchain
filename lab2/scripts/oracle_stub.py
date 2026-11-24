"""Oracle stub for Lab 2: generates deterministic flight risk quotes & mock observations."""
import hashlib
import json
import os
import time
from eth_account import Account
from eth_account.messages import encode_typed_data

DEFAULT_KEY = "0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80"


def build_quote_signature(
    chain_id: int,
    verifying_contract: str,
    flight_id: str,
    payout_wei: int,
    premium_wei: int,
    deadline: int,
    model_hash: str,
    private_key: str,
) -> dict:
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
            "verifyingContract": verifying_contract,
        },
        "message": {
            "flightId": flight_id,
            "payout": payout_wei,
            "premium": premium_wei,
            "deadline": deadline,
            "modelHash": model_hash,
        },
    }
    signed = Account.sign_message(encode_typed_data(full_message=typed), private_key=private_key)
    return {
        "quote": typed["message"],
        "signature": "0x" + signed.signature.hex(),
        "signer": Account.from_key(private_key).address,
    }


def main() -> None:
    key = os.getenv("ORACLE_PRIVATE_KEY", DEFAULT_KEY)
    chain_id = int(os.getenv("CHAIN_ID", "11155111"))
    contract = os.getenv("POLICY_MANAGER_ADDRESS", "0x0000000000000000000000000000000000000001")

    features = {"origin": "JFK", "carrier": "UA", "sched_dep_hour": 19, "month": 12}
    input_hash = "0x" + hashlib.sha256(json.dumps(features, sort_keys=True).encode()).hexdigest()
    flight_id = "0x" + hashlib.sha256(b"UA101-JFK-LAX-20261201").hexdigest()
    model_hash = "0x" + hashlib.sha256(b"nycflights13-logreg-v1.0.0").hexdigest()

    # Stubbed probability (12%) -> premium = 0.12 * payout * 1.15
    payout_wei = 10**16  # 0.01 ETH
    premium_wei = int(payout_wei * 0.12 * 1.15)
    deadline = int(time.time()) + 600

    res = build_quote_signature(chain_id, contract, flight_id, payout_wei, premium_wei, deadline, model_hash, key)
    res["stub_observation"] = {
        "flightId": flight_id,
        "delayMin": 85,
        "modelVersion": "v1.0.0-stub",
        "inputHash": input_hash,
    }
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
