# src/07_check_zone_rosse.py


# === 1. IMPORTS ===

# general
import json
import re
import shutil
import sys
import time
import unicodedata
import urllib.request
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Dict, List, Tuple

# third party
import geopandas as gpd
import matplotlib
matplotlib.use("Agg")  # draw figures to files, never open a window
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy.stats import mannwhitneyu

# internal
from src.utils import get_city_slug, get_dir, hexagons_gdf, latlng_to_cell, load_boundaries, load_config, require_file


# === 2. STREET MATCHING UTILS ===

STREET_TYPES = ["via privata", "viale", "via", "piazzale", "piazzetta", "piazza", "corso", "largo", "alzaia", "ripa",
                "vicolo", "ponte", "sottopasso", "foro", "parco", "quartiere", "colonne"]
STOP_WORDS = {"di", "de", "del", "della", "dei", "delle", "d", "da", "dal", "la", "lo", "il", "e"}


def split_street_name(
    name: str
    ) -> Tuple[str, List[str]]:
    """
    Splits an Italian street name into its type and its other words, without accents, case or small words
    Args:
        name (str): e.g. "Via de Amicis", "Piazza Duca d'Aosta"
    Returns:
        Tuple[str, List[str]]: ("via", ["amicis"]), ("piazza", ["duca", "aosta"])
    """
    text = unicodedata.normalize("NFKD", str(name)).encode("ascii", "ignore").decode("ascii").lower()
    text = re.sub(r"\(.*?\)", " ", text)             # drop notes in brackets
    text = re.sub(r"[^a-z0-9 ]+", " ", text)          # apostrophes, dots, dashes become spaces
    text = re.sub(r"\s+", " ", text).strip()
    street_type = next((t for t in STREET_TYPES if text == t or text.startswith(t + " ")), "")
    rest = text[len(street_type):].split()
    return street_type, [w for w in rest if w not in STOP_WORDS]


def names_match(
    listed: str,
    osm_name: str,
    min_ratio: float = 0.85
    ) -> bool:
    """
    Tells whether a street from the Prefettura list and an OSM street name are the same street
    Args:
        listed (str): Name as written in the notice (often shortened: "Via Galvani")
        osm_name (str): Full OSM name ("Via Luigi Galvani")
        min_ratio (float): Similarity needed to accept a spelling difference ("Pioppete" vs "Pioppette")
    Returns:
        bool: True when the type is the same and the listed words are all in the OSM name, the surnames agree,
            or the two names are nearly identical
    Logic:
        The notice shortens names (first names dropped), so "all listed words appear in the OSM name" is the main
        rule; the same last word, or a near-identical spelling, catch "Cardinal / Cardinale" and typos.
        Matching is only tried near the zone's centre, so a same-named street elsewhere cannot slip in
    """
    t1, w1 = split_street_name(listed)
    t2, w2 = split_street_name(osm_name)
    # the notice sometimes writes "Via" for a "Viale" (Via Vittorio Veneto is Viale Vittorio Veneto)
    same_type = t1 == t2 or {t1, t2} == {"via", "viale"}
    if not same_type or not w1 or not w2:
        return False
    if set(w1) <= set(w2) or w1[-1] == w2[-1]:
        return True
    return SequenceMatcher(None, " ".join(w1), " ".join(w2)).ratio() >= min_ratio


