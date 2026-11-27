# src/router.py


# === 1. IMPORTS ===

# general
import json
import math
from pathlib import Path
from typing import Any, Dict, List, Tuple

# third party
import geopandas as gpd
import networkx as nx
import numpy as np
import pandas as pd
from scipy.spatial import cKDTree


# === 2. NETWORK UTILS ===

class WalkNetwork:
    """
    The walking network ready for routing: graph, snapping index and settings
    Built once when the server starts; every route request then only runs a search
    """

    def __init__(
        self,
        graph: nx.Graph,
        node_ids: np.ndarray,
        node_xy: np.ndarray,
        node_lonlat: np.ndarray,
        origin: Tuple[float, float],
        walk_speed: float = 83.3
        ):
        self.graph = graph
        self.node_ids = node_ids
        self.node_lonlat = node_lonlat
        self.origin = origin
        self.walk_speed = walk_speed
        self.tree = cKDTree(node_xy)
        self.index_of = {n: i for i, n in enumerate(node_ids)}


def to_local_xy(
    lat: np.ndarray,
    lon: np.ndarray,
    origin: Tuple[float, float]
    ) -> np.ndarray:
    """
    Converts lat/lon to metres on a flat plane centred on the city (good to a few metres within ~20 km)
    Args:
        lat (np.ndarray): Latitudes in degrees
        lon (np.ndarray): Longitudes in degrees
        origin (Tuple[float, float]): (lat, lon) of the plane's centre
    Returns:
        np.ndarray: (n, 2) array of x, y in metres
    """
    lat0 = math.radians(origin[0])
    x = (np.asarray(lon) - origin[1]) * 111_320 * math.cos(lat0)
    y = (np.asarray(lat) - origin[0]) * 110_540
    return np.column_stack([x, y])


def add_segment(
    graph: nx.Graph,
    u: Any,
    v: Any,
    segment: Dict[str, Any]
    ) -> None:
    """
    Adds one street segment between two intersections, keeping any segment already there
    Args:
        graph (nx.Graph): Routing graph
        u (Any): One intersection
        v (Any): The other intersection
        segment (Dict[str, Any]): length, danger, name, coords, start
    Logic:
        Two segments can join the same intersections (a street and a footway side by side). Both are kept as
        options on one edge, because the shorter one is not always the cheaper one once danger counts
    """
    if graph.has_edge(u, v):
        graph[u][v]["options"].append(segment)
        graph[u][v]["length"] = min(graph[u][v]["length"], segment["length"])
    else:
        graph.add_edge(u, v, options=[segment], length=segment["length"])


def segment_cost(
    segment: Dict[str, Any],
    lam: float
    ) -> float:
    """
    Cost of walking one segment: length x (1 + lambda x danger)
    Args:
        segment (Dict[str, Any]): Segment with length and danger
        lam (float): How much danger counts (0 = plain length)
    Returns:
        float: Cost in "safety-weighted metres"
    """
    return segment["length"] * (1 + lam * segment["danger"])


def best_segment(
    edge: Dict[str, Any],
    lam: float
    ) -> Dict[str, Any]:
    """
    Picks the segment a walker would take between two intersections for a given lambda
    Args:
        edge (Dict[str, Any]): Edge data with its options
        lam (float): How much danger counts
    Returns:
        Dict[str, Any]: The cheapest segment (on a tie, the less dangerous one)
    """
    return min(edge["options"], key=lambda seg: (segment_cost(seg, lam), seg["danger"]))


def load_network(
    app_dir: Path
    ) -> WalkNetwork:
    """
    Loads the network written by step 06 and builds the routing graph
    Args:
        app_dir (Path): data/app/<city>/ with edges.parquet, nodes.parquet and meta.json
    Returns:
        WalkNetwork: Graph with length, danger, name and shape on every segment
    Logic:
        Each pair of intersections becomes one edge; when several segments join them (a street and a footway
        side by side), all are kept and each search takes the cheapest one for its lambda
    """
    print("-> Loading walking network for routing...")
    meta = json.loads((Path(app_dir) / "meta.json").read_text(encoding="utf-8"))
    nodes = pd.read_parquet(Path(app_dir) / "nodes.parquet")
    edges = gpd.read_parquet(Path(app_dir) / "edges.parquet")

    position = dict(zip(nodes["node"], zip(nodes["lon"], nodes["lat"])))
    graph = nx.Graph()
    for u, v, length, danger, name, geom in zip(edges["u"], edges["v"], edges["length"], edges["danger"], edges["name"], edges.geometry):
        coords = [(round(x, 6), round(y, 6)) for x, y in geom.coords]
        # the stored shape can run from v to u (osmnx keeps one direction per street), so the start is
        # whichever intersection the shape's first point is closest to
        first = coords[0]
        d_u = (position[u][0] - first[0]) ** 2 + (position[u][1] - first[1]) ** 2
        d_v = (position[v][0] - first[0]) ** 2 + (position[v][1] - first[1]) ** 2
        add_segment(graph, u, v, {"length": float(length), "danger": float(danger), "name": name if isinstance(name, str) else None,
                                  "coords": coords, "start": u if d_u <= d_v else v})

    origin = (meta["centre"]["lat"], meta["centre"]["lon"])
    node_ids = nodes["node"].to_numpy()
    xy = to_local_xy(nodes["lat"].to_numpy(), nodes["lon"].to_numpy(), origin)
    lonlat = nodes[["lon", "lat"]].to_numpy()
    print(f"-> Routing graph: {graph.number_of_nodes():,} intersections, {len(edges):,} segments")
    return WalkNetwork(graph, node_ids, xy, lonlat, origin, float(meta.get("walk_speed_m_per_min", 83.3)))


