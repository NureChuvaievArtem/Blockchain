"""Benchmark PoW mining time across multiple difficulty levels and plot log-scale results."""

from __future__ import annotations

import statistics
import time
from pathlib import Path

import matplotlib.pyplot as plt

from src.block import Block, BlockHeader
from src.merkle import compute_merkle_root
from src.transaction import Transaction


def benchmark(difficulties: list[int], runs_per_level: int = 10) -> dict[int, list[float]]:
    results: dict[int, list[float]] = {}
    merkle = compute_merkle_root([Transaction.create_coinbase("miner", 50, 1).tx_hash()])

    for diff in difficulties:
        times: list[float] = []
        for run in range(runs_per_level):
            header = BlockHeader(
                index=run + 1,
                timestamp=round(time.time(), 6),
                previous_hash="0" * 64,
                merkle_root=merkle,
                difficulty=diff,
                nonce=0,
            )
            block = Block(header=header, transactions=[])
            t0 = time.perf_counter()
            block.mine()
            dt = time.perf_counter() - t0
            times.append(dt)
        results[diff] = times
        mean_t = statistics.mean(times)
        std_t = statistics.stdev(times) if len(times) > 1 else 0.0
        print(
            f"Difficulty {diff}: mean={mean_t:.5f}s, std={std_t:.5f}s, "
            f"min={min(times):.5f}s, max={max(times):.5f}s"
        )
    return results


def plot_results(results: dict[int, list[float]], output_path: Path) -> None:
    diffs = sorted(results.keys())
    means = [statistics.mean(results[d]) for d in diffs]
    mins = [means[i] - min(results[d]) for i, d in enumerate(diffs)]
    maxs = [max(results[d]) - means[i] for i, d in enumerate(diffs)]

    fig, ax = plt.subplots(figsize=(8, 5))
    ax.errorbar(
        diffs,
        means,
        yerr=[mins, maxs],
        fmt="o-",
        capsize=5,
        linewidth=2,
        markersize=7,
        color="#1f77b4",
        ecolor="#d62728",
        label="Середній час ± (min/max)",
    )
    ax.set_yscale("log")
    ax.set_xticks(diffs)
    ax.set_xlabel("Складність (кількість початкових шістнадцяткових нулів)", fontsize=11)
    ax.set_ylabel("Час майнінгу, с (логарифмічна шкала)", fontsize=11)
    ax.set_title("Залежність часу майнінгу Proof of Work від складності", fontsize=12)
    ax.grid(True, which="both", linestyle="--", alpha=0.5)
    ax.legend()

    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.tight_layout()
    fig.savefig(output_path, dpi=200)
    plt.close(fig)
    print(f"Saved plot to {output_path}")


if __name__ == "__main__":
    data = benchmark([2, 3, 4, 5], runs_per_level=10)
    plot_results(data, Path("docs/mining_experiment.png"))