def match_zone_streets(
    zones: pd.DataFrame,
    segments: gpd.GeoDataFrame,
    centres: Dict[str, Dict[str, float]],
    radius_m: float
    ) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """
    Finds the OSM street segments of every listed zona-rossa street
    Args:
        zones (pd.DataFrame): Prefettura list (zone, name, kind)
        segments (gpd.GeoDataFrame): Street segments from step 06 (u, v, key, name, names, geometry)
        centres (Dict[str, Dict[str, float]]): Rough centre of each zone
        radius_m (float): Largest distance from the zone's centre for a matching segment
    Returns:
        Tuple[pd.DataFrame, pd.DataFrame]: matched segments (zone, u, v, key), and one row per listed name
            with how many segments matched and which OSM names
    """
    print("-> Matching the listed streets to OpenStreetMap...")
    # a segment can carry several names (joined ways); it matches when any of them does
    aliases = segments["names"] if "names" in segments.columns else segments["name"]
    named = segments.assign(aliases=aliases)
    named = named[named["aliases"].notna()].copy()
    named["aliases"] = named["aliases"].astype(str).str.split("|")
    metric = named.estimate_utm_crs()
    mids = named.geometry.to_crs(metric).interpolate(0.5, normalized=True)
    matched, report = [], []
    for zone, group in zones.groupby("zone", sort=False):
        c = centres[zone]
        centre = gpd.GeoSeries(gpd.points_from_xy([c["lon"]], [c["lat"]]), crs="EPSG:4326").to_crs(metric).iloc[0]
        near = named[(mids.distance(centre) <= radius_m).to_numpy()]
        near_names = sorted({n for ns in near["aliases"] for n in ns})
        for _, row in group.iterrows():
            if row["kind"] != "street":
                report.append({"zone": zone, "name": row["name"], "kind": row["kind"], "segments": 0, "osm_names": "not a street"})
                continue
            hits = [n for n in near_names if names_match(row["name"], n)]
            segs = near[near["aliases"].apply(lambda ns: any(n in hits for n in ns)).to_numpy()]
            matched.append(segs[["u", "v", "key"]].assign(zone=zone))
            report.append({"zone": zone, "name": row["name"], "kind": "street", "segments": len(segs), "osm_names": "; ".join(hits)})
    return pd.concat(matched, ignore_index=True).drop_duplicates(), pd.DataFrame(report)


# === 3. COMPARISON UTILS ===

def download_file(
    url: str,
    out_path: Path,
    timeout_s: float = 60.0
    ) -> Path:
    """
    Downloads a file to a temporary name, and gives it its real name only once it is complete
    Args:
        url (str): Address of the file
        out_path (Path): Where the finished file goes
        timeout_s (float): Longest wait for the server at each step, in seconds
    Returns:
        Path: out_path, holding the whole file
    Logic:
        Writing straight to out_path left a half-written file after an interrupted download; the next run saw
        the file, skipped the download and failed to read it on every run. A ".part" file renamed at the end
        means out_path either holds the whole file or does not exist
    """
    print(f"-> Downloading {url}...")
    part = out_path.with_name(out_path.name + ".part")
    try:
        # note: the timeout covers each wait for data, not the whole download, so a slow but steady server is not cut off
        with urllib.request.urlopen(url, timeout=timeout_s) as response, open(part, "wb") as f:
            shutil.copyfileobj(response, f)
        if part.stat().st_size == 0:
            raise ValueError(f"The server sent an empty file for {url}")
        part.replace(out_path)
    finally:
        # a failed download leaves nothing behind
        if part.exists():
            part.unlink()
    return out_path


def auc(
    inside: np.ndarray,
    outside: np.ndarray
    ) -> Tuple[float, float]:
    """
    Measures how often a zona-rossa hexagon scores higher than an ordinary one
    Args:
        inside (np.ndarray): Scores of zona-rossa hexagons
        outside (np.ndarray): Scores of the other city hexagons
    Returns:
        Tuple[float, float]: AUC (0.5 = no difference, above 0.5 = zone rosse score as SAFER), two-sided p-value
    Logic:
        AUC = Mann-Whitney U / (n_inside x n_outside): the probability that a random zona-rossa hexagon has a higher
        score than a random other one. A score that matched the Prefettura's view would give an AUC well below 0.5
    """
    u, p = mannwhitneyu(inside, outside, alternative="two-sided")
    return float(u / (len(inside) * len(outside))), float(p)


