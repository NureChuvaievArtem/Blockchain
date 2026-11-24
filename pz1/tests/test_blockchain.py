"""Comprehensive unit and integration tests for the custom blockchain."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from src.blockchain import Blockchain
from src.crypto_utils import Wallet, canonical_json, sha256_hex
from src.mempool import MempoolError
from src.merkle import compute_merkle_root, get_merkle_proof, verify_merkle_proof
from src.node import create_app
from src.transaction import Transaction


def test_deterministic_serialization() -> None:
    d1 = {"b": 2, "a": 1, "nested": {"y": 10, "x": 20}}
    d2 = {"nested": {"x": 20, "y": 10}, "a": 1, "b": 2}
    assert canonical_json(d1) == canonical_json(d2)


def test_wallet_signature_and_forgery() -> None:
    alice = Wallet.generate()
    bob = Wallet.generate()
    tx = Transaction.create_signed(
        private_key=alice.private_key,
        public_key=alice.public_key,
        recipient=bob.address,
        amount=25,
        fee=1,
        nonce=0,
    )
    assert tx.verify_signature()

    tampered = Transaction(
        sender=tx.sender,
        recipient=tx.recipient,
        amount=999,
        fee=tx.fee,
        nonce=tx.nonce,
        public_key=tx.public_key,
        signature=tx.signature,
    )
    assert not tampered.verify_signature()

    forged = Transaction(
        sender=tx.sender,
        recipient=tx.recipient,
        amount=tx.amount,
        fee=tx.fee,
        nonce=tx.nonce,
        public_key=bob.public_key,
        signature=tx.signature,
    )
    assert not forged.verify_signature()


def test_merkle_root_even_and_odd() -> None:
    assert compute_merkle_root([]) == sha256_hex(b"")

    h1 = sha256_hex(b"tx1")
    h2 = sha256_hex(b"tx2")
    h3 = sha256_hex(b"tx3")
    h4 = sha256_hex(b"tx4")

    assert compute_merkle_root([h1]) == h1

    expected_2 = sha256_hex((h1 + h2).encode("utf-8"))
    assert compute_merkle_root([h1, h2]) == expected_2

    # Odd count (3): h3 is duplicated -> pair(h1, h2) and pair(h3, h3)
    h12 = sha256_hex((h1 + h2).encode("utf-8"))
    h33 = sha256_hex((h3 + h3).encode("utf-8"))
    expected_3 = sha256_hex((h12 + h33).encode("utf-8"))
    assert compute_merkle_root([h1, h2, h3]) == expected_3

    h34 = sha256_hex((h3 + h4).encode("utf-8"))
    expected_4 = sha256_hex((h12 + h34).encode("utf-8"))
    assert compute_merkle_root([h1, h2, h3, h4]) == expected_4


def test_merkle_proof_spv() -> None:
    hashes = [sha256_hex(f"tx{i}".encode()) for i in range(5)]
    root = compute_merkle_root(hashes)
    for target in hashes:
        proof = get_merkle_proof(hashes, target)
        assert verify_merkle_proof(target, proof, root)
        assert not verify_merkle_proof(sha256_hex(b"fake"), proof, root)
        assert not verify_merkle_proof(target, proof, sha256_hex(b"wrong_root"))


def test_mempool_rejects_double_spend() -> None:
    bc = Blockchain(initial_difficulty=2)
    alice = Wallet.generate()
    bob = Wallet.generate()
    carol = Wallet.generate()

    bc.mine_block(alice.address)  # Alice has 50

    tx1 = Transaction.create_signed(alice.private_key, alice.public_key, bob.address, 45, 5, 0)
    bc.add_transaction(tx1)

    tx2 = Transaction.create_signed(alice.private_key, alice.public_key, carol.address, 45, 5, 1)
    with pytest.raises(MempoolError, match="Insufficient balance"):
        bc.add_transaction(tx2)


def test_mempool_rejects_bad_signature() -> None:
    bc = Blockchain(initial_difficulty=2)
    alice = Wallet.generate()
    bob = Wallet.generate()
    bc.mine_block(alice.address)

    bad_tx = Transaction(
        sender=alice.address,
        recipient=bob.address,
        amount=10,
        fee=1,
        nonce=0,
        public_key=alice.public_key,
        signature="00" * 64,
    )
    with pytest.raises(MempoolError, match="Invalid transaction signature"):
        bc.add_transaction(bad_tx)


def test_mempool_rejects_bad_nonce() -> None:
    bc = Blockchain(initial_difficulty=2)
    alice = Wallet.generate()
    bob = Wallet.generate()
    bc.mine_block(alice.address)

    tx_wrong_nonce = Transaction.create_signed(
        alice.private_key, alice.public_key, bob.address, 10, 1, nonce=2
    )
    with pytest.raises(MempoolError, match="Invalid nonce"):
        bc.add_transaction(tx_wrong_nonce)


def test_mempool_rejects_duplicates_and_replay() -> None:
    bc = Blockchain(initial_difficulty=2)
    alice = Wallet.generate()
    bob = Wallet.generate()
    bc.mine_block(alice.address)

    tx = Transaction.create_signed(alice.private_key, alice.public_key, bob.address, 10, 1, 0)
    bc.add_transaction(tx)
    with pytest.raises(MempoolError, match="Duplicate transaction"):
        bc.add_transaction(tx)

    bc.mine_block(alice.address)
    with pytest.raises(MempoolError, match="already confirmed"):
        bc.add_transaction(tx)


def test_mempool_fee_priority_and_block_limit() -> None:
    bc = Blockchain(initial_difficulty=2, max_tx_per_block=2)
    alice = Wallet.generate()
    bob = Wallet.generate()
    carol = Wallet.generate()
    bc.mine_block(alice.address)
    bc.mine_block(bob.address)

    tx_low = Transaction.create_signed(alice.private_key, alice.public_key, carol.address, 5, 1, 0)
    tx_high = Transaction.create_signed(bob.private_key, bob.public_key, carol.address, 5, 10, 0)
    tx_mid = Transaction.create_signed(alice.private_key, alice.public_key, carol.address, 5, 5, 1)

    bc.add_transaction(tx_low)
    bc.add_transaction(tx_high)
    bc.add_transaction(tx_mid)

    block = bc.mine_block(carol.address)
    included = block.transactions[1:]
    assert len(included) == 2
    assert included[0].tx_hash() == tx_high.tx_hash()
    assert included[1].tx_hash() == tx_low.tx_hash()  # nonce 0 must precede nonce 1
    assert len(bc.mempool) == 1


def test_mining_coinbase_reward_and_fees() -> None:
    bc = Blockchain(initial_difficulty=2, block_reward=50)
    alice = Wallet.generate()
    bob = Wallet.generate()
    miner = Wallet.generate()

    bc.mine_block(alice.address)
    tx = Transaction.create_signed(alice.private_key, alice.public_key, bob.address, 20, 3, 0)
    bc.add_transaction(tx)
    bc.mine_block(miner.address)

    assert bc.get_balance(alice.address) == 27
    assert bc.get_balance(bob.address) == 20
    assert bc.get_balance(miner.address) == 53


def test_difficulty_adjustment() -> None:
    bc = Blockchain(
        initial_difficulty=1,
        adjustment_interval=3,
        target_block_time=10.0,
    )
    miner = Wallet.generate()
    # Mine 3 blocks very quickly (< 15s total) -> difficulty at index 3 should increase to 2
    bc.mine_block(miner.address)
    bc.mine_block(miner.address)
    b3 = bc.mine_block(miner.address)
    assert b3.header.difficulty == 2
    assert bc.validate_chain(bc.chain)[0]


def test_chain_persistence_save_and_reload(tmp_path: Path) -> None:
    path = tmp_path / "chain.json"
    bc1 = Blockchain(initial_difficulty=2, storage_path=path)
    alice = Wallet.generate()
    bob = Wallet.generate()
    bc1.mine_block(alice.address)
    tx = Transaction.create_signed(alice.private_key, alice.public_key, bob.address, 15, 2, 0)
    bc1.add_transaction(tx)
    bc1.mine_block(alice.address)

    bc2 = Blockchain(initial_difficulty=2, storage_path=path)
    assert len(bc2.chain) == len(bc1.chain)
    assert bc2.get_balance(bob.address) == 15
    assert bc2.validate_chain(bc2.chain)[0]


def test_attack_tamper_old_tx_detected() -> None:
    bc = Blockchain(initial_difficulty=2)
    alice = Wallet.generate()
    bob = Wallet.generate()
    bc.mine_block(alice.address)
    tx = Transaction.create_signed(alice.private_key, alice.public_key, bob.address, 10, 1, 0)
    bc.add_transaction(tx)
    bc.mine_block(alice.address)
    bc.mine_block(alice.address)

    # Attacker modifies tx amount in block 2
    old_tx = bc.chain[2].transactions[1]
    bc.chain[2].transactions[1] = Transaction(
        sender=old_tx.sender,
        recipient=old_tx.recipient,
        amount=40,
        fee=old_tx.fee,
        nonce=old_tx.nonce,
        public_key=old_tx.public_key,
        signature=old_tx.signature,
    )
    ok, reason = bc.validate_chain(bc.chain)
    assert not ok
    assert "merkle_root mismatch" in reason


def test_attack_tamper_and_rehash_block_detected() -> None:
    bc = Blockchain(initial_difficulty=2)
    alice = Wallet.generate()
    bob = Wallet.generate()
    bc.mine_block(alice.address)
    tx = Transaction.create_signed(alice.private_key, alice.public_key, bob.address, 10, 1, 0)
    bc.add_transaction(tx)
    bc.mine_block(alice.address)
    bc.mine_block(alice.address)

    # Attacker alters block 2 coinbase, updates merkle_root, and re-mines block 2
    bc.chain[2].transactions[0] = Transaction.create_coinbase(alice.address, 49, 2)
    bc.chain[2].header.merkle_root = bc.chain[2].compute_merkle_root()
    bc.chain[2].header.nonce = 0
    bc.chain[2].mine()

    ok, reason = bc.validate_chain(bc.chain)
    assert not ok
    assert "broken previous_hash link" in reason


def test_fork_resolution_greatest_work_and_mempool_recovery() -> None:
    bc_a = Blockchain(initial_difficulty=2)
    bc_b = Blockchain(initial_difficulty=2)

    alice = Wallet.generate()
    bob = Wallet.generate()
    miner_b = Wallet.generate()

    # Shared block 1
    b1 = bc_a.mine_block(alice.address)
    bc_b.add_block(b1)

    # Fork: Node A mines 1 block containing tx_ab
    tx_ab = Transaction.create_signed(alice.private_key, alice.public_key, bob.address, 12, 1, 0)
    bc_a.add_transaction(tx_ab)
    bc_a.mine_block(alice.address)

    # Node B mines 2 blocks (higher cumulative work)
    bc_b.mine_block(miner_b.address)
    bc_b.mine_block(miner_b.address)

    assert bc_b.total_work(bc_b.chain) > bc_a.total_work(bc_a.chain)
    replaced = bc_a.replace_chain(bc_b.chain)
    assert replaced
    assert len(bc_a.chain) == 4
    # tx_ab from orphaned block must be back in Node A's mempool
    assert bc_a.mempool.contains(tx_ab.tx_hash())


def test_node_api_end_to_end(tmp_path: Path) -> None:
    app = create_app(storage_path=tmp_path / "node.json", initial_difficulty=2)
    client = TestClient(app)

    w1 = client.post("/wallet/new").json()
    w2 = client.post("/wallet/new").json()

    mine_res = client.post("/mine", json={"miner_address": w1["address"]})
    assert mine_res.status_code == 200

    tx_res = client.post(
        "/tx",
        json={
            "private_key": w1["private_key"],
            "public_key": w1["public_key"],
            "recipient": w2["address"],
            "amount": 20,
            "fee": 2,
        },
    )
    assert tx_res.status_code == 200
    tx_hash = tx_res.json()["tx_hash"]

    client.post("/mine", json={"miner_address": w1["address"]})
    assert client.get(f"/balance/{w2['address']}").json()["balance"] == 20
    assert client.get("/validate").json()["valid"] is True

    proof_data = client.get(f"/spv/proof/{tx_hash}").json()
    verify_res = client.post(
        "/spv/verify",
        json={
            "tx_hash": tx_hash,
            "proof": proof_data["proof"],
            "merkle_root": proof_data["merkle_root"],
        },
    ).json()
    assert verify_res["valid"] is True
