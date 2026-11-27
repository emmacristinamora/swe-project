# tests/test_04_hex_features.py


# === 1. IMPORTS ===

# general
import importlib
import unittest

# third party
import geopandas as gpd
import numpy as np
import pandas as pd
from shapely.geometry import Point, box

# internal
from src.utils import cell_to_latlng, grid_disk, latlng_to_cell

features = importlib.import_module("src.04_hex_features")


# === 2. HELPERS ===

METRIC_CRS = "EPSG:32632"
CENTRE = latlng_to_cell(45.464, 9.19, 10)
HEX_IDS = sorted(grid_disk(CENTRE, 1))  # a centre hexagon and its 6 neighbours


def hexagon_table() -> pd.DataFrame:
    """
    Builds the 7-hexagon table (h3_id, in_city, lat, lon)
    Returns:
        pd.DataFrame: One row per hexagon
    """
    centres = [cell_to_latlng(c) for c in HEX_IDS]
    return pd.DataFrame({"h3_id": HEX_IDS, "in_city": True,
                         "lat": [lat for lat, _ in centres], "lon": [lng for _, lng in centres]})


def point_place(
    cell: str,
    ingredient: str = "night_activity",
    ptype: str = "bar"
    ) -> dict:
    """
    Builds one point place at the centre of a hexagon
    Args:
        cell (str): Hexagon id
        ingredient (str): Ingredient name
        ptype (str): Place type
    Returns:
        dict: One row of the places table
    """
    lat, lng = cell_to_latlng(cell)
    return {"ingredient": ingredient, "type": ptype, "osm_key": "amenity", "is_area": False, "h3_id": cell, "geometry": Point(lng, lat)}


# === 3. TESTS ===

class TestNeighbours(unittest.TestCase):

    def test_matrix_shape_and_degrees(self):
        adjacency = features.hex_adjacency_matrix(HEX_IDS, 1)
        degrees = np.asarray(adjacency.sum(axis=1)).ravel()
        centre_row = HEX_IDS.index(CENTRE)
        # the centre sees all 7; an outer hexagon sees itself, the centre and its 2 outer neighbours
        self.assertEqual(degrees[centre_row], 7)
        self.assertEqual(sorted(np.delete(degrees, centre_row).tolist()), [4] * 6)
        self.assertEqual((adjacency != adjacency.T).nnz, 0)

    def test_ring_counts(self):
        adjacency = features.hex_adjacency_matrix(HEX_IDS, 1)
        outer = [c for c in HEX_IDS if c != CENTRE][0]
        places = gpd.GeoDataFrame([point_place(CENTRE), point_place(outer)], crs="EPSG:4326")
        counts = features.count_places(HEX_IDS, places)
        rings = features.ring_counts(counts, adjacency)
        self.assertEqual(int(counts["n_bar"].sum()), 2)
        self.assertEqual(int(rings.loc[CENTRE, "ring_bar"]), 2)
        self.assertEqual(int(rings.loc[outer, "ring_bar"]), 2)
        # every hexagon sees the centre place; the outer place is seen by 4 of the 7
        self.assertEqual(sorted(rings["ring_bar"].tolist()), [1, 1, 1, 2, 2, 2, 2])

    def test_offices_grouped_and_rare_types_skipped(self):
        office = point_place(CENTRE, "empties_at_night", "estate_agent"); office["osm_key"] = "office"
        police = point_place(CENTRE, "help_nearby", "police")
        places = gpd.GeoDataFrame([office, police], crs="EPSG:4326")
        counts = features.count_places(HEX_IDS, places, skip_types=["police"])
        self.assertEqual(list(counts.columns), ["n_office"])


class TestFeatureTypes(unittest.TestCase):

    def test_hotels_split_by_stars(self):
        rows = []
        for stars in ["1", "2", "3", "4", "5S", np.nan]:
            r = point_place(CENTRE, "night_activity", "hotel"); r["osm_key"] = "tourism"; r["stars"] = stars; rows.append(r)
        types = features.feature_types(gpd.GeoDataFrame(rows, crs="EPSG:4326"))
        self.assertEqual(types.tolist(), ["hotel_low", "hotel_low", "hotel_mid", "hotel_high", "hotel_high", "hotel_unrated"])


class TestDistancesAndAreas(unittest.TestCase):

    def test_distance_to_nearest_place(self):
        places = gpd.GeoDataFrame([point_place(CENTRE, "help_nearby", "pharmacy")], crs="EPSG:4326")
        dist = features.nearest_distances(hexagon_table(), places, ["pharmacy", "police"], METRIC_CRS)
        self.assertLess(dist.loc[CENTRE, "dist_pharmacy"], 1.0)
        # neighbouring centres are ~131 m apart at resolution 10 (edge ~76 m in Milan)
        outer = dist.drop(CENTRE)["dist_pharmacy"]
        self.assertTrue(((outer > 115) & (outer < 145)).all(), outer.tolist())
        self.assertTrue(dist["dist_police"].isna().all())

    def test_park_share(self):
        lat, lng = cell_to_latlng(CENTRE)
        centre_m = gpd.GeoSeries([Point(lng, lat)], crs="EPSG:4326").to_crs(METRIC_CRS).iloc[0]
        big = box(centre_m.x - 1000, centre_m.y - 1000, centre_m.x + 1000, centre_m.y + 1000)
        areas = gpd.GeoDataFrame([{"ingredient": "dark_and_isolated", "type": "park", "osm_key": "leisure", "is_area": True, "h3_id": CENTRE},
                                  {"ingredient": "dark_and_isolated", "type": "park", "osm_key": "leisure", "is_area": True, "h3_id": CENTRE}],
                                 geometry=gpd.GeoSeries([big, big], crs=METRIC_CRS).to_crs("EPSG:4326").values, crs="EPSG:4326")
        share = features.area_shares(HEX_IDS, areas, METRIC_CRS)
        # two overlapping parks cover each hexagon once, not twice
        self.assertEqual(list(share.columns), ["share_park"])
        self.assertTrue(np.allclose(share["share_park"].to_numpy(), 1.0))
        no_areas = gpd.GeoDataFrame([point_place(CENTRE)], crs="EPSG:4326")
        self.assertEqual(features.area_shares(HEX_IDS, no_areas, METRIC_CRS).shape[1], 0)

    def test_street_totals(self):
        street_hex = pd.DataFrame({"h3_id": [CENTRE, CENTRE, HEX_IDS[0]], "metres": [10.0, 5.0, 2.5], "unlit": [False, True, False]})
        totals = features.street_totals(HEX_IDS, street_hex)
        self.assertAlmostEqual(totals.loc[CENTRE, "street_m"], 15.0)
        self.assertAlmostEqual(totals.loc[CENTRE, "unlit_m"], 5.0)
        self.assertEqual(len(totals), 7)


if __name__ == "__main__":
    unittest.main()
