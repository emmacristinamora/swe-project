# experiments/licences_score.py


# === 1. IMPORTS ===

# general
import importlib
import json
import sys

# third party
import geopandas as gpd
import matplotlib
matplotlib.use("Agg")  # draw figures to files, never open a window
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

# internal
from src.utils import get_city_slug, get_dir, hexagons_gdf, latlng_to_cell, load_config, require_file

features_mod = importlib.import_module("src.04_hex_features")
score_mod = importlib.import_module("src.05_score")
checks = importlib.import_module("src.07_check_zone_rosse")


# === 2. REGISTER UTILS ===

# register categories -> our place types, in priority order (a place with several categories takes the first match)
CATEGORY_RULES = [
    ("restaurant", ["ristorante", "trattoria", "osteria", "pizzeri"]),
    ("fast_food", ["tavole calde", "fast food", "self service"]),
    ("pub", ["wine bar", "birreria", "pub", "enoteche"]),
    ("bar", ["bar"])
]


def register_type(
    description: str
    ) -> str:
    """
    Maps a licence's description to one of our place types
    Args:
        description (str): The register's "denominazione_pe" (one or more categories)
    Returns:
        str: restaurant, fast_food, pub, bar, or "" when nothing matches
    Logic:
        "Disco bar, america bar, locali serali" counts as a bar here: it is not clear that these are nightclubs,
        and nightclubs keep coming from OpenStreetMap
    """
    text = str(description).lower()
    for ptype, words in CATEGORY_RULES:
        if any(w in text for w in words):
            return ptype
    return ""


def counts_from_register(
    licences: gpd.GeoDataFrame,
    hex_ids: list,
    resolution: int
    ) -> pd.DataFrame:
    """
    Counts licensed places of each type per hexagon
    Args:
        licences (gpd.GeoDataFrame): Register ds58 (points, denominazione_pe)
        hex_ids (list): Hexagon ids of the grid
        resolution (int): H3 resolution
    Returns:
        pd.DataFrame: Index h3_id, columns n_restaurant, n_fast_food, n_pub, n_bar
    """
    pts = licences[licences.geometry.notna() & ~licences.geometry.is_empty].copy()
    pts["ptype"] = pts["denominazione_pe"].apply(register_type)
    pts = pts[pts["ptype"] != ""]
    pts["h3_id"] = [latlng_to_cell(p.y, p.x, resolution) for p in pts.geometry]
    counts = pd.crosstab(pts["h3_id"], pts["ptype"]).reindex(index=hex_ids, fill_value=0)
    counts.columns = [f"n_{c}" for c in counts.columns]
    return counts


# === 3. MAIN EXECUTION BLOCK ===

