# src/01_grid.py


# === 1. IMPORTS ===

# general
import sys
import time
from pathlib import Path
from typing import Dict, Set

# third party
import geopandas as gpd
import h3
import matplotlib
matplotlib.use("Agg")  # draw figures to files, never open a window
import matplotlib.pyplot as plt
import osmnx as ox
import pandas as pd
from shapely.geometry import Point

# internal
from src.utils import cell_to_latlng, get_dir, get_metric_crs, hexagons_gdf, get_city_slug, load_config, setup_osmnx


# === 2. BOUNDARY UTILS ===

def fetch_boundary(
    city_name: str
    ) -> gpd.GeoDataFrame:
    """
    Downloads the administrative outline of a city from OpenStreetMap
    Args:
        city_name (str): City as OpenStreetMap knows it, e.g. "Milan, Italy"
    Returns:
        gpd.GeoDataFrame: One row with the city outline (EPSG:4326) and kind = "city"
    """
    print(f"-> Fetching boundary for {city_name}...")

    boundary = ox.geocode_to_gdf(city_name)
    if boundary.empty:
        raise ValueError(f"OpenStreetMap returned no boundary for {city_name}")

    geom_type = boundary.geometry.iloc[0].geom_type
    if geom_type not in ("Polygon", "MultiPolygon"):
        raise ValueError(f"Expected a polygon outline for {city_name}, got a {geom_type} (try a more precise name)")

    # keep the OSM reference so the outline can be traced back
    for col in ["display_name", "osm_type", "osm_id"]:
        if col in boundary.columns:
            print(f"-> {col}: {boundary[col].iloc[0]}")

    return gpd.GeoDataFrame({"kind": ["city"]}, geometry=[boundary.geometry.iloc[0]], crs="EPSG:4326")


def buffer_boundary(
    boundary: gpd.GeoDataFrame,
    buffer_m: float,
    metric_crs: str
    ) -> gpd.GeoDataFrame:
    """
    Widens the city outline by a margin in metres
    Args:
        boundary (gpd.GeoDataFrame): City outline in EPSG:4326
        buffer_m (float): Margin around the city, in metres
        metric_crs (str): CRS measured in metres (the city's UTM zone)
    Returns:
        gpd.GeoDataFrame: One row with the widened outline (EPSG:4326) and kind = "buffered"
    Logic:
        Degrees are not metres (in Milan one degree of longitude is ~78 km, one of latitude ~111 km),
        so the outline is moved to a metric CRS, widened there, and moved back to lat/lon
    """
    print(f"-> Buffering boundary by {buffer_m:.0f} m in {metric_crs}...")

    if buffer_m < 0:
        raise ValueError(f"Buffer must be zero or positive, got {buffer_m}")

    widened = boundary.to_crs(metric_crs).buffer(buffer_m).to_crs("EPSG:4326")
    return gpd.GeoDataFrame({"kind": ["buffered"]}, geometry=[widened.iloc[0]], crs="EPSG:4326")


def find_centre(
    city_name: str,
    override: Dict[str, float] = None
    ) -> gpd.GeoDataFrame:
    """
    Finds the city's real centre (its main square), used to fade the "way home" weights in step 05
    Args:
        city_name (str): City as OpenStreetMap knows it
        override (Dict[str, float]): Optional {"lat": ..., "lon": ...} from the config, used as is when given
    Returns:
        gpd.GeoDataFrame: One row with the centre point (EPSG:4326) and kind = "centre"
    Logic:
        OpenStreetMap places each city's point on its historic centre or town hall, not on the middle of its outline.
        Checked: Milan 30 m from the Duomo, Bologna 10 m from Piazza Maggiore, Turin 450 m from
        Piazza Castello; Paris 2.4 km from the Hôtel de Ville, which is why the config can override it
    """
    if override:
        lat, lon = float(override["lat"]), float(override["lon"])
        print(f"-> Centre from the config: {lat:.5f}, {lon:.5f}")
    else:
        lat, lon = ox.geocode(city_name)
        print(f"-> Centre from OpenStreetMap: {lat:.5f}, {lon:.5f}")
    return gpd.GeoDataFrame({"kind": ["centre"]}, geometry=[Point(lon, lat)], crs="EPSG:4326")


# === 3. GRID UTILS ===

def fill_hexagons(
    geometry,
    resolution: int
    ) -> Set[str]:
    """
    Fills a shape with the H3 hexagons whose centre lies inside it
    Args:
        geometry (Polygon | MultiPolygon): Shape in lat/lon (EPSG:4326)
        resolution (int): H3 resolution (0-15); 10 gives hexagons ~120 m across
    Returns:
        Set[str]: Ids of the hexagons whose centre is inside the shape
    Logic:
        h3.geo_to_cells reads the shape's __geo_interface__ (lng, lat order), so no manual coordinate swap is needed;
        it keeps a hexagon exactly when its centre falls inside the shape
    """
    if not 0 <= resolution <= 15:
        raise ValueError(f"H3 resolution must be between 0 and 15, got {resolution}")
    if not hasattr(h3, "geo_to_cells"):
        raise ImportError("h3 >= 4 is required (h3.geo_to_cells not found); see requirements.txt")
    return set(h3.geo_to_cells(geometry, resolution))