def snap(
    net: WalkNetwork,
    lat: float,
    lon: float,
    max_m: float = 300.0
    ) -> Any:
    """
    Finds the intersection nearest to a clicked point
    Args:
        net (WalkNetwork): Loaded network
        lat (float): Latitude of the point
        lon (float): Longitude of the point
        max_m (float): Furthest a point may be from the network
    Returns:
        Any: Id of the nearest intersection
    """
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError(f"Not a valid position: {lat}, {lon}")
    distance, i = net.tree.query(to_local_xy(np.array([lat]), np.array([lon]), net.origin)[0])
    if distance > max_m:
        raise ValueError(f"This point is {distance / 1000:.1f} km from the nearest walkable street of the mapped area")
    return net.node_ids[i]


# === 3. ROUTE UTILS ===

def path_summary(
    net: WalkNetwork,
    path: List[Any],
    lam: float = 0.0,
    min_stretch_m: float = 30.0
    ) -> Dict[str, Any]:
    """
    Describes a route: shape, length, minutes, average score along it and its worst stretch
    Args:
        net (WalkNetwork): Loaded network
        path (List[Any]): Intersection ids from A to B
        lam (float): Lambda the path was found with (picks the same segment the search used)
        min_stretch_m (float): Shortest segment that can count as the worst stretch (ignores tiny crossings)
    Returns:
        Dict[str, Any]: coords, metres, minutes, avg_score, worst {score, name, coords}
    Logic:
        The average score is weighted by length, so 500 m along a park weigh more than a 20 m crossing
    """
    coords, metres, weighted = [], 0.0, 0.0
    worst = None
    for a, b in zip(path[:-1], path[1:]):
        edge = best_segment(net.graph[a][b], lam)
        piece = edge["coords"] if edge["start"] == a else edge["coords"][::-1]
        coords.extend(piece if not coords else piece[1:])
        metres += edge["length"]
        weighted += edge["length"] * (1 - edge["danger"])
        if edge["length"] >= min_stretch_m and (worst is None or edge["danger"] > worst["danger"]):
            worst = {"danger": edge["danger"], "name": edge["name"], "coords": piece}
    result = {
        "coords": coords,
        "metres": round(metres),
        "minutes": round(metres / net.walk_speed, 1),
        "avg_score": round(100 * weighted / metres) if metres else None,
        "worst": None
    }
    if worst:
        result["worst"] = {"score": round(100 * (1 - worst["danger"])), "name": worst["name"], "coords": worst["coords"]}
    return result


def plan_routes(
    net: WalkNetwork,
    start: Tuple[float, float],
    end: Tuple[float, float],
    lam: float = 3.0,
    max_lambda: float = 10.0
    ) -> Dict[str, Any]:
    """
    Finds the shortest and the safest walking route between two points
    Args:
        net (WalkNetwork): Loaded network
        start (Tuple[float, float]): (lat, lon) of A
        end (Tuple[float, float]): (lat, lon) of B
        lam (float): How much detour is accepted to avoid low-score streets (0 = plain shortest route)
        max_lambda (float): Largest accepted lambda
    Returns:
        Dict[str, Any]: shortest and safest routes (see path_summary), lambda, extra minutes, same_route flag
    Logic:
        Every segment costs length x (1 + lambda x danger). Dijkstra (run from both ends) finds the cheapest route;
        with lambda = 0 the cost is plain length, which gives the shortest route used as the baseline
    """
    if not 0 <= lam <= max_lambda:
        raise ValueError(f"lambda must be between 0 and {max_lambda}, got {lam}")
    a, b = snap(net, *start), snap(net, *end)
    if a == b:
        raise ValueError("Start and destination are the same place")

    try:
        _, short_path = nx.bidirectional_dijkstra(net.graph, a, b, weight="length")
        _, safe_path = nx.bidirectional_dijkstra(net.graph, a, b, weight=lambda u, v, d: segment_cost(best_segment(d, lam), lam))
    except nx.NetworkXNoPath:
        raise ValueError("No walking route connects these two points")

    shortest, safest = path_summary(net, short_path, 0.0), path_summary(net, safe_path, lam)
    return {
        "lambda": lam,
        "shortest": shortest,
        "safest": safest,
        "same_route": shortest["coords"] == safest["coords"],
        "extra_minutes": round(safest["minutes"] - shortest["minutes"], 1)
    }
