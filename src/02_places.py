# src/02_places.py


# === 1. IMPORTS ===

# general
import sys
import time
from pathlib import Path
from typing import Dict, List, Tuple, Union

# third party
import geopandas as gpd
import matplotlib
matplotlib.use("Agg")  # draw figures to files, never open a window
import matplotlib.pyplot as plt
import numpy as np
import osmnx as ox
import pandas as pd
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree

# internal
from src.utils import get_dir, get_metric_crs, latlng_to_cell, load_boundaries, get_city_slug, load_config, setup_osmnx


# === 2. FETCH UTILS ===

PLACE_COLUMNS = ["ingredient", "type", "osm_key", "name", "lit", "opening_hours", "stars", "element", "osm_id", "is_area", "h3_id", "geometry"]


def empty_places() -> gpd.GeoDataFrame:
    """
    Returns an empty places table with the standard columns
    Returns:
        gpd.GeoDataFrame: No rows, columns PLACE_COLUMNS, EPSG:4326
    """
    return gpd.GeoDataFrame({c: [] for c in PLACE_COLUMNS if c != "geometry"}, geometry=[], crs="EPSG:4326")


def fetch_ingredient(
    area,
    tags: Dict[str, Union[List[str], bool]],
    ingredient: str
    ) -> gpd.GeoDataFrame:
    """
    Downloads all OpenStreetMap features with the ingredient's tags inside the area
    Args:
        area (Polygon | MultiPolygon): Download area in lat/lon (the widened outline from step 01)
        tags (Dict[str, Union[List[str], bool]]): OSM tags, {key: [values]} or {key: True} for any value
        ingredient (str): Ingredient name, for the progress print
    Returns:
        gpd.GeoDataFrame: Raw osmnx result (points, lines and areas, one column per tag), or an empty table
    """
    print(f"-> Fetching {ingredient} with tags {tags}...")
    try:
        return ox.features_from_polygon(area, tags=tags)
    except Exception as e:
        # osmnx raises InsufficientResponseError when nothing in the area matches the tags
        if type(e).__name__ == "InsufficientResponseError":
            print(f"-> No {ingredient} places found")
            return gpd.GeoDataFrame(geometry=[], crs="EPSG:4326")
        raise


# === 3. CLEANING UTILS ===

def assign_place_type(
    raw: pd.DataFrame,
    tags: Dict[str, Union[List[str], bool]]
    ) -> Tuple[pd.Series, pd.Series]:
    """
    Finds which configured tag each feature matched
    Args:
        raw (pd.DataFrame): Raw osmnx result, one column per OSM key
        tags (Dict[str, Union[List[str], bool]]): The ingredient's tags, in config order
    Returns:
        Tuple[pd.Series, pd.Series]: The matched value (the place type, e.g. "bar") and the matched key (e.g. "amenity")
    Logic:
        A feature can carry several matching tags (a metro station is railway=station and station=subway);
        the first key in config order wins, so the result does not depend on osmnx's column order
    """
    types = pd.Series(np.nan, index=raw.index, dtype="object")
    keys = pd.Series(np.nan, index=raw.index, dtype="object")
    for key, values in tags.items():
        if key not in raw.columns:
            continue
        column = raw[key]
        match = column.notna() if values is True else column.isin(values)
        new = (match & types.isna()).to_numpy()
        types[new] = column[new].astype(str)
        keys[new] = key
    return types, keys