def main_licences_score():
    """
    Main execution block for the experiment: the score with the Comune's licence register instead of OSM for bars and restaurants
    Usage:
        python -m experiments.licences_score   (after steps 04, 05 and 07)
    Steps:
        1. Load the features (04), scores (05), zona-rossa hexagons (07) and the register (ds58)
        2. In city hexagons, replace OSM's counts of restaurants, fast food, pubs and bars with the register's;
           buffer hexagons keep OSM (the register covers only the Comune); recompute the neighbourhood counts
        3. Score again with the same weights and centre factor
        4. Compare with the OSM score: overall agreement, by distance from the centre, known places, zone rosse
        5. Save the summary and a map of the difference
    This is an experiment: nothing here changes the pipeline or the map
    """
    try:
        print("-> STARTING LICENCES SCORE EXPERIMENT...")
        config = load_config()
        proc_dir = get_dir(config, "processed", per_city=True)
        ext_dir = get_dir(config, "external")
        fig_dir = get_dir(config, "figures") / get_city_slug(config)
        res = int(config["grid"]["resolution"])
        features = pd.read_csv(require_file(proc_dir / "04_features.csv", "src.04_hex_features"))
        scored = pd.read_csv(require_file(proc_dir / "05_scores.csv", "src.05_score"))
        zones = pd.read_csv(require_file(proc_dir / "07_zone_hexagons.csv", "src.07_check_zone_rosse"))
        licences = gpd.read_file(require_file(ext_dir / config["checks"]["licences_file"], "src.07_check_zone_rosse"))
        hex_ids = features["h3_id"].tolist()

        # per-hexagon counts: register in the city, OSM in the buffer
        reg = counts_from_register(licences, hex_ids, res)
        in_city = features["in_city"].to_numpy()
        mixed = pd.DataFrame(index=pd.Index(hex_ids, name="h3_id"))
        for col in reg.columns:
            osm = features[col].to_numpy() if col in features.columns else np.zeros(len(features))
            mixed[col] = np.where(in_city, reg[col].to_numpy(), osm)
        print("-> City totals, OSM vs register: " + ", ".join(
            f"{c[2:]} {int(features.loc[in_city, c].sum()) if c in features else 0:,} vs {int(reg.loc[in_city, c].sum()):,}" for c in reg.columns))

        # neighbourhood counts and new score
        adjacency = features_mod.hex_adjacency_matrix(hex_ids, int(config["features"]["ring_k"]))
        rings = features_mod.ring_counts(mixed, adjacency)
        alt = features.copy()
        for col in rings.columns:
            alt[col] = rings[col].to_numpy()
        new = score_mod.compute_scores(alt, config["score"]["weights"], scored["centre_factor"].to_numpy())
        scored["score_register"] = new["score"].to_numpy()

        # comparison
        cls = scored[scored["in_class"]].copy()
        corr = cls["score"].corr(cls["score_register"], method="spearman")
        moved = float((np.abs(cls["score"] - cls["score_register"]) > 20).mean())
        bands = pd.cut(cls["centre_km"], [0, 2, 4, 6, 20], right=False)
        by_band = cls.groupby(bands, observed=True)[["score", "score_register"]].mean().round(1)
        print(f"-> Rank correlation with the OSM score {corr:.3f} | hexagons moving more than 20 points: {moved * 100:.1f}%")
        print("-> Mean score by distance from the centre (OSM vs register):")
        print(by_band.to_string())

        in_zone = cls["h3_id"].isin(set(zones["h3_id"])).to_numpy()
        auc_osm, _ = checks.auc(cls.loc[in_zone, "score"].to_numpy(), cls.loc[~in_zone, "score"].to_numpy())
        auc_reg, _ = checks.auc(cls.loc[in_zone, "score_register"].to_numpy(), cls.loc[~in_zone, "score_register"].to_numpy())
        per_zone = []
        for z in zones["zone"].unique():
            ids = cls["h3_id"].isin(set(zones.loc[zones["zone"] == z, "h3_id"])).to_numpy()
            per_zone.append({"zone": z, "median_osm": float(cls.loc[ids, "score"].median()), "median_register": float(cls.loc[ids, "score_register"].median())})
        per_zone = pd.DataFrame(per_zone)
        print(f"-> Zone rosse AUC: OSM {auc_osm:.2f}, register {auc_reg:.2f}")
        print(per_zone.to_string(index=False))

        known = {"Duomo": (45.4642, 9.1900), "Brera": (45.4720, 9.1880), "Darsena": (45.4535, 9.1795), "Centrale": (45.4855, 9.2035),
                 "Via Gola": (45.4472, 9.1752), "Rogoredo": (45.4335, 9.2390), "Isola": (45.4880, 9.1890), "Parco Sempione": (45.4730, 9.1765),
                 "Via Padova (Crespi)": (45.4985, 9.2270), "Bovisa": (45.5030, 9.1600)}
        by_id = scored.set_index("h3_id")
        spots = pd.DataFrame([{"place": n, "osm": by_id.loc[latlng_to_cell(a, o, res), "score"], "register": by_id.loc[latlng_to_cell(a, o, res), "score_register"]}
                              for n, (a, o) in known.items()])
        print("-> Known places:")
        print(spots.to_string(index=False))

        # save
        summary = {"rank_corr": round(float(corr), 3), "moved_over_20": round(moved, 3), "auc_osm": round(auc_osm, 3), "auc_register": round(auc_reg, 3),
                   "mean_by_band": {str(k): v for k, v in by_band.to_dict(orient="index").items()},
                   "per_zone": per_zone.to_dict(orient="records"), "known_places": spots.to_dict(orient="records")}
        cls[["h3_id", "score_register"]].to_csv(proc_dir / "experiment_licences_scores.csv", index=False)
        (proc_dir / "experiment_licences_score.json").write_text(json.dumps(summary, indent=2, default=float), encoding="utf-8")
        shapes = hexagons_gdf(cls["h3_id"].tolist())
        shapes["diff"] = (cls["score_register"] - cls["score"]).to_numpy()
        fig, ax = plt.subplots(figsize=(9, 9))
        shapes.plot(ax=ax, column="diff", cmap="RdBu", vmin=-40, vmax=40, linewidth=0, legend=True,
                    legend_kwds={"label": "score with the register − score with OSM", "shrink": 0.6})
        ax.set_title("Where the licence register changes the score (blue = safer, red = less safe)")
        ax.set_axis_off()
        fig.tight_layout()
        fig.savefig(fig_dir / "experiment_licences_score.png", dpi=130)
        plt.close(fig)
        print(f"-> Saved experiment_licences_score.json in {proc_dir} and the figure in {fig_dir}")
        print("-> LICENCES SCORE EXPERIMENT COMPLETED")

    except Exception as e:
        print(f"-> ERROR: could not run the experiment: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main_licences_score()
