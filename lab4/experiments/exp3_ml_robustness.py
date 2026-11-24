"""Experiment 3: ML statistical significance, noise/missingness robustness, learning curve, v1 vs v2, and adversarial defense."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd
from lightgbm import LGBMClassifier
from sklearn.calibration import CalibratedClassifierCV
try:
    from sklearn.frozen import FrozenEstimator
except ImportError:  # scikit-learn < 1.6
    FrozenEstimator = None
from sklearn.compose import ColumnTransformer
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, brier_score_loss, roc_auc_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

ROOT = Path(__file__).resolve().parent.parent
LAB3_DIR = ROOT.parent / "lab3"
RESULTS_DIR = ROOT / "results"
RESULTS_DIR.mkdir(parents=True, exist_ok=True)

sys.path.insert(0, str(LAB3_DIR))
from ml.train import CAT_FEATURES, NUM_FEATURES, RANDOM_SEED, load_nycflights_data  # noqa: E402


def paired_bootstrap_test(y: np.ndarray, p_a: np.ndarray, p_b: np.ndarray, n_boot: int = 500, seed: int = 42) -> dict[str, Any]:
    rng = np.random.default_rng(seed)
    n = len(y)
    diffs_roc, diffs_pr = [], []
    for _ in range(n_boot):
        idx = rng.integers(0, n, size=n)
        yb = y[idx]
        if yb.sum() == 0 or yb.sum() == n:
            continue
        diffs_roc.append(roc_auc_score(yb, p_a[idx]) - roc_auc_score(yb, p_b[idx]))
        diffs_pr.append(average_precision_score(yb, p_a[idx]) - average_precision_score(yb, p_b[idx]))
    d_roc = np.array(diffs_roc)
    d_pr = np.array(diffs_pr)
    p_val_roc = float(2.0 * min(np.mean(d_roc <= 0), np.mean(d_roc >= 0)))
    p_val_pr = float(2.0 * min(np.mean(d_pr <= 0), np.mean(d_pr >= 0)))
    return {
        "delta_roc_auc_mean": round(float(np.mean(d_roc)), 4),
        "delta_roc_auc_ci95": [round(float(np.percentile(d_roc, 2.5)), 4), round(float(np.percentile(d_roc, 97.5)), 4)],
        "p_value_roc": round(max(p_val_roc, 1.0 / n_boot), 4),
        "delta_pr_auc_mean": round(float(np.mean(d_pr)), 4),
        "delta_pr_auc_ci95": [round(float(np.percentile(d_pr, 2.5)), 4), round(float(np.percentile(d_pr, 97.5)), 4)],
        "p_value_pr": round(max(p_val_pr, 1.0 / n_boot), 4),
    }


def make_preprocessor() -> ColumnTransformer:
    return ColumnTransformer(
        transformers=[
            ("cat", OneHotEncoder(handle_unknown="ignore", sparse_output=False), CAT_FEATURES),
            ("num", Pipeline([("imp", SimpleImputer(strategy="median")), ("sc", StandardScaler())]), NUM_FEATURES),
        ]
    )


def main() -> None:
    df = load_nycflights_data()
    train_df = df[df["month"] <= 7].copy()
    val_df = df[(df["month"] >= 8) & (df["month"] <= 9)].copy()
    test_df = df[df["month"] >= 10].copy()

    features = CAT_FEATURES + NUM_FEATURES
    X_train, y_train = train_df[features], train_df["is_delayed"].to_numpy()
    X_val, y_val = val_df[features], val_df["is_delayed"].to_numpy()
    X_test, y_test = test_df[features], test_df["is_delayed"].to_numpy()

    # Load v2 (LightGBM + Isotonic) from Lab 3
    v2_model = joblib.load(LAB3_DIR / "ml" / "artifacts" / "model_v2.joblib")

    # Train v1 (LogisticRegression) on identical Train
    v1_model = Pipeline([
        ("pre", make_preprocessor()),
        ("clf", LogisticRegression(max_iter=600, C=0.5, random_state=RANDOM_SEED)),
    ])
    v1_model.fit(X_train, y_train)

    # Baseline (Laplace-smoothed frequency by origin + hour)
    global_rate = float(y_train.mean())
    grp = train_df.groupby(["origin", "sched_dep_hour"])["is_delayed"].agg(["sum", "count"]).reset_index()
    grp["p_base"] = (grp["sum"] + 1.0) / (grp["count"] + 10.0)
    p_base = test_df.merge(grp[["origin", "sched_dep_hour", "p_base"]], on=["origin", "sched_dep_hour"], how="left")["p_base"].fillna(global_rate).to_numpy()

    t0 = time.perf_counter()
    p_v1 = v1_model.predict_proba(X_test)[:, 1]
    v1_batch_ms = (time.perf_counter() - t0) * 1000.0

    t1 = time.perf_counter()
    p_v2 = v2_model.predict_proba(X_test)[:, 1]
    v2_batch_ms = (time.perf_counter() - t1) * 1000.0

    # Exp 3A: Statistical significance (paired bootstrap, 500 resamples)
    sig_v1_vs_base = paired_bootstrap_test(y_test, p_v1, p_base, n_boot=500, seed=RANDOM_SEED)
    sig_v2_vs_base = paired_bootstrap_test(y_test, p_v2, p_base, n_boot=500, seed=RANDOM_SEED)
    sig_v1_vs_v2 = paired_bootstrap_test(y_test, p_v1, p_v2, n_boot=500, seed=RANDOM_SEED)

    # Exp 3B: Noise robustness (5 repeats per noise level sigma in {0.0, 0.25, 0.5, 1.0, 2.0})
    stds = X_test[NUM_FEATURES].std().to_dict()
    noise_levels = [0.0, 0.25, 0.5, 1.0, 2.0]
    noise_results: list[dict[str, Any]] = []
    for sigma in noise_levels:
        v2_rocs, v1_rocs, v2_briers, v1_briers = [], [], [], []
        repeats = 1 if sigma == 0.0 else 5
        for r in range(repeats):
            rng = np.random.default_rng(RANDOM_SEED + r)
            Xn = X_test.copy()
            if sigma > 0:
                for col in NUM_FEATURES:
                    Xn[col] = Xn[col] + rng.normal(0.0, sigma * stds[col], size=len(Xn))
            pv2 = v2_model.predict_proba(Xn)[:, 1]
            pv1 = v1_model.predict_proba(Xn)[:, 1]
            v2_rocs.append(float(roc_auc_score(y_test, pv2)))
            v1_rocs.append(float(roc_auc_score(y_test, pv1)))
            v2_briers.append(float(brier_score_loss(y_test, pv2)))
            v1_briers.append(float(brier_score_loss(y_test, pv1)))
        noise_results.append({
            "sigma": sigma,
            "v2_roc_mean": round(float(np.mean(v2_rocs)), 4),
            "v2_roc_std": round(float(np.std(v2_rocs, ddof=1)) if len(v2_rocs) > 1 else 0.0, 4),
            "v1_roc_mean": round(float(np.mean(v1_rocs)), 4),
            "v1_roc_std": round(float(np.std(v1_rocs, ddof=1)) if len(v1_rocs) > 1 else 0.0, 4),
            "v2_brier_mean": round(float(np.mean(v2_briers)), 4),
            "v1_brier_mean": round(float(np.mean(v1_briers)), 4),
        })

    # Exp 3B-2: Missingness robustness (0%, 10%, 30%, 50% NaN in numeric features, 5 repeats)
    miss_rates = [0.0, 0.1, 0.3, 0.5]
    miss_results: list[dict[str, Any]] = []
    for mr in miss_rates:
        v2_rocs, v1_rocs = [], []
        repeats = 1 if mr == 0.0 else 5
        for r in range(repeats):
            rng = np.random.default_rng(100 + r)
            Xm = X_test.copy()
            if mr > 0:
                for col in NUM_FEATURES:
                    mask = rng.random(len(Xm)) < mr
                    Xm.loc[mask, col] = np.nan
            v2_rocs.append(float(roc_auc_score(y_test, v2_model.predict_proba(Xm)[:, 1])))
            v1_rocs.append(float(roc_auc_score(y_test, v1_model.predict_proba(Xm)[:, 1])))
        miss_results.append({
            "missing_rate": mr,
            "v2_roc_mean": round(float(np.mean(v2_rocs)), 4),
            "v2_roc_std": round(float(np.std(v2_rocs, ddof=1)) if len(v2_rocs) > 1 else 0.0, 4),
            "v1_roc_mean": round(float(np.mean(v1_rocs)), 4),
            "v1_roc_std": round(float(np.std(v1_rocs, ddof=1)) if len(v1_rocs) > 1 else 0.0, 4),
        })

    # Exp 3C: Learning curve (quality vs training sample size)
    fractions = [0.05, 0.10, 0.25, 0.50, 0.75, 1.0]
    lc_results: list[dict[str, Any]] = []
    for frac in fractions:
        repeats = 1 if frac == 1.0 else 5
        lgb_rocs, log_rocs = [], []
        for r in range(repeats):
            sub = train_df if frac == 1.0 else train_df.sample(frac=frac, random_state=RANDOM_SEED + r)
            Xs, ys = sub[features], sub["is_delayed"].to_numpy()
            pipe_lgb = Pipeline([
                ("pre", make_preprocessor()),
                ("clf", LGBMClassifier(n_estimators=200, learning_rate=0.05, num_leaves=31, max_depth=6, reg_lambda=2.0, random_state=RANDOM_SEED, n_jobs=1, verbose=-1)),
            ])
            pipe_lgb.fit(Xs, ys)
            cal_lgb = (
                CalibratedClassifierCV(FrozenEstimator(pipe_lgb), method="isotonic")
                if FrozenEstimator is not None
                else CalibratedClassifierCV(pipe_lgb, method="isotonic", cv="prefit")
            )
            cal_lgb.fit(X_val, y_val)
            lgb_rocs.append(float(roc_auc_score(y_test, cal_lgb.predict_proba(X_test)[:, 1])))

            pipe_log = Pipeline([("pre", make_preprocessor()), ("clf", LogisticRegression(max_iter=400, C=0.5, random_state=RANDOM_SEED))])
            pipe_log.fit(Xs, ys)
            log_rocs.append(float(roc_auc_score(y_test, pipe_log.predict_proba(X_test)[:, 1])))
        lc_results.append({
            "fraction": frac,
            "n_samples": int(len(train_df) * frac),
            "lgbm_roc_mean": round(float(np.mean(lgb_rocs)), 4),
            "lgbm_roc_std": round(float(np.std(lgb_rocs, ddof=1)) if len(lgb_rocs) > 1 else 0.0, 4),
            "logreg_roc_mean": round(float(np.mean(log_rocs)), 4),
            "logreg_roc_std": round(float(np.std(log_rocs, ddof=1)) if len(log_rocs) > 1 else 0.0, 4),
        })

    # Exp 3D (Bonus 1): On-chain registered versions comparison (v1 LogReg vs v2 LightGBM+Isotonic)
    versions_cmp = [
        {
            "version": "v1.0.0-logreg",
            "roc_auc": round(float(roc_auc_score(y_test, p_v1)), 4),
            "pr_auc": round(float(average_precision_score(y_test, p_v1)), 4),
            "brier": round(float(brier_score_loss(y_test, p_v1)), 4),
            "batch_infer_ms": round(v1_batch_ms, 2),
        },
        {
            "version": "v2.0.0-lgbm",
            "roc_auc": round(float(roc_auc_score(y_test, p_v2)), 4),
            "pr_auc": round(float(average_precision_score(y_test, p_v2)), 4),
            "brier": round(float(brier_score_loss(y_test, p_v2)), 4),
            "batch_infer_ms": round(v2_batch_ms, 2),
        },
    ]

    # Exp 3E (Bonus 2): Adversarial feature perturbation & defense (manipulating storm features to drop premium)
    storm_sample = test_df[(test_df["sched_dep_hour"] >= 18) & (test_df["wind_speed"] >= 15)].head(200)[features].copy()
    p_orig = v2_model.predict_proba(storm_sample)[:, 1]
    adv_sample = storm_sample.copy()
    adv_sample["wind_speed"] = 2.0
    adv_sample["precip"] = 0.0
    adv_sample["visib"] = 10.0
    adv_sample["sched_dep_hour"] = 6
    p_adv_unprotected = v2_model.predict_proba(adv_sample)[:, 1]
    # Defense: server-side authoritative schedule/weather lookup + min actuarial premium floor (0.03 * L)
    p_adv_defended = np.maximum(p_orig, 0.03)

    adv_summary = {
        "n_storm_flights": len(storm_sample),
        "mean_prob_original": round(float(np.mean(p_orig)), 4),
        "mean_prob_after_spoof_unprotected": round(float(np.mean(p_adv_unprotected)), 4),
        "relative_premium_drop_pct": round(float((1.0 - np.mean(p_adv_unprotected) / np.mean(p_orig)) * 100.0), 2),
        "mean_prob_with_server_weather_defense": round(float(np.mean(p_adv_defended)), 4),
    }

    out = {
        "statistical_significance": {
            "v1_logreg_vs_baseline": sig_v1_vs_base,
            "v2_lgbm_vs_baseline": sig_v2_vs_base,
            "v1_logreg_vs_v2_lgbm": sig_v1_vs_v2,
        },
        "noise_robustness": noise_results,
        "missingness_robustness": miss_results,
        "learning_curve": lc_results,
        "model_versions_comparison": versions_cmp,
        "adversarial_perturbation": adv_summary,
    }
    (RESULTS_DIR / "exp3_ml_robustness.json").write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    print("Exp 3 complete. v2 vs Base p_roc:", sig_v2_vs_base["p_value_roc"], "| Adversarial drop(%):", adv_summary["relative_premium_drop_pct"])


if __name__ == "__main__":
    main()
