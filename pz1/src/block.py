"""Block header, block structure, Proof-of-Work mining, and work calculation."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .crypto_utils import canonical_json, sha256_hex
from .merkle import compute_merkle_root
from .transaction import Transaction


@dataclass
class BlockHeader:
    """Metadata hashed during Proof-of-Work mining."""

    index: int
    timestamp: float
    previous_hash: str
    merkle_root: str
    difficulty: int
    nonce: int = 0

    def to_dict(self) -> dict[str, Any]:
        """Serialize header fields deterministically."""
        return {
            "index": self.index,
            "timestamp": float(self.timestamp),
            "previous_hash": self.previous_hash,
            "merkle_root": self.merkle_root,
            "difficulty": self.difficulty,
            "nonce": self.nonce,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> BlockHeader:
        """Deserialize a BlockHeader from a dictionary."""
        return cls(
            index=int(data["index"]),
            timestamp=float(data["timestamp"]),
            previous_hash=str(data["previous_hash"]),
            merkle_root=str(data["merkle_root"]),
            difficulty=int(data["difficulty"]),
            nonce=int(data["nonce"]),
        )

    def compute_hash(self) -> str:
        """Compute SHA-256 hash of the canonical JSON header."""
        return sha256_hex(canonical_json(self.to_dict()))

    def meets_difficulty(self, block_hash: str | None = None) -> bool:
        """Check whether the header hash satisfies the leading-zeros target."""
        if self.difficulty < 0:
            return False
        digest = block_hash if block_hash is not None else self.compute_hash()
        return digest.startswith("0" * self.difficulty)

    def work(self) -> int:
        """Expected hash attempts represented by this block's difficulty."""
        return 16**self.difficulty


@dataclass
class Block:
    """A blockchain block consisting of a header and a list of transactions."""

    header: BlockHeader
    transactions: list[Transaction]

    def compute_merkle_root(self) -> str:
        """Recompute the Merkle root from this block's transactions."""
        return compute_merkle_root([tx.tx_hash() for tx in self.transactions])

    def compute_hash(self) -> str:
        """Return the SHA-256 hash of this block's header."""
        return self.header.compute_hash()

    def mine(self) -> str:
        """Increment header.nonce until the block hash meets header.difficulty."""
        while True:
            digest = self.header.compute_hash()
            if self.header.meets_difficulty(digest):
                return digest
            self.header.nonce += 1

    def to_dict(self) -> dict[str, Any]:
        """Serialize block header, transactions, and cached hash."""
        return {
            "header": self.header.to_dict(),
            "transactions": [tx.to_dict() for tx in self.transactions],
            "hash": self.compute_hash(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Block:
        """Deserialize a Block from a dictionary."""
        return cls(
            header=BlockHeader.from_dict(data["header"]),
            transactions=[Transaction.from_dict(tx) for tx in data["transactions"]],
        )