def clean_places(
    raw: gpd.GeoDataFrame,
    ingredient: str,
    tags: Dict[str, Union[List[str], bool]],
    metric_crs: str,
    resolution: int,
    keep_areas: bool
    ) -> gpd.GeoDataFrame:
    """
    Turns a raw osmnx result into the standard places table
    Args:
        raw (gpd.GeoDataFrame): Raw osmnx result for one ingredient
        ingredient (str): Ingredient name
        tags (Dict[str, Union[List[str], bool]]): The ingredient's tags
        metric_crs (str): CRS in metres, for centroids
        resolution (int): H3 resolution, for the h3_id column
        keep_areas (bool): True for areas (parks): keep polygons, drop points and lines;
            False for places: every shape becomes a point
    Returns:
        gpd.GeoDataFrame: Columns PLACE_COLUMNS, EPSG:4326
    """
    if raw.empty:
        return empty_places()

    places = raw.reset_index()
    # osmnx 2 names the index (element, id); osmnx 1 used (element_type, osmid)
    places = places.rename(columns={"element_type": "element", "osmid": "id"}).rename(columns={"id": "osm_id"})

    places["type"], places["osm_key"] = assign_place_type(places, tags)
    places = places[places["type"].notna()].copy()
    for col in ["name", "lit", "opening_hours", "stars"]:  # stars: hotel rating, 91% of Milan hotels have it
        if col not in places.columns:
            places[col] = np.nan

    places["is_area"] = places.geometry.geom_type.isin(["Polygon", "MultiPolygon"]).to_numpy()
    if keep_areas:
        # note: a park mapped as a single point has no area to measure, so it is dropped here
        dropped = int((~places["is_area"]).sum())
        if dropped:
            print(f"-> {ingredient}: dropped {dropped} features that are not areas")
        places = places[places["is_area"]].copy()
        anchor = places.geometry.representative_point()
    else:
        # buildings and lines become their centre point, measured in metres
        places["geometry"] = places.geometry.to_crs(metric_crs).centroid.to_crs("EPSG:4326").to_numpy()
        # the stored shape is now a point, so it must be counted as a place, not measured as an area
        places["is_area"] = False
        anchor = places.geometry

    places["h3_id"] = [latlng_to_cell(p.y, p.x, resolution) for p in anchor]
    places["ingredient"] = ingredient
    return gpd.GeoDataFrame(places[PLACE_COLUMNS], geometry="geometry", crs="EPSG:4326")


def deduplicate_places(
    places: gpd.GeoDataFrame,
    metric_crs: str,
    distance_m: float = 20.0
    ) -> Tuple[gpd.GeoDataFrame, int]:
    """
    Merges places of the same ingredient, type and name that are closer than distance_m
    Args:
        places (gpd.GeoDataFrame): Standard places table
        metric_crs (str): CRS in metres
        distance_m (float): Largest distance between two copies of the same place
    Returns:
        Tuple[gpd.GeoDataFrame, int]: Places without duplicates, number of rows removed
    Logic:
        The same bar is sometimes mapped twice, as a point and as a building. Pairs closer than distance_m
        are found with a KD-tree, kept only if (ingredient, type, lowercase name) match, and joined into groups;
        the first row of each group survives. Unnamed places and areas are never merged: two unnamed kiosks
        10 m apart can really be two kiosks
    """
    named = (places["name"].notna() & ~places["is_area"].astype(bool)).to_numpy()
    candidates = places[named]
    if len(candidates) < 2:
        return places, 0

    points = candidates.geometry.to_crs(metric_crs)
    xy = np.column_stack([points.x.to_numpy(), points.y.to_numpy()])
    keys = (candidates["ingredient"].astype(str) + "|" + candidates["type"].astype(str) + "|"
            + candidates["name"].astype(str).str.strip().str.lower()).to_numpy()

    pairs = cKDTree(xy).query_pairs(distance_m, output_type="ndarray")
    if len(pairs):
        pairs = pairs[keys[pairs[:, 0]] == keys[pairs[:, 1]]]
    n = len(candidates)
    graph = coo_matrix((np.ones(len(pairs)), (pairs[:, 0], pairs[:, 1])), shape=(n, n)) if len(pairs) else coo_matrix((n, n))
    _, labels = connected_components(graph, directed=False)
    first_of_group = ~pd.Series(labels).duplicated().to_numpy()

    result = pd.concat([places[~named], candidates[first_of_group]], ignore_index=True)
    return gpd.GeoDataFrame(result, geometry="geometry", crs="EPSG:4326"), int(n - first_of_group.sum())


# === 4. CHECK UTILS ===

INGREDIENT_COLOURS = {
    "night_activity": "#d4860f",
    "help_nearby": "#2f6bd0",
    "way_home": "#131a2a",
    "empties_at_night": "#7b8396",
    "dark_and_isolated": "#4b8755"
}


def summarize_places(
    places: gpd.GeoDataFrame
    ) -> pd.DataFrame:
    """
    Counts places per ingredient: total, unnamed (what the old pipeline dropped), areas, with lit / opening_hours
    Args:
        places (gpd.GeoDataFrame): Standard places table
    Returns:
        pd.DataFrame: One row per ingredient
    """
    return places.groupby("ingredient").agg(
        places=("type", "size"),
        unnamed=("name", lambda s: int(s.isna().sum())),
        areas=("is_area", "sum"),
        with_lit=("lit", lambda s: int(s.notna().sum())),
        with_opening_hours=("opening_hours", lambda s: int(s.notna().sum()))
    )


