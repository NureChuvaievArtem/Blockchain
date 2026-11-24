"""Blockchain core: genesis block, difficulty adjustment, full validation, and fork resolution."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from .block import Block, BlockHeader
from .mempool import Mempool, MempoolError
from .merkle import compute_merkle_root
from .transaction import COINBASE_SENDER, Transaction


class ChainValidationError(ValueError):
    """Raised when a block or full chain fails validation."""


class Blockchain:
    """Manages the canonical chain, mempool, balances, difficulty, and persistence."""

    def __init__(
        self,
        initial_difficulty: int = 3,
        block_reward: int = 50,
        adjustment_interval: int = 10,
        target_block_time: float = 10.0,
        max_tx_per_block: int = 10,
        storage_path: str | Path | None = None,
    ) -> None:
        self.initial_difficulty = initial_difficulty
        self.block_reward = block_reward
        self.adjustment_interval = adjustment_interval
        self.target_block_time = target_block_time
        self.max_tx_per_block = max_tx_per_block
        self.storage_path = Path(storage_path) if storage_path else None

        self.mempool = Mempool()
        self.chain: list[Block] = [self.create_genesis_block()]
        self._confirmed_tx_hashes: set[str] = set()

        if self.storage_path and self.storage_path.exists():
            self.load()

    def create_genesis_block(self) -> Block:
        """Create the deterministic genesis block shared by all nodes."""
        header = BlockHeader(
            index=0,
            timestamp=1700000000.0,
            previous_hash="0" * 64,
            merkle_root=compute_merkle_root([]),
            difficulty=0,
            nonce=0,
        )
        return Block(header=header, transactions=[])

    def expected_difficulty(self, blocks: list[Block], next_index: int) -> int:
        """Compute the required PoW difficulty for block at next_index."""
        if next_index == 0:
            return 0
        if next_index == 1:
            return self.initial_difficulty

        prev_diff = blocks[next_index - 1].header.difficulty
        if next_index % self.adjustment_interval != 0:
            return prev_diff

        start_idx = max(1, next_index - self.adjustment_interval)
        window_start = blocks[start_idx]
        window_end = blocks[next_index - 1]
        span_blocks = max(1, (next_index - 1) - start_idx)
        actual_time = max(0.0001, window_end.header.timestamp - window_start.header.timestamp)
        expected_time = span_blocks * self.target_block_time

        if actual_time < expected_time / 2.0:
            return prev_diff + 1
        if actual_time > expected_time * 2.0:
            return max(1, prev_diff - 1)
        return prev_diff

    def _compute_state(
        self, blocks: list[Block] | None = None
    ) -> tuple[dict[str, int], dict[str, int]]:
        """Replay blocks to compute confirmed balances and next expected nonces."""
        target = blocks if blocks is not None else self.chain
        balances: dict[str, int] = {}
        nonces: dict[str, int] = {}
        for block in target[1:]:
            for tx in block.transactions:
                if tx.is_coinbase():
                    balances[tx.recipient] = balances.get(tx.recipient, 0) + tx.amount
                else:
                    balances[tx.sender] = balances.get(tx.sender, 0) - (tx.amount + tx.fee)
                    balances[tx.recipient] = balances.get(tx.recipient, 0) + tx.amount
                    nonces[tx.sender] = nonces.get(tx.sender, 0) + 1
        return balances, nonces

    def get_balance(self, address: str) -> int:
        """Return confirmed balance for address."""
        balances, _ = self._compute_state()
        return balances.get(address, 0)

    def get_nonce(self, address: str) -> int:
        """Return next expected confirmed nonce for address."""
        _, nonces = self._compute_state()
        return nonces.get(address, 0)

    def is_tx_confirmed(self, tx_hash: str) -> bool:
        """Return True if tx_hash is already included in the canonical chain."""
        return tx_hash in self._confirmed_tx_hashes

    def add_transaction(self, tx: Transaction) -> str:
        """Validate and add a transaction to the mempool."""
        return self.mempool.add_transaction(
            tx,
            confirmed_balance_fn=self.get_balance,
            confirmed_nonce_fn=self.get_nonce,
            is_confirmed_fn=self.is_tx_confirmed,
        )

    def mine_block(self, miner_address: str) -> Block:
        """Select fee-prioritized transactions from mempool, mine a new block, and append it."""
        selected = self.mempool.select_transactions(self.max_tx_per_block)
        total_fees = sum(tx.fee for tx in selected)
        next_index = len(self.chain)
        coinbase = Transaction.create_coinbase(
            recipient=miner_address,
            reward=self.block_reward + total_fees,
            block_index=next_index,
        )
        txs = [coinbase, *selected]
        difficulty = self.expected_difficulty(self.chain, next_index)
        header = BlockHeader(
            index=next_index,
            timestamp=round(time.time(), 6),
            previous_hash=self.chain[-1].compute_hash(),
            merkle_root=compute_merkle_root([tx.tx_hash() for tx in txs]),
            difficulty=difficulty,
            nonce=0,
        )
        block = Block(header=header, transactions=txs)
        block.mine()
        self.add_block(block)
        return block

    def validate_chain(self, blocks: list[Block]) -> tuple[bool, str]:
        """Perform full validation of a candidate chain from genesis to tip."""
        if not blocks:
            return False, "Chain is empty"

        genesis = self.create_genesis_block()
        if blocks[0].compute_hash() != genesis.compute_hash() or blocks[0].transactions:
            return False, "Invalid genesis block"

        balances: dict[str, int] = {}
        nonces: dict[str, int] = {}
        seen_tx_hashes: set[str] = set()

        for i in range(1, len(blocks)):
            block = blocks[i]
            prev_hash = blocks[i - 1].compute_hash()

            if block.header.index != i:
                return False, f"Block {i}: invalid index {block.header.index}"
            if block.header.previous_hash != prev_hash:
                return False, f"Block {i}: broken previous_hash link"

            exp_diff = self.expected_difficulty(blocks, i)
            if block.header.difficulty != exp_diff:
                return False, f"Block {i}: expected difficulty {exp_diff}, got {block.header.difficulty}"

            block_hash = block.compute_hash()
            if not block.header.meets_difficulty(block_hash):
                return False, f"Block {i}: hash {block_hash} does not meet difficulty {block.header.difficulty}"

            if not block.transactions:
                return False, f"Block {i}: missing coinbase transaction"
            if len(block.transactions) - 1 > self.max_tx_per_block:
                return False, f"Block {i}: exceeds max_tx_per_block ({self.max_tx_per_block})"

            if block.header.merkle_root != block.compute_merkle_root():
                return False, f"Block {i}: merkle_root mismatch"

            coinbase = block.transactions[0]
            if not coinbase.is_coinbase() or coinbase.sender != COINBASE_SENDER:
                return False, f"Block {i}: first transaction must be coinbase"
            if coinbase.fee != 0 or coinbase.nonce != i:
                return False, f"Block {i}: invalid coinbase metadata"

            total_fees = 0
            for tx in block.transactions[1:]:
                if tx.is_coinbase():
                    return False, f"Block {i}: multiple coinbase transactions"
                if tx.amount <= 0 or tx.fee < 0:
                    return False, f"Block {i}: invalid amount or fee"

                tx_hash = tx.tx_hash()
                if tx_hash in seen_tx_hashes:
                    return False, f"Block {i}: duplicate transaction {tx_hash}"
                if not tx.verify_signature():
                    return False, f"Block {i}: invalid signature on {tx_hash}"

                expected_nonce = nonces.get(tx.sender, 0)
                if tx.nonce != expected_nonce:
                    return False, f"Block {i}: invalid nonce for {tx.sender} (expected {expected_nonce}, got {tx.nonce})"

                sender_bal = balances.get(tx.sender, 0)
                cost = tx.amount + tx.fee
                if sender_bal < cost:
                    return False, f"Block {i}: overspend by {tx.sender} (balance {sender_bal}, cost {cost})"

                balances[tx.sender] = sender_bal - cost
                balances[tx.recipient] = balances.get(tx.recipient, 0) + tx.amount
                nonces[tx.sender] = expected_nonce + 1
                total_fees += tx.fee
                seen_tx_hashes.add(tx_hash)

            max_reward = self.block_reward + total_fees
            if coinbase.amount < 0 or coinbase.amount > max_reward:
                return False, f"Block {i}: inflated coinbase reward ({coinbase.amount} > {max_reward})"

            balances[coinbase.recipient] = balances.get(coinbase.recipient, 0) + coinbase.amount
            seen_tx_hashes.add(coinbase.tx_hash())

        return True, "OK"

    def add_block(self, block: Block) -> None:
        """Validate and append a newly mined or received block to the tip."""
        candidate = [*self.chain, block]
        ok, reason = self.validate_chain(candidate)
        if not ok:
            raise ChainValidationError(reason)

        self.chain.append(block)
        tx_hashes = {tx.tx_hash() for tx in block.transactions}
        self._confirmed_tx_hashes.update(tx_hashes)
        self.mempool.remove_transactions(tx_hashes)
        self.save()

    @staticmethod
    def total_work(blocks: list[Block]) -> int:
        """Calculate cumulative Proof-of-Work across a chain."""
        return sum(b.header.work() for b in blocks)

    def replace_chain(self, new_blocks: list[Block]) -> bool:
        """Replace current chain if new_blocks is valid and has strictly greater cumulative work.

        Non-coinbase transactions from orphaned blocks are returned to the mempool.
        """
        ok, reason = self.validate_chain(new_blocks)
        if not ok:
            raise ChainValidationError(reason)

        if self.total_work(new_blocks) <= self.total_work(self.chain):
            return False

        # Find divergence index
        common = 0
        limit = min(len(self.chain), len(new_blocks))
        while common < limit and self.chain[common].compute_hash() == new_blocks[common].compute_hash():
            common += 1

        orphaned_txs: list[Transaction] = []
        for b in self.chain[common:]:
            for tx in b.transactions:
                if not tx.is_coinbase():
                    orphaned_txs.append(tx)

        self.chain = list(new_blocks)
        self._confirmed_tx_hashes = {
            tx.tx_hash()
            for b in self.chain[1:]
            for tx in b.transactions
        }

        # Revalidate existing mempool, then re-insert orphaned txs
        self.mempool.revalidate(
            self.get_balance, self.get_nonce, self.is_tx_confirmed
        )
        for tx in orphaned_txs:
            try:
                self.add_transaction(tx)
            except MempoolError:
                continue

        self.save()
        return True

    def to_dict(self) -> dict[str, Any]:
        """Serialize the chain to a dictionary."""
        return {
            "length": len(self.chain),
            "total_work": self.total_work(self.chain),
            "blocks": [b.to_dict() for b in self.chain],
        }

    def save(self) -> None:
        """Persist chain to storage_path if configured."""
        if not self.storage_path:
            return
        self.storage_path.parent.mkdir(parents=True, exist_ok=True)
        payload = [b.to_dict() for b in self.chain]
        self.storage_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    def load(self) -> None:
        """Load and validate chain from storage_path if present."""
        if not self.storage_path or not self.storage_path.exists():
            return
        raw = json.loads(self.storage_path.read_text(encoding="utf-8"))
        loaded = [Block.from_dict(item) for item in raw]
        ok, reason = self.validate_chain(loaded)
        if not ok:
            raise ChainValidationError(f"Corrupted chain file: {reason}")
        self.chain = loaded
        self._confirmed_tx_hashes = {
            tx.tx_hash()
            for b in self.chain[1:]
            for tx in b.transactions
        }
