# src/04_hex_features.py


# === 1. IMPORTS ===

# general
import sys
import time
from pathlib import Path
from typing import List

# third party
import geopandas as gpd
import matplotlib
matplotlib.use("Agg")  # draw figures to files, never open a window
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import scipy.sparse as sp
import shapely
from scipy.spatial import cKDTree

# internal
from src.utils import get_city_slug, get_dir, get_metric_crs, grid_disk, hexagons_gdf, load_boundaries, load_config, require_file


# === 2. NEIGHBOUR UTILS ===

def hex_adjacency_matrix(
    hex_ids: List[str],
    k: int = 1
    ) -> sp.csr_matrix:
    """
    Builds the neighbourhood matrix: A[i, j] = 1 if hexagon j is within k steps of hexagon i (itself included)
    Args:
        hex_ids (List[str]): Hexagon ids, in the row and column order of the matrix
        k (int): Number of rings around each hexagon (k=1: the hexagon and its 6 neighbours)
    Returns:
        sp.csr_matrix: Sparse (n x n) matrix of 0/1
    Logic:
        Ported from the old pipeline (features_counts.py). Neighbours outside the grid are skipped,
        so hexagons on the edge of the buffer have fewer than 7 hexagons in their neighbourhood
    """
    print(f"-> Building neighbourhood matrix with k={k}...")

    if k < 1:
        raise ValueError(f"k must be at least 1, got {k}")

    row_of = {h: i for i, h in enumerate(hex_ids)}
    rows, cols = [], []
    for i, h in enumerate(hex_ids):
        for neighbour in grid_disk(h, k):
            j = row_of.get(neighbour)
            if j is not None:
                rows.append(i)
                cols.append(j)
    n = len(hex_ids)
    return sp.csr_matrix((np.ones(len(rows), dtype=np.int32), (rows, cols)), shape=(n, n))


# === 3. FEATURE UTILS ===

def feature_types(
    places: gpd.GeoDataFrame
    ) -> pd.Series:
    """
    Returns the type each place is scored as: its OSM value, with offices grouped and hotels split by stars
    Args:
        places (gpd.GeoDataFrame): Places table from step 02
    Returns:
        pd.Series: One type per place (e.g. "bar", "police", "office", "hotel_low", "park")
    Logic:
        Offices come with dozens of OSM values (company, estate_agent, lawyer...) that all behave the same at night.
        Hotels are split by their stars tag (Emma): 1-2 stars -> hotel_low, 3 -> hotel_mid,
        4-5 (also 5S, 5L) -> hotel_high, no tag -> hotel_unrated
    """
    types = places["type"].where(places["osm_key"] != "office", "office").astype(str)
    stars = places["stars"] if "stars" in places.columns else pd.Series(np.nan, index=places.index)
    first_digit = stars.astype(str).str[0]
    band = first_digit.map({"1": "hotel_low", "2": "hotel_low", "3": "hotel_mid", "4": "hotel_high", "5": "hotel_high"})
    is_hotel = (types == "hotel").to_numpy()
    types[is_hotel] = band[is_hotel].fillna("hotel_unrated")
    return types


def count_places(
    hex_ids: List[str],
    places: gpd.GeoDataFrame,
    skip_types: List[str] = None
    ) -> pd.DataFrame:
    """
    Counts the places of each type inside each hexagon
    Args:
        hex_ids (List[str]): Hexagon ids of the grid
        places (gpd.GeoDataFrame): Places table from step 02 (only point places are counted, not areas)
        skip_types (List[str]): Types described by a distance instead (police, stations...), left out here
    Returns:
        pd.DataFrame: Index h3_id (in hex_ids order), one column n_<type> per place type
    """
    print("-> Counting places per hexagon and type...")
    points = places[~places["is_area"].astype(bool) & places["h3_id"].isin(set(hex_ids))].copy()
    points["ftype"] = feature_types(points)
    points = points[~points["ftype"].isin(skip_types or [])]
    counts = pd.crosstab(points["h3_id"], points["ftype"]).reindex(index=hex_ids, fill_value=0)
    counts.columns = [f"n_{c}" for c in counts.columns]
    counts.index.name = "h3_id"
    return counts.astype(int)


def ring_counts(
    counts: pd.DataFrame,
    adjacency: sp.csr_matrix
    ) -> pd.DataFrame:
    """
    Adds up each hexagon's counts with those of its neighbours
    Args:
        counts (pd.DataFrame): Output of count_places (n_<type> columns, rows in matrix order)
        adjacency (sp.csr_matrix): Neighbourhood matrix (hexagon itself included)
    Returns:
        pd.DataFrame: Same index, one column ring_<type> per type
    Logic:
        Row i of (A x counts) is the sum of counts over the hexagons in i's neighbourhood
    """
    assert adjacency.shape[0] == len(counts), "Matrix and counts must have the same hexagons"
    ring = adjacency @ counts.to_numpy()  # neighbourhood counts = A x hexagon counts
    columns = [c.replace("n_", "ring_", 1) for c in counts.columns]
    return pd.DataFrame(ring, index=counts.index, columns=columns).astype(int)