def plot_places(
    places: gpd.GeoDataFrame,
    boundaries: gpd.GeoDataFrame,
    out_path: Path
    ) -> None:
    """
    Draws the check figure: areas in green, places as dots coloured by ingredient
    Args:
        places (gpd.GeoDataFrame): Standard places table
        boundaries (gpd.GeoDataFrame): City outline (and optionally the widened one)
        out_path (Path): Where to save the PNG
    Returns:
        None
    """
    print("-> Drawing check figure...")
    fig, ax = plt.subplots(figsize=(9, 9))
    areas = places[places["is_area"].astype(bool)]
    if len(areas):
        areas.plot(ax=ax, color="#cfe3cf", edgecolor="#4b8755", linewidth=0.2)
    for ingredient, colour in INGREDIENT_COLOURS.items():
        pts = places[(places["ingredient"] == ingredient) & ~places["is_area"].astype(bool)]
        if len(pts):
            pts.plot(ax=ax, color=colour, markersize=0.6, label=f"{ingredient} ({len(pts):,})")
    boundaries.boundary.plot(ax=ax, color="#131a2a", linewidth=0.8)
    ax.legend(loc="lower left", markerscale=12, fontsize=8, frameon=False)
    ax.set_title(f"02 places: {len(places):,} places and areas")
    ax.set_axis_off()
    fig.tight_layout()
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


# === 5. MAIN EXECUTION BLOCK ===

def main_places():
    """
    Main execution block for downloading the places that matter at night
    Usage:
        python -m src.02_places
    Steps:
        1. Load the config, the outlines from step 01 and set up the osmnx cache
        2. For each ingredient, download its OSM tags inside the widened outline
        3. Standardise the rows: place type, points for places, polygons for areas, h3_id
        4. Merge same-name duplicates, print the summary
        5. Save 02_places.parquet and the check figure
    Any failure (missing step 01 output, no internet, write error) prints a message and exits with code 1
    """
    try:
        print("-> STARTING PLACES PIPELINE...")
        start = time.time()

        # load config, outlines, osmnx cache
        config = load_config()
        setup_osmnx(config)
        city, buffered = load_boundaries(config)
        metric_crs = get_metric_crs(city)
        resolution = int(config["grid"]["resolution"])
        ingredients = config["places"]["ingredients"]
        out_dir = get_dir(config, "processed", per_city=True)
        fig_dir = get_dir(config, "figures") / get_city_slug(config)
        fig_dir.mkdir(parents=True, exist_ok=True)

        # download and standardise each ingredient
        parts = []
        for ingredient, tags in ingredients.items():
            raw = fetch_ingredient(buffered.geometry.iloc[0], tags, ingredient)
            cleaned = clean_places(raw, ingredient, tags, metric_crs, resolution, keep_areas=(ingredient == "dark_and_isolated"))
            print(f"-> {ingredient}: {len(raw):,} raw features -> {len(cleaned):,} rows")
            parts.append(cleaned)
        places = gpd.GeoDataFrame(pd.concat(parts, ignore_index=True), geometry="geometry", crs="EPSG:4326")

        # merge duplicates, summarise
        places, merged = deduplicate_places(places, metric_crs, float(config["places"]["dedup_distance_m"]))
        print(f"-> Merged {merged:,} same-name duplicates within {config['places']['dedup_distance_m']} m")
        print("-> Summary per ingredient:")
        print(summarize_places(places).to_string())
        print("-> Most common types:")
        print(places.groupby(["ingredient", "type"]).size().sort_values(ascending=False).groupby(level=0).head(5).to_string())

        # save table and figure
        places = places.sort_values(["ingredient", "type", "osm_id"]).reset_index(drop=True)
        places.to_parquet(out_dir / "02_places.parquet")
        plot_places(places, city, fig_dir / "02_places.png")
        print(f"-> Saved {out_dir / '02_places.parquet'} ({len(places):,} rows)")
        print(f"-> Saved {fig_dir / '02_places.png'}")

        print(f"-> PLACES COMPLETED in {time.time() - start:.1f} s")

    except Exception as e:
        print(f"-> ERROR: could not build the places table: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main_places()
