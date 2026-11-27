# main_app.py


# === 1. IMPORTS ===

# general
import argparse
import subprocess
import sys
import time
from pathlib import Path
from typing import List, Tuple

# internal
# a wrong Python or a broken environment fails here (Python 3.14.1 cannot import networkx): say so, not a traceback
try:
    from src.utils import get_dir, load_config, missing_app_files
except Exception as e:
    print(f"-> ERROR: could not import the project's libraries ({type(e).__name__}: {e})")
    print(f"-> This project needs Python 3.12 (this is {sys.version.split()[0]}) and the packages in requirements.txt: see Installation in the README")
    sys.exit(1)


# === 2. RUNNER UTILS ===

ROOT = Path(__file__).resolve().parent

# (module, what it does, rough minutes on Milan: first run with downloads, later runs from the cache)
STEPS: List[Tuple[str, str, float, float]] = [
    ("src.01_grid", "hexagon grid and city centre", 0.2, 0.1),
    ("src.02_places", "places from OpenStreetMap", 13.0, 1.5),
    ("src.03_streets", "walking network", 4.0, 1.0),
    ("src.04_hex_features", "features per hexagon", 0.3, 0.3),
    ("src.05_score", "night-safety score", 0.2, 0.2),
    ("src.06_prepare_app", "files for the map", 0.2, 0.2),
    ("src.07_check_zone_rosse", "checks against Milan's zone rosse", 0.2, 0.1)
]


def format_minutes(
    minutes: float
    ) -> str:
    """
    Writes a duration in words
    Args:
        minutes (float): Duration in minutes
    Returns:
        str: e.g. "about 13 min" or "under a minute"
    """
    return "under a minute" if minutes < 1 else f"about {minutes:.0f} min"


def run_step(
    module: str
    ) -> int:
    """
    Runs one pipeline step in its own Python process, showing its output as it goes
    Args:
        module (str): Module to run, e.g. "src.01_grid"
    Returns:
        int: The step's exit code (0 = success)
    """
    return subprocess.call([sys.executable, "-u", "-m", module], cwd=ROOT)


def has_cache(
    cache: Path = ROOT / "data" / "raw" / "osmnx_cache",
    marker: bytes = b"Overpass API",
    head_bytes: int = 200
    ) -> bool:
    """
    Tells whether OpenStreetMap map downloads are already cached (later runs are much faster)
    Args:
        cache (Path): osmnx cache folder
        marker (bytes): Text at the start of a cached map download (places, streets)
        head_bytes (int): How much of each file to read
    Returns:
        bool: True when the cache holds at least one map download
    Logic:
        The app's address searches also land in the cache, as small Nominatim answers; counting any file made a
        fresh clone print "downloads cached, about 3 min" after one search, for a first run of about 20 min.
        Map downloads come from the Overpass API, whose answers start with {"version": 0.6, "generator": "Overpass API ...
    """
    # note: downloads of another city count too, so after a switch of city the estimate can still be too short
    if not cache.is_dir():
        return False
    for path in cache.glob("*.json"):
        with open(path, "rb") as f:
            if marker in f.read(head_bytes):
                return True
    return False


# === 3. MAIN EXECUTION BLOCK ===

def main_app():
    """
    Main execution block: run the pipeline and/or open the map
    Usage:
        python main_app.py              open the map (uses data/app/<city>/; builds it first if a file is missing)
        python main_app.py --all        run all 7 steps, then open the map
        python main_app.py --from 05    run steps 05-07 (e.g. after changing the weights), then open the map
        python main_app.py --all --no-map
        python main_app.py --port 8051  open the map on another port (if 8050 is busy)
    Steps:
        1. Pick the steps to run and print the plan with time estimates
        2. Run each step, printing progress; stop at the first failure
        3. Start the map server (http://127.0.0.1:8050, or the --port given)
    A failing step prints which one failed and exits with code 1
    """
    parser = argparse.ArgumentParser(description="Safe Night Walks: build the night-safety map and open it")
    parser.add_argument("--all", action="store_true", help="run all 7 pipeline steps")
    parser.add_argument("--from", dest="start", metavar="NN", help="run from step NN to 07 (e.g. 05)")
    parser.add_argument("--no-map", action="store_true", help="do not start the map at the end")
    parser.add_argument("--port", type=int, default=8050, help="port for the map (default 8050)")
    args = parser.parse_args()
    # print each line at once, so the progress lines and the steps' own output appear in order
    sys.stdout.reconfigure(line_buffering=True)

    # warn, without stopping, on a Python other than the tested one
    # note: on Python 3.14.1 networkx itself fails to import, so nothing runs there
    if sys.version_info[:2] != (3, 12):
        print(f"-> WARNING: this project is tested on Python 3.12, this is {sys.version.split()[0]}; "
              "if imports fail, create the environment from the README")

    # pick the steps to run: the map is ready when the configured city has all its map files
    try:
        app_dir = get_dir(load_config(), "app", per_city=True)
    except Exception as e:
        print(f"-> ERROR: could not read config/config.yaml: {e}")
        sys.exit(1)
    missing = missing_app_files(app_dir)
    if args.all:
        steps = STEPS
    elif args.start:
        steps = [s for s in STEPS if s[0].split(".")[1][:2] >= args.start.zfill(2)]
        if not steps:
            print(f"-> ERROR: no step {args.start}; steps go from 01 to 07")
            sys.exit(1)
    elif missing:
        print(f"-> Map files missing in {app_dir.relative_to(ROOT)} ({', '.join(missing)}): running the whole pipeline first")
        steps = STEPS
    else:
        steps = []

    # plan with time estimates
    if steps:
        cached = has_cache()
        total = sum(s[3] if cached else s[2] for s in steps)
        print(f"-> STARTING PIPELINE: {len(steps)} steps, {format_minutes(total)} in total "
              f"({'downloads cached' if cached else 'first run: OpenStreetMap downloads included'})")
        start_all = time.time()
        for i, (module, what, first, later) in enumerate(steps, 1):
            estimate = later if cached else first
            print(f"\n-> [{i}/{len(steps)}] {module[4:]}: {what} ({format_minutes(estimate)})")
            t0 = time.time()
            if run_step(module) != 0:
                print(f"\n-> ERROR: step {module[4:]} failed; fix it and rerun with --from {module[4:6]}")
                sys.exit(1)
            done = 100 * i / len(steps)
            print(f"-> [{i}/{len(steps)}] done in {time.time() - t0:.0f} s | {done:.0f}% of the pipeline, {time.time() - start_all:.0f} s so far")
        print(f"\n-> PIPELINE COMPLETED in {(time.time() - start_all) / 60:.1f} min")

    # open the map
    if not args.no_map:
        print("\n-> Starting the map (loading the street network takes a few seconds)...")
        sys.exit(subprocess.call([sys.executable, "-u", "-m", "app.server", "--port", str(args.port)], cwd=ROOT))


if __name__ == "__main__":
    main_app()