def osm_vs_licences(
    scores: pd.DataFrame,
    places: gpd.GeoDataFrame,
    licences: gpd.GeoDataFrame,
    food_types: List[str],
    resolution: int,
    bands_km: List[float] = None
    ) -> Tuple[pd.DataFrame, Dict[str, Any]]:
    """
    Compares OSM's bars and restaurants with the Comune's licence register, per hexagon and by distance from the centre
    Args:
        scores (pd.DataFrame): Step 05 scores (h3_id, in_city, in_class, centre_km)
        places (gpd.GeoDataFrame): Step 02 places
        licences (gpd.GeoDataFrame): Comune ds58 points (licensed bars and restaurants "in piano")
        food_types (List[str]): OSM types comparable with the register
        resolution (int): H3 resolution
        bands_km (List[float]): Edges of the distance bands from the centre
    Returns:
        Tuple[pd.DataFrame, Dict[str, Any]]: coverage per band, and summary numbers
    Logic:
        If OSM missed places evenly, the ratio OSM / register would be the same everywhere and the score would only be
        shifted. A ratio that falls with distance from the centre means the outskirts look emptier than they are
    """
    print("-> Comparing OSM with the licence register...")
    bands_km = bands_km or [0, 2, 4, 6, 20]
    city = scores[scores["in_city"]].set_index("h3_id")
    osm = places[(places["type"].isin(food_types)) & ~places["is_area"].astype(bool)]
    osm_counts = osm["h3_id"].value_counts()
    pts = licences[licences.geometry.notna() & ~licences.geometry.is_empty]
    lic_cells = pd.Series([latlng_to_cell(p.y, p.x, resolution) for p in pts.geometry])
    lic_counts = lic_cells.value_counts()

    table = pd.DataFrame({"osm": osm_counts.reindex(city.index).fillna(0), "licensed": lic_counts.reindex(city.index).fillna(0),
                          "centre_km": city["centre_km"]})
    table["band"] = pd.cut(table["centre_km"], bands_km, right=False)
    per_band = table.groupby("band", observed=True)[["osm", "licensed"]].sum()
    per_band["osm_per_licensed"] = (per_band["osm"] / per_band["licensed"]).round(2)
    busy = table[(table["osm"] > 0) | (table["licensed"] > 0)]
    summary = {
        "osm_food_places_in_city": int(table["osm"].sum()),
        "licensed_in_city": int(table["licensed"].sum()),
        "licences_without_coordinates": int(len(licences) - len(pts)),
        "rank_corr_per_hexagon": round(float(busy["osm"].corr(busy["licensed"], method="spearman")), 3),
        "hexagons_with_licences_but_no_osm": int(((table["licensed"] > 0) & (table["osm"] == 0)).sum()),
        "hexagons_with_licences": int((table["licensed"] > 0).sum())
    }
    return per_band, summary


# === 4. CHECK UTILS ===

def plot_zone_check(
    scored: pd.DataFrame,
    zone_hexes: pd.DataFrame,
    city: gpd.GeoDataFrame,
    out_path: Path
    ) -> None:
    """
    Draws the zone check: the score map with zone rosse outlined, and the score distribution per zone
    Args:
        scored (pd.DataFrame): Step 05 scores
        zone_hexes (pd.DataFrame): h3_id, zone
        city (gpd.GeoDataFrame): City outline
        out_path (Path): Where to save the PNG
    Returns:
        None
    """
    print("-> Drawing zone rosse figure...")
    fig, (ax_map, ax_box) = plt.subplots(1, 2, figsize=(16, 8), gridspec_kw={"width_ratios": [1.1, 1]})
    cls = scored[scored["in_class"]]
    shapes = hexagons_gdf(cls["h3_id"].tolist())
    shapes["score"] = cls["score"].to_numpy()
    shapes.plot(ax=ax_map, column="score", cmap="RdYlGn", vmin=0, vmax=100, linewidth=0, alpha=0.75,
                legend=True, legend_kwds={"label": "score (0 least safe, 100 safest)", "shrink": 0.6})
    zones = hexagons_gdf(zone_hexes["h3_id"].unique().tolist())
    zones.boundary.plot(ax=ax_map, color="#111111", linewidth=0.7)
    city.boundary.plot(ax=ax_map, color="#555555", linewidth=0.6)
    ax_map.set_title("Score, with the zone rosse hexagons outlined")
    ax_map.set_axis_off()

    names = list(dict.fromkeys(zone_hexes["zone"]))
    data = [cls.loc[cls["h3_id"].isin(zone_hexes.loc[zone_hexes["zone"] == z, "h3_id"]), "score"].to_numpy() for z in names]
    data.append(cls.loc[~cls["h3_id"].isin(zone_hexes["h3_id"]), "score"].to_numpy())
    # matplotlib 3.10 replaced vert=False with orientation="horizontal", and 3.9 renamed "labels" to "tick_labels"
    labels = names + ["rest of the city"]
    try:
        ax_box.boxplot(data, orientation="horizontal", tick_labels=labels)
    except TypeError:
        try:
            ax_box.boxplot(data, vert=False, tick_labels=labels)
        except TypeError:
            ax_box.boxplot(data, vert=False, labels=labels)
    ax_box.axvline(50, color="#999999", linestyle="--", linewidth=0.8)
    ax_box.set_xlabel("score")
    ax_box.set_title("Score inside each zona rossa vs the rest of the city")
    fig.tight_layout()
    fig.savefig(out_path, dpi=130)
    plt.close(fig)


