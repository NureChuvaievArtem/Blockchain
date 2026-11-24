"""Live 3-node network synchronization and fork-resolution demonstration."""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx


def _wait_ready(url: str, timeout: float = 10.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            r = httpx.get(f"{url}/health", timeout=1.0)
            if r.status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.2)
    raise RuntimeError(f"Node {url} did not become ready in time")


def main() -> None:
    tmp_dir = Path(tempfile.mkdtemp(prefix="bc_fork_demo_"))
    ports = [5011, 5012, 5013]
    urls = [f"http://127.0.0.1:{p}" for p in ports]
    procs: list[subprocess.Popen[bytes]] = []

    try:
        for i, port in enumerate(ports):
            peers = ",".join(u for j, u in enumerate(urls) if j != i)
            cmd = [
                sys.executable,
                "-m",
                "src.node",
                "--port",
                str(port),
                "--difficulty",
                "2",
                "--data",
                str(tmp_dir / f"node_{port}.json"),
                "--peers",
                peers,
            ]
            procs.append(
                subprocess.Popen(
                    cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            )

        for u in urls:
            _wait_ready(u)
        print("1. All 3 nodes started and healthy:", urls)

        alice = httpx.post(f"{urls[0]}/wallet/new").json()
        bob = httpx.post(f"{urls[0]}/wallet/new").json()
        miner3 = httpx.post(f"{urls[2]}/wallet/new").json()

        # Mine block 1 on Node 1 -> broadcasts to Node 2 and Node 3
        httpx.post(f"{urls[0]}/mine", json={"miner_address": alice["address"]}).raise_for_status()
        lengths = [httpx.get(f"{u}/health").json()["length"] for u in urls]
        print(f"2. After mining block 1 on Node 1, chain lengths = {lengths}")

        # Isolate Node 3 to create a network partition
        httpx.post(f"{urls[2]}/peers/isolate", json={"isolated": True}).raise_for_status()
        print("3. Node 3 isolated from the network.")

        # On partition A (Node 1 + 2): send tx and mine 1 block
        tx_res = httpx.post(
            f"{urls[0]}/tx",
            json={
                "private_key": alice["private_key"],
                "public_key": alice["public_key"],
                "recipient": bob["address"],
                "amount": 15,
                "fee": 2,
            },
        ).json()
        tx_hash = tx_res["tx_hash"]
        httpx.post(f"{urls[0]}/mine", json={"miner_address": alice["address"]}).raise_for_status()

        # On partition B (Node 3): mine 2 blocks (higher cumulative work)
        httpx.post(f"{urls[2]}/mine", json={"miner_address": miner3["address"]}).raise_for_status()
        httpx.post(f"{urls[2]}/mine", json={"miner_address": miner3["address"]}).raise_for_status()

        state_before = [
            (u, httpx.get(f"{u}/health").json()["length"], httpx.get(f"{u}/health").json()["total_work"])
            for u in urls
        ]
        print("4. Fork state before reconnect (url, length, total_work):")
        for item in state_before:
            print(f"   {item}")

        # Reconnect Node 3 and sync Node 1 & Node 2
        httpx.post(f"{urls[2]}/peers/isolate", json={"isolated": False}).raise_for_status()
        sync1 = httpx.post(f"{urls[0]}/sync").json()
        sync2 = httpx.post(f"{urls[1]}/sync").json()
        print(f"5. Sync results: Node1={sync1}, Node2={sync2}")

        mempool1 = httpx.get(f"{urls[0]}/mempool").json()
        recovered = any(tx["sender"] == alice["address"] for tx in mempool1["transactions"])
        print(f"6. Node 1 mempool count after reorg = {mempool1['count']}, orphaned tx recovered = {recovered} ({tx_hash[:16]}...)")

    finally:
        for p in procs:
            p.terminate()
        for p in procs:
            try:
                p.wait(timeout=3)
            except subprocess.TimeoutExpired:
                p.kill()
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
