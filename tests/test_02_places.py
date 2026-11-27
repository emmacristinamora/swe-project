# tests/test_02_places.py


# === 1. IMPORTS ===

# general
import importlib
import unittest

# third party
import geopandas as gpd
import numpy as np
import pandas as pd
from shapely.geometry import Point, box

places_mod = importlib.import_module("src.02_places")


# === 2. HELPERS ===

METRIC_CRS = "EPSG:32632"


def place_rows(
    rows: list
    ) -> gpd.GeoDataFrame:
    """
    Builds a places table from (ingredient, type, name, dx_m, dy_m, is_area) rows placed around the Duomo
    Args:
        rows (list): One tuple per place; offsets in metres from the base point
    Returns:
        gpd.GeoDataFrame: Standard places table, EPSG:4326
    """
    base = gpd.GeoSeries([Point(9.19, 45.464)], crs="EPSG:4326").to_crs(METRIC_CRS).iloc[0]
    geoms, records = [], []
    for ingredient, ptype, name, dx, dy, is_area in rows:
        x, y = base.x + dx, base.y + dy
        geoms.append(box(x - 20, y - 20, x + 20, y + 20) if is_area else Point(x, y))
        records.append({"ingredient": ingredient, "type": ptype, "osm_key": "amenity", "name": name,
                        "lit": np.nan, "opening_hours": np.nan, "element": "node", "osm_id": len(records),
                        "is_area": is_area, "h3_id": "x"})
    return gpd.GeoDataFrame(records, geometry=gpd.GeoSeries(geoms, crs=METRIC_CRS).to_crs("EPSG:4326").values, crs="EPSG:4326")


# === 3. TESTS ===

class TestPlaceType(unittest.TestCase):

    def test_first_key_in_config_order_wins(self):
        raw = pd.DataFrame({"railway": ["station", np.nan, "tram_stop"], "station": ["subway", "subway", np.nan]})
        tags = {"railway": ["station", "tram_stop"], "station": ["subway"]}
        types, keys = places_mod.assign_place_type(raw, tags)
        self.assertEqual(types.tolist(), ["station", "subway", "tram_stop"])
        self.assertEqual(keys.tolist(), ["railway", "station", "railway"])

    def test_true_matches_any_value(self):
        raw = pd.DataFrame({"office": ["company", np.nan], "amenity": [np.nan, "school"]})
        types, _ = places_mod.assign_place_type(raw, {"office": True, "amenity": ["school"]})
        self.assertEqual(types.tolist(), ["company", "school"])


class TestCleanPlaces(unittest.TestCase):

    def raw_features(self) -> gpd.GeoDataFrame:
        """
        Builds a raw osmnx-like result: a police station mapped as a building and a park mapped as an area
        Returns:
            gpd.GeoDataFrame: Index (element, id), one column per tag
        """
        base = gpd.GeoSeries([Point(9.19, 45.464)], crs="EPSG:4326").to_crs(METRIC_CRS).iloc[0]
        building = box(base.x, base.y, base.x + 30, base.y + 30)
        park = box(base.x + 100, base.y, base.x + 300, base.y + 200)
        index = pd.MultiIndex.from_tuples([("way", 1), ("way", 2)], names=["element", "id"])
        return gpd.GeoDataFrame({"amenity": ["police", np.nan], "leisure": [np.nan, "park"], "name": ["Questura", np.nan]},
                                geometry=gpd.GeoSeries([building, park], crs=METRIC_CRS).to_crs("EPSG:4326").values,
                                index=index, crs="EPSG:4326")

    def test_buildings_become_points_counted_as_places(self):
        cleaned = places_mod.clean_places(self.raw_features(), "help_nearby", {"amenity": ["police"]}, METRIC_CRS, 10, keep_areas=False)
        self.assertEqual(len(cleaned), 1)
        self.assertEqual(cleaned.geometry.iloc[0].geom_type, "Point")
        self.assertFalse(bool(cleaned["is_area"].iloc[0]))

    def test_areas_stay_areas(self):
        cleaned = places_mod.clean_places(self.raw_features(), "dark_and_isolated", {"leisure": ["park"]}, METRIC_CRS, 10, keep_areas=True)
        self.assertEqual(len(cleaned), 1)
        self.assertEqual(cleaned.geometry.iloc[0].geom_type, "Polygon")
        self.assertTrue(bool(cleaned["is_area"].iloc[0]))


class TestDeduplicate(unittest.TestCase):

    def test_merges_only_same_name_and_type_nearby(self):
        places = place_rows([
            ("night_activity", "bar", "Bar Magenta", 0, 0, False),
            ("night_activity", "bar", "bar magenta ", 10, 0, False),    # same bar, mapped twice: merged
            ("night_activity", "bar", "Bar Magenta", 60, 0, False),     # same name, 60 m away: kept
            ("night_activity", "restaurant", "Bar Magenta", 5, 5, False),  # other type: kept
            ("night_activity", "kiosk", np.nan, 200, 0, False),         # unnamed: never merged
            ("night_activity", "kiosk", np.nan, 205, 0, False),
            ("dark_and_isolated", "park", "Parco", 0, 0, True),         # areas: never merged
            ("dark_and_isolated", "park", "Parco", 5, 0, True)
        ])
        result, removed = places_mod.deduplicate_places(places, METRIC_CRS, 20.0)
        self.assertEqual(removed, 1)
        self.assertEqual(len(result), len(places) - 1)
        self.assertEqual(int(result["name"].isna().sum()), 2)

    def test_nothing_to_merge(self):
        places = place_rows([("help_nearby", "pharmacy", "A", 0, 0, False)])
        result, removed = places_mod.deduplicate_places(places, METRIC_CRS, 20.0)
        self.assertEqual(removed, 0)
        self.assertEqual(len(result), 1)


if __name__ == "__main__":
    unittest.main()
