"""CLI client for managing a running blockchain node via its REST API."""

from __future__ import annotations

import argparse
import json
import sys

import httpx


def _print_json(data: object) -> None:
    print(json.dumps(data, indent=2, ensure_ascii=False))


def main() -> None:
    parser = argparse.ArgumentParser(description="CLI for Custom Blockchain Node")
    parser.add_argument("--node", default="http://127.0.0.1:5001", help="Node base URL")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("wallet-new", help="Generate a new wallet")

    p_send = sub.add_parser("send", help="Send a signed transaction")
    p_send.add_argument("--private-key", required=True)
    p_send.add_argument("--public-key", required=True)
    p_send.add_argument("--to", required=True, dest="recipient")
    p_send.add_argument("--amount", type=int, required=True)
    p_send.add_argument("--fee", type=int, default=0)
    p_send.add_argument("--nonce", type=int, default=None)

    p_mine = sub.add_parser("mine", help="Mine a new block")
    p_mine.add_argument("--miner", required=True)

    sub.add_parser("chain", help="Print the full blockchain")

    p_bal = sub.add_parser("balance", help="Check address balance and nonce")
    p_bal.add_argument("--address", required=True)

    sub.add_parser("validate", help="Validate the node's chain")

    p_peer = sub.add_parser("add-peer", help="Add a peer URL")
    p_peer.add_argument("--peer", required=True)

    sub.add_parser("sync", help="Synchronize chain with peers")

    args = parser.parse_args()
    base = args.node.rstrip("/")

    try:
        if args.cmd == "wallet-new":
            resp = httpx.post(f"{base}/wallet/new", timeout=5.0)
        elif args.cmd == "send":
            payload = {
                "private_key": args.private_key,
                "public_key": args.public_key,
                "recipient": args.recipient,
                "amount": args.amount,
                "fee": args.fee,
                "nonce": args.nonce,
            }
            resp = httpx.post(f"{base}/tx", json=payload, timeout=5.0)
        elif args.cmd == "mine":
            resp = httpx.post(f"{base}/mine", json={"miner_address": args.miner}, timeout=30.0)
        elif args.cmd == "chain":
            resp = httpx.get(f"{base}/chain", timeout=5.0)
        elif args.cmd == "balance":
            resp = httpx.get(f"{base}/balance/{args.address}", timeout=5.0)
        elif args.cmd == "validate":
            resp = httpx.get(f"{base}/validate", timeout=5.0)
        elif args.cmd == "add-peer":
            resp = httpx.post(f"{base}/peers/add", json={"peer_url": args.peer}, timeout=5.0)
        elif args.cmd == "sync":
            resp = httpx.post(f"{base}/sync", timeout=10.0)
        else:
            sys.exit(1)

        _print_json(resp.json())
        if resp.status_code >= 400:
            sys.exit(1)
    except httpx.HTTPError as exc:
        print(f"HTTP error: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
