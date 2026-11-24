"""Demonstrates all 5 required security attacks and how the blockchain repels them."""

from __future__ import annotations

import copy

from src.blockchain import Blockchain
from src.crypto_utils import Wallet
from src.mempool import MempoolError
from src.transaction import Transaction


def run_attacks() -> None:
    bc = Blockchain(initial_difficulty=2)
    alice = Wallet.generate()
    bob = Wallet.generate()
    carol = Wallet.generate()

    bc.mine_block(alice.address)
    tx1 = Transaction.create_signed(alice.private_key, alice.public_key, bob.address, 10, 1, 0)
    bc.add_transaction(tx1)
    bc.mine_block(alice.address)
    bc.mine_block(alice.address)

    print("=== Attack 1: Modify amount in old block transaction ===")
    bc1 = copy.deepcopy(bc)
    old_tx = bc1.chain[2].transactions[1]
    bc1.chain[2].transactions[1] = Transaction(
        sender=old_tx.sender,
        recipient=old_tx.recipient,
        amount=999,
        fee=old_tx.fee,
        nonce=old_tx.nonce,
        public_key=old_tx.public_key,
        signature=old_tx.signature,
    )
    ok, reason = bc1.validate_chain(bc1.chain)
    print(f"valid={ok}, reason={reason}\n")

    print("=== Attack 2: Modify old block data AND recalculate its hash ===")
    bc2 = copy.deepcopy(bc)
    bc2.chain[2].transactions[0] = Transaction.create_coinbase(alice.address, 49, 2)
    bc2.chain[2].header.merkle_root = bc2.chain[2].compute_merkle_root()
    bc2.chain[2].header.nonce = 0
    new_hash = bc2.chain[2].mine()
    ok, reason = bc2.validate_chain(bc2.chain)
    print(f"remined_block2_hash={new_hash[:16]}..., valid={ok}, reason={reason}\n")

    print("=== Attack 3: Transaction with forged signature ===")
    forged_tx = Transaction(
        sender=alice.address,
        recipient=bob.address,
        amount=5,
        fee=1,
        nonce=1,
        public_key=alice.public_key,
        signature="ab" * 64,
    )
    try:
        bc.add_transaction(forged_tx)
    except MempoolError as exc:
        print(f"Rejected by mempool: {exc}\n")

    print("=== Attack 4: Double spend (two txs each spending full balance) ===")
    bal = bc.get_balance(alice.address)
    print(f"Alice current balance: {bal}")
    ds1 = Transaction.create_signed(alice.private_key, alice.public_key, bob.address, bal - 1, 1, 1)
    ds2 = Transaction.create_signed(alice.private_key, alice.public_key, carol.address, bal - 1, 1, 2)
    h1 = bc.add_transaction(ds1)
    print(f"First tx accepted: {h1[:16]}...")
    try:
        bc.add_transaction(ds2)
    except MempoolError as exc:
        print(f"Second tx rejected: {exc}\n")

    print("=== Attack 5: Replay of already-confirmed transaction ===")
    try:
        bc.add_transaction(tx1)
    except MempoolError as exc:
        print(f"Replay rejected: {exc}\n")


if __name__ == "__main__":
    run_attacks()
