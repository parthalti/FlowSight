"""Build traffic analytics artifacts and report deterministic held-out diagnostics.

The dataset is synthetic. Held-out metrics describe recovery of the simulator's
patterns, not predictive performance on measured city traffic.
"""
import json
import os
from pathlib import Path

os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("LOKY_MAX_CPU_COUNT", "4")

import joblib
import numpy as np
import pandas as pd
from sklearn.cluster import KMeans
from sklearn.linear_model import LinearRegression
from sklearn.metrics import accuracy_score, mean_absolute_error, mean_squared_error, r2_score
from sklearn.model_selection import train_test_split
from sklearn.neighbors import NearestNeighbors
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.tree import DecisionTreeClassifier, export_text

from analytics import FEATURES

ROOT = Path(__file__).parent
OUT = ROOT / "artifacts"
DATA = ROOT / "data"
OUT.mkdir(exist_ok=True)
DATA.mkdir(exist_ok=True)
SEED = 42
CLUSTER_FEATURES = [
    "traffic_volume", "average_speed_kmph", "rainfall_mm", "incidents", "delay_minutes"
]


def create_traffic_data(n=2400, seed=SEED):
    """Create transparent city-traffic observations for classroom analytics."""
    rng = np.random.default_rng(seed)
    hour = rng.integers(0, 24, n)
    zone = rng.choice(["City Centre", "Business District", "Residential", "Highway"], n, p=[.28, .26, .28, .18])
    weather = rng.choice(["Clear", "Cloudy", "Rain"], n, p=[.57, .27, .16])
    rain = np.where(weather == "Rain", rng.gamma(2, 2, n), np.where(weather == "Cloudy", rng.gamma(1, .35, n), 0)).round(2)
    peak = ((hour >= 8) & (hour <= 10)) | ((hour >= 17) & (hour <= 20))
    base = pd.Series(zone).map({"City Centre": 900, "Business District": 800, "Residential": 440, "Highway": 650}).to_numpy()
    lanes = pd.Series(zone).map({"City Centre": 2, "Business District": 3, "Residential": 2, "Highway": 4}).to_numpy() + rng.choice([0, 0, 1], n, p=[.7, .2, .1])
    incidents = rng.choice([0, 1, 2], n, p=[.78, .18, .04])
    volume = np.clip(base + peak * 850 + rain * 48 + incidents * 330 + rng.normal(0, 150, n), 80, 3100).round().astype(int)
    speed = np.clip(72 - volume * .017 - rain * 1.1 - incidents * 7 - (zone == "City Centre") * 6 + rng.normal(0, 5, n), 8, 100).round(1)
    delay = np.clip(6 + (volume / lanes) * .025 + (65 - speed) * .65 + rain * 1.3 + incidents * 8 + rng.normal(0, 3, n), 2, 130).round(1)
    return pd.DataFrame({
        "hour": hour, "road_zone": zone, "weather": weather, "traffic_volume": volume,
        "average_speed_kmph": speed, "rainfall_mm": rain, "incidents": incidents,
        "road_lanes": lanes, "delay_minutes": delay,
    })


def fit_clusterer(frame):
    return Pipeline([
        ("scale", StandardScaler()),
        ("kmeans", KMeans(n_clusters=3, n_init=25, random_state=SEED)),
    ]).fit(frame[CLUSTER_FEATURES])


def make_label_map(cluster_ids, delays):
    summary = pd.DataFrame({"cluster_id": cluster_ids, "delay": delays}).groupby("cluster_id").delay.mean()
    labels = ["Free Flow", "Moderate Congestion", "Severe Congestion"]
    return dict(zip(summary.sort_values().index.astype(int), labels))


