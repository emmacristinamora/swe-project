# src/utils.py


# === 1. IMPORTS ===

# general
import re
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Tuple

# third party
import geopandas as gpd
import h3
import osmnx as ox
import yaml
from shapely.geometry import Polygon


# === 2. CONFIG AND PATH UTILS ===

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def load_config(
    config_path: Path = None
    ) -> Dict[str, Any]:
    """
    Loads the project settings from the YAML config
    Args:
        config_path (Path): Path to the config; defaults to config/config.yaml in the project root
    Returns:
        Dict[str, Any]: The settings, one top-level key per section
    """
    path = Path(config_path) if config_path else PROJECT_ROOT / "config" / "config.yaml"
    if not path.is_file():
        raise FileNotFoundError(f"Config file not found at {path}")

    with open(path, "r", encoding="utf-8") as f:
        config = yaml.safe_load(f)

    if not isinstance(config, dict) or "paths" not in config or "project" not in config:
        raise ValueError(f"Config at {path} needs at least a 'paths' and a 'project' section")
    return config


def get_city_slug(
    config: Dict[str, Any]
    ) -> str:
    """
    Returns the folder name for the city: the optional city_slug, or one derived from city_name
    Args:
        config (Dict[str, Any]): Project settings
    Returns:
        str: Folder-safe name, e.g. "Milan, Italy" -> "milan", "Reggio nell'Emilia, Italy" -> "reggio_nell_emilia"
    Logic:
        Deriving the name from city_name means a new city can never overwrite another city's files by mistake;
        city_slug stays available as an override for names that would come out awkward
    """
    slug = config["project"].get("city_slug")
    if not slug:
        # first part of the name, accents removed, anything not a letter or digit becomes "_"
        first = str(config["project"]["city_name"]).split(",")[0]
        ascii_name = unicodedata.normalize("NFKD", first).encode("ascii", "ignore").decode("ascii")
        slug = re.sub(r"[^a-z0-9]+", "_", ascii_name.lower()).strip("_")
    if not slug:
        raise ValueError(f"Could not build a folder name from city_name '{config['project']['city_name']}'")
    return slug


def get_dir(
    config: Dict[str, Any],
    key: str,
    per_city: bool = False
    ) -> Path:
    """
    Returns a folder from the config's paths section, creating it if needed
    Args:
        config (Dict[str, Any]): Project settings
        key (str): Name of the folder in the paths section (e.g. "processed")
        per_city (bool): Whether to add the city's own subfolder (processed/milan/)
    Returns:
        Path: Absolute path to the folder
    """
    if key not in config["paths"]:
        raise ValueError(f"Unknown path '{key}' (known: {', '.join(config['paths'])})")

    folder = PROJECT_ROOT / config["paths"][key]
    if per_city:
        folder = folder / get_city_slug(config)
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def require_file(
    path: Path,
    step: str
    ) -> Path:
    """
    Checks that an input file from an earlier step exists
    Args:
        path (Path): File the current step needs
        step (str): Script that writes it, for the error message (e.g. "src.01_grid")
    Returns:
        Path: The same path, if the file exists
    """
    if not Path(path).is_file():
        raise FileNotFoundError(f"Missing {Path(path).name}: run python -m {step} first")
    return Path(path)


def missing_app_files(
    app_dir: Path,
    names: Tuple[str, ...] = ("meta.json", "hexagons.geojson", "city.geojson", "edges.parquet", "nodes.parquet")
    ) -> List[str]:
    """
    Lists the map files step 06 should have written for a city but that are missing
    Args:
        app_dir (Path): data/app/<city>/
        names (Tuple[str, ...]): Files the map server needs
    Returns:
        List[str]: Missing file names (empty when the map can start)
    """
    return [n for n in names if not (Path(app_dir) / n).is_file()]


def setup_osmnx(
    config: Dict[str, Any]
    ) -> None:
    """
    Points the osmnx download cache to data/raw/osmnx_cache and keeps its log quiet
    Args:
        config (Dict[str, Any]): Project settings
    Returns:
        None
    """
    ox.settings.use_cache = True
    ox.settings.cache_folder = str(get_dir(config, "osmnx_cache"))
    ox.settings.log_console = False


# === 3. GEOMETRY UTILS ===

