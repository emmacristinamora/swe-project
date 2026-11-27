# src/06_prepare_app.py


# === 1. IMPORTS ===

# general
import json
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

# third party
import numpy as np
import osmnx as ox
import pandas as pd

# internal
from src.utils import get_dir, hexagons_gdf, load_boundaries, load_centre, load_config, require_file


# === 2. DANGER UTILS ===

def edge_danger(
    street_hex: pd.DataFrame,
    scores: pd.DataFrame
    ) -> pd.DataFrame:
    """
    Gives every street segment a danger between 0 (safest) and 1 (least safe)
    Args:
        street_hex (pd.DataFrame): Step 03 split (u, v, key, h3_id, metres)
        scores (pd.DataFrame): Step 05 scores (h3_id, score)
    Returns:
        pd.DataFrame: u, v, key, danger
    Logic:
        A segment's danger is the average of (1 - score / 100) over the hexagons it crosses, weighted by
        how many of its metres lie in each: a street that is 80% in a dark park and 20% on a lively square
        is mostly as dangerous as the park
    """
    print("-> Computing the danger of each street segment...")
    pieces = street_hex.merge(scores[["h3_id", "score"]], on="h3_id", how="left")
    pieces = pieces[pieces["score"].notna()].copy()
    pieces["weighted"] = pieces["metres"] * (1 - pieces["score"] / 100)
    grouped = pieces.groupby(["u", "v", "key"], as_index=False)[["weighted", "metres"]].sum()
    grouped["danger"] = (grouped["weighted"] / grouped["metres"]).clip(0, 1).round(3)
    return grouped[["u", "v", "key", "danger"]]


# === 3. EXPLANATION UTILS ===

# how each place type reads in the tooltip: (when it helps or hurts because it is there, ... because it is not)
TYPE_PHRASES = {
    "restaurant": ("restaurants nearby", "few restaurants nearby"),
    "bar": ("bars nearby", "few bars nearby"),
    "pub": ("pubs nearby", "few pubs nearby"),
    "biergarten": ("beer gardens nearby", "no beer gardens nearby"),
    "cinema": ("a cinema nearby", "no cinema nearby"),
    "theatre": ("a theatre nearby", "no theatre nearby"),
    "nightclub": ("nightclubs nearby", "no nightclubs nearby"),
    "hotel_high": ("upscale hotels nearby", "no upscale hotels nearby"),
    "hotel_low": ("budget hotels nearby", "no budget hotels nearby"),
    "police": ("close to the police", "far from the police"),
    "pharmacy": ("close to a pharmacy", "far from a pharmacy"),
    "hospital": ("close to a hospital", "far from a hospital"),
    "fire_station": ("close to a fire station", "far from a fire station"),
    "subway": ("close to the metro", "far from the metro"),
    "tram_stop": ("close to a tram stop", "far from a tram stop"),
    "bus_stop": ("close to a bus stop", "far from a bus stop"),
    "station": ("close to a train station", "far from a train station"),
    "office": ("offices, empty at night", "few offices"),
    "school": ("schools, empty at night", "few schools"),
    "kindergarten": ("nurseries, empty at night", "few nurseries"),
    "university": ("university buildings, empty at night", "no university buildings"),
    "college": ("colleges, empty at night", "no colleges"),
    "clothes": ("shops that close in the evening", "few daytime shops"),
    "shoes": ("shops that close in the evening", "few daytime shops"),
    "fashion": ("shops that close in the evening", "few daytime shops"),
    "park": ("inside or next to a park", "no park"),
    "cemetery": ("next to a cemetery", "no cemetery"),
    "garden": ("gardens", "no gardens"),
    "pitch": ("sports fields", "no sports fields")
}


def hex_reasons(
    scores: pd.DataFrame,
    weights: Dict[str, Dict[str, Any]],
    top: int = 2
    ) -> List[Dict[str, List[str]]]:
    """
    Explains each hexagon's score with the place types that push it most up and down
    Args:
        scores (pd.DataFrame): Step 05 scores (p_<type> percentiles, centre_factor)
        weights (Dict[str, Dict[str, Any]]): Score weights from the config
        top (int): How many reasons to keep on each side
    Returns:
        List[Dict[str, List[str]]]: One {"up": [...], "down": [...]} per row of scores
    Logic:
        Uses the same contribution as step 05, weight x factor x (p - 0.5); a type's phrase depends on whether
        the place is there (p > 0.5) or not, so "far from the police" and "no nightclubs nearby" both read naturally
    """
    print("-> Writing the reasons behind each score...")
    active = {t: s for t, s in weights.items() if float(s["weight"]) != 0 and f"p_{t}" in scores.columns}
    types = list(active)
    p = scores[[f"p_{t}" for t in types]].to_numpy(dtype=float)
    w = np.array([float(active[t]["weight"]) for t in types])
    fades = np.array([bool(active[t].get("centre")) for t in types])
    factor = np.where(fades[None, :], scores["centre_factor"].to_numpy(dtype=float)[:, None], 1.0)
    contrib = w[None, :] * factor * (p - 0.5)

    reasons = []
    for row_c, row_p in zip(contrib, p):
        order = np.argsort(row_c)
        up, down = [], []
        for j in order[::-1][:top]:
            if row_c[j] > 0.001:
                up.append(TYPE_PHRASES.get(types[j], (types[j], types[j]))[0 if row_p[j] > 0.5 else 1])
        for j in order[:top]:
            if row_c[j] < -0.001:
                down.append(TYPE_PHRASES.get(types[j], (types[j], types[j]))[0 if row_p[j] > 0.5 else 1])
        reasons.append({"up": list(dict.fromkeys(up)), "down": list(dict.fromkeys(down))})
    return reasons


