"""Transaction model, deterministic signing payload, and signature verification."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .crypto_utils import (
    address_from_public_key,
    canonical_json,
    sha256_hex,
    sign_bytes,
    verify_bytes,
)

COINBASE_SENDER = "COINBASE"


@dataclass(frozen=True)
class Transaction:
    """Represents a value transfer or coinbase reward transaction."""

    sender: str
    recipient: str
    amount: int
    fee: int
    nonce: int
    public_key: str = ""
    signature: str = ""

    def signing_dict(self) -> dict[str, Any]:
        """Return fields covered by the sender's digital signature."""
        return {
            "sender": self.sender,
            "recipient": self.recipient,
            "amount": self.amount,
            "fee": self.fee,
            "nonce": self.nonce,
            "public_key": self.public_key,
        }

    def signing_bytes(self) -> bytes:
        """Return deterministic canonical bytes to sign/verify."""
        return canonical_json(self.signing_dict())

    def to_dict(self) -> dict[str, Any]:
        """Serialize the full transaction including signature."""
        data = self.signing_dict()
        data["signature"] = self.signature
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Transaction:
        """Deserialize a transaction from a dictionary."""
        return cls(
            sender=str(data["sender"]),
            recipient=str(data["recipient"]),
            amount=int(data["amount"]),
            fee=int(data["fee"]),
            nonce=int(data["nonce"]),
            public_key=str(data.get("public_key", "")),
            signature=str(data.get("signature", "")),
        )

    def tx_hash(self) -> str:
        """Compute deterministic SHA-256 hash of the full transaction."""
        return sha256_hex(canonical_json(self.to_dict()))

    def is_coinbase(self) -> bool:
        """Return True if this transaction is a block reward (coinbase)."""
        return self.sender == COINBASE_SENDER

    def verify_signature(self) -> bool:
        """Verify sender address derivation and Ed25519 signature."""
        if self.is_coinbase():
            return False
        if not self.public_key or not self.signature:
            return False
        try:
            derived = address_from_public_key(self.public_key)
        except ValueError:
            return False
        if derived != self.sender:
            return False
        return verify_bytes(self.public_key, self.signing_bytes(), self.signature)

    @classmethod
    def create_signed(
        cls,
        private_key: str,
        public_key: str,
        recipient: str,
        amount: int,
        fee: int,
        nonce: int,
    ) -> Transaction:
        """Construct and sign a new transaction."""
        sender = address_from_public_key(public_key)
        unsigned = cls(
            sender=sender,
            recipient=recipient,
            amount=amount,
            fee=fee,
            nonce=nonce,
            public_key=public_key,
            signature="",
        )
        sig = sign_bytes(private_key, unsigned.signing_bytes())
        return cls(
            sender=sender,
            recipient=recipient,
            amount=amount,
            fee=fee,
            nonce=nonce,
            public_key=public_key,
            signature=sig,
        )

    @classmethod
    def create_coinbase(cls, recipient: str, reward: int, block_index: int) -> Transaction:
        """Create a coinbase reward transaction for the given block index."""
        return cls(
            sender=COINBASE_SENDER,
            recipient=recipient,
            amount=reward,
            fee=0,
            nonce=block_index,
            public_key="",
            signature="",
        )
