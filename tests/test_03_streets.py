# tests/test_03_streets.py


# === 1. IMPORTS ===

# general
import importlib
import unittest

# third party
import geopandas as gpd
import numpy as np
from shapely.geometry import LineString, Point

streets = importlib.import_module("src.03_streets")


# === 2. HELPERS ===

METRIC_CRS = "EPSG:32632"


def straight_segment(
    length_m: float,
    unlit: bool = False
    ) -> gpd.GeoDataFrame:
    """
    Builds a one-row segments table: a straight east-west street of the given length near the Duomo
    Args:
        length_m (float): Length of the street in metres
        unlit (bool): Value of the unlit flag
    Returns:
        gpd.GeoDataFrame: Columns u, v, key, name, unlit, geometry (EPSG:4326)
    """
    base = gpd.GeoSeries([Point(9.19, 45.464)], crs="EPSG:4326").to_crs(METRIC_CRS).iloc[0]
    line = LineString([(base.x, base.y), (base.x + length_m, base.y)])
    geometry = gpd.GeoSeries([line], crs=METRIC_CRS).to_crs("EPSG:4326")
    return gpd.GeoDataFrame({"u": [1], "v": [2], "key": [0], "name": ["Via Test"], "unlit": [unlit]},
                            geometry=geometry.values, crs="EPSG:4326")


# === 3. TESTS ===

class TestSplit(unittest.TestCase):

    def test_metres_add_up_to_the_length(self):
        segments = straight_segment(300)
        split = streets.split_segments_by_hexagon(segments, METRIC_CRS, 10, 10.0)
        true_length = segments.geometry.to_crs(METRIC_CRS).length.iloc[0]
        self.assertAlmostEqual(split["metres"].sum(), true_length, delta=0.05)

    def test_long_street_crosses_several_hexagons(self):
        split = streets.split_segments_by_hexagon(straight_segment(300), METRIC_CRS, 10, 10.0)
        # hexagons are ~120 m across, so 300 m must cross at least 3
        self.assertGreaterEqual(split["h3_id"].nunique(), 3)
        self.assertEqual(len(split), split["h3_id"].nunique())

    def test_unlit_flag_is_carried(self):
        split = streets.split_segments_by_hexagon(straight_segment(50, unlit=True), METRIC_CRS, 10, 10.0)
        self.assertTrue(split["unlit"].all())

    def test_very_short_segment_gets_one_step(self):
        split = streets.split_segments_by_hexagon(straight_segment(3), METRIC_CRS, 10, 10.0)
        self.assertEqual(len(split), 1)
        self.assertAlmostEqual(split["metres"].iloc[0], 3.0, delta=0.05)

    def test_bad_step_raises(self):
        with self.assertRaises(ValueError):
            streets.split_segments_by_hexagon(straight_segment(50), METRIC_CRS, 10, 0)


class TestUnlit(unittest.TestCase):

    def test_only_explicit_no_counts(self):
        self.assertTrue(streets.is_unlit("no"))
        self.assertTrue(streets.is_unlit(["yes", "no"]))
        self.assertFalse(streets.is_unlit("yes"))
        self.assertFalse(streets.is_unlit(np.nan))
        self.assertFalse(streets.is_unlit(["yes", "24/7"]))


if __name__ == "__main__":
    unittest.main()
