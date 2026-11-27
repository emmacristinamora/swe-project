# src/05_score.py


# === 1. IMPORTS ===

# general
import sys
import time
from pathlib import Path
from typing import Any, Dict

# third party
import geopandas as gpd
import matplotlib
matplotlib.use("Agg")  # draw figures to files, never open a window
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

# internal
from src.utils import (
    get_city_slug, get_dir, get_metric_crs, grid_distance, hexagons_gdf, latlng_to_cell, load_boundaries, load_centre, load_config, require_file
)


# === 2. CENTRE UTILS ===

def distance_to_centre_km(
    features: pd.DataFrame,
    centre: tuple,
    metric_crs: str
    ) -> np.ndarray:
    """
    Measures how far each hexagon's centre is from the city centre
    Args:
        features (pd.DataFrame): Feature table (lat, lon of each hexagon)
        centre (tuple): (lat, lon) of the city centre
        metric_crs (str): CRS in metres
    Returns:
        np.ndarray: Distance in km, one per hexagon
    """
    hexes = gpd.GeoSeries(gpd.points_from_xy(features["lon"], features["lat"]), crs="EPSG:4326").to_crs(metric_crs)
    point = gpd.GeoSeries(gpd.points_from_xy([centre[1]], [centre[0]]), crs="EPSG:4326").to_crs(metric_crs).iloc[0]
    return hexes.distance(point).to_numpy() / 1000


def centre_factor(
    rings_from_centre: np.ndarray,
    full_k: int = 4
    ) -> np.ndarray:
    """
    Gives each hexagon a factor for the "way home" weights, by how many hexagon rings it is from the centre's hexagon
    Args:
        rings_from_centre (np.ndarray): Number of H3 steps from the centre's hexagon (0 = the centre itself)
        full_k (int): Rings where stops count fully (4 = about 0.5 km around the centre)
    Returns:
        np.ndarray: Factor between 0 and 1, one per hexagon
    Logic:
        Emma: stops count fully in the hexagons at most 4 rings from the centre's hexagon and less in
        the outer rings. Outside, the factor is full_k / k, so it halves at twice the distance (k = 8 -> 0.5)
        and keeps falling smoothly (k = 40, ~5 km -> 0.1) instead of jumping
    """
    if full_k < 1:
        raise ValueError(f"full_k must be at least 1, got {full_k}")
    k = np.asarray(rings_from_centre, dtype=float)
    return np.where(k <= full_k, 1.0, full_k / np.maximum(k, 1.0))


# === 3. SCORE UTILS ===

def percentile_within(
    values: np.ndarray,
    reference: np.ndarray
    ) -> np.ndarray:
    """
    Places every value on the curve of a reference group: the share of the group below it
    Args:
        values (np.ndarray): Values to grade
        reference (np.ndarray): The group they are graded against (the class)
    Returns:
        np.ndarray: Percentile between 0 and 1 for each value
    Logic:
        Ties share the middle of their block (midrank): if 52% of the class has 0 restaurants nearby,
        all of them get 0.26, not 0 and not 0.52
    """
    ref = np.sort(np.asarray(reference, dtype=float))
    if len(ref) == 0:
        raise ValueError("The reference group is empty")
    below = np.searchsorted(ref, values, side="left")
    up_to = np.searchsorted(ref, values, side="right")
    return (below + 0.5 * (up_to - below)) / len(ref)


def feature_column(
    features: pd.DataFrame,
    ptype: str,
    spec: Dict[str, Any]
    ) -> np.ndarray:
    """
    Returns the values that describe one place type, oriented so that higher means "more of it nearby"
    Args:
        features (pd.DataFrame): Feature table from step 04
        ptype (str): Place type (e.g. "nightclub")
        spec (Dict[str, Any]): Its entry in the config (feature: ring | dist | share)
    Returns:
        np.ndarray: ring count, area share, or minus the distance (closer = higher); zeros if the type is absent
    """
    prefix = {"ring": "ring_", "share": "share_", "dist": "dist_"}.get(spec["feature"])
    if prefix is None:
        raise ValueError(f"Unknown feature '{spec['feature']}' for {ptype} (use ring, dist or share)")
    column = prefix + ptype
    if column not in features.columns:
        print(f"-> No '{column}' in the features: {ptype} has no effect on the score")
        return np.zeros(len(features))
    values = features[column].to_numpy(dtype=float)
    return -values if spec["feature"] == "dist" else values