def load_boundaries(
    config: Dict[str, Any]
    ) -> Tuple[gpd.GeoDataFrame, gpd.GeoDataFrame]:
    """
    Loads the city outline and the widened outline written by step 01
    Args:
        config (Dict[str, Any]): Project settings
    Returns:
        Tuple[gpd.GeoDataFrame, gpd.GeoDataFrame]: City outline, widened outline (both EPSG:4326)
    """
    path = require_file(get_dir(config, "processed", per_city=True) / "01_boundary.geojson", "src.01_grid")
    boundaries = gpd.read_file(path)
    city = boundaries[boundaries["kind"] == "city"]
    buffered = boundaries[boundaries["kind"] == "buffered"]
    if len(city) != 1 or len(buffered) != 1:
        raise ValueError(f"{path.name} should hold one 'city' and one 'buffered' outline")
    return city, buffered


def load_centre(
    config: Dict[str, Any]
    ) -> Tuple[float, float]:
    """
    Loads the city centre found by step 01
    Args:
        config (Dict[str, Any]): Project settings
    Returns:
        Tuple[float, float]: (lat, lon) of the centre
    """
    path = require_file(get_dir(config, "processed", per_city=True) / "01_boundary.geojson", "src.01_grid")
    centre = gpd.read_file(path)
    centre = centre[centre["kind"] == "centre"]
    if len(centre) != 1:
        raise ValueError(f"{path.name} has no centre point: rerun python -m src.01_grid")
    point = centre.geometry.iloc[0]
    return point.y, point.x


def get_metric_crs(
    gdf: gpd.GeoDataFrame
    ) -> str:
    """
    Picks the UTM zone of the area, so distances and buffers can be measured in metres
    Args:
        gdf (gpd.GeoDataFrame): Any shapes of the city (e.g. its outline)
    Returns:
        str: CRS code, e.g. "EPSG:32632" for Milan
    """
    return gdf.estimate_utm_crs().to_string()


# === 4. H3 UTILS ===
# note: the project needs h3 >= 4; the fallbacks keep the helpers working on h3 v3 if someone has it installed

def latlng_to_cell(
    lat: float,
    lng: float,
    resolution: int
    ) -> str:
    """
    Returns the id of the hexagon that contains a point
    Args:
        lat (float): Latitude in degrees
        lng (float): Longitude in degrees
        resolution (int): H3 resolution (0-15)
    Returns:
        str: H3 cell id
    """
    if hasattr(h3, "latlng_to_cell"):
        return h3.latlng_to_cell(lat, lng, resolution)
    return h3.geo_to_h3(lat, lng, resolution)


def cell_to_latlng(
    cell: str
    ) -> Tuple[float, float]:
    """
    Returns the centre of a hexagon
    Args:
        cell (str): H3 cell id
    Returns:
        Tuple[float, float]: (lat, lng) of the centre
    """
    if hasattr(h3, "cell_to_latlng"):
        return h3.cell_to_latlng(cell)
    return h3.h3_to_geo(cell)


def cell_polygon(
    cell: str
    ) -> Polygon:
    """
    Rebuilds the shape of a hexagon from its id
    Args:
        cell (str): H3 cell id
    Returns:
        Polygon: Hexagon outline in (lng, lat) order, as shapely and geopandas expect
    """
    if hasattr(h3, "cell_to_boundary"):
        boundary = h3.cell_to_boundary(cell)
    else:
        boundary = h3.h3_to_geo_boundary(cell)
    # h3 gives (lat, lng) pairs; shapely wants (x, y) = (lng, lat)
    return Polygon([(lng, lat) for lat, lng in boundary])


def grid_disk(
    cell: str,
    k: int
    ) -> List[str]:
    """
    Returns a hexagon and all hexagons within k steps of it
    Args:
        cell (str): H3 cell id
        k (int): Number of rings around the hexagon
    Returns:
        List[str]: Ids of the hexagon and its neighbours
    """
    if hasattr(h3, "grid_disk"):
        return list(h3.grid_disk(cell, k))
    return list(h3.k_ring(cell, k))


def grid_distance(
    origin: str,
    cell: str
    ) -> int:
    """
    Counts how many hexagon steps separate two hexagons (1 = neighbours)
    Args:
        origin (str): H3 cell id
        cell (str): H3 cell id
    Returns:
        int: Number of rings between the two hexagons
    """
    if hasattr(h3, "grid_distance"):
        return h3.grid_distance(origin, cell)
    return h3.h3_distance(origin, cell)


def hexagons_gdf(
    h3_ids: List[str]
    ) -> gpd.GeoDataFrame:
    """
    Builds a GeoDataFrame of hexagon shapes from their ids
    Args:
        h3_ids (List[str]): H3 cell ids
    Returns:
        gpd.GeoDataFrame: One row per hexagon, columns h3_id and geometry (EPSG:4326)
    """
    return gpd.GeoDataFrame(
        {"h3_id": list(h3_ids)},
        geometry=[cell_polygon(c) for c in h3_ids],
        crs="EPSG:4326"
    )
