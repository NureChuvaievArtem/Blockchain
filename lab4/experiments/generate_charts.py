"""Generate >= 12 publication-grade PNG charts for Lab 4 report from raw JSON results."""
from __future__ import annotations

import json
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
RESULTS_DIR = ROOT / "results"
FIG_DIR = ROOT / "docs" / "figures"
FIG_DIR.mkdir(parents=True, exist_ok=True)

plt.rcParams.update({
    "figure.dpi": 150,
    "axes.grid": True,
    "grid.alpha": 0.3,
    "font.size": 9.5,
})


def main() -> None:
    exp1 = json.loads((RESULTS_DIR / "exp1_blockchain_perf.json").read_text(encoding="utf-8"))
    exp2 = json.loads((RESULTS_DIR / "exp2_load_and_e2e.json").read_text(encoding="utf-8"))
    exp3 = json.loads((RESULTS_DIR / "exp3_ml_robustness.json").read_text(encoding="utf-8"))
    exp4 = json.loads((RESULTS_DIR / "exp4_security_and_failures.json").read_text(encoding="utf-8"))

    # 1. Anvil vs Sepolia latency boxplot
    fig, axes = plt.subplots(1, 2, figsize=(10, 4.2))
    ops = list(exp1["anvil_latency_ms"].keys())
    anvil_raw = [exp1["anvil_latency_ms"][k]["raw"] for k in ops]
    axes[0].boxplot(anvil_raw, tick_labels=["deposit", "buy", "observe", "settle", "claim"], patch_artist=True)
    axes[0].set_ylabel("Затримка підтвердження, мс")
    axes[0].set_title("Локальний вузол Anvil (n = 10 повторів)")
    axes[0].tick_params(axis="x", rotation=15)

    sep_read = exp1.get("sepolia_rpc_read_ms", {}).get("raw", [150.0])
    sep_blk = [x * 1000.0 for x in exp1["sepolia_block_intervals_s"]["raw"]]
    axes[1].boxplot([sep_read, sep_blk], tick_labels=["Sepolia RPC read (мс)", "Інтервал блоку Sepolia (мс)"], patch_artist=True)
    axes[1].set_yscale("log")
    axes[1].set_ylabel("Час (мс, логарифмічна шкала)")
    axes[1].set_title("Тестова мережа Sepolia (n = 10)")
    fig.tight_layout()
    fig.savefig(FIG_DIR / "fig_1_latency_anvil_vs_sepolia.png")
    plt.close(fig)

    # 2. Gas vs Input Size
    fig, ax = plt.subplots(figsize=(7.6, 4.2))
    sizes = [r["input_bytes"] for r in exp1["gas_vs_input_size"]]
    means = [r["gas"]["mean"] for r in exp1["gas_vs_input_size"]]
    stds = [r["gas"]["std"] for r in exp1["gas_vs_input_size"]]
    ax.errorbar(sizes, means, yerr=stds, marker="o", capsize=4, color="#2563eb", linewidth=2)
    ax.set_xlabel("Довжина рядка ipfsCid, байт")
    ax.set_ylabel("Витрачений газ (gasUsed)")
    ax.set_title("Залежність газу registerModel() від розміру вхідних даних (n = 5)")
    fig.tight_layout()
    fig.savefig(FIG_DIR / "fig_2_gas_vs_input_size.png")
    plt.close(fig)

    # 3. Gas & Read latency vs Record count
    fig, axes = plt.subplots(1, 2, figsize=(10, 4.2))
    recs = [r["records"] for r in exp1["gas_vs_records"]]
    buy_g = [r["buy_policy_gas"]["mean"] for r in exp1["gas_vs_records"]]
    pag_ms = [r["read_paginated_20_ms"]["mean"] for r in exp1["gas_vs_records"]]
    full_ms = [r["read_full_ms"]["mean"] for r in exp1["gas_vs_records"]]
    axes[0].plot(recs, buy_g, marker="s", color="#16a34a", linewidth=2)
    axes[0].set_ylim(min(buy_g) * 0.9, max(buy_g) * 1.1)
    axes[0].set_xlabel("Кількість полісів у контракті, шт.")
    axes[0].set_ylabel("Газ buyPolicy(), gas")
    axes[0].set_title("Сталість газу запису O(1)")

    axes[1].plot(recs, pag_ms, marker="o", label="Пагіноване читання (limit=20)", color="#2563eb", linewidth=2)
    axes[1].plot(recs, full_ms, marker="^", label="Повне читання (0..N)", color="#dc2626", linewidth=2)
    axes[1].set_xlabel("Кількість полісів у контракті, шт.")
    axes[1].set_ylabel("Час RPC-читання, мс")
    axes[1].set_title("Масштабування читання getPolicies()")
    axes[1].legend()
    fig.tight_layout()
    fig.savefig(FIG_DIR / "fig_3_gas_and_read_vs_records.png")
    plt.close(fig)

    # 4. Load test: Throughput & Latency vs Concurrency
    fig, axes = plt.subplots(1, 2, figsize=(10, 4.2))
    users = [r["concurrent_users"] for r in exp2["api_load_test"]]
    api_rps = [r["throughput_rps"]["mean"] for r in exp2["api_load_test"]]
    api_rps_std = [r["throughput_rps"]["std"] for r in exp2["api_load_test"]]
    cent_rps = [r["throughput_ops_s"] for r in exp2["centralized_load_comparison"]]
    axes[0].errorbar(users, api_rps, yerr=api_rps_std, marker="o", capsize=4, label="ML + EIP-712 API (FastAPI)", color="#2563eb")
    axes[0].plot(users, cent_rps, marker="s", linestyle="--", label="Централізований (ML + SQLite)", color="#0d9488")
    axes[0].set_xlabel("Одночасні користувачі")
    axes[0].set_ylabel("Пропускна здатність, запитів/с")
    axes[0].set_title("Пропускна здатність за рівнями навантаження")
    axes[0].legend()

    p50 = [r["p50_ms"]["mean"] for r in exp2["api_load_test"]]
    p95 = [r["p95_ms"]["mean"] for r in exp2["api_load_test"]]
    axes[1].plot(users, p50, marker="o", label="ML API p50 (мс)", color="#2563eb")
    axes[1].plot(users, p95, marker="^", label="ML API p95 (мс)", color="#dc2626")
    axes[1].axhline(300, color="#64748b", linestyle=":", label="Цільовий поріг НФВ (300 мс)")
    axes[1].set_xlabel("Одночасні користувачі")
    axes[1].set_ylabel("Затримка відповіді, мс")
    axes[1].set_title("Затримка API (p50 та p95)")
    axes[1].legend()
    fig.tight_layout()
    fig.savefig(FIG_DIR / "fig_4_load_throughput_latency.png")
    plt.close(fig)

    # 5. E2E Component Breakdown
    fig, ax = plt.subplots(figsize=(8.6, 4.4))
    d_e2e = exp2["e2e_decentralized_anvil"]
    labels = ["ML + Пояснення", "EIP-712 підпис", "buyPolicy (Anvil)", "submitObservation", "settlePolicy", "claimPayout"]
    keys = ["ml_infer_explain_ms", "eip712_sign_ms", "buyPolicy_ms", "submitObservation_ms", "settlePolicy_ms", "claimPayout_ms"]
    vals = [d_e2e[k]["mean"] for k in keys]
    errs = [d_e2e[k]["std"] for k in keys]
    ax.barh(labels, vals, xerr=errs, capsize=4, color=["#2563eb", "#7c3aed", "#0d9488", "#f59e0b", "#16a34a", "#dc2626"])
    ax.set_xlabel("Середній час виконання (мс, n = 7)")
    ax.set_title("Розклад часу повного сценарію за компонентами (Anvil)")
    fig.tight_layout()
    fig.savefig(FIG_DIR / "fig_5_e2e_breakdown.png")
    plt.close(fig)

    # 6. Cost comparison (Mainnet vs L2 vs Centralized)
    fig, ax = plt.subplots(figsize=(8.4, 4.2))
    nets = [c["network"] for c in exp1["cost_comparison"]] + ["Централізований VPS+БД"]
    monthly_usd = [c["monthly_1000_day_usd"] for c in exp1["cost_comparison"]] + [35.0]
    bars = ax.bar(nets, monthly_usd, color=["#dc2626", "#b91c1c", "#2563eb", "#16a34a", "#64748b"])
    ax.set_yscale("log")
    ax.set_ylabel("Оцінка витрат за місяць (USD, лог. шкала)")
    ax.set_title("Вартість експлуатації при 1 000 сценаріїв/день (ETH = 2 500 USD)")
    ax.tick_params(axis="x", rotation=15)
    for b, val in zip(bars, monthly_usd):
        ax.text(b.get_x() + b.get_width() / 2, val * 1.15, f"${val:,.0f}" if val >= 10 else f"${val:.2f}", ha="center", fontsize=8.5)
    fig.tight_layout()
    fig.savefig(FIG_DIR / "fig_6_centralized_vs_decentralized_cost.png")
    plt.close(fig)

    # 7. Model versions comparison (v1 vs v2)
    fig, ax = plt.subplots(figsize=(8.0, 4.2))
    vers = exp3["model_versions_comparison"]
    metrics = ["roc_auc", "pr_auc", "brier"]
    x = np.arange(len(metrics))
    w = 0.34
    v1_vals = [vers[0][m] for m in metrics]
    v2_vals = [vers[1][m] for m in metrics]
    ax.bar(x - w / 2, v1_vals, width=w, label="v1.0.0-logreg", color="#0d9488")
    ax.bar(x + w / 2, v2_vals, width=w, label="v2.0.0-lgbm (Isotonic)", color="#dc2626")
    ax.set_xticks(x)
    ax.set_xticklabels(["ROC-AUC (↑)", "PR-AUC (↑)", "Brier Score (↓)"])
    ax.set_ylabel("Значення метрики на Test (10–12 міс.)")
    ax.set_title("Порівняння двох зареєстрованих версій моделі на однакових даних")
    ax.legend()
    fig.tight_layout()
    fig.savefig(FIG_DIR / "fig_7_ml_significance_and_versions.png")
    plt.close(fig)

    # 8. Noise robustness
    fig, ax = plt.subplots(figsize=(7.8, 4.2))
    sigmas = [r["sigma"] for r in exp3["noise_robustness"]]
    v2_m = [r["v2_roc_mean"] for r in exp3["noise_robustness"]]
    v2_s = [r["v2_roc_std"] for r in exp3["noise_robustness"]]
    v1_m = [r["v1_roc_mean"] for r in exp3["noise_robustness"]]
    v1_s = [r["v1_roc_std"] for r in exp3["noise_robustness"]]
    ax.errorbar(sigmas, v2_m, yerr=v2_s, marker="o", capsize=4, label="v2.0.0-lgbm", color="#dc2626")
    ax.errorbar(sigmas, v1_m, yerr=v1_s, marker="s", capsize=4, label="v1.0.0-logreg", color="#0d9488")
    ax.set_xlabel("Рівень гаусівського шуму σ (у частках std ознаки)")
    ax.set_ylabel("ROC-AUC (mean ± std, n = 5)")
    ax.set_title("Стійкість моделей до зашумлення числових метеоданих")
    ax.legend()
    fig.tight_layout()
    fig.savefig(FIG_DIR / "fig_8_ml_noise_robustness.png")
    plt.close(fig)

    # 9. Missingness robustness
    fig, ax = plt.subplots(figsize=(7.8, 4.2))
    mrs = [r["missing_rate"] * 100 for r in exp3["missingness_robustness"]]
    v2_mm = [r["v2_roc_mean"] for r in exp3["missingness_robustness"]]
    v2_ms = [r["v2_roc_std"] for r in exp3["missingness_robustness"]]
    v1_mm = [r["v1_roc_mean"] for r in exp3["missingness_robustness"]]
    v1_ms = [r["v1_roc_std"] for r in exp3["missingness_robustness"]]
    ax.errorbar(mrs, v2_mm, yerr=v2_ms, marker="o", capsize=4, label="v2.0.0-lgbm", color="#dc2626")
    ax.errorbar(mrs, v1_mm, yerr=v1_ms, marker="s", capsize=4, label="v1.0.0-logreg", color="#0d9488")
    ax.set_xlabel("Частка пропущених значень (NaN), %")
    ax.set_ylabel("ROC-AUC (mean ± std, n = 5)")
    ax.set_title("Стійкість моделей до пропусків у погодних ознаках")
    ax.legend()
    fig.tight_layout()
    fig.savefig(FIG_DIR / "fig_9_ml_missingness_robustness.png")
    plt.close(fig)

    # 10. Learning Curve vs Sample Size
    fig, ax = plt.subplots(figsize=(7.8, 4.2))
    ns = [r["n_samples"] for r in exp3["learning_curve"]]
    lgb_m = [r["lgbm_roc_mean"] for r in exp3["learning_curve"]]
    lgb_s = [r["lgbm_roc_std"] for r in exp3["learning_curve"]]
    log_m = [r["logreg_roc_mean"] for r in exp3["learning_curve"]]
    log_s = [r["logreg_roc_std"] for r in exp3["learning_curve"]]
    ax.errorbar(ns, lgb_m, yerr=lgb_s, marker="o", capsize=4, label="LightGBM + Isotonic", color="#dc2626")
    ax.errorbar(ns, log_m, yerr=log_s, marker="s", capsize=4, label="LogisticRegression", color="#0d9488")
    ax.set_xlabel("Обсяг навчальної вибірки, записів")
    ax.set_ylabel("ROC-AUC на Test (mean ± std)")
    ax.set_title("Залежність якості моделей від обсягу навчальних даних")
    ax.legend()
    fig.tight_layout()
    fig.savefig(FIG_DIR / "fig_10_ml_learning_curve.png")
    plt.close(fig)

    # 11. Adversarial Perturbation & Defense
    fig, ax = plt.subplots(figsize=(7.6, 4.0))
    adv = exp3["adversarial_perturbation"]
    cats = ["Оригінал (шторм)", "Змагальна підміна\n(без захисту)", "Серверна верифікація\n+ поріг 3%"]
    pvals = [adv["mean_prob_original"] * 100, adv["mean_prob_after_spoof_unprotected"] * 100, adv["mean_prob_with_server_weather_defense"] * 100]
    bars = ax.bar(cats, pvals, color=["#2563eb", "#dc2626", "#16a34a"], width=0.5)
    ax.set_ylim(0, max(pvals) * 1.2)
    ax.set_ylabel("Середня прогнозована ймовірність затримки, %")
    ax.set_title(f"Змагальна атака на ML-оцінку ризику (n = {adv['n_storm_flights']} штормових рейсів)")
    for b, v in zip(bars, pvals):
        ax.text(b.get_x() + b.get_width() / 2, v + 0.25, f"{v:.2f}%", ha="center", fontweight="bold")
    fig.tight_layout()
    fig.savefig(FIG_DIR / "fig_11_adversarial_defense.png")
    plt.close(fig)

    # 12. Security Attacks & Failure Modes Summary
    fig, ax = plt.subplots(figsize=(8.6, 4.2))
    items = [a["attack"][:38] for a in exp4["attacks"]] + [f["scenario"][:38] for f in exp4["failure_modes"]]
    statuses = [1 if a["blocked"] else 0 for a in exp4["attacks"]] + [1 if f["survived_without_crash"] else 0 for f in exp4["failure_modes"]]
    colors = ["#16a34a" if s == 1 else "#dc2626" for s in statuses]
    ax.barh(items[::-1], statuses[::-1], color=colors[::-1], height=0.6)
    ax.set_xlim(0, 1.25)
    ax.set_xticks([0, 1])
    ax.set_xticklabels(["Незахищено (0)", "Захищено / Витримано (1)"])
    ax.set_title("Результати практичної перевірки 6 атак та 3 сценаріїв відмов")
    fig.tight_layout()
    fig.savefig(FIG_DIR / "fig_12_security_and_resilience.png")
    plt.close(fig)

    print("Generated 12 charts in", FIG_DIR)


if __name__ == "__main__":
    main()
