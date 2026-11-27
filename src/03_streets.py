# src/03_streets.py


# === 1. IMPORTS ===

# general
import sys
import time
from pathlib import Path

# third party
import geopandas as gpd
import matplotlib
matplotlib.use("Agg")  # draw figures to files, never open a window
from matplotlib.colors import LogNorm
import matplotlib.pyplot as plt
import networkx as nx
import numpy as np
import osmnx as ox
import pandas as pd
import shapely

# internal
from src.utils import (
    get_city_slug, get_dir, get_metric_crs, hexagons_gdf, latlng_to_cell, load_boundaries, load_config, require_file, setup_osmnx
)


# === 2. NETWORK UTILS ===

def download_walk_network(
    area,
    network_type: str = "walk"
    ) -> nx.MultiDiGraph:
    """
    Downloads the OpenStreetMap walking network inside the area
    Args:
        area (Polygon | MultiPolygon): Download area in lat/lon (the widened outline from step 01)
        network_type (str): osmnx network type; "walk" keeps streets, footways, pedestrian areas, steps, underpasses
    Returns:
        nx.MultiDiGraph: osmnx graph, intersections as nodes, street segments as edges (one per direction)
    """
    print(f"-> Downloading the '{network_type}' network (can take a few minutes the first time)...")

    # osmnx keeps only a short list of street tags; add 'lit' so known-unlit streets survive
    if "lit" not in ox.settings.useful_tags_way:
        ox.settings.useful_tags_way = list(ox.settings.useful_tags_way) + ["lit"]

    return ox.graph_from_polygon(area, network_type=network_type)


def to_undirected(
    graph: nx.MultiDiGraph
    ) -> nx.MultiGraph:
    """
    Keeps one edge per street segment instead of one per direction
    Args:
        graph (nx.MultiDiGraph): osmnx graph
    Returns:
        nx.MultiGraph: Same network, each segment once (walking works both ways)
    """
    # osmnx 2 moved this helper from utils_graph to convert
    if hasattr(ox, "convert") and hasattr(ox.convert, "to_undirected"):
        return ox.convert.to_undirected(graph)
    return ox.utils_graph.get_undirected(graph)


def is_unlit(
    value
    ) -> bool:
    """
    Tells whether a segment's lit tag says it is unlit
    Args:
        value (str | list | float): The lit tag; a list when several OSM ways were merged into one segment, NaN when missing
    Returns:
        bool: True when the tag (or one of the merged tags) is "no"
    Logic:
        A missing tag does not mean dark (most Milan streets have no lit tag and are lit), so only an explicit "no" counts
    """
    if isinstance(value, (list, tuple)):
        return "no" in value
    return value == "no"


def street_segments(
    graph: nx.MultiGraph
    ) -> gpd.GeoDataFrame:
    """
    Turns the network into a table of street segments
    Args:
        graph (nx.MultiGraph): Undirected osmnx graph
    Returns:
        gpd.GeoDataFrame: One row per segment: u, v, key, name, unlit, geometry (EPSG:4326)
    """
    edges = ox.graph_to_gdfs(graph, nodes=False, fill_edge_geometry=True).reset_index()
    edges["unlit"] = edges["lit"].apply(is_unlit) if "lit" in edges.columns else False
    if "name" not in edges.columns:
        edges["name"] = np.nan
    return edges[["u", "v", "key", "name", "unlit", "geometry"]]


# === 3. SPLIT UTILS ===

def split_segments_by_hexagon(
    segments: gpd.GeoDataFrame,
    metric_crs: str,
    resolution: int,
    step_m: float = 10.0
    ) -> pd.DataFrame:
    """
    Splits every street segment between the hexagons it crosses
    Args:
        segments (gpd.GeoDataFrame): Street segments (u, v, key, unlit, geometry in EPSG:4326)
        metric_crs (str): CRS in metres
        resolution (int): H3 resolution of the grid
        step_m (float): Length of each step along a segment, in metres
    Returns:
        pd.DataFrame: One row per (segment, hexagon): u, v, key, h3_id, metres, unlit
    Logic:
        Each segment of length L is cut into n = ceil(L / step_m) equal steps; the middle point of every step
        is looked up in H3 and carries L / n metres. Adding up the steps per (segment, hexagon) gives how much
        of the segment lies in each hexagon, and the total over all rows equals the network length exactly
    """
    print(f"-> Splitting {len(segments):,} segments into {step_m:g} m steps...")

    if step_m <= 0:
        raise ValueError(f"Step must be positive, got {step_m}")

    lines = segments.geometry.to_crs(metric_crs)
    lengths = lines.length.to_numpy()
    steps = np.maximum(1, np.ceil(lengths / step_m)).astype(int)

    # one row per step: which segment it belongs to, and where along it its middle lies (0-1)
    seg_index = np.repeat(np.arange(len(segments)), steps)
    first_step = np.repeat(np.cumsum(steps) - steps, steps)
    fraction = (np.arange(steps.sum()) - first_step + 0.5) / np.repeat(steps, steps)
    middles = shapely.line_interpolate_point(np.repeat(lines.to_numpy(), steps), fraction, normalized=True)
    middles = gpd.GeoSeries(middles, crs=metric_crs).to_crs("EPSG:4326")

    pieces = pd.DataFrame({
        "seg": seg_index,
        "h3_id": [latlng_to_cell(lat, lng, resolution) for lat, lng in zip(middles.y.to_numpy(), middles.x.to_numpy())],
        "metres": (lengths / steps)[seg_index]
    })
    pieces = pieces.groupby(["seg", "h3_id"], as_index=False)["metres"].sum()

    info = segments[["u", "v", "key", "unlit"]].reset_index(drop=True)
    result = info.iloc[pieces["seg"].to_numpy()].reset_index(drop=True)
    result["h3_id"] = pieces["h3_id"].to_numpy()
    result["metres"] = pieces["metres"].round(2).to_numpy()
    return result[["u", "v", "key", "h3_id", "metres", "unlit"]]


