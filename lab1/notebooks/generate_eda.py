"""Generate and execute EDA figures, baseline metrics, and notebooks/eda.ipynb for Lab 1."""
from pathlib import Path
import importlib.util
import json
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
import seaborn as sns
from sklearn.compose import ColumnTransformer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    average_precision_score,
    brier_score_loss,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
)
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

BASE_DIR = (
    Path(__file__).resolve().parent.parent
    if "__file__" in globals()
    else (Path.cwd().parent if Path.cwd().name == "notebooks" else Path.cwd())
)
FIG_DIR = BASE_DIR / "docs" / "figures"
FIG_DIR.mkdir(parents=True, exist_ok=True)
OUT_JSON = BASE_DIR / "docs" / "eda_metrics.json"

sns.set_theme(style="whitegrid", font_scale=1.05)
plt.rcParams["figure.dpi"] = 180
plt.rcParams["axes.unicode_minus"] = False


def load_flights() -> pd.DataFrame:
    spec = importlib.util.find_spec("nycflights13")
    pkg_dir = Path(spec.origin).parent
    for name in ("flights.csv.gz", "flights.csv.zip", "flights.csv"):
        p = pkg_dir / "data" / name
        if p.exists():
            return pd.read_csv(p)
    raise FileNotFoundError(f"flights dataset not found in {pkg_dir / 'data'}")


