# experiments/zone_weights.py


# === 1. IMPORTS ===

# general
import importlib
import json
import sys

# third party
import matplotlib
matplotlib.use("Agg")  # draw figures to files, never open a window
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy.optimize import minimize

# internal
from src.utils import get_city_slug, get_dir, latlng_to_cell, load_config, require_file

checks = importlib.import_module("src.07_check_zone_rosse")


# === 2. FITTING UTILS ===

def fit_logistic(
    X: np.ndarray,
    y: np.ndarray,
    l2: float = 1.0
    ) -> np.ndarray:
    """
    Fits a balanced, L2-penalised logistic regression: which place types go with being in a zona rossa
    Args:
        X (np.ndarray): (n, k) centred percentiles (p - 0.5) of the k place types
        y (np.ndarray): 1 if the hexagon is in a zona rossa, else 0
        l2 (float): Penalty on the coefficients, keeps them small when types barely matter
    Returns:
        np.ndarray: k + 1 values, intercept first
    Logic:
        Zone rosse are ~5% of hexagons, so each class gets the same total weight (balanced); otherwise
        "never a zona rossa" would already be 95% right and the fit would learn little
    """
    w_pos = 0.5 / y.mean()
    w_neg = 0.5 / (1 - y.mean())
    sample_w = np.where(y == 1, w_pos, w_neg)
    Xb = np.column_stack([np.ones(len(X)), X])

    def loss(beta):
        z = Xb @ beta
        # log(1 + e^z) - y z, written stably
        ll = np.logaddexp(0, z) - y * z
        return (sample_w * ll).sum() / len(y) + l2 * (beta[1:] ** 2).sum() / len(y)

    def grad(beta):
        p = 1 / (1 + np.exp(-(Xb @ beta)))
        g = Xb.T @ (sample_w * (p - y)) / len(y)
        g[1:] += 2 * l2 * beta[1:] / len(y)
        return g

    return minimize(loss, np.zeros(Xb.shape[1]), jac=grad, method="L-BFGS-B").x


