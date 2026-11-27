# experiments/compare_maps.py


# === 1. IMPORTS ===

# general
import sys

# third party
import matplotlib
matplotlib.use("Agg")  # draw figures to files, never open a window
import matplotlib.pyplot as plt
import pandas as pd

# internal
from src.utils import get_city_slug, get_dir, hexagons_gdf, load_boundaries, load_config, require_file


# === 2. MAIN EXECUTION BLOCK ===

def main_compare_maps():
    """
    Main execution block for drawing the three scores of Milan side by side
    Usage:
        python -m experiments.compare_maps   (after both experiments)
    Steps:
        1. Load the chosen score (05), the score with weights fitted to the zone rosse, the score with the licence register
        2. Draw the three maps with the same colours (0 red = least safe, 100 green = safest), zone rosse outlined
        3. Save docs/figures/<city>/experiments_three_maps.png
    Any failure (missing experiment output) prints a message and exits with code 1
    """
    try:
        print("-> STARTING COMPARE MAPS...")
        config = load_config()
        proc_dir = get_dir(config, "processed", per_city=True)
        fig_dir = get_dir(config, "figures") / get_city_slug(config)
        city, _ = load_boundaries(config)
        scored = pd.read_csv(require_file(proc_dir / "05_scores.csv", "src.05_score"))
        fitted = pd.read_csv(require_file(proc_dir / "experiment_zone_weights_scores.csv", "experiments.zone_weights"))
        register = pd.read_csv(require_file(proc_dir / "experiment_licences_scores.csv", "experiments.licences_score"))
        zones = pd.read_csv(require_file(proc_dir / "07_zone_hexagons.csv", "src.07_check_zone_rosse"))

        # one table, class hexagons only (the three scores are all graded on the city's walkable hexagons)
        cls = scored.loc[scored["in_class"], ["h3_id", "score"]]
        cls = cls.merge(fitted, on="h3_id").merge(register, on="h3_id")
        shapes = hexagons_gdf(cls["h3_id"].tolist())
        zone_shapes = hexagons_gdf(zones["h3_id"].unique().tolist()).dissolve()

        panels = [
            ("score", "1 · Our score\n(chosen weights, OpenStreetMap)"),
            ("fitted_score", "2 · Weights fitted to the zone rosse\n(restaurants, bars, metro become negative)"),
            ("score_register", "3 · Bars and restaurants from the\nComune's licence register")
        ]
        fig, axes = plt.subplots(1, 3, figsize=(21, 6.2))
        for ax, (col, title) in zip(axes, panels):
            shapes["value"] = cls[col].to_numpy()
            shapes.plot(ax=ax, column="value", cmap="RdYlGn", vmin=0, vmax=100, linewidth=0)
            zone_shapes.boundary.plot(ax=ax, color="#111111", linewidth=1.1)
            city.boundary.plot(ax=ax, color="#666666", linewidth=0.6)
            ax.set_title(title, fontsize=13)
            ax.set_axis_off()
        sm = plt.cm.ScalarMappable(cmap="RdYlGn", norm=plt.Normalize(0, 100))
        fig.colorbar(sm, ax=axes, shrink=0.6, label="score: 0 least safe, 100 safest", location="right")
        fig.suptitle("Milan: three ways to score walking alone at night (black outlines: zone rosse)", fontsize=15, y=0.9)
        out = fig_dir / "experiments_three_maps.png"
        fig.savefig(out, dpi=130, bbox_inches="tight")
        plt.close(fig)
        print(f"-> Saved {out}")
        print("-> COMPARE MAPS COMPLETED")

    except Exception as e:
        print(f"-> ERROR: could not draw the comparison: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main_compare_maps()
