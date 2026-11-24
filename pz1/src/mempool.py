"""Unconfirmed transaction pool (mempool) with 4-step validation and fee selection."""

from __future__ import annotations

import heapq
from typing import Callable

from .transaction import Transaction


class MempoolError(ValueError):
    """Raised when a transaction is rejected by mempool validation."""


class Mempool:
    """Stores validated pending transactions waiting to be mined into a block."""

    def __init__(self) -> None:
        self._txs: dict[str, Transaction] = {}

    def __len__(self) -> int:
        return len(self._txs)

    def all_transactions(self) -> list[Transaction]:
        """Return all pending transactions."""
        return list(self._txs.values())

    def contains(self, tx_hash: str) -> bool:
        """Return True if tx_hash is already in the mempool."""
        return tx_hash in self._txs

    def pending_outgoing_for(self, address: str) -> int:
        """Total amount + fee of pending transactions sent by address."""
        return sum(
            tx.amount + tx.fee
            for tx in self._txs.values()
            if tx.sender == address
        )

    def pending_count_for(self, address: str) -> int:
        """Number of pending transactions in the mempool from address."""
        return sum(1 for tx in self._txs.values() if tx.sender == address)

    def add_transaction(
        self,
        tx: Transaction,
        confirmed_balance_fn: Callable[[str], int],
        confirmed_nonce_fn: Callable[[str], int],
        is_confirmed_fn: Callable[[str], bool],
    ) -> str:
        """Validate and add a transaction to the mempool. Returns tx_hash."""
        if tx.is_coinbase():
            raise MempoolError("Coinbase transactions cannot enter the mempool")
        if tx.amount <= 0:
            raise MempoolError("Transaction amount must be positive")
        if tx.fee < 0:
            raise MempoolError("Transaction fee cannot be negative")

        tx_hash = tx.tx_hash()

        # Check 1: Duplicate in mempool or chain
        if tx_hash in self._txs:
            raise MempoolError(f"Duplicate transaction {tx_hash} already in mempool")
        if is_confirmed_fn(tx_hash):
            raise MempoolError(f"Transaction {tx_hash} is already confirmed in chain")

        # Check 2: Valid digital signature & sender address match
        if not tx.verify_signature():
            raise MempoolError("Invalid transaction signature")

        # Check 3: Sequential nonce (confirmed + pending)
        expected_nonce = confirmed_nonce_fn(tx.sender) + self.pending_count_for(tx.sender)
        if tx.nonce != expected_nonce:
            raise MempoolError(
                f"Invalid nonce: expected {expected_nonce}, got {tx.nonce}"
            )

        # Check 4: Sufficient balance accounting for pending outgoing txs
        available = confirmed_balance_fn(tx.sender) - self.pending_outgoing_for(tx.sender)
        required = tx.amount + tx.fee
        if available < required:
            raise MempoolError(
                f"Insufficient balance: available {available}, required {required}"
            )

        self._txs[tx_hash] = tx
        return tx_hash

    def select_transactions(self, max_count: int) -> list[Transaction]:
        """Select up to max_count transactions prioritized by fee while preserving per-sender nonce order."""
        if max_count <= 0 or not self._txs:
            return []

        by_sender: dict[str, list[Transaction]] = {}
        for tx in self._txs.values():
            by_sender.setdefault(tx.sender, []).append(tx)
        for txs in by_sender.values():
            txs.sort(key=lambda t: t.nonce)

        # Max-heap by fee (negated for heapq), tie-breaking by nonce and hash
        heap: list[tuple[int, int, str, str]] = []
        indices: dict[str, int] = {}
        for sender, txs in by_sender.items():
            indices[sender] = 0
            first = txs[0]
            heapq.heappush(heap, (-first.fee, first.nonce, first.tx_hash(), sender))

        selected: list[Transaction] = []
        while heap and len(selected) < max_count:
            _, _, _, sender = heapq.heappop(heap)
            idx = indices[sender]
            selected.append(by_sender[sender][idx])
            idx += 1
            indices[sender] = idx
            if idx < len(by_sender[sender]):
                nxt = by_sender[sender][idx]
                heapq.heappush(heap, (-nxt.fee, nxt.nonce, nxt.tx_hash(), sender))

        return selected

    def remove_transactions(self, tx_hashes: set[str]) -> None:
        """Remove transactions (e.g., after they are mined into a block)."""
        for h in tx_hashes:
            self._txs.pop(h, None)

    def revalidate(
        self,
        confirmed_balance_fn: Callable[[str], int],
        confirmed_nonce_fn: Callable[[str], int],
        is_confirmed_fn: Callable[[str], bool],
    ) -> None:
        """Re-verify all mempool transactions against updated chain state (e.g., after reorg)."""
        candidates = sorted(self._txs.values(), key=lambda t: (t.sender, t.nonce))
        self._txs.clear()
        for tx in candidates:
            try:
                self.add_transaction(
                    tx,
                    confirmed_balance_fn,
                    confirmed_nonce_fn,
                    is_confirmed_fn,
                )
            except MempoolError:
                continue
