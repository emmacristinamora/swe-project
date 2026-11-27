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
from src.utils import get_dir, load_config, missing_app_files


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


def has_cache() -> bool:
    """
    Tells whether OpenStreetMap downloads are already cached (later runs are much faster)
    Returns:
        bool: True when data/raw/osmnx_cache has files
    """
    cache = ROOT / "data" / "raw" / "osmnx_cache"
    return cache.is_dir() and any(cache.iterdir())


# === 3. MAIN EXECUTION BLOCK ===

def main_app():
    """
    Main execution block: run the pipeline and/or open the map
    Usage:
        python main_app.py              open the map (uses data/app/<city>/; builds it first if a file is missing)
        python main_app.py --all        run all 7 steps, then open the map
        python main_app.py --from 05    run steps 05-07 (e.g. after changing the weights), then open the map
        python main_app.py --all --no-map
    Steps:
        1. Pick the steps to run and print the plan with time estimates
        2. Run each step, printing progress; stop at the first failure
        3. Start the map server (http://127.0.0.1:8050)
    A failing step prints which one failed and exits with code 1
    """
    parser = argparse.ArgumentParser(description="Safe Night Walks: build the night-safety map and open it")
    parser.add_argument("--all", action="store_true", help="run all 7 pipeline steps")
    parser.add_argument("--from", dest="start", metavar="NN", help="run from step NN to 07 (e.g. 05)")
    parser.add_argument("--no-map", action="store_true", help="do not start the map at the end")
    args = parser.parse_args()
    # print each line at once, so the progress lines and the steps' own output appear in order
    sys.stdout.reconfigure(line_buffering=True)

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
        sys.exit(subprocess.call([sys.executable, "-u", "-m", "app.server"], cwd=ROOT))


if __name__ == "__main__":
    main_app()