def leave_one_zone_out(
    X: np.ndarray,
    y: np.ndarray,
    zone_of: np.ndarray,
    seed: int = 0
    ) -> pd.DataFrame:
    """
    Tests the fitted weights on a zone they never saw
    Args:
        X (np.ndarray): Centred percentiles
        y (np.ndarray): Zona-rossa labels
        zone_of (np.ndarray): Zone name per hexagon ("" for ordinary hexagons)
        seed (int): Random seed for splitting the ordinary hexagons
    Returns:
        pd.DataFrame: One row per held-out zone with the AUC of the fitted score on it
    Logic:
        For each zone: fit on the other six zones and half of the ordinary hexagons; score the held-out zone
        against the other half. AUC is computed on "zona-rossa-ness", so 0.5 = no skill, 1 = perfect
    """
    rng = np.random.default_rng(seed)
    ordinary = np.where(y == 0)[0]
    rng.shuffle(ordinary)
    train_neg, test_neg = ordinary[: len(ordinary) // 2], ordinary[len(ordinary) // 2:]
    rows = []
    for zone in sorted(set(zone_of[y == 1])):
        train = np.concatenate([np.where((y == 1) & (zone_of != zone))[0], train_neg])
        beta = fit_logistic(X[train], y[train])
        test_pos = np.where(zone_of == zone)[0]
        z = np.column_stack([np.ones(len(X)), X]) @ beta
        a, _ = checks.auc(z[test_pos], z[test_neg])
        rows.append({"held_out_zone": zone, "hexagons": len(test_pos), "auc": round(a, 3)})
    return pd.DataFrame(rows)


# === 3. MAIN EXECUTION BLOCK ===

def main_zone_weights():
    """
    Main execution block for the experiment: which weights would make the score agree with the zone rosse?
    Usage:
        python -m experiments.zone_weights   (after steps 05 and 07)
    Steps:
        1. Load the scores (05), the zona-rossa hexagons (07) and Emma's weights
        2. Fit a logistic regression of "in a zona rossa" on the centred place-type percentiles
        3. Turn the coefficients into safety weights (minus the coefficient, scaled to at most 2) and compare
           them with the chosen weights
        4. Test the fit on each zone left out, and score the known places with the fitted weights
        5. Save the table, the summary and a figure
    This is an experiment: nothing here changes the pipeline or the map
    """
    try:
        print("-> STARTING ZONE WEIGHTS EXPERIMENT...")
        config = load_config()
        proc_dir = get_dir(config, "processed", per_city=True)
        fig_dir = get_dir(config, "figures") / get_city_slug(config)
        scored = pd.read_csv(require_file(proc_dir / "05_scores.csv", "src.05_score"))
        zones = pd.read_csv(require_file(proc_dir / "07_zone_hexagons.csv", "src.07_check_zone_rosse"))
        weights = config["score"]["weights"]

        # data: class hexagons, centred percentiles of the types that vary
        cls = scored[scored["in_class"]].reset_index(drop=True)
        types = [t for t in weights if f"p_{t}" in cls.columns and cls[f"p_{t}"].std() > 0]
        X = cls[[f"p_{t}" for t in types]].to_numpy() - 0.5
        zone_map = zones.drop_duplicates("h3_id").set_index("h3_id")["zone"]
        zone_of = cls["h3_id"].map(zone_map).fillna("").to_numpy()
        y = (zone_of != "").astype(float)
        print(f"-> {len(cls):,} hexagons, {int(y.sum())} in zone rosse, {len(types)} place types")

        # fit on everything: what goes with zone rosse?
        beta = fit_logistic(X, y)
        coef = beta[1:]
        fitted = -coef / np.abs(coef).max() * 2       # safety weight: what pushes zone rosse down
        table = pd.DataFrame({"type": types, "chosen_weight": [float(weights[t]["weight"]) for t in types],
                              "fitted_weight": np.round(fitted, 2)})
        table["signs_agree"] = np.sign(table["chosen_weight"]) == np.sign(table["fitted_weight"])
        table = table.reindex(table["fitted_weight"].abs().sort_values(ascending=False).index)
        print("-> Weights that would make the score agree with the zone rosse (scaled to at most ±2):")
        print(table.to_string(index=False))

        # in-sample and held-out agreement
        z = np.column_stack([np.ones(len(X)), X]) @ beta
        in_auc, _ = checks.auc(-z[y == 1], -z[y == 0])          # as a safety score: low = zona rossa
        chosen_auc, _ = checks.auc(cls.loc[y == 1, "score"].to_numpy(), cls.loc[y == 0, "score"].to_numpy())
        loo = leave_one_zone_out(X, y, zone_of)
        print(f"-> AUC of zone rosse vs the rest (0.5 = no difference, low = zone rosse look unsafe): chosen weights {chosen_auc:.2f}, "
              f"fitted weights {in_auc:.2f} (in sample)")
        print("-> Held-out zones (AUC of 'zona-rossa-ness', 0.5 = no skill):")
        print(loo.to_string(index=False))

        # what the fitted score says about known places
        safe = 100 * np.argsort(np.argsort(-z)) / (len(z) - 1)  # rank of -z within the class, as 0-100
        cls["fitted_score"] = np.round(safe)
        res = int(config["grid"]["resolution"])
        known = {"Duomo": (45.4642, 9.1900), "Brera": (45.4720, 9.1880), "Darsena": (45.4535, 9.1795), "Centrale": (45.4855, 9.2035),
                 "Via Gola": (45.4472, 9.1752), "Isola": (45.4880, 9.1890), "Parco Sempione": (45.4730, 9.1765), "Bovisa": (45.5030, 9.1600)}
        by_id = cls.set_index("h3_id")
        spots = []
        for name, (lat, lon) in known.items():
            cell = latlng_to_cell(lat, lon, res)
            if cell in by_id.index:
                spots.append({"place": name, "chosen_score": by_id.loc[cell, "score"], "fitted_score": by_id.loc[cell, "fitted_score"]})
        spots = pd.DataFrame(spots)
        print("-> Known places, chosen vs fitted weights:")
        print(spots.to_string(index=False))

        # save
        table.to_csv(proc_dir / "experiment_zone_weights.csv", index=False)
        cls[["h3_id", "fitted_score"]].to_csv(proc_dir / "experiment_zone_weights_scores.csv", index=False)
        summary = {"auc_chosen": round(chosen_auc, 3), "auc_fitted_in_sample": round(in_auc, 3),
                   "held_out": loo.to_dict(orient="records"), "known_places": spots.to_dict(orient="records"),
                   "sign_disagreements": table.loc[~table["signs_agree"], "type"].tolist()}
        (proc_dir / "experiment_zone_weights.json").write_text(json.dumps(summary, indent=2, default=float), encoding="utf-8")

        fig, ax = plt.subplots(figsize=(8, 9))
        t = table.sort_values("fitted_weight")
        yy = np.arange(len(t))
        ax.barh(yy - 0.2, t["chosen_weight"], height=0.4, color="#9aa0a6", label="chosen weights")
        ax.barh(yy + 0.2, t["fitted_weight"], height=0.4, color="#6d28d9", label="fitted to the zone rosse")
        ax.set_yticks(yy, t["type"])
        ax.axvline(0, color="#333333", linewidth=0.8)
        ax.set_xlabel("weight (+ safer, − less safe)")
        ax.set_title("Weights chosen vs weights that would match the zone rosse")
        ax.legend(loc="lower right")
        fig.tight_layout()
        fig.savefig(fig_dir / "experiment_zone_weights.png", dpi=130)
        plt.close(fig)
        print(f"-> Saved experiment_zone_weights.csv/.json in {proc_dir} and the figure in {fig_dir}")
        print("-> ZONE WEIGHTS EXPERIMENT COMPLETED")

    except Exception as e:
        print(f"-> ERROR: could not run the experiment: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main_zone_weights()