def compute_scores(
    features: pd.DataFrame,
    weights: Dict[str, Dict[str, Any]],
    factor: np.ndarray
    ) -> pd.DataFrame:
    """
    Turns the features into a score from 0 (least safe) to 100 (safest)
    Args:
        features (pd.DataFrame): Feature table (in_city, street_m and one column per place type)
        weights (Dict[str, Dict[str, Any]]): One entry per place type: feature, signed weight, optional centre flag
        factor (np.ndarray): Centre factor per hexagon, applied to the types with centre: true
    Returns:
        pd.DataFrame: has_street, in_class, one p_<type> percentile per type, raw, score
    Logic:
        1. The class is the city hexagons with some street: every hexagon is graded against it
        2. Each type becomes a percentile within the class ("more restaurants nearby than 80% of Milan")
        3. Each percentile is centred on the middle (p - 0.5), so a type with an average presence adds nothing;
           this way the centre factor fades a stop's effect towards neutral instead of penalising the outskirts
        4. raw = sum of weight x factor x (p - 0.5), divided by the sum of the absolute weights
        5. score = percentile of raw within the class x 100: "safer than score% of the city's walkable hexagons";
           hexagons with no street get no score (grey)
    """
    has_street = features["street_m"].to_numpy(dtype=float) > 0
    in_class = has_street & features["in_city"].astype(bool).to_numpy()
    if not in_class.any():
        raise ValueError("No city hexagon has streets: the class to grade against is empty")

    result = pd.DataFrame({"has_street": has_street, "in_class": in_class}, index=features.index)
    raw = np.zeros(len(features))
    total_weight = sum(abs(float(spec["weight"])) for spec in weights.values())
    for ptype, spec in weights.items():
        values = feature_column(features, ptype, spec)
        p = percentile_within(values, values[in_class])
        result[f"p_{ptype}"] = np.round(p, 3)
        f = factor if spec.get("centre") else 1.0
        raw += float(spec["weight"]) * f * (p - 0.5)

    raw = raw / total_weight
    score = np.round(100 * percentile_within(raw, raw[in_class]))
    result["raw"] = np.round(raw, 4)
    result["score"] = np.where(has_street, score, np.nan)
    return result


# === 4. CHECK UTILS ===

KNOWN_PLACES = {
    "Duomo": (45.4642, 9.1900), "Darsena / Navigli": (45.4535, 9.1795), "Centrale": (45.4860, 9.2040),
    "Parco Sempione": (45.4730, 9.1765), "Bovisa": (45.5030, 9.1600), "Scalo Farini": (45.4935, 9.1720)
}


def spot_check(
    scored: pd.DataFrame,
    resolution: int,
    places: Dict[str, tuple] = None
    ) -> pd.DataFrame:
    """
    Looks up the score of a few well-known places, with the place types that push it most up and down
    Args:
        scored (pd.DataFrame): Features joined with scores, indexed by h3_id
        resolution (int): H3 resolution of the grid
        places (Dict[str, tuple]): Name -> (lat, lon); defaults to six places in Milan
    Returns:
        pd.DataFrame: One row per place found in the grid
    """
    rows = []
    for name, (lat, lon) in (places or KNOWN_PLACES).items():
        cell = latlng_to_cell(lat, lon, resolution)
        if cell in scored.index:
            r = scored.loc[cell]
            rows.append({"place": name, "score": r["score"], "centre_km": round(r["centre_km"], 1)})
    return pd.DataFrame(rows)


def weight_sensitivity(
    features: pd.DataFrame,
    weights: Dict[str, Dict[str, Any]],
    factor: np.ndarray,
    base: pd.Series,
    draws: int = 30,
    seed: int = 0
    ) -> pd.DataFrame:
    """
    Re-scores the city with every weight moved by -1, 0 or +1 at random (signs kept) and compares with the base score
    Args:
        features (pd.DataFrame): Feature table
        weights (Dict[str, Dict[str, Any]]): The chosen weights
        factor (np.ndarray): Centre factor per hexagon
        base (pd.Series): Scores with the chosen weights
        draws (int): Number of random weight sets
        seed (int): Random seed, for repeatable results
    Returns:
        pd.DataFrame: One row per draw: rank correlation with the base, share of hexagons moving more than 20 points
    """
    print(f"-> Checking weight sensitivity on {draws} random weight sets...")
    # types absent from the features have no effect; leave them out so their warning is not repeated every draw
    prefix = {"ring": "ring_", "share": "share_", "dist": "dist_"}
    weights = {t: s for t, s in weights.items() if prefix.get(s["feature"], "") + t in features.columns}
    rng = np.random.default_rng(seed)
    mask = base.notna().to_numpy()
    rows = []
    for _ in range(draws):
        moved = {}
        for ptype, spec in weights.items():
            w = float(spec["weight"])
            new = abs(w) + rng.choice([-1, 0, 1])
            moved[ptype] = {**spec, "weight": np.sign(w) * max(1.0, new)}
        other = compute_scores(features, moved, factor)["score"].to_numpy()
        a, b = base.to_numpy()[mask], other[mask]
        rows.append({"rank_corr": pd.Series(a).corr(pd.Series(b), method="spearman"),
                     "moved_20": float(np.mean(np.abs(a - b) > 20))})
    return pd.DataFrame(rows)