def nearest_distances(
    hexagons: pd.DataFrame,
    places: gpd.GeoDataFrame,
    types: List[str],
    metric_crs: str
    ) -> pd.DataFrame:
    """
    Measures the distance from each hexagon's centre to the nearest place of each rare type
    Args:
        hexagons (pd.DataFrame): Hexagon table from step 01 (h3_id, lat, lon)
        places (gpd.GeoDataFrame): Places table from step 02
        types (List[str]): Rare place types (e.g. police, subway, station)
        metric_crs (str): CRS in metres
    Returns:
        pd.DataFrame: Index h3_id, one column dist_<type> in metres (NaN if the city has none of that type)
    Logic:
        Rare places are better described by a distance than by a count: most hexagons have none,
        so their counts would all tie at zero. A KD-tree finds the nearest one quickly
    """
    print("-> Measuring distances to the nearest rare places...")
    centres = gpd.GeoSeries(gpd.points_from_xy(hexagons["lon"], hexagons["lat"]), crs="EPSG:4326").to_crs(metric_crs)
    centre_xy = np.column_stack([centres.x.to_numpy(), centres.y.to_numpy()])

    points = places[~places["is_area"].astype(bool)].copy()
    points["ftype"] = feature_types(points)
    result = pd.DataFrame(index=pd.Index(hexagons["h3_id"], name="h3_id"))
    for ptype in types:
        chosen = points[points["ftype"] == ptype].geometry.to_crs(metric_crs)
        if chosen.empty:
            print(f"-> No places of type '{ptype}'; distances left empty")
            result[f"dist_{ptype}"] = np.nan
            continue
        # note: places just outside the widened outline were not downloaded, so distances at the very edge of
        # the buffer can be too long; city hexagons have at least 1 km of margin, so they are not affected
        distance, _ = cKDTree(np.column_stack([chosen.x.to_numpy(), chosen.y.to_numpy()])).query(centre_xy)
        result[f"dist_{ptype}"] = np.round(distance, 1)
    return result


def area_shares(
    hex_ids: List[str],
    places: gpd.GeoDataFrame,
    metric_crs: str
    ) -> pd.DataFrame:
    """
    Measures how much of each hexagon each area type covers (parks, gardens, pitches, cemeteries)
    Args:
        hex_ids (List[str]): Hexagon ids of the grid
        places (gpd.GeoDataFrame): Places table from step 02 (only areas are used)
        metric_crs (str): CRS in metres
    Returns:
        pd.DataFrame: Index h3_id, one column share_<type> per area type (0 to 1)
    Logic:
        Areas of the same type are merged first, so a garden drawn twice is not counted twice; the merged parts are
        then intersected only with the hexagons that touch them (found with a spatial index)
    """
    print("-> Measuring area shares per hexagon and type...")
    hex_geoms = hexagons_gdf(hex_ids).to_crs(metric_crs).geometry.to_numpy()
    hex_area = shapely.area(hex_geoms)
    result = pd.DataFrame(index=pd.Index(hex_ids, name="h3_id"))

    areas = places[places["is_area"].astype(bool)]
    for atype, group in areas.groupby("type"):
        # repair invalid OSM polygons, keep only polygon parts, merge overlaps
        parts = shapely.get_parts(shapely.make_valid(group.geometry.to_crs(metric_crs).to_numpy()))
        parts = parts[np.isin(shapely.get_type_id(parts), [3, 6])]  # 3 = Polygon, 6 = MultiPolygon
        merged = shapely.get_parts(shapely.union_all(parts))

        # intersect each hexagon only with the merged parts it touches
        hex_idx, part_idx = shapely.STRtree(merged).query(hex_geoms, predicate="intersects")
        overlap = shapely.area(shapely.intersection(hex_geoms[hex_idx], merged[part_idx]))
        covered = np.bincount(hex_idx, weights=overlap, minlength=len(hex_ids))
        result[f"share_{atype}"] = np.round(np.clip(covered / hex_area, 0, 1), 3)
    return result


def street_totals(
    hex_ids: List[str],
    street_hex: pd.DataFrame
    ) -> pd.DataFrame:
    """
    Adds up the metres of walkable street, and of street tagged unlit, in each hexagon
    Args:
        hex_ids (List[str]): Hexagon ids of the grid
        street_hex (pd.DataFrame): Split table from step 03 (h3_id, metres, unlit)
    Returns:
        pd.DataFrame: Index h3_id, columns street_m and unlit_m
    """
    unlit = street_hex["unlit"].astype(str).str.lower().eq("true")
    totals = pd.DataFrame({
        "street_m": street_hex.groupby("h3_id")["metres"].sum(),
        "unlit_m": street_hex[unlit].groupby("h3_id")["metres"].sum()  # note: kept as a record, not used (lit tag unreliable)
    })
    return totals.reindex(hex_ids).fillna(0).round(1).rename_axis("h3_id")


# === 4. CHECK UTILS ===

