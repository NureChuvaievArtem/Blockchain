"""FastAPI P2P blockchain node with REST control API, gossip, and fork resolution."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Any

import httpx
import uvicorn
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from .block import Block
from .blockchain import Blockchain, ChainValidationError
from .crypto_utils import Wallet, address_from_public_key
from .mempool import MempoolError
from .merkle import get_merkle_proof, verify_merkle_proof
from .transaction import Transaction


class TxRequest(BaseModel):
    """Either a pre-signed transaction or signing keys + transfer fields."""

    sender: str | None = None
    recipient: str
    amount: int
    fee: int = 0
    nonce: int | None = None
    public_key: str
    signature: str | None = None
    private_key: str | None = None


class MineRequest(BaseModel):
    miner_address: str


class PeerRequest(BaseModel):
    peer_url: str | None = None
    peers: list[str] | None = None


class IsolateRequest(BaseModel):
    isolated: bool


class SpvVerifyRequest(BaseModel):
    tx_hash: str
    proof: list[dict[str, str]]
    merkle_root: str


def create_app(
    storage_path: str | Path | None = None,
    initial_difficulty: int = 3,
    peers: list[str] | None = None,
) -> FastAPI:
    """Create and configure a FastAPI blockchain node instance."""
    app = FastAPI(title="Custom Blockchain Node")
    chain = Blockchain(
        initial_difficulty=initial_difficulty,
        storage_path=storage_path,
    )
    node_peers: set[str] = {p.rstrip("/") for p in (peers or []) if p.strip()}
    state: dict[str, Any] = {"isolated": False}

    app.state.blockchain = chain
    app.state.peers = node_peers
    app.state.isolated = state

    def _broadcast(path: str, payload: dict[str, Any]) -> None:
        if state["isolated"]:
            return
        for peer in list(node_peers):
            try:
                httpx.post(f"{peer}{path}", json=payload, timeout=2.0)
            except httpx.HTTPError:
                continue

    def _sync_from_peers() -> dict[str, Any]:
        if state["isolated"]:
            return {"replaced": False, "reason": "Node is isolated", "length": len(chain.chain)}

        best_chain: list[Block] | None = None
        best_work = chain.total_work(chain.chain)
        best_peer: str | None = None

        for peer in list(node_peers):
            try:
                resp = httpx.get(f"{peer}/chain", timeout=3.0)
                if resp.status_code != 200:
                    continue
                data = resp.json()
                candidate = [Block.from_dict(b) for b in data["blocks"]]
                ok, _ = chain.validate_chain(candidate)
                if not ok:
                    continue
                work = chain.total_work(candidate)
                if work > best_work:
                    best_work = work
                    best_chain = candidate
                    best_peer = peer
            except (httpx.HTTPError, KeyError, ValueError):
                continue

        if best_chain is not None:
            replaced = chain.replace_chain(best_chain)
            return {
                "replaced": replaced,
                "from_peer": best_peer,
                "length": len(chain.chain),
                "total_work": chain.total_work(chain.chain),
            }
        return {
            "replaced": False,
            "length": len(chain.chain),
            "total_work": chain.total_work(chain.chain),
        }

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "length": len(chain.chain),
            "total_work": chain.total_work(chain.chain),
            "peers": sorted(node_peers),
            "isolated": state["isolated"],
        }

    @app.post("/wallet/new")
    def wallet_new() -> dict[str, str]:
        w = Wallet.generate()
        return {
            "address": w.address,
            "public_key": w.public_key,
            "private_key": w.private_key,
        }

    @app.post("/tx")
    def submit_tx(req: TxRequest) -> dict[str, Any]:
        try:
            sender = req.sender or address_from_public_key(req.public_key)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"Invalid public_key: {exc}") from exc

        nonce = (
            req.nonce
            if req.nonce is not None
            else chain.get_nonce(sender) + chain.mempool.pending_count_for(sender)
        )

        if req.signature:
            tx = Transaction(
                sender=sender,
                recipient=req.recipient,
                amount=req.amount,
                fee=req.fee,
                nonce=nonce,
                public_key=req.public_key,
                signature=req.signature,
            )
        elif req.private_key:
            tx = Transaction.create_signed(
                private_key=req.private_key,
                public_key=req.public_key,
                recipient=req.recipient,
                amount=req.amount,
                fee=req.fee,
                nonce=nonce,
            )
        else:
            raise HTTPException(status_code=400, detail="Provide signature or private_key")

        try:
            tx_hash = chain.add_transaction(tx)
        except MempoolError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        _broadcast("/p2p/tx", tx.to_dict())
        return {"status": "accepted", "tx_hash": tx_hash, "transaction": tx.to_dict()}

    @app.post("/mine")
    def mine(req: MineRequest) -> dict[str, Any]:
        block = chain.mine_block(req.miner_address)
        block_dict = block.to_dict()
        _broadcast("/p2p/block", block_dict)
        return {"status": "mined", "block": block_dict}

    @app.get("/chain")
    def get_chain() -> dict[str, Any]:
        return chain.to_dict()

    @app.get("/mempool")
    def get_mempool() -> dict[str, Any]:
        txs = [tx.to_dict() for tx in chain.mempool.all_transactions()]
        return {"count": len(txs), "transactions": txs}

    @app.get("/balance/{address}")
    def get_balance(address: str) -> dict[str, Any]:
        return {
            "address": address,
            "balance": chain.get_balance(address),
            "nonce": chain.get_nonce(address),
        }

    @app.get("/validate")
    def validate() -> dict[str, Any]:
        ok, reason = chain.validate_chain(chain.chain)
        return {"valid": ok, "reason": reason, "length": len(chain.chain)}

    @app.post("/peers/add")
    def add_peers(req: PeerRequest) -> dict[str, Any]:
        if req.peer_url:
            node_peers.add(req.peer_url.rstrip("/"))
        if req.peers:
            for p in req.peers:
                if p.strip():
                    node_peers.add(p.rstrip("/"))
        return {"peers": sorted(node_peers)}

    @app.post("/peers/isolate")
    def set_isolate(req: IsolateRequest) -> dict[str, Any]:
        state["isolated"] = req.isolated
        return {"isolated": state["isolated"]}

    @app.post("/sync")
    def sync() -> dict[str, Any]:
        return _sync_from_peers()

    @app.post("/p2p/tx")
    def receive_tx(payload: dict[str, Any]) -> dict[str, Any]:
        if state["isolated"]:
            return {"status": "ignored", "reason": "isolated"}
        try:
            tx = Transaction.from_dict(payload)
            if chain.mempool.contains(tx.tx_hash()) or chain.is_tx_confirmed(tx.tx_hash()):
                return {"status": "duplicate"}
            tx_hash = chain.add_transaction(tx)
            return {"status": "accepted", "tx_hash": tx_hash}
        except (KeyError, ValueError, MempoolError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/p2p/block")
    def receive_block(payload: dict[str, Any]) -> dict[str, Any]:
        if state["isolated"]:
            return {"status": "ignored", "reason": "isolated"}
        try:
            block = Block.from_dict(payload)
        except (KeyError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=f"Malformed block: {exc}") from exc

        tip_hash = chain.chain[-1].compute_hash()
        if block.header.index == len(chain.chain) and block.header.previous_hash == tip_hash:
            try:
                chain.add_block(block)
                return {"status": "appended", "index": block.header.index}
            except ChainValidationError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

        if block.header.index >= len(chain.chain):
            sync_res = _sync_from_peers()
            return {"status": "synced", **sync_res}

        return {"status": "ignored", "reason": "stale block"}

    @app.get("/spv/proof/{tx_hash}")
    def spv_proof(tx_hash: str) -> dict[str, Any]:
        for block in chain.chain[1:]:
            hashes = [tx.tx_hash() for tx in block.transactions]
            if tx_hash in hashes:
                proof = get_merkle_proof(hashes, tx_hash)
                return {
                    "block_index": block.header.index,
                    "block_hash": block.compute_hash(),
                    "merkle_root": block.header.merkle_root,
                    "tx_hash": tx_hash,
                    "proof": proof,
                }
        raise HTTPException(status_code=404, detail="Transaction not found in chain")

    @app.post("/spv/verify")
    def spv_verify(req: SpvVerifyRequest) -> dict[str, Any]:
        valid = verify_merkle_proof(req.tx_hash, req.proof, req.merkle_root)
        return {"valid": valid}

    return app


def main() -> None:
    parser = argparse.ArgumentParser(description="Run a custom blockchain node")
    parser.add_argument("--port", type=int, default=5001)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--data", default=None, help="Path to chain JSON file")
    parser.add_argument("--difficulty", type=int, default=3)
    parser.add_argument("--peers", default="", help="Comma-separated peer URLs")
    args = parser.parse_args()

    data_path = args.data or os.path.join("data", f"node_{args.port}.json")
    peers = [p.strip() for p in args.peers.split(",") if p.strip()]
    app = create_app(storage_path=data_path, initial_difficulty=args.difficulty, peers=peers)
    uvicorn.run(app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