# === 4. CHECK UTILS ===

def plot_street_metres(
    hexagons: pd.DataFrame,
    street_m: pd.Series,
    city: gpd.GeoDataFrame,
    out_path: Path
    ) -> None:
    """
    Draws the check figure: metres of walkable street per hexagon, hexagons without streets in grey
    Args:
        hexagons (pd.DataFrame): Hexagon table from step 01
        street_m (pd.Series): Metres of street per h3_id
        city (gpd.GeoDataFrame): City outline
        out_path (Path): Where to save the PNG
    Returns:
        None
    """
    print("-> Drawing check figure...")
    shapes = hexagons_gdf(hexagons["h3_id"].tolist())
    shapes["street_m"] = shapes["h3_id"].map(street_m).fillna(0).to_numpy()

    fig, ax = plt.subplots(figsize=(9, 9))
    shapes[shapes["street_m"] == 0].plot(ax=ax, color="#b9bfca", linewidth=0)
    with_streets = shapes[shapes["street_m"] > 0]
    with_streets.plot(ax=ax, column="street_m", cmap="viridis", norm=LogNorm(vmin=max(1, with_streets["street_m"].min()), vmax=with_streets["street_m"].max()),
                      linewidth=0, legend=True, legend_kwds={"label": "metres of walkable street (log scale)", "shrink": 0.6})
    city.boundary.plot(ax=ax, color="#d4860f", linewidth=0.8)
    n_none = int((shapes["street_m"] == 0).sum())
    ax.set_title(f"03 streets: metres per hexagon ({n_none:,} hexagons without streets in grey)")
    ax.set_axis_off()
    fig.tight_layout()
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


# === 5. MAIN EXECUTION BLOCK ===

def main_streets():
    """
    Main execution block for the walking network and its split between hexagons
    Usage:
        python -m src.03_streets
    Steps:
        1. Load the config, the outlines and hexagons from step 01, set up the osmnx cache
        2. Download the walking network inside the widened outline, keep one edge per segment
        3. Split every segment between the hexagons it crosses (10 m steps)
        4. Check that the metres add up, print the summary
        5. Save 03_streets.graphml, 03_street_hex.csv and the check figure
    Any failure (missing step 01 output, no internet, write error) prints a message and exits with code 1
    """
    try:
        print("-> STARTING STREETS PIPELINE...")
        start = time.time()

        # load config, outlines, hexagons, osmnx cache
        config = load_config()
        setup_osmnx(config)
        city, buffered = load_boundaries(config)
        metric_crs = get_metric_crs(city)
        out_dir = get_dir(config, "processed", per_city=True)
        hexagons = pd.read_csv(require_file(out_dir / "01_hexagons.csv", "src.01_grid"))
        resolution = int(config["grid"]["resolution"])
        step_m = float(config["streets"]["step_m"])
        fig_dir = get_dir(config, "figures") / get_city_slug(config)
        fig_dir.mkdir(parents=True, exist_ok=True)

        # download network, one edge per segment
        t0 = time.time()
        graph = to_undirected(download_walk_network(buffered.geometry.iloc[0], config["streets"]["network_type"]))
        segments = street_segments(graph)
        print(f"-> Network: {graph.number_of_nodes():,} intersections | {graph.number_of_edges():,} segments | {time.time() - t0:.0f} s")

        # split segments between hexagons
        street_hex = split_segments_by_hexagon(segments, metric_crs, resolution, step_m)

        # check: metres add up; metres outside the grid are dropped
        total_m = segments.geometry.to_crs(metric_crs).length.sum()
        in_grid = street_hex["h3_id"].isin(set(hexagons["h3_id"]))
        print(f"-> Network length: {total_m / 1000:,.1f} km | split rows add up to {street_hex['metres'].sum() / 1000:,.1f} km")
        print(f"-> Dropped {street_hex.loc[~in_grid, 'metres'].sum() / 1000:,.1f} km that fall in hexagons outside the grid")
        street_hex = street_hex[in_grid].reset_index(drop=True)

        street_m = street_hex.groupby("h3_id")["metres"].sum()
        city_ids = set(hexagons.loc[hexagons["in_city"], "h3_id"])
        city_with = len(city_ids & set(street_m.index))
        print(f"-> Hexagons with streets: {len(street_m):,} of {len(hexagons):,} | in the city: {city_with:,} of {len(city_ids):,} ({len(city_ids) - city_with:,} without)")
        print(f"-> Known unlit (lit=no): {street_hex.loc[street_hex['unlit'], 'metres'].sum() / 1000:,.1f} km on {int(segments['unlit'].sum()):,} segments")

        # save network, split table, figure
        ox.save_graphml(graph, out_dir / "03_streets.graphml")
        street_hex.to_csv(out_dir / "03_street_hex.csv", index=False)
        reloaded = ox.load_graphml(out_dir / "03_streets.graphml")
        print(f"-> Reloaded graphml: {reloaded.number_of_edges():,} segments, directed = {reloaded.is_directed()}")
        plot_street_metres(hexagons, street_m, city, fig_dir / "03_streets.png")
        print(f"-> Saved {out_dir / '03_streets.graphml'}")
        print(f"-> Saved {out_dir / '03_street_hex.csv'} ({len(street_hex):,} rows)")
        print(f"-> Saved {fig_dir / '03_streets.png'}")

        print(f"-> STREETS COMPLETED in {time.time() - start:.1f} s")

    except Exception as e:
        print(f"-> ERROR: could not build the street tables: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main_streets()