def build_hexagon_table(
    all_cells: Set[str],
    city_cells: Set[str]
    ) -> pd.DataFrame:
    """
    Builds the hexagon table: one row per hexagon with its in_city flag and centre
    Args:
        all_cells (Set[str]): Hexagons of the widened outline
        city_cells (Set[str]): Hexagons of the city outline
    Returns:
        pd.DataFrame: Columns h3_id, in_city, lat, lon, sorted by h3_id
    """
    print("-> Building hexagon table...")

    # internal consistency: the city lies inside its own buffer
    assert city_cells <= all_cells, "Some city hexagons are missing from the buffered grid"

    ids = sorted(all_cells)
    centres = [cell_to_latlng(c) for c in ids]
    return pd.DataFrame({
        "h3_id": ids,
        "in_city": [c in city_cells for c in ids],
        "lat": [round(lat, 6) for lat, _ in centres],
        "lon": [round(lng, 6) for _, lng in centres]
    })


# === 4. CHECK UTILS ===

def plot_grid(
    hexagons: pd.DataFrame,
    boundaries: gpd.GeoDataFrame,
    out_path: Path
    ) -> None:
    """
    Draws the check figure: city hexagons and buffer hexagons in two colours, outlines on top
    Args:
        hexagons (pd.DataFrame): Hexagon table from build_hexagon_table
        boundaries (gpd.GeoDataFrame): City and widened outlines
        out_path (Path): Where to save the PNG
    Returns:
        None
    """
    print("-> Drawing check figure...")

    shapes = hexagons_gdf(hexagons["h3_id"].tolist())
    shapes["in_city"] = hexagons["in_city"].values

    fig, ax = plt.subplots(figsize=(9, 9))
    shapes[~shapes["in_city"]].plot(ax=ax, color="#d9dde5", edgecolor="white", linewidth=0.1)
    shapes[shapes["in_city"]].plot(ax=ax, color="#8fa3c7", edgecolor="white", linewidth=0.1)
    boundaries[boundaries["kind"] == "city"].boundary.plot(ax=ax, color="#131a2a", linewidth=1)
    boundaries[boundaries["kind"] == "buffered"].boundary.plot(ax=ax, color="#d4860f", linewidth=1, linestyle="--")
    n_city = int(hexagons["in_city"].sum())
    ax.set_title(f"01 grid: {n_city:,} hexagons in the city (blue), {len(hexagons) - n_city:,} in the buffer (grey)")
    ax.set_axis_off()
    fig.tight_layout()
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


# === 5. MAIN EXECUTION BLOCK ===

def main_grid():
    """
    Main execution block for building the hexagon grid of a city
    Usage:
        python -m src.01_grid
    Steps:
        1. Load the config and set up the osmnx cache
        2. Fetch the city outline and widen it by the buffer (in metres)
        3. Find the city centre (OpenStreetMap's city point, or the config's override)
        4. Fill the widened outline (all hexagons) and the city outline (in_city hexagons)
        5. Save 01_hexagons.csv, 01_boundary.geojson (city, buffered, centre) and the check figure
    Any failure (no internet, unknown city, write error) prints a message and exits with code 1
    """
    try:
        print("-> STARTING GRID PIPELINE...")
        start = time.time()

        # load config, set up osmnx cache
        config = load_config()
        setup_osmnx(config)
        city_name = config["project"]["city_name"]
        resolution = int(config["grid"]["resolution"])
        buffer_m = float(config["grid"]["buffer_m"])
        out_dir = get_dir(config, "processed", per_city=True)
        fig_dir = get_dir(config, "figures") / get_city_slug(config)
        fig_dir.mkdir(parents=True, exist_ok=True)

        # fetch outline, widen it in metres
        city = fetch_boundary(city_name)
        metric_crs = get_metric_crs(city)
        print(f"-> Metric CRS: {metric_crs} | city area: {city.to_crs(metric_crs).area.iloc[0] / 1e6:.2f} km2")
        buffered = buffer_boundary(city, buffer_m, metric_crs)
        centre = find_centre(city_name, config["project"].get("centre"))

        # fill both outlines with hexagons
        print(f"-> Filling outlines with H3 hexagons at resolution {resolution}...")
        all_cells = fill_hexagons(buffered.geometry.iloc[0], resolution)
        city_cells = fill_hexagons(city.geometry.iloc[0], resolution)
        hexagons = build_hexagon_table(all_cells, city_cells)
        n_city = int(hexagons["in_city"].sum())
        print(f"-> Hexagons: {len(hexagons):,} in total | {n_city:,} in the city | {len(hexagons) - n_city:,} in the buffer")

        # save table, outlines, figure
        boundaries = gpd.GeoDataFrame(pd.concat([city, buffered, centre], ignore_index=True), geometry="geometry", crs="EPSG:4326")
        hexagons.to_csv(out_dir / "01_hexagons.csv", index=False)
        boundaries.to_file(out_dir / "01_boundary.geojson", driver="GeoJSON")
        plot_grid(hexagons, boundaries, fig_dir / "01_grid.png")
        print(f"-> Saved {out_dir / '01_hexagons.csv'}")
        print(f"-> Saved {out_dir / '01_boundary.geojson'}")
        print(f"-> Saved {fig_dir / '01_grid.png'}")

        print(f"-> GRID COMPLETED in {time.time() - start:.1f} s")

    except Exception as e:
        print(f"-> ERROR: could not build the grid: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main_grid()