def plot_coverage(
    per_band: pd.DataFrame,
    out_path: Path
    ) -> None:
    """
    Draws the OSM completeness check: OSM bars and restaurants per licensed one, by distance from the centre
    Args:
        per_band (pd.DataFrame): Output of osm_vs_licences
        out_path (Path): Where to save the PNG
    Returns:
        None
    """
    print("-> Drawing OSM coverage figure...")
    fig, ax = plt.subplots(figsize=(8, 4.5))
    labels = [f"{int(b.left)}-{int(b.right)} km" if b.right < 20 else f"{int(b.left)}+ km" for b in per_band.index]
    ax.bar(labels, per_band["osm_per_licensed"], color="#6d28d9")
    for i, (r, o, l) in enumerate(zip(per_band["osm_per_licensed"], per_band["osm"], per_band["licensed"])):
        ax.text(i, r + 0.01, f"{r:.2f}\n({int(o)} / {int(l)})", ha="center", va="bottom", fontsize=9)
    ax.set_ylabel("OSM bars + restaurants per licensed one")
    ax.set_xlabel("distance from the centre")
    ax.set_ylim(0, max(1.0, per_band["osm_per_licensed"].max() * 1.25))
    ax.set_title("How complete is OpenStreetMap? (Comune ds58 licences as reference)")
    fig.tight_layout()
    fig.savefig(out_path, dpi=130)
    plt.close(fig)


# === 5. MAIN EXECUTION BLOCK ===