def plot_features(
    features: pd.DataFrame,
    city: gpd.GeoDataFrame,
    out_path: Path
    ) -> None:
    """
    Draws the check figure: four features on the map (restaurants nearby, park share, police and metro distance)
    Args:
        features (pd.DataFrame): Feature table
        city (gpd.GeoDataFrame): City outline
        out_path (Path): Where to save the PNG
    Returns:
        None
    """
    print("-> Drawing check figure...")
    shapes = hexagons_gdf(features["h3_id"].tolist())
    panels = [
        ("ring_restaurant", "restaurants, hexagon + ring (log)", "magma", True),
        ("share_park", "park share", "Greens", False),
        ("dist_police", "distance to police (m)", "viridis_r", False),
        ("dist_subway", "distance to a metro stop (m)", "viridis_r", False)
    ]
    fig, axes = plt.subplots(2, 2, figsize=(12, 12))
    for ax, (column, title, cmap, log) in zip(axes.ravel(), panels):
        if column not in features.columns:
            ax.set_axis_off()
            continue
        values = features[column].to_numpy(dtype=float)
        shapes["value"] = np.log1p(values) if log else values
        shapes.plot(ax=ax, column="value", cmap=cmap, linewidth=0, legend=True, legend_kwds={"shrink": 0.6})
        city.boundary.plot(ax=ax, color="#131a2a", linewidth=0.6)
        ax.set_title(title)
        ax.set_axis_off()
    fig.suptitle("04 hexagon features")
    fig.tight_layout()
    fig.savefig(out_path, dpi=130)
    plt.close(fig)


# === 5. MAIN EXECUTION BLOCK ===

def main_hex_features():
    """
    Main execution block for describing each hexagon's neighbourhood, one column per place type
    Usage:
        python -m src.04_hex_features
    Steps:
        1. Load the config, the hexagons (01), places (02) and street split (03)
        2. Count common place types per hexagon, then per neighbourhood (hexagon + ring)
        3. Measure distances to the nearest place of each rare type (police, stations...)
        4. Measure the share of each hexagon covered by each area type, and its street metres
        5. Check the totals, save 04_features.csv and the check figure
    Any failure (missing input, write error) prints a message and exits with code 1
    """
    try:
        print("-> STARTING HEXAGON FEATURES PIPELINE...")
        start = time.time()

        # load config and inputs
        config = load_config()
        city, _ = load_boundaries(config)
        metric_crs = get_metric_crs(city)
        out_dir = get_dir(config, "processed", per_city=True)
        hexagons = pd.read_csv(require_file(out_dir / "01_hexagons.csv", "src.01_grid"))
        places = gpd.read_parquet(require_file(out_dir / "02_places.parquet", "src.02_places"))
        street_hex = pd.read_csv(require_file(out_dir / "03_street_hex.csv", "src.03_streets"))
        hex_ids = hexagons["h3_id"].tolist()
        distance_types = list(config["features"]["distance_types"])
        fig_dir = get_dir(config, "figures") / get_city_slug(config)
        fig_dir.mkdir(parents=True, exist_ok=True)

        # common types: counts per hexagon and per neighbourhood
        counts = count_places(hex_ids, places, skip_types=distance_types)
        adjacency = hex_adjacency_matrix(hex_ids, int(config["features"]["ring_k"]))
        rings = ring_counts(counts, adjacency)

        # rare types: distances; area types: shares; streets
        distances = nearest_distances(hexagons, places, distance_types, metric_crs)
        shares = area_shares(hex_ids, places, metric_crs)
        streets = street_totals(hex_ids, street_hex)

        # join into one table, one row per hexagon
        features = (hexagons.set_index("h3_id")
                    .join([streets, shares, counts, rings, distances])
                    .reset_index())

        # checks
        points = places[~places["is_area"].astype(bool) & places["h3_id"].isin(set(hex_ids))]
        n_rare = int(feature_types(points).isin(distance_types).sum())
        print(f"-> Counted places: {int(counts.to_numpy().sum()):,} + {n_rare:,} rare (as distances) | point places in the grid: {len(points):,}")
        print(f"-> Street metres: {features['street_m'].sum() / 1000:,.1f} km (step 03: {street_hex['metres'].sum() / 1000:,.1f} km)")
        print(f"-> Types: {counts.shape[1]} counted, {distances.shape[1]} as distances, {shares.shape[1]} as area shares")
        in_city = features[features["in_city"]]
        print("-> Median distances in the city (m): " + ", ".join(f"{c[5:]} {in_city[c].median():.0f}" for c in distances.columns))

        # save table and figure
        features.to_csv(out_dir / "04_features.csv", index=False)
        plot_features(features, city, fig_dir / "04_features.png")
        print(f"-> Saved {out_dir / '04_features.csv'} ({len(features):,} rows x {features.shape[1]} columns)")
        print(f"-> Saved {fig_dir / '04_features.png'}")

        print(f"-> HEXAGON FEATURES COMPLETED in {time.time() - start:.1f} s")

    except Exception as e:
        print(f"-> ERROR: could not build the hexagon features: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main_hex_features()
