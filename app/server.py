# app/server.py


# === 1. IMPORTS ===

# general
import argparse
import json
import socket
import sys
from pathlib import Path
from typing import List

# third party
import osmnx as ox
from flask import Flask, jsonify, request, send_from_directory
from werkzeug.exceptions import HTTPException

# internal
from src.router import load_network, plan_routes
from src.utils import get_dir, load_config, missing_app_files, setup_osmnx


# === 2. APP UTILS ===

def parse_point(
    text: str,
    name: str
    ) -> tuple:
    """
    Reads a "lat,lon" query parameter
    Args:
        text (str): Raw parameter, e.g. "45.4642,9.19"
        name (str): Parameter name, for the error message
    Returns:
        tuple: (lat, lon) as floats
    """
    try:
        lat, lon = (float(x) for x in str(text).split(","))
        return lat, lon
    except (TypeError, ValueError):
        raise ValueError(f"'{name}' must look like lat,lon (e.g. 45.4642,9.19), got '{text}'")


def inside_bounds(
    lat: float,
    lon: float,
    bounds: List[List[float]],
    margin_deg: float = 0.01
    ) -> bool:
    """
    Tells whether a point lies in the mapped area: the city's bounding box, widened by a margin
    Args:
        lat (float): Latitude of the point
        lon (float): Longitude of the point
        bounds (List[List[float]]): [[min lon, min lat], [max lon, max lat]] from meta.json
        margin_deg (float): Margin in degrees (0.01 = ~1 km, the buffer of step 01)
    Returns:
        bool: True when the point is inside the widened box
    """
    (min_lon, min_lat), (max_lon, max_lat) = bounds
    return (min_lat - margin_deg <= lat <= max_lat + margin_deg) and (min_lon - margin_deg <= lon <= max_lon + margin_deg)


def port_is_free(
    port: int,
    host: str = "127.0.0.1"
    ) -> bool:
    """
    Tells whether the server could listen on a port, by trying to open it for a moment
    Args:
        port (int): Port number
        host (str): Address the server listens on
    Returns:
        bool: True when nothing else is listening there
    Logic:
        Checked before the network is loaded, so a busy port fails at once instead of after the loading.
        SO_REUSEADDR is set as Flask sets it, so a port left in TIME_WAIT by a server just stopped counts as free
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((host, port))
            return True
        except OSError:
            return False


def create_app(
    config: dict = None
    ) -> Flask:
    """
    Builds the web app: the map page and three small JSON endpoints
    Args:
        config (dict): Project settings; loaded from config/config.yaml when not given
    Returns:
        Flask: The app, with the walking network loaded once
    Logic:
        The server only reads the files written by step 06 (data/app/<city>/): it never runs the pipeline.
        Every error goes back to the page as {"error": "..."} with status 400, never as a traceback
    """
    config = config or load_config()
    setup_osmnx(config)
    app_dir = get_dir(config, "app", per_city=True)
    missing = missing_app_files(app_dir)
    if missing:
        raise FileNotFoundError(f"Missing {', '.join(missing)} in {app_dir}: run python -m src.06_prepare_app first")
    static_dir = Path(__file__).resolve().parent / "static"
    net = load_network(app_dir)
    bounds = json.loads((app_dir / "meta.json").read_text(encoding="utf-8"))["bounds"]
    city_name = config["project"]["city_name"]

    app = Flask(__name__, static_folder=None)

    @app.get("/")
    def index():
        return send_from_directory(static_dir, "index.html")

    @app.get("/static/<path:name>")
    def static_files(name):
        return send_from_directory(static_dir, name)

    @app.get("/data/<path:name>")
    def data_files(name):
        # only the files the page needs
        if name not in {"meta.json", "hexagons.geojson", "city.geojson"}:
            return jsonify(error="Not found"), 404
        return send_from_directory(app_dir, name)

    @app.get("/api/route")
    def route():
        try:
            start = parse_point(request.args.get("from"), "from")
            end = parse_point(request.args.get("to"), "to")
            lam = float(request.args.get("lambda", 3))
            return jsonify(plan_routes(net, start, end, lam))
        except ValueError as e:
            return jsonify(error=str(e)), 400

    @app.get("/api/geocode")
    def geocode():
        query = (request.args.get("q") or "").strip()
        if not query:
            return jsonify(error="Type a place or an address"), 400
        try:
            # search inside the city first, so "Duomo" means Milan's Duomo
            lat, lon = ox.geocode(f"{query}, {city_name}")
        except Exception:
            return jsonify(error=f"Could not find '{query}' in {city_name}"), 400
        # the city name does not limit the search: "Via Roma" came back 30 km away, in another town of the province
        # note: the check uses the city's bounding box, so a same-named street in a town inside a corner of the box still passes
        if not inside_bounds(lat, lon, bounds):
            return jsonify(error=f"'{query}' was found outside {city_name}: try a fuller address or a landmark, or click the map"), 400
        return jsonify(lat=lat, lon=lon, label=query)

    @app.errorhandler(Exception)
    def unexpected(e):
        # normal web errors (404 not found, 405 wrong method) keep their own status; only real crashes become 500
        if isinstance(e, HTTPException):
            return jsonify(error=e.description), e.code
        return jsonify(error=f"Something went wrong: {e}"), 500

    return app


# === 3. MAIN EXECUTION BLOCK ===

def main_server():
    """
    Main execution block for running the map on this computer
    Usage:
        python -m app.server [--port 8050]   then open http://127.0.0.1:8050
    Steps:
        1. Check that the port is free
        2. Load the config and the walking network (once, a few seconds)
        3. Serve the map page and the route, geocode and data endpoints
    A missing app folder or a port already in use prints a message and exits with code 1
    """
    # default 8050, not 5000, which macOS AirPlay already uses
    parser = argparse.ArgumentParser(description="Safe Night Walks: serve the map")
    parser.add_argument("--port", type=int, default=8050, help="port to serve the map on (default 8050)")
    port = parser.parse_args().port
    if not 1024 <= port <= 65535:
        print(f"-> ERROR: port must be between 1024 and 65535, got {port}")
        sys.exit(1)

    try:
        print("-> STARTING MAP SERVER...")

        # check the port before the slow network loading
        if not port_is_free(port):
            raise OSError(f"port {port} is already in use (another map server, or a Dash app?): "
                          f"stop that program or choose another port, e.g. --port {port + 1}")

        # load network, serve
        app = create_app()
        print(f"-> Open http://127.0.0.1:{port} in your browser (Ctrl+C to stop)")
        app.run(host="127.0.0.1", port=port, debug=False)
    except Exception as e:
        print(f"-> ERROR: could not start the map server: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main_server()
