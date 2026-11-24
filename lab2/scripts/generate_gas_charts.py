"""Generates gas bar chart and Ethereum L1 vs L2 cost comparison chart for Lab 2."""
from pathlib import Path
import matplotlib.pyplot as plt
import numpy as np

FIG_DIR = Path(__file__).resolve().parent.parent / "docs" / "figures"
FIG_DIR.mkdir(parents=True, exist_ok=True)
plt.rcParams["figure.dpi"] = 180


def main() -> None:
    # 1. Median gas by state-changing function (from forge test --gas-report)
    funcs = [
        "buyPolicy",
        "registerModel",
        "submitObservation",
        "settlePolicy",
        "withdrawLiquidity",
        "resolveDispute",
        "depositLiquidity",
        "markDisputed",
        "claimPayout",
        "openDispute",
        "replaceOracle",
    ]
    gas_vals = [
        195150,
        142315,
        67394,
        61304,
        56349,
        50846,
        46554,
        30133,
        28688,
        27621,
        24533,
    ]

    fig, ax = plt.subplots(figsize=(9.5, 4.8))
    y_pos = np.arange(len(funcs))
    colors = ["#dc2626" if g > 100000 else "#2563eb" for g in gas_vals]
    bars = ax.barh(y_pos, gas_vals, color=colors, height=0.62)
    ax.set_yticks(y_pos)
    ax.set_yticklabels(funcs)
    ax.invert_yaxis()
    ax.set_xlabel("Медіанні витрати газу (gas)")
    ax.set_title("Витрати газу за основними функціями смарт-контрактів")
    for bar, val in zip(bars, gas_vals):
        ax.text(bar.get_width() + 2500, bar.get_y() + bar.get_height() / 2, f"{val:,}", va="center", fontsize=8.8)
    ax.set_xlim(0, max(gas_vals) * 1.18)
    fig.tight_layout()
    fig.savefig(FIG_DIR / "gas_by_function.png")
    plt.close(fig)

    # 2. Main scenario total gas = deposit(46554) + buy(195150) + 2*obs(134788) + settle(61304) + claim(28688) = 466,484 gas
    scenario_gas = 466484
    eth_usd = 2500.0
    matic_usd = 0.50

    networks = [
        "Ethereum L1\n(20 Gwei)",
        "Ethereum L1\n(5 Gwei)",
        "Arbitrum One\n(0.02 Gwei)",
        "Optimism / Base\n(0.01 Gwei + L1 data)",
        "Polygon PoS\n(30 Gwei POL)",
    ]
    costs_usd = [
        scenario_gas * 20e-9 * eth_usd,
        scenario_gas * 5e-9 * eth_usd,
        scenario_gas * 0.02e-9 * eth_usd + 0.012,
        scenario_gas * 0.01e-9 * eth_usd + 0.010,
        scenario_gas * 30e-9 * matic_usd,
    ]

    fig, ax = plt.subplots(figsize=(9, 4.4))
    bar_colors = ["#dc2626", "#f59e0b", "#16a34a", "#0d9488", "#7c3aed"]
    bars = ax.bar(networks, costs_usd, color=bar_colors, width=0.55)
    ax.set_ylabel("Вартість повного сценарію, USD")
    ax.set_title("Порівняння вартості головного сценарію (466 484 gas): Ethereum L1 vs L2")
    for bar, val in zip(bars, costs_usd):
        ax.text(
            bar.get_x() + bar.get_width() / 2,
            bar.get_height() + 0.4,
            f"${val:.3f}",
            ha="center",
            fontsize=9.5,
            fontweight="bold",
        )
    ax.set_ylim(0, max(costs_usd) * 1.18)
    fig.tight_layout()
    fig.savefig(FIG_DIR / "l2_cost_comparison.png")
    plt.close(fig)
    print("Generated gas_by_function.png and l2_cost_comparison.png")


if __name__ == "__main__":
    main()
