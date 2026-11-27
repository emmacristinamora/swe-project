# tests/test_05_score.py


# === 1. IMPORTS ===

# general
import importlib
import unittest

# third party
import numpy as np
import pandas as pd

score = importlib.import_module("src.05_score")


# === 2. HELPERS ===

WEIGHTS = {
    "restaurant": {"feature": "ring", "weight": 2},
    "nightclub": {"feature": "ring", "weight": -2},
    "park": {"feature": "share", "weight": -2},
    "police": {"feature": "dist", "weight": 2},
    "bus_stop": {"feature": "dist", "weight": 1, "centre": True}
}


def toy_features(
    n: int = 40,
    seed: int = 1
    ) -> pd.DataFrame:
    """
    Builds a random feature table with the columns the toy weights need
    Args:
        n (int): Number of hexagons
        seed (int): Random seed
    Returns:
        pd.DataFrame: in_city, street_m and one column per weighted type
    """
    rng = np.random.default_rng(seed)
    return pd.DataFrame({
        "in_city": True,
        "street_m": rng.uniform(50, 900, n),
        "ring_restaurant": rng.integers(0, 10, n),
        "ring_nightclub": rng.integers(0, 3, n),
        "share_park": rng.uniform(0, 1, n).round(2),
        "dist_police": rng.uniform(50, 2000, n),
        "dist_bus_stop": rng.uniform(20, 600, n)
    })


def scores_of(
    features: pd.DataFrame
    ) -> np.ndarray:
    """
    Scores a table with the toy weights and no centre fading
    Args:
        features (pd.DataFrame): Feature table
    Returns:
        np.ndarray: Score per hexagon
    """
    return score.compute_scores(features, WEIGHTS, np.ones(len(features)))["score"].to_numpy()


# === 3. TESTS ===

class TestPercentile(unittest.TestCase):

    def test_ties_share_the_middle(self):
        p = score.percentile_within(np.array([0, 0, 0, 0, 5]), np.array([0, 0, 0, 0, 5]))
        self.assertTrue(np.allclose(p[:4], 0.4))
        self.assertAlmostEqual(p[4], 0.9)


class TestScore(unittest.TestCase):

    def test_range_and_grey(self):
        f = toy_features()
        f.loc[3, "street_m"] = 0
        s = scores_of(f)
        self.assertTrue(np.isnan(s[3]))
        valid = s[~np.isnan(s)]
        self.assertTrue(((valid >= 0) & (valid <= 100)).all())

    def test_more_restaurants_never_lower_the_score(self):
        f = toy_features()
        before = scores_of(f)[5]
        f.loc[5, "ring_restaurant"] += 20
        self.assertGreaterEqual(scores_of(f)[5], before)

    def test_nightclubs_and_parks_never_raise_the_score(self):
        f = toy_features()
        before = scores_of(f)[7]
        f.loc[7, "ring_nightclub"] += 5
        f.loc[7, "share_park"] = 1.0
        self.assertLessEqual(scores_of(f)[7], before)

    def test_closer_police_never_lowers_the_score(self):
        f = toy_features()
        before = scores_of(f)[9]
        f.loc[9, "dist_police"] = 1.0
        self.assertGreaterEqual(scores_of(f)[9], before)

    def test_bad_feature_name_raises(self):
        with self.assertRaises(ValueError):
            score.compute_scores(toy_features(), {"bar": {"feature": "count", "weight": 1}}, np.ones(40))


class TestCentreFactor(unittest.TestCase):

    def test_rings(self):
        f = score.centre_factor(np.array([0, 3, 4, 5, 8, 40]), 4)
        self.assertTrue(np.allclose(f, [1.0, 1.0, 1.0, 0.8, 0.5, 0.1]))

    def test_fading_moves_towards_neutral(self):
        # a hexagon right next to a bus stop gains less from it when the stop counts less
        f = toy_features()
        f.loc[2, "dist_bus_stop"] = 1.0
        full = score.compute_scores(f, WEIGHTS, np.ones(len(f)))["raw"][2]
        faded = score.compute_scores(f, WEIGHTS, np.where(np.arange(len(f)) == 2, 0.25, 1.0))["raw"][2]
        self.assertLess(faded, full)


if __name__ == "__main__":
    unittest.main()
