# tests/test_01_grid.py


# === 1. IMPORTS ===

# general
import importlib
import tempfile
import unittest
from pathlib import Path

# third party
import geopandas as gpd
import pandas as pd
from shapely.geometry import Point, box

# internal
from src.utils import cell_to_latlng

grid = importlib.import_module("src.01_grid")


# === 2. HELPERS ===

METRIC_CRS = "EPSG:32632"  # UTM zone of Milan


def square_near_milan(
    side_m: float = 1000.0
    ) -> gpd.GeoDataFrame:
    """
    Builds a square "city" of the given side, centred near the Duomo
    Args:
        side_m (float): Side of the square in metres
    Returns:
        gpd.GeoDataFrame: One row, kind = "city", EPSG:4326
    """
    centre = gpd.GeoSeries([Point(9.19, 45.464)], crs="EPSG:4326").to_crs(METRIC_CRS).iloc[0]
    half = side_m / 2
    square = box(centre.x - half, centre.y - half, centre.x + half, centre.y + half)
    return gpd.GeoDataFrame({"kind": ["city"]}, geometry=[square], crs=METRIC_CRS).to_crs("EPSG:4326")


# === 3. TESTS ===

class TestGrid(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.buffer_m = 300
        cls.city = square_near_milan()
        cls.buffered = grid.buffer_boundary(cls.city, cls.buffer_m, METRIC_CRS)
        cls.all_cells = grid.fill_hexagons(cls.buffered.geometry.iloc[0], 10)
        cls.city_cells = grid.fill_hexagons(cls.city.geometry.iloc[0], 10)
        cls.table = grid.build_hexagon_table(cls.all_cells, cls.city_cells)

    def test_city_hexagons_are_in_the_grid(self):
        self.assertTrue(self.city_cells <= self.all_cells)

    def test_count_matches_area(self):
        # 1 km2 / ~14,900 m2 per hexagon at resolution 10 = ~67 hexagons
        self.assertTrue(55 <= len(self.city_cells) <= 80, len(self.city_cells))

    def test_city_centres_are_inside_the_city(self):
        square = self.city.geometry.iloc[0]
        for cell in self.city_cells:
            lat, lng = cell_to_latlng(cell)
            self.assertTrue(square.contains(Point(lng, lat)), cell)

    def test_buffer_centres_are_within_the_margin(self):
        outline = self.city.to_crs(METRIC_CRS).geometry.iloc[0]
        buffer_only = self.all_cells - self.city_cells
        self.assertGreater(len(buffer_only), 0)
        for cell in buffer_only:
            lat, lng = cell_to_latlng(cell)
            centre = gpd.GeoSeries([Point(lng, lat)], crs="EPSG:4326").to_crs(METRIC_CRS).iloc[0]
            self.assertFalse(outline.contains(centre), cell)
            self.assertLessEqual(outline.distance(centre), self.buffer_m + 1, cell)

    def test_table_columns_and_flags(self):
        self.assertEqual(list(self.table.columns), ["h3_id", "in_city", "lat", "lon"])
        self.assertEqual(self.table["h3_id"].tolist(), sorted(self.all_cells))
        self.assertEqual(int(self.table["in_city"].sum()), len(self.city_cells))

    def test_csv_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "01_hexagons.csv"
            self.table.to_csv(path, index=False)
            back = pd.read_csv(path)
        pd.testing.assert_frame_equal(back, self.table, check_dtype=False)

    def test_bad_inputs_raise(self):
        with self.assertRaises(ValueError):
            grid.fill_hexagons(self.city.geometry.iloc[0], 16)
        with self.assertRaises(ValueError):
            grid.buffer_boundary(self.city, -5, METRIC_CRS)


if __name__ == "__main__":
    unittest.main()