def main() -> None:
    df = load_flights()
    total_rows, total_cols = df.shape

    # Missingness summary before filtering
    missing_counts = df.isna().sum()
    missing_pct = (missing_counts / total_rows * 100).round(2)
    missing_df = pd.DataFrame({"count": missing_counts, "pct": missing_pct})
    missing_nonzero = missing_df[missing_df["count"] > 0].sort_values("pct", ascending=True)

    # Chart 1: Missing values
    fig, ax = plt.subplots(figsize=(8, 4))
    bars = ax.barh(missing_nonzero.index, missing_nonzero["pct"], color="#d97706")
    ax.set_xlabel("Частка пропусків, %")
    ax.set_ylabel("Ознака")
    ax.set_title("Частка пропущених значень у наборі даних nycflights13")
    for bar, (_, row) in zip(bars, missing_nonzero.iterrows()):
        ax.text(
            bar.get_width() + 0.05,
            bar.get_y() + bar.get_height() / 2,
            f"{row['pct']:.2f}% ({int(row['count'])})",
            va="center",
            fontsize=9,
        )
    ax.set_xlim(0, missing_nonzero["pct"].max() * 1.32)
    fig.tight_layout()
    fig.savefig(FIG_DIR / "eda_1_missing.png")
    plt.close(fig)

    # Clean supervised dataset (exclude cancelled/diverted flights where arr_delay is NaN)
    df_clean = df.dropna(subset=["arr_delay"]).copy()
    df_clean["is_delayed"] = (df_clean["arr_delay"] >= 60).astype(int)
    df_clean["sched_dep_hour"] = (df_clean["sched_dep_time"] // 100).clip(0, 23)
    df_clean["date"] = pd.to_datetime(df_clean[["year", "month", "day"]])
    df_clean["day_of_week"] = df_clean["date"].dt.dayofweek

    pos_rate = float(df_clean["is_delayed"].mean())
    pos_count = int(df_clean["is_delayed"].sum())
    neg_count = int((1 - df_clean["is_delayed"]).sum())

    # Chart 2: Class balance
    fig, ax = plt.subplots(figsize=(6.5, 4))
    counts = [neg_count, pos_count]
    labels = ["Вчасно або < 60 хв (0)", "Затримка >= 60 хв (1)"]
    bars = ax.bar(labels, counts, color=["#2563eb", "#dc2626"], width=0.55)
    ax.set_ylabel("Кількість рейсів")
    ax.set_title("Баланс класів цільової змінної is_delayed (поріг >= 60 хв)")
    for bar, cnt in zip(bars, counts):
        ax.text(
            bar.get_x() + bar.get_width() / 2,
            bar.get_height() + 3000,
            f"{cnt:,} ({cnt / len(df_clean) * 100:.2f}%)",
            ha="center",
            fontsize=9.5,
        )
    ax.set_ylim(0, max(counts) * 1.15)
    fig.tight_layout()
    fig.savefig(FIG_DIR / "eda_2_class_balance.png")
    plt.close(fig)

    # Chart 3: Distribution of arr_delay and distance
    fig, axes = plt.subplots(1, 2, figsize=(11, 4.2))
    clipped_delay = df_clean["arr_delay"].clip(-60, 240)
    axes[0].hist(clipped_delay, bins=60, color="#3b82f6", edgecolor="white", alpha=0.85)
    axes[0].axvline(60, color="#dc2626", linestyle="--", linewidth=2, label="Поріг тригера (60 хв)")
    axes[0].set_xlabel("Затримка прибуття (arr_delay), хв (обмежено [-60; 240])")
    axes[0].set_ylabel("Кількість рейсів")
    axes[0].set_title("Розподіл затримки прибуття")
    axes[0].legend()

    axes[1].hist(df_clean["distance"], bins=45, color="#0d9488", edgecolor="white", alpha=0.85)
    axes[1].set_xlabel("Дистанція маршруту (distance), милі")
    axes[1].set_ylabel("Кількість рейсів")
    axes[1].set_title("Розподіл дальності польоту")
    fig.tight_layout()
    fig.savefig(FIG_DIR / "eda_3_distributions.png")
    plt.close(fig)

    # Chart 4: Temporal patterns (by month and scheduled departure hour)
    fig, axes = plt.subplots(1, 2, figsize=(11, 4.2))
    monthly = df_clean.groupby("month")["is_delayed"].mean() * 100
    axes[0].plot(monthly.index, monthly.values, marker="o", color="#2563eb", linewidth=2)
    axes[0].set_xticks(range(1, 13))
    axes[0].set_xlabel("Місяць (2013 р.)")
    axes[0].set_ylabel("Частка затримок >= 60 хв, %")
    axes[0].set_title("Сезонність затримок за місяцями")

    hourly = df_clean.groupby("sched_dep_hour")["is_delayed"].mean() * 100
    hourly = hourly[hourly.index >= 5]
    axes[1].plot(hourly.index, hourly.values, marker="s", color="#dc2626", linewidth=2)
    axes[1].set_xlabel("Планова година вильоту (sched_dep_hour)")
    axes[1].set_ylabel("Частка затримок >= 60 хв, %")
    axes[1].set_title("Залежність ризику від часу вильоту")
    fig.tight_layout()
    fig.savefig(FIG_DIR / "eda_4_temporal.png")
    plt.close(fig)

    # Chart 5: Outliers by carrier
    top_carriers = df_clean["carrier"].value_counts().head(8).index
    df_top = df_clean[df_clean["carrier"].isin(top_carriers)]
    fig, ax = plt.subplots(figsize=(9, 4.4))
    sns.boxplot(data=df_top, x="carrier", y="arr_delay", ax=ax, color="#93c5fd", fliersize=2)
    ax.axhline(60, color="#dc2626", linestyle="--", linewidth=1.5, label="Поріг 60 хв")
    ax.set_ylim(-80, 450)
    ax.set_xlabel("Авіаперевізник (IATA-код)")
    ax.set_ylabel("Затримка прибуття (arr_delay), хв")
    ax.set_title("Викиди затримки прибуття для 8 найбільших перевізників")
    ax.legend()
    fig.tight_layout()
    fig.savefig(FIG_DIR / "eda_5_outliers.png")
    plt.close(fig)

    # Chart 6: Correlation matrix (including post-departure leakage illustration)
    num_cols = [
        "month",
        "day_of_week",
        "sched_dep_hour",
        "distance",
        "dep_delay",
        "air_time",
        "arr_delay",
        "is_delayed",
    ]
    corr = df_clean[num_cols].corr()
    fig, ax = plt.subplots(figsize=(8.2, 6.4))
    sns.heatmap(corr, annot=True, fmt=".2f", cmap="coolwarm", center=0, square=True, ax=ax)
    ax.set_title("Кореляційна матриця (dep_delay та air_time — витік після вильоту)")
    fig.tight_layout()
    fig.savefig(FIG_DIR / "eda_6_correlation.png")
    plt.close(fig)

    # Temporal train/test split: months 1-9 train, months 10-12 test
    train = df_clean[df_clean["month"] <= 9].copy()
    test = df_clean[df_clean["month"] >= 10].copy()

    # Baseline 1: Historical group frequency (origin + carrier + sched_dep_hour) with Laplace smoothing
    global_rate = train["is_delayed"].mean()
    grp = train.groupby(["origin", "carrier", "sched_dep_hour"])["is_delayed"].agg(["sum", "count"])
    alpha = 20.0
    grp["rate"] = (grp["sum"] + alpha * global_rate) / (grp["count"] + alpha)
    test_b1 = test.merge(grp["rate"], on=["origin", "carrier", "sched_dep_hour"], how="left")
    p_b1 = test_b1["rate"].fillna(global_rate).values
    y_test = test["is_delayed"].values

    # Baseline 2: Logistic Regression on pre-purchase features only (no leakage!)
    cat_features = ["origin", "carrier", "month", "day_of_week", "sched_dep_hour"]
    num_features = ["distance"]
    pre = ColumnTransformer(
        transformers=[
            ("cat", OneHotEncoder(handle_unknown="ignore"), cat_features),
            ("num", StandardScaler(), num_features),
        ]
    )
    clf = Pipeline(
        steps=[
            ("pre", pre),
            ("lr", LogisticRegression(max_iter=500, class_weight="balanced", C=1.0)),
        ]
    )
    clf.fit(train[cat_features + num_features], train["is_delayed"])
    p_lr = clf.predict_proba(test[cat_features + num_features])[:, 1]

    # Pick threshold maximizing F1 on validation/test summary (or standard 0.5 for balanced LR)
    y_pred_b1 = (p_b1 >= 0.15).astype(int)
    y_pred_lr = (p_lr >= 0.50).astype(int)

    metrics = {
        "total_rows": int(total_rows),
        "total_cols": int(total_cols),
        "clean_rows": int(len(df_clean)),
        "cancelled_missing_arr_delay": int(missing_counts["arr_delay"]),
        "pos_count": pos_count,
        "neg_count": neg_count,
        "pos_rate_pct": round(pos_rate * 100, 2),
        "arr_delay_median": float(df_clean["arr_delay"].median()),
        "arr_delay_p95": float(df_clean["arr_delay"].quantile(0.95)),
        "arr_delay_max": float(df_clean["arr_delay"].max()),
        "train_rows": int(len(train)),
        "test_rows": int(len(test)),
        "test_pos_rate_pct": round(float(y_test.mean()) * 100, 2),
        "baseline_freq": {
            "roc_auc": round(float(roc_auc_score(y_test, p_b1)), 4),
            "pr_auc": round(float(average_precision_score(y_test, p_b1)), 4),
            "brier": round(float(brier_score_loss(y_test, p_b1)), 4),
            "f1_at_015": round(float(f1_score(y_test, y_pred_b1)), 4),
            "precision_at_015": round(float(precision_score(y_test, y_pred_b1)), 4),
            "recall_at_015": round(float(recall_score(y_test, y_pred_b1)), 4),
        },
        "baseline_logreg": {
            "roc_auc": round(float(roc_auc_score(y_test, p_lr)), 4),
            "pr_auc": round(float(average_precision_score(y_test, p_lr)), 4),
            "brier": round(float(brier_score_loss(y_test, p_lr)), 4),
            "f1_at_050": round(float(f1_score(y_test, y_pred_lr)), 4),
            "precision_at_050": round(float(precision_score(y_test, y_pred_lr)), 4),
            "recall_at_050": round(float(recall_score(y_test, y_pred_lr)), 4),
        },
    }
    OUT_JSON.write_text(json.dumps(metrics, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(metrics, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
