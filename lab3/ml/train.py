"""Reproducible ML training, hyperparameter tuning, calibration, and evaluation pipeline (Lab 3)."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import time
from pathlib import Path

import joblib
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import seaborn as sns
from lightgbm import LGBMClassifier
from sklearn.calibration import CalibratedClassifierCV, calibration_curve
try:
    from sklearn.frozen import FrozenEstimator
except ImportError:  # scikit-learn < 1.6
    FrozenEstimator = None
from sklearn.compose import ColumnTransformer
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    average_precision_score,
    brier_score_loss,
    confusion_matrix,
    f1_score,
    log_loss,
    precision_recall_curve,
    roc_auc_score,
    roc_curve,
)
from sklearn.neural_network import MLPClassifier
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

RANDOM_SEED = 42
np.random.seed(RANDOM_SEED)

BASE_DIR = Path(__file__).resolve().parent.parent
ART_DIR = BASE_DIR / "ml" / "artifacts"
FIG_DIR = BASE_DIR / "docs" / "figures"
ART_DIR.mkdir(parents=True, exist_ok=True)
FIG_DIR.mkdir(parents=True, exist_ok=True)

sns.set_theme(style="whitegrid", font_scale=1.0)
plt.rcParams["figure.dpi"] = 180
plt.rcParams["axes.unicode_minus"] = False

CAT_FEATURES = ["origin", "carrier", "month", "day_of_week", "sched_dep_hour"]
NUM_FEATURES = ["distance", "temp", "wind_speed", "precip", "visib", "pressure", "hourly_congestion"]
ALL_FEATURES = CAT_FEATURES + NUM_FEATURES


def load_nycflights_data() -> pd.DataFrame:
    """Loads nycflights13 flights + hourly weather joined strictly on pre-departure schedule."""
    spec = importlib.util.find_spec("nycflights13")
    pkg_dir = Path(spec.origin).parent / "data"

    flights_df = None
    for name in ("flights.csv.gz", "flights.csv.zip", "flights.csv"):
        p = pkg_dir / name
        if p.exists():
            flights_df = pd.read_csv(p)
            break
    if flights_df is None:
        raise FileNotFoundError("flights dataset not found in nycflights13")

    weather_df = None
    for name in ("weather.csv.gz", "weather.csv.zip", "weather.csv"):
        p = pkg_dir / name
        if p.exists():
            weather_df = pd.read_csv(p)
            break

    df = flights_df.dropna(subset=["arr_delay"]).copy()
    df["is_delayed"] = (df["arr_delay"] >= 60).astype(int)
    df["sched_dep_hour"] = (df["sched_dep_time"] // 100).clip(0, 23).astype(int)
    df["date"] = pd.to_datetime(df[["year", "month", "day"]])
    df["day_of_week"] = df["date"].dt.dayofweek.astype(int)

    # Pre-departure scheduled airport congestion (known from published flight schedule)
    cong = (
        df.groupby(["origin", "year", "month", "day", "sched_dep_hour"])["flight"]
        .transform("count")
        .astype(float)
    )
    df["hourly_congestion"] = cong

    if weather_df is not None:
        w = weather_df[["origin", "year", "month", "day", "hour", "temp", "wind_speed", "precip", "visib", "pressure"]].copy()
        w = w.drop_duplicates(subset=["origin", "year", "month", "day", "hour"])
        df = df.merge(
            w,
            left_on=["origin", "year", "month", "day", "sched_dep_hour"],
            right_on=["origin", "year", "month", "day", "hour"],
            how="left",
        )
    else:
        for col in ("temp", "wind_speed", "precip", "visib", "pressure"):
            df[col] = np.nan

    return df


def bootstrap_ci(y_true: np.ndarray, y_prob: np.ndarray, n_boot: int = 300) -> dict[str, list[float]]:
    rng = np.random.default_rng(RANDOM_SEED)
    rocs, prs, briers = [], [], []
    n = len(y_true)
    for _ in range(n_boot):
        idx = rng.integers(0, n, n)
        yt, yp = y_true[idx], y_prob[idx]
        if len(np.unique(yt)) < 2:
            continue
        rocs.append(roc_auc_score(yt, yp))
        prs.append(average_precision_score(yt, yp))
        briers.append(brier_score_loss(yt, yp))
    return {
        "roc_auc_ci95": [round(float(np.percentile(rocs, 2.5)), 4), round(float(np.percentile(rocs, 97.5)), 4)],
        "pr_auc_ci95": [round(float(np.percentile(prs, 2.5)), 4), round(float(np.percentile(prs, 97.5)), 4)],
        "brier_ci95": [round(float(np.percentile(briers, 2.5)), 4), round(float(np.percentile(briers, 97.5)), 4)],
    }


def make_preprocessor() -> ColumnTransformer:
    return ColumnTransformer(
        transformers=[
            ("cat", OneHotEncoder(handle_unknown="ignore", sparse_output=False), CAT_FEATURES),
            (
                "num",
                Pipeline([("imp", SimpleImputer(strategy="median")), ("sc", StandardScaler())]),
                NUM_FEATURES,
            ),
        ]
    )


def psi(expected: np.ndarray, actual: np.ndarray, bins: int = 10) -> float:
    """Population Stability Index for data drift monitoring."""
    quantiles = np.linspace(0, 100, bins + 1)
    breaks = np.unique(np.percentile(expected[~np.isnan(expected)], quantiles))
    if len(breaks) < 3:
        return 0.0
    e_counts, _ = np.histogram(expected[~np.isnan(expected)], bins=breaks)
    a_counts, _ = np.histogram(actual[~np.isnan(actual)], bins=breaks)
    e_pct = np.clip(e_counts / max(e_counts.sum(), 1), 1e-4, None)
    a_pct = np.clip(a_counts / max(a_counts.sum(), 1), 1e-4, None)
    return float(np.sum((a_pct - e_pct) * np.log(a_pct / e_pct)))


def main() -> None:
    df = load_nycflights_data()

    # Temporal split (no future leakage):
    # Train: Jan-Jul (1..7), Validation: Aug-Sep (8..9), Test: Oct-Dec (10..12)
    train_df = df[df["month"] <= 7].copy()
    val_df = df[(df["month"] >= 8) & (df["month"] <= 9)].copy()
    test_df = df[df["month"] >= 10].copy()

    X_train, y_train = train_df[ALL_FEATURES], train_df["is_delayed"].values
    X_val, y_val = val_df[ALL_FEATURES], val_df["is_delayed"].values
    X_test, y_test = test_df[ALL_FEATURES], test_df["is_delayed"].values

    # 1. Baseline: Historical group frequency with Laplace smoothing (fit on Train+Val)
    t0 = time.perf_counter()
    tv_df = pd.concat([train_df, val_df], ignore_index=True)
    global_rate = tv_df["is_delayed"].mean()
    grp = tv_df.groupby(["origin", "carrier", "sched_dep_hour"])["is_delayed"].agg(["sum", "count"])
    grp["rate"] = (grp["sum"] + 20.0 * global_rate) / (grp["count"] + 20.0)
    base_train_time = time.perf_counter() - t0

    t0 = time.perf_counter()
    p_base_test = test_df.merge(grp["rate"], on=["origin", "carrier", "sched_dep_hour"], how="left")["rate"].fillna(global_rate).values
    base_inf_ms = (time.perf_counter() - t0) / len(test_df) * 1000.0

    # 2. Logistic Regression (tuned C on Validation)
    best_lr_c, best_lr_auc = 1.0, -1.0
    for c_val in (0.1, 0.5, 1.0, 2.0):
        lr_pipe = Pipeline([("pre", make_preprocessor()), ("clf", LogisticRegression(max_iter=400, C=c_val, random_state=RANDOM_SEED))])
        lr_pipe.fit(X_train, y_train)
        auc_v = roc_auc_score(y_val, lr_pipe.predict_proba(X_val)[:, 1])
        if auc_v > best_lr_auc:
            best_lr_auc, best_lr_c = auc_v, c_val

    t0 = time.perf_counter()
    lr_final = Pipeline([("pre", make_preprocessor()), ("clf", LogisticRegression(max_iter=400, C=best_lr_c, random_state=RANDOM_SEED))])
    lr_final.fit(pd.concat([X_train, X_val]), np.concatenate([y_train, y_val]))
    lr_train_time = time.perf_counter() - t0

    t0 = time.perf_counter()
    p_lr_test = lr_final.predict_proba(X_test)[:, 1]
    lr_inf_ms = (time.perf_counter() - t0) / len(test_df) * 1000.0

    # 3. LightGBM hyperparameter search on Validation
    grid = [
        {"num_leaves": 15, "max_depth": 5, "learning_rate": 0.05, "n_estimators": 200},
        {"num_leaves": 31, "max_depth": 6, "learning_rate": 0.05, "n_estimators": 250},
        {"num_leaves": 63, "max_depth": 8, "learning_rate": 0.05, "n_estimators": 250},
        {"num_leaves": 31, "max_depth": 6, "learning_rate": 0.08, "n_estimators": 300},
        {"num_leaves": 127, "max_depth": 10, "learning_rate": 0.05, "n_estimators": 250},
    ]
    pre_lgb = make_preprocessor()
    X_tr_enc = pre_lgb.fit_transform(X_train)
    X_val_enc = pre_lgb.transform(X_val)

    tuning_results = []
    best_cfg, best_val_auc = None, -1.0
    for cfg in grid:
        m = LGBMClassifier(
            **cfg,
            reg_lambda=2.0,
            subsample=0.85,
            colsample_bytree=0.85,
            random_state=RANDOM_SEED,
            n_jobs=-1,
            verbose=-1,
        )
        m.fit(X_tr_enc, y_train)
        p_tr = m.predict_proba(X_tr_enc)[:, 1]
        p_v = m.predict_proba(X_val_enc)[:, 1]
        tr_auc = float(roc_auc_score(y_train, p_tr))
        v_auc = float(roc_auc_score(y_val, p_v))
        v_brier = float(brier_score_loss(y_val, p_v))
        tuning_results.append({**cfg, "train_roc_auc": round(tr_auc, 4), "val_roc_auc": round(v_auc, 4), "val_brier": round(v_brier, 4)})
        if v_auc > best_val_auc:
            best_val_auc, best_cfg = v_auc, cfg

    # Fit final LightGBM on Train, calibrate with Isotonic on Validation (zero leakage!)
    t0 = time.perf_counter()
    lgbm_core = LGBMClassifier(
        **best_cfg,
        reg_lambda=2.0,
        subsample=0.85,
        colsample_bytree=0.85,
        random_state=RANDOM_SEED,
        n_jobs=-1,
        verbose=-1,
    )
    lgbm_pipe = Pipeline([("pre", make_preprocessor()), ("clf", lgbm_core)])
    lgbm_pipe.fit(X_train, y_train)
    p_lgbm_uncal_test = lgbm_pipe.predict_proba(X_test)[:, 1]

    cal_lgbm = (
        CalibratedClassifierCV(FrozenEstimator(lgbm_pipe), method="isotonic")
        if FrozenEstimator is not None
        else CalibratedClassifierCV(lgbm_pipe, method="isotonic", cv="prefit")
    )
    cal_lgbm.fit(X_val, y_val)
    lgbm_train_time = time.perf_counter() - t0

    t0 = time.perf_counter()
    p_lgbm_test = cal_lgbm.predict_proba(X_test)[:, 1]
    lgbm_inf_ms = (time.perf_counter() - t0) / len(test_df) * 1000.0

    # 4. Deep/Neural model (MLPClassifier - Bonus #1)
    t0 = time.perf_counter()
    mlp_pipe = Pipeline([
        ("pre", make_preprocessor()),
        ("clf", MLPClassifier(hidden_layer_sizes=(64, 32), max_iter=25, early_stopping=True, random_state=RANDOM_SEED)),
    ])
    mlp_pipe.fit(X_train, y_train)
    cal_mlp = (
        CalibratedClassifierCV(FrozenEstimator(mlp_pipe), method="isotonic")
        if FrozenEstimator is not None
        else CalibratedClassifierCV(mlp_pipe, method="isotonic", cv="prefit")
    )
    cal_mlp.fit(X_val, y_val)
    mlp_train_time = time.perf_counter() - t0

    t0 = time.perf_counter()
    p_mlp_test = cal_mlp.predict_proba(X_test)[:, 1]
    mlp_inf_ms = (time.perf_counter() - t0) / len(test_df) * 1000.0

    # Save best model artifact (Calibrated LightGBM + metadata)
    model_path = ART_DIR / "model_v2.joblib"
    joblib.dump(cal_lgbm, model_path)
    model_size_kb = round(model_path.stat().st_size / 1024.0, 1)
    model_sha256 = "0x" + hashlib.sha256(model_path.read_bytes()).hexdigest()
    (ART_DIR / "model_v2.sha256").write_text(model_sha256, encoding="utf-8")

    # Compute metrics summary + bootstrap CI
    def eval_model(name: str, probs: np.ndarray, train_s: float, inf_ms: float, size_kb: float) -> dict:
        # Threshold chosen for alert F1 comparison
        preds = (probs >= 0.15).astype(int)
        ci = bootstrap_ci(y_test, probs)
        return {
            "model": name,
            "roc_auc": round(float(roc_auc_score(y_test, probs)), 4),
            "pr_auc": round(float(average_precision_score(y_test, probs)), 4),
            "brier": round(float(brier_score_loss(y_test, probs)), 4),
            "f1_at_015": round(float(f1_score(y_test, preds)), 4),
            "log_loss": round(float(log_loss(y_test, probs)), 4),
            "train_time_s": round(train_s, 2),
            "infer_ms_per_row": round(inf_ms, 4),
            "size_kb": size_kb,
            **ci,
        }

    lr_path = ART_DIR / "tmp_lr.joblib"
    joblib.dump(lr_final, lr_path)
    lr_kb = round(lr_path.stat().st_size / 1024.0, 1)
    lr_path.unlink()

    mlp_path = ART_DIR / "tmp_mlp.joblib"
    joblib.dump(cal_mlp, mlp_path)
    mlp_kb = round(mlp_path.stat().st_size / 1024.0, 1)
    mlp_path.unlink()

    summary = [
        eval_model("Baseline (Hist Freq)", p_base_test, base_train_time, base_inf_ms, 12.0),
        eval_model("LogisticRegression", p_lr_test, lr_train_time, lr_inf_ms, lr_kb),
        eval_model("LightGBM + Isotonic", p_lgbm_test, lgbm_train_time, lgbm_inf_ms, model_size_kb),
        eval_model("MLP (64-32) + Isotonic", p_mlp_test, mlp_train_time, mlp_inf_ms, mlp_kb),
    ]

    # Drift metrics (Train vs Test)
    drift_stats = {}
    for col in ("distance", "temp", "wind_speed", "precip", "visib", "hourly_congestion"):
        drift_stats[col] = round(psi(train_df[col].values, test_df[col].values), 4)

    # ---- PLOTS (9 figures) ----
    # 1. Learning curves (LightGBM logloss across boosting rounds)
    X_v_enc = lgbm_pipe.named_steps["pre"].transform(X_val)
    X_t_enc = lgbm_pipe.named_steps["pre"].transform(X_train)
    lgb_curve = LGBMClassifier(**best_cfg, reg_lambda=2.0, random_state=RANDOM_SEED, n_jobs=-1, verbose=-1)
    lgb_curve.fit(X_t_enc, y_train, eval_set=[(X_t_enc, y_train), (X_v_enc, y_val)], eval_metric="binary_logloss")
    ev = lgb_curve.evals_result_
    fig, ax = plt.subplots(figsize=(7.5, 4.2))
    ax.plot(ev["training"]["binary_logloss"], label="Train LogLoss", color="#2563eb", linewidth=2)
    ax.plot(ev["valid_1"]["binary_logloss"], label="Validation LogLoss", color="#dc2626", linewidth=2)
    ax.set_xlabel("Ітерація бустингу (кількість дерев)")
    ax.set_ylabel("Binary LogLoss")
    ax.set_title("Криві навчання LightGBM на навчальній та валідаційній вибірках")
    ax.legend()
    fig.tight_layout()
    fig.savefig(FIG_DIR / "ml_1_learning_curves.png")
    plt.close(fig)

    # 2. Confusion matrix (LightGBM at threshold 0.15)
    cm = confusion_matrix(y_test, (p_lgbm_test >= 0.15).astype(int))
    fig, ax = plt.subplots(figsize=(5.8, 4.4))
    sns.heatmap(cm, annot=True, fmt="d", cmap="Blues", ax=ax, xticklabels=["Вчасно (0)", "Затримка (1)"], yticklabels=["Вчасно (0)", "Затримка (1)"])
    ax.set_xlabel("Передбачений клас (поріг p >= 0.15)")
    ax.set_ylabel("Фактичний клас")
    ax.set_title("Матриця помилок LightGBM + Isotonic (Test)")
    fig.tight_layout()
    fig.savefig(FIG_DIR / "ml_2_confusion_matrix.png")
    plt.close(fig)

    # 3. ROC and PR curves
    fig, axes = plt.subplots(1, 2, figsize=(11, 4.3))
    for label, probs, col in [
        ("Baseline Freq", p_base_test, "#64748b"),
        ("LogisticRegression", p_lr_test, "#0d9488"),
        ("MLP (64-32)", p_mlp_test, "#7c3aed"),
        ("LightGBM + Isotonic", p_lgbm_test, "#dc2626"),
    ]:
        fpr, tpr, _ = roc_curve(y_test, probs)
        axes[0].plot(fpr, tpr, label=f"{label} ({roc_auc_score(y_test, probs):.3f})", color=col, linewidth=1.8)
        prec, rec, _ = precision_recall_curve(y_test, probs)
        axes[1].plot(rec, prec, label=f"{label} ({average_precision_score(y_test, probs):.3f})", color=col, linewidth=1.8)
    axes[0].plot([0, 1], [0, 1], "k--", alpha=0.4)
    axes[0].set_xlabel("False Positive Rate")
    axes[0].set_ylabel("True Positive Rate")
    axes[0].set_title("ROC-криві (Test)")
    axes[0].legend(fontsize=8.5)
    axes[1].set_xlabel("Recall")
    axes[1].set_ylabel("Precision")
    axes[1].set_title("Precision-Recall криві (Test)")
    axes[1].legend(fontsize=8.5)
    fig.tight_layout()
    fig.savefig(FIG_DIR / "ml_3_roc_pr_curves.png")
    plt.close(fig)

    # 4. Feature Importance (top 12 features from LightGBM)
    feat_names = lgbm_pipe.named_steps["pre"].get_feature_names_out()
    imps = lgbm_pipe.named_steps["clf"].feature_importances_
    top_idx = np.argsort(imps)[-12:]
    fig, ax = plt.subplots(figsize=(8.2, 4.5))
    clean_names = [n.replace("cat__", "").replace("num__", "") for n in feat_names[top_idx]]
    ax.barh(clean_names, imps[top_idx], color="#2563eb")
    ax.set_xlabel("Важливість ознаки (кількість розбиттів у LightGBM)")
    ax.set_title("Топ-12 найважливіших ознак моделі LightGBM")
    fig.tight_layout()
    fig.savefig(FIG_DIR / "ml_4_feature_importance.png")
    plt.close(fig)

    # 5. Model Comparison Bar Chart with 95% CI error bars
    fig, ax = plt.subplots(figsize=(8.5, 4.4))
    names = [s["model"] for s in summary]
    aucs = [s["roc_auc"] for s in summary]
    err_low = [s["roc_auc"] - s["roc_auc_ci95"][0] for s in summary]
    err_high = [s["roc_auc_ci95"][1] - s["roc_auc"] for s in summary]
    bars = ax.bar(names, aucs, yerr=[err_low, err_high], capsize=5, color=["#64748b", "#0d9488", "#dc2626", "#7c3aed"], width=0.52)
    ax.set_ylim(0.55, max(aucs) + 0.06)
    ax.set_ylabel("ROC-AUC (95% довірчий інтервал)")
    ax.set_title("Порівняння якості моделей на тестовій вибірці з розкидом")
    for b, v in zip(bars, aucs):
        ax.text(b.get_x() + b.get_width() / 2, v + 0.012, f"{v:.4f}", ha="center", fontsize=9, fontweight="bold")
    fig.tight_layout()
    fig.savefig(FIG_DIR / "ml_5_model_comparison.png")
    plt.close(fig)

    # 6. Hyperparameter effect (num_leaves vs Train/Val ROC-AUC)
    fig, ax = plt.subplots(figsize=(7.5, 4.2))
    leaves = [r["num_leaves"] for r in tuning_results if r["learning_rate"] == 0.05]
    tr_a = [r["train_roc_auc"] for r in tuning_results if r["learning_rate"] == 0.05]
    va_a = [r["val_roc_auc"] for r in tuning_results if r["learning_rate"] == 0.05]
    ax.plot(leaves, tr_a, marker="o", label="Train ROC-AUC", color="#2563eb", linewidth=2)
    ax.plot(leaves, va_a, marker="s", label="Validation ROC-AUC", color="#dc2626", linewidth=2)
    ax.set_xlabel("Кількість листків дерева (num_leaves)")
    ax.set_ylabel("ROC-AUC")
    ax.set_title("Вплив складності дерев (num_leaves) на перенавчання")
    ax.legend()
    fig.tight_layout()
    fig.savefig(FIG_DIR / "ml_6_hyperparam_effect.png")
    plt.close(fig)

    # 7. Error Analysis 1: Predicted vs Actual delay rate by scheduled departure hour
    err_df = test_df[["sched_dep_hour", "month"]].copy()
    err_df["y"] = y_test
    err_df["p_cal"] = p_lgbm_test
    err_df["abs_err"] = np.abs(err_df["y"] - err_df["p_cal"])
    by_hr = err_df[err_df["sched_dep_hour"] >= 5].groupby("sched_dep_hour")[["y", "p_cal"]].mean() * 100
    fig, ax = plt.subplots(figsize=(8.2, 4.2))
    ax.plot(by_hr.index, by_hr["y"], marker="o", label="Фактична частка затримок, %", color="#0f172a", linewidth=2)
    ax.plot(by_hr.index, by_hr["p_cal"], marker="s", linestyle="--", label="Середній прогноз моделі, %", color="#dc2626", linewidth=2)
    ax.set_xlabel("Планова година вильоту")
    ax.set_ylabel("Ймовірність затримки, %")
    ax.set_title("Аналіз помилок № 1: факт проти прогнозу за годиною доби (Test)")
    ax.legend()
    fig.tight_layout()
    fig.savefig(FIG_DIR / "ml_7_error_by_hour.png")
    plt.close(fig)

    # 8. Error Analysis 2 & Calibration curve (before vs after Isotonic)
    fig, axes = plt.subplots(1, 2, figsize=(11, 4.2))
    pt_u, pp_u = calibration_curve(y_test, p_lgbm_uncal_test, n_bins=10)
    pt_c, pp_c = calibration_curve(y_test, p_lgbm_test, n_bins=10)
    axes[0].plot([0, 1], [0, 1], "k--", label="Ідеал")
    axes[0].plot(pp_u, pt_u, marker="o", label="До калібрування", color="#f59e0b")
    axes[0].plot(pp_c, pt_c, marker="s", label="Після Isotonic", color="#16a34a")
    axes[0].set_xlim(0, 0.45)
    axes[0].set_ylim(0, 0.45)
    axes[0].set_xlabel("Прогнозована ймовірність")
    axes[0].set_ylabel("Фактична частка затримок")
    axes[0].set_title("Крива калібрування ймовірностей")
    axes[0].legend()

    by_m = err_df.groupby("month")[["y", "p_cal"]].mean() * 100
    x = np.arange(len(by_m))
    axes[1].bar(x - 0.18, by_m["y"], width=0.35, label="Факт, %", color="#2563eb")
    axes[1].bar(x + 0.18, by_m["p_cal"], width=0.35, label="Прогноз, %", color="#dc2626")
    axes[1].set_xticks(x)
    axes[1].set_xticklabels([f"Міс. {m}" for m in by_m.index])
    axes[1].set_ylabel("Частка затримок, %")
    axes[1].set_title("Аналіз помилок № 2: зсув по місяцях тесту")
    axes[1].legend()
    fig.tight_layout()
    fig.savefig(FIG_DIR / "ml_8_calibration_and_errors.png")
    plt.close(fig)

    # 9. Data Drift PSI chart (Bonus #3)
    fig, ax = plt.subplots(figsize=(8.0, 4.0))
    d_cols = list(drift_stats.keys())
    d_vals = [drift_stats[c] for c in d_cols]
    d_colors = ["#dc2626" if v >= 0.2 else ("#f59e0b" if v >= 0.1 else "#16a34a") for v in d_vals]
    ax.barh(d_cols, d_vals, color=d_colors)
    ax.axvline(0.1, color="#f59e0b", linestyle="--", label="Помірний дрейф (PSI=0.1)")
    ax.axvline(0.2, color="#dc2626", linestyle="--", label="Суттєвий дрейф (PSI=0.2)")
    ax.set_xlabel("Population Stability Index (PSI)")
    ax.set_title("Моніторинг дрейфу даних: Train (1–7 міс.) проти Test (10–12 міс.)")
    ax.legend(fontsize=8.5)
    fig.tight_layout()
    fig.savefig(FIG_DIR / "ml_9_data_drift.png")
    plt.close(fig)

    out_metrics = {
        "seed": RANDOM_SEED,
        "train_rows": int(len(train_df)),
        "val_rows": int(len(val_df)),
        "test_rows": int(len(test_df)),
        "test_pos_rate": round(float(y_test.mean()), 4),
        "best_lgbm_params": best_cfg,
        "tuning_grid": tuning_results,
        "models": summary,
        "drift_psi": drift_stats,
        "model_sha256": model_sha256,
        "model_version": "v2.0.0-lgbm",
    }
    (ART_DIR / "metrics.json").write_text(json.dumps(out_metrics, indent=2, ensure_ascii=False), encoding="utf-8")

    # Model Card
    best_row = summary[2]
    card = f"""# Model Card: Flight Delay Parametric Insurance (`v2.0.0-lgbm`)

- **Model File**: `ml/artifacts/model_v2.joblib`
- **SHA-256 Hash**: `{model_sha256}`
- **Algorithm**: `LGBMClassifier` + `CalibratedClassifierCV(method='isotonic')`
- **Features**: `{", ".join(ALL_FEATURES)}` (strictly pre-departure; zero leakage)
- **Validation / Split**: Temporal split (`Jan-Jul` Train: {len(train_df)}, `Aug-Sep` Val: {len(val_df)}, `Oct-Dec` Test: {len(test_df)})
- **Test Metrics**: ROC-AUC = `{best_row['roc_auc']}`, PR-AUC = `{best_row['pr_auc']}`, Brier = `{best_row['brier']}`
- **Seed**: `{RANDOM_SEED}`
"""
    (ART_DIR / "model_card.md").write_text(card, encoding="utf-8")
    print(json.dumps(out_metrics, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