def evaluate_holdout(train, test):
    """Evaluate on rows excluded from every fitted preprocessing/model step."""
    clusterer = fit_clusterer(train)
    train_clusters = clusterer.predict(train[CLUSTER_FEATURES])
    test_clusters = clusterer.predict(test[CLUSTER_FEATURES])
    label_map = make_label_map(train_clusters, train.delay_minutes)
    train_labels = pd.Series(train_clusters).map(label_map).to_numpy()
    test_labels = pd.Series(test_clusters).map(label_map).to_numpy()

    tree = DecisionTreeClassifier(max_depth=3, min_samples_leaf=40, random_state=SEED)
    tree.fit(train[FEATURES], train_clusters)
    tree_predictions = tree.predict(test[FEATURES])

    regression = LinearRegression().fit(train[FEATURES], train.delay_minutes)
    delay_predictions = regression.predict(test[FEATURES])

    neighbors = Pipeline([
        ("scale", StandardScaler()),
        ("knn", NearestNeighbors(n_neighbors=5)),
    ]).fit(train[FEATURES])
    distances, _ = neighbors.named_steps["knn"].kneighbors(
        neighbors.named_steps["scale"].transform(test[FEATURES])
    )

    return {
        "split": {
            "method": "random holdout; 80% train / 20% test",
            "seed": SEED,
            "train_rows": int(len(train)),
            "test_rows": int(len(test)),
        },
        "regression_delay_minutes": {
            "mae": round(float(mean_absolute_error(test.delay_minutes, delay_predictions)), 3),
            "rmse": round(float(np.sqrt(mean_squared_error(test.delay_minutes, delay_predictions))), 3),
            "r2": round(float(r2_score(test.delay_minutes, delay_predictions)), 4),
        },
        "decision_tree_cluster_agreement": {
            "accuracy": round(float(accuracy_score(test_clusters, tree_predictions)), 4),
            "meaning": "Agreement with K-Means cluster assignments; not accuracy against real traffic labels.",
        },
        "knn_retrieval": {
            "mean_distance_to_5th_neighbor": round(float(np.mean(distances[:, -1])), 4),
            "meaning": "Feature-space retrieval diagnostic, not a predictive accuracy score.",
        },
        "limitations": [
            "All rows are generated by the project's synthetic simulator.",
            "The random holdout tests recovery of simulator patterns, not generalization to real roads or future time periods.",
            "Cluster agreement measures imitation of K-Means labels, not agreement with independently observed congestion labels.",
        ],
    }


def main():
    df = create_traffic_data()
    df.to_csv(DATA / "traffic_observations_simulated.csv", index=False)

    train, test = train_test_split(df, test_size=0.20, random_state=SEED)
    evaluation = evaluate_holdout(train, test)

    # Refit final serving artifacts on all available synthetic rows only after
    # held-out evaluation is complete. Dashboard metrics remain holdout-only.
    clusterer = fit_clusterer(df)
    cluster_ids = clusterer.predict(df[CLUSTER_FEATURES])
    label_map = make_label_map(cluster_ids, df.delay_minutes)
    df["cluster_id"] = cluster_ids
    df["segment_name"] = pd.Series(cluster_ids, index=df.index).map(label_map)

    summary = df.groupby("cluster_id").agg(
        observations=("hour", "size"), avg_speed=("average_speed_kmph", "mean"),
        avg_volume=("traffic_volume", "mean"), avg_delay=("delay_minutes", "mean"),
        rainy_share=("rainfall_mm", lambda x: (x > 0).mean()),
    ).reset_index()
    summary["segment_name"] = summary.cluster_id.map(label_map)

    neighbor_pipe = Pipeline([
        ("scale", StandardScaler()),
        ("knn", NearestNeighbors(n_neighbors=100)),
    ]).fit(df[FEATURES])
    explainer = DecisionTreeClassifier(max_depth=3, min_samples_leaf=40, random_state=SEED)
    explainer.fit(df[FEATURES], cluster_ids)
    regression = LinearRegression().fit(df[FEATURES], df.delay_minutes)
    impacts = [
        {"feature": feature, "coefficient": round(float(coef), 3)}
        for feature, coef in zip(FEATURES, regression.coef_)
    ]

    df["record_id"] = np.arange(1, len(df) + 1)
    ordered_labels = {int(key): label_map[key] for key in sorted(label_map)}
    joblib.dump({
        "schema_version": 2, "clusterer": clusterer, "neighbors": neighbor_pipe,
        "explainer": explainer, "regression": regression, "similar_features": FEATURES,
        "label_map": ordered_labels,
        "records": df[["record_id"] + FEATURES + ["road_zone", "weather", "delay_minutes", "segment_name"]],
    }, OUT / "traffic_analytics.joblib")

    dashboard = {
        "data_note": "All 2,400 observations are synthetic and seeded. Road geometry may come from OpenStreetMap; traffic values do not.",
        "observations": len(df),
        "evaluation": evaluation,
        "segments": summary.round(2).to_dict(orient="records"),
        "linear_impacts": impacts,
        "decision_tree_rules": export_text(explainer, feature_names=FEATURES),
    }
    (OUT / "dashboard.json").write_text(json.dumps(dashboard, indent=2), encoding="utf-8")
    print(json.dumps(evaluation, indent=2))
    print(summary.to_string(index=False))


if __name__ == "__main__":
    main()