def plot_score(
    scored: pd.DataFrame,
    city: gpd.GeoDataFrame,
    out_path: Path
    ) -> None:
    """
    Draws the check figure: the score on the map, hexagons without streets in grey
    Args:
        scored (pd.DataFrame): Features joined with scores (h3_id, score)
        city (gpd.GeoDataFrame): City outline
        out_path (Path): Where to save the PNG
    Returns:
        None
    """
    print("-> Drawing check figure...")
    shapes = hexagons_gdf(scored["h3_id"].tolist())
    shapes["score"] = scored["score"].to_numpy()
    fig, ax = plt.subplots(figsize=(10, 10))
    shapes[shapes["score"].isna()].plot(ax=ax, color="#b9bfca", linewidth=0)
    shapes[shapes["score"].notna()].plot(ax=ax, column="score", cmap="magma", vmin=0, vmax=100, linewidth=0,
                                         legend=True, legend_kwds={"label": "score: 0 least safe, 100 safest", "shrink": 0.6})
    city.boundary.plot(ax=ax, color="#2f6bd0", linewidth=0.8)
    ax.set_title("05 score: safer than X% of the city's walkable hexagons (grey: no street)")
    ax.set_axis_off()
    fig.tight_layout()
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


# === 5. MAIN EXECUTION BLOCK ===

def main_score():
    """
    Main execution block for scoring every hexagon from 0 (least safe) to 100 (safest)
    Usage:
        python -m src.05_score
    Steps:
        1. Load the config, the features (04) and the city centre (01)
        2. Count each hexagon's rings from the centre's hexagon and its factor for the way-home types
        3. Grade each place type within the class, combine with the signed weights, grade again: 0-100
        4. Check: score range, known places, ingredients that move together, weight sensitivity
        5. Save 05_scores.csv and the check figure
    Any failure (missing input, bad weights, write error) prints a message and exits with code 1
    """
    try:
        print("-> STARTING SCORE PIPELINE...")
        start = time.time()

        # load config and inputs
        config = load_config()
        city, _ = load_boundaries(config)
        metric_crs = get_metric_crs(city)
        out_dir = get_dir(config, "processed", per_city=True)
        features = pd.read_csv(require_file(out_dir / "04_features.csv", "src.04_hex_features"))
        weights = config["score"]["weights"]
        rings = config["score"]["centre_rings"]
        centre = load_centre(config)
        fig_dir = get_dir(config, "figures") / get_city_slug(config)
        fig_dir.mkdir(parents=True, exist_ok=True)

        # distance from the centre, ring factor
        centre_km = distance_to_centre_km(features, centre, metric_crs)
        centre_cell = latlng_to_cell(centre[0], centre[1], int(config["grid"]["resolution"]))
        rings_from_centre = np.array([grid_distance(centre_cell, h) for h in features["h3_id"]])
        factor = centre_factor(rings_from_centre, int(rings["full_k"]))
        print(f"-> Centre at {centre[0]:.4f}, {centre[1]:.4f} | city hexagons with full way-home weight: "
              f"{int((factor[features['in_city'].to_numpy()] == 1).sum()):,} of {int(features['in_city'].sum()):,}")

        # score
        print(f"-> Scoring with {len(weights)} place types...")
        scores = compute_scores(features, weights, factor)
        scored = pd.concat([features[["h3_id", "in_city", "lat", "lon"]], scores], axis=1)
        scored.insert(4, "centre_km", np.round(centre_km, 2))
        scored.insert(5, "centre_rings", rings_from_centre)
        scored.insert(6, "centre_factor", np.round(factor, 3))

        # checks
        cls = scored[scored["in_class"]]
        print(f"-> Class: {len(cls):,} city hexagons with streets | grey (no street): {int(scored['score'].isna().sum()):,}")
        print(f"-> Score range {scored['score'].min():.0f}-{scored['score'].max():.0f} | class median {cls['score'].median():.0f} (50 by construction)")
        print("-> Known places:")
        print(spot_check(scored.set_index("h3_id"), int(config["grid"]["resolution"])).to_string(index=False))
        corr = cls[[c for c in cls.columns if c.startswith("p_")]].corr(method="spearman")
        pairs = [(a, b, corr.loc[a, b]) for i, a in enumerate(corr.columns) for b in corr.columns[i + 1:] if abs(corr.loc[a, b]) > 0.7]
        print(f"-> Place types that move together (|rank corr| > 0.7): {len(pairs)}")
        for a, b, r in sorted(pairs, key=lambda x: -abs(x[2]))[:8]:
            print(f"   {a[2:]} ~ {b[2:]}: {r:.2f}")
        sens = weight_sensitivity(features, weights, factor, scored["score"])
        print(f"-> Weight sensitivity: rank correlation with the chosen weights median {sens['rank_corr'].median():.3f}, "
              f"lowest {sens['rank_corr'].min():.3f} | hexagons moving > 20 points: median {sens['moved_20'].median() * 100:.1f}%, "
              f"worst {sens['moved_20'].max() * 100:.1f}%")

        # save table and figure
        scored.to_csv(out_dir / "05_scores.csv", index=False)
        plot_score(scored, city, fig_dir / "05_score.png")
        print(f"-> Saved {out_dir / '05_scores.csv'} ({len(scored):,} rows)")
        print(f"-> Saved {fig_dir / '05_score.png'}")

        print(f"-> SCORE COMPLETED in {time.time() - start:.1f} s")

    except Exception as e:
        print(f"-> ERROR: could not compute the scores: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main_score()