# === 4. EXPORT UTILS ===

def street_names(
    value: Any
    ) -> List[str]:
    """
    Turns an OSM name field into a sorted list of the street's names
    Args:
        value (Any): A name, a list of names (osmnx merges the names of joined ways), or nothing
    Returns:
        List[str]: The distinct names in alphabetical order (empty when the segment has no name)
    Logic:
        osmnx builds the merged lists from sets, whose order can change from one run to the next; keeping all
        names, sorted, makes the display name and the zone-rosse matching the same on every run
    """
    if isinstance(value, (list, tuple, set, np.ndarray)):
        return sorted({str(n) for n in value if isinstance(n, str) and n.strip()})
    if isinstance(value, str) and value.strip():
        return [value]
    return []


def export_hexagons(
    scores: pd.DataFrame,
    reasons: List[Dict[str, List[str]]],
    out_path: Path
    ) -> int:
    """
    Writes the scored hexagons as GeoJSON for the map: shape, score and reasons
    Args:
        scores (pd.DataFrame): Step 05 scores (h3_id, score)
        reasons (List[Dict[str, List[str]]]): Output of hex_reasons, same row order
        out_path (Path): Where to write hexagons.geojson
    Returns:
        int: Number of hexagons written (grey hexagons, with no street, are left out)
    """
    keep = scores["score"].notna().to_numpy()
    shapes = hexagons_gdf(scores.loc[keep, "h3_id"].tolist())
    shapes["score"] = scores.loc[keep, "score"].astype(int).to_numpy()
    shapes["up"] = [", ".join(r["up"]) for r, k in zip(reasons, keep) if k]
    shapes["down"] = [", ".join(r["down"]) for r, k in zip(reasons, keep) if k]
    shapes.to_file(out_path, driver="GeoJSON", COORDINATE_PRECISION=6)
    return len(shapes)


# === 5. MAIN EXECUTION BLOCK ===

def main_prepare_app():
    """
    Main execution block for preparing the files the web app reads
    Usage:
        python -m src.06_prepare_app
    Steps:
        1. Load the config, the scores (05), the street split (03) and the walking network (03)
        2. Give every street segment its danger from the hexagons it crosses
        3. Save the network as two compact tables (segments with shape and danger, intersections)
        4. Save the scored hexagons with their reasons, the outline and the app settings
    Any failure (missing input, write error) prints a message and exits with code 1
    """
    try:
        print("-> STARTING PREPARE APP PIPELINE...")
        start = time.time()

        # load config and inputs
        config = load_config()
        proc_dir = get_dir(config, "processed", per_city=True)
        app_dir = get_dir(config, "app", per_city=True)
        scores = pd.read_csv(require_file(proc_dir / "05_scores.csv", "src.05_score"))
        street_hex = pd.read_csv(require_file(proc_dir / "03_street_hex.csv", "src.03_streets"))
        graph = ox.load_graphml(require_file(proc_dir / "03_streets.graphml", "src.03_streets"))
        city, _ = load_boundaries(config)
        centre = load_centre(config)

        # danger per segment
        danger = edge_danger(street_hex, scores)
        nodes, edges = ox.graph_to_gdfs(graph, fill_edge_geometry=True)
        edges = edges.reset_index()[["u", "v", "key", "length", "name", "geometry"]]
        # every name kept for matching ("|"-separated), the first in alphabetical order shown on the map
        names = edges["name"].apply(street_names)
        edges["names"] = names.apply(lambda ns: "|".join(ns) if ns else None)
        edges["name"] = names.apply(lambda ns: ns[0] if ns else None)
        edges = edges.merge(danger, on=["u", "v", "key"], how="left")
        # note: a few segments at the very edge of the buffer have no scored hexagon; they get the highest danger,
        # so routes avoid leaving the scored area instead of treating unknown streets as safe
        missing = int(edges["danger"].isna().sum())
        edges["danger"] = edges["danger"].fillna(1.0)
        print(f"-> Segments: {len(edges):,} | without a scored hexagon (danger set to 1): {missing:,}")

        # save network tables
        edges.to_parquet(app_dir / "edges.parquet")
        pd.DataFrame({"node": nodes.index, "lat": nodes["y"].round(7), "lon": nodes["x"].round(7)}).to_parquet(app_dir / "nodes.parquet")

        # hexagons, outline, settings
        reasons = hex_reasons(scores, config["score"]["weights"])
        n_hex = export_hexagons(scores, reasons, app_dir / "hexagons.geojson")
        city.to_file(app_dir / "city.geojson", driver="GeoJSON")
        bounds = city.total_bounds
        meta = {
            "city_name": config["project"]["city_name"],
            "centre": {"lat": centre[0], "lon": centre[1]},
            "bounds": [[float(bounds[0]), float(bounds[1])], [float(bounds[2]), float(bounds[3])]],
            "hexagons": n_hex,
            "walk_speed_m_per_min": 83.3
        }
        (app_dir / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
        print(f"-> Saved edges.parquet, nodes.parquet, hexagons.geojson ({n_hex:,} hexagons), city.geojson, meta.json in {app_dir}")

        print(f"-> PREPARE APP COMPLETED in {time.time() - start:.1f} s")

    except Exception as e:
        print(f"-> ERROR: could not prepare the app files: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main_prepare_app()