def main_check_zone_rosse():
    """
    Main execution block for checking the score against Milan-only data
    Usage:
        python -m src.07_check_zone_rosse
    Steps:
        1. Load the config, the scores (05), places (02), street split (03) and street names (06)
        2. Match the Prefettura's zona-rossa streets to OSM segments near each zone, and those to hexagons
        3. Compare scores inside and outside the zone rosse (AUC), overall, per zone and among equally lively hexagons
        4. Compare OSM bars and restaurants with the Comune's licence register, by distance from the centre
        5. Save the tables, the summary and two figures
    Any failure (missing input, no internet for the register, write error) prints a message and exits with code 1
    """
    try:
        print("-> STARTING CHECKS PIPELINE...")
        start = time.time()

        # load config and inputs
        config = load_config()
        checks = config["checks"]
        if get_city_slug(config) != checks.get("city", "milan"):
            print(f"-> Skipped: these checks use {checks.get('city', 'milan')}-only data, the config's city is {get_city_slug(config)}")
            return
        city, _ = load_boundaries(config)
        proc_dir = get_dir(config, "processed", per_city=True)
        ext_dir = get_dir(config, "external")
        app_dir = get_dir(config, "app", per_city=True)
        fig_dir = get_dir(config, "figures") / get_city_slug(config)
        fig_dir.mkdir(parents=True, exist_ok=True)
        scored = pd.read_csv(require_file(proc_dir / "05_scores.csv", "src.05_score"))
        features = pd.read_csv(require_file(proc_dir / "04_features.csv", "src.04_hex_features"))
        places = gpd.read_parquet(require_file(proc_dir / "02_places.parquet", "src.02_places"))
        street_hex = pd.read_csv(require_file(proc_dir / "03_street_hex.csv", "src.03_streets"))
        segments = gpd.read_parquet(require_file(app_dir / "edges.parquet", "src.06_prepare_app"))
        zones = pd.read_csv(require_file(ext_dir / checks["zone_rosse_file"], "the zone rosse list (see data/external/README.md)"))

        # check 1: zone rosse
        matched, report = match_zone_streets(zones, segments, checks["zone_centres"], float(checks["match_radius_m"]))
        zone_hexes = matched.merge(street_hex[["u", "v", "key", "h3_id"]], on=["u", "v", "key"])[["zone", "h3_id"]].drop_duplicates()
        streets = report[report["kind"] == "street"]
        print(f"-> Listed streets found in OSM: {int((streets['segments'] > 0).sum())} of {len(streets)} "
              f"| areas not matched: {int((report['kind'] != 'street').sum())}")
        print(report[report["kind"] == "street"].groupby("zone", sort=False)["segments"].apply(lambda s: f"{int((s > 0).sum())}/{len(s)}").to_string())
        missing = streets[streets["segments"] == 0]
        if len(missing):
            print("-> Not found: " + ", ".join(f"{z}: {n}" for z, n in zip(missing["zone"], missing["name"])))

        cls = scored[scored["in_class"]].copy()
        cls["in_zone"] = cls["h3_id"].isin(set(zone_hexes["h3_id"]))
        overall_auc, overall_p = auc(cls.loc[cls["in_zone"], "score"].to_numpy(), cls.loc[~cls["in_zone"], "score"].to_numpy())
        print(f"-> Zone rosse hexagons in the class: {int(cls['in_zone'].sum())} | median score inside {cls.loc[cls['in_zone'], 'score'].median():.0f}, "
              f"outside {cls.loc[~cls['in_zone'], 'score'].median():.0f} | AUC {overall_auc:.2f} (p = {overall_p:.1e})")

        per_zone = []
        for zone in zones["zone"].unique():
            ids = set(zone_hexes.loc[zone_hexes["zone"] == zone, "h3_id"])
            inside = cls.loc[cls["h3_id"].isin(ids), "score"].to_numpy()
            if len(inside) >= 3:
                a, p = auc(inside, cls.loc[~cls["in_zone"], "score"].to_numpy())
                per_zone.append({"zone": zone, "hexagons": len(inside), "median_score": float(np.median(inside)), "auc": round(a, 2)})
        per_zone = pd.DataFrame(per_zone)
        print(per_zone.to_string(index=False))

        # like-for-like: among the liveliest third of hexagons, do zone rosse still score higher?
        night_cols = [c for c in ["ring_restaurant", "ring_bar", "ring_pub", "ring_fast_food", "ring_nightclub", "ring_biergarten"] if c in features.columns]
        lively = features.set_index("h3_id")[night_cols].sum(axis=1)
        cls["lively"] = cls["h3_id"].map(lively)
        top = cls[cls["lively"] >= cls["lively"].quantile(2 / 3)]
        lively_auc, lively_p = auc(top.loc[top["in_zone"], "score"].to_numpy(), top.loc[~top["in_zone"], "score"].to_numpy())
        print(f"-> Among the liveliest third of hexagons ({len(top):,}, {int(top['in_zone'].sum())} in zone rosse): AUC {lively_auc:.2f} (p = {lively_p:.1e})")

        # check 2: OSM vs licence register
        lic_path = ext_dir / checks["licences_file"]
        if not lic_path.is_file():
            print("-> Licence register (ds58) not found locally")
            download_file(checks["licences_url"], lic_path)
        licences = gpd.read_file(lic_path)
        per_band, coverage = osm_vs_licences(scored, places, licences, checks["osm_food_types"], int(config["grid"]["resolution"]))
        print(f"-> OSM food and drink places in the city: {coverage['osm_food_places_in_city']:,} | licensed: {coverage['licensed_in_city']:,} "
              f"(+{coverage['licences_without_coordinates']} without coordinates) | rank correlation per hexagon {coverage['rank_corr_per_hexagon']}")
        print(f"-> Hexagons with licensed places but none in OSM: {coverage['hexagons_with_licences_but_no_osm']:,} of {coverage['hexagons_with_licences']:,}")
        print(per_band.to_string())

        # save tables, summary, figures
        report.to_csv(proc_dir / "07_zone_streets.csv", index=False)
        zone_hexes.to_csv(proc_dir / "07_zone_hexagons.csv", index=False)
        summary = {
            "zone_rosse": {"listed_streets": len(streets), "found_in_osm": int((streets["segments"] > 0).sum()),
                           "hexagons_in_class": int(cls["in_zone"].sum()),
                           "median_inside": float(cls.loc[cls["in_zone"], "score"].median()), "median_outside": float(cls.loc[~cls["in_zone"], "score"].median()),
                           "auc": round(overall_auc, 3), "p_value": overall_p, "auc_liveliest_third": round(lively_auc, 3), "p_value_liveliest_third": lively_p,
                           "per_zone": per_zone.to_dict(orient="records")},
            "osm_vs_licences": {**coverage, "per_band": {str(k): v for k, v in per_band["osm_per_licensed"].items()}}
        }
        (proc_dir / "07_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
        plot_zone_check(scored, zone_hexes, city, fig_dir / "07_zone_rosse.png")
        plot_coverage(per_band, fig_dir / "07_osm_coverage.png")
        print(f"-> Saved 07_zone_streets.csv, 07_zone_hexagons.csv, 07_summary.json in {proc_dir}")
        print(f"-> Saved 07_zone_rosse.png and 07_osm_coverage.png in {fig_dir}")

        print(f"-> CHECKS COMPLETED in {time.time() - start:.1f} s")

    except Exception as e:
        print(f"-> ERROR: could not run the checks: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main_check_zone_rosse()
