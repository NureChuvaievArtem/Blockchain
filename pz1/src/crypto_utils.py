"""Cryptographic helpers: canonical serialization, SHA-256, and Ed25519 wallets."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)


def canonical_json(data: Any) -> bytes:
    """Serialize data deterministically to UTF-8 JSON bytes with sorted keys."""
    return json.dumps(
        data,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")


def sha256_hex(data: bytes) -> str:
    """Return lowercase hexadecimal SHA-256 digest of raw bytes."""
    return hashlib.sha256(data).hexdigest()


def address_from_public_key(public_key_hex: str) -> str:
    """Derive a 40-character hexadecimal address from a public key hex string."""
    return sha256_hex(bytes.fromhex(public_key_hex))[:40]


def sign_bytes(private_key_hex: str, payload: bytes) -> str:
    """Sign raw bytes with an Ed25519 private key and return signature as hex."""
    private_key = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(private_key_hex))
    return private_key.sign(payload).hex()


def verify_bytes(public_key_hex: str, payload: bytes, signature_hex: str) -> bool:
    """Verify an Ed25519 signature over payload bytes."""
    try:
        public_key = Ed25519PublicKey.from_public_bytes(bytes.fromhex(public_key_hex))
        public_key.verify(bytes.fromhex(signature_hex), payload)
        return True
    except (ValueError, InvalidSignature):
        return False


@dataclass(frozen=True)
class Wallet:
    """Ed25519 keypair and derived blockchain address."""

    private_key: str
    public_key: str
    address: str

    @classmethod
    def generate(cls) -> Wallet:
        """Generate a new random Ed25519 wallet."""
        priv = Ed25519PrivateKey.generate()
        priv_bytes = priv.private_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PrivateFormat.Raw,
            encryption_algorithm=serialization.NoEncryption(),
        )
        pub_bytes = priv.public_key().public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )
        pub_hex = pub_bytes.hex()
        return cls(
            private_key=priv_bytes.hex(),
            public_key=pub_hex,
            address=address_from_public_key(pub_hex),
        )

    @classmethod
    def from_private_key(cls, private_key_hex: str) -> Wallet:
        """Restore a wallet from an existing private key hex string."""
        priv = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(private_key_hex))
        pub_bytes = priv.public_key().public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )
        pub_hex = pub_bytes.hex()
        return cls(
            private_key=private_key_hex,
            public_key=pub_hex,
            address=address_from_public_key(pub_hex),
        )
