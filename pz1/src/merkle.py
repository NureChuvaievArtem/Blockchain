"""Custom Merkle tree root computation and SPV Merkle proof verification."""

from __future__ import annotations

from .crypto_utils import sha256_hex


def _hash_pair(left_hex: str, right_hex: str) -> str:
    """Hash two concatenated hex digests with SHA-256."""
    return sha256_hex((left_hex + right_hex).encode("utf-8"))


def compute_merkle_root(tx_hashes: list[str]) -> str:
    """Compute the Merkle root for a list of transaction hashes.

    If a tree level has an odd number of nodes (> 1), the last hash is duplicated.
    """
    if not tx_hashes:
        return sha256_hex(b"")

    level = list(tx_hashes)
    while len(level) > 1:
        if len(level) % 2 == 1:
            level.append(level[-1])
        next_level: list[str] = []
        for i in range(0, len(level), 2):
            next_level.append(_hash_pair(level[i], level[i + 1]))
        level = next_level
    return level[0]


def get_merkle_proof(tx_hashes: list[str], target_hash: str) -> list[dict[str, str]]:
    """Build an SPV Merkle inclusion proof for target_hash in tx_hashes."""
    if target_hash not in tx_hashes:
        raise ValueError("Target transaction hash not found in block transactions")

    proof: list[dict[str, str]] = []
    index = tx_hashes.index(target_hash)
    level = list(tx_hashes)

    while len(level) > 1:
        if len(level) % 2 == 1:
            level.append(level[-1])
        if index % 2 == 0:
            sibling_index = index + 1
            position = "right"
        else:
            sibling_index = index - 1
            position = "left"
        proof.append({"position": position, "hash": level[sibling_index]})

        level = [_hash_pair(level[i], level[i + 1]) for i in range(0, len(level), 2)]
        index //= 2

    return proof


def verify_merkle_proof(
    tx_hash: str,
    proof: list[dict[str, str]],
    expected_root: str,
) -> bool:
    """Verify an SPV Merkle inclusion proof against a block header's Merkle root."""
    current = tx_hash
    for step in proof:
        sibling = step["hash"]
        position = step["position"]
        if position == "right":
            current = _hash_pair(current, sibling)
        elif position == "left":
            current = _hash_pair(sibling, current)
        else:
            return False
    return current == expected_root
