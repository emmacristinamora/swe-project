# tests/test_06_app.py


# === 1. IMPORTS ===

# general
import importlib
import json
import socket
import tempfile
import unittest
from pathlib import Path
from unittest import mock

# third party
import geopandas as gpd
import pandas as pd
from shapely.geometry import LineString, box

# internal
from app.server import create_app, inside_bounds, port_is_free
from main_app import has_cache
from src.utils import missing_app_files

prepare = importlib.import_module("src.06_prepare_app")


# === 2. HELPERS ===

def write_tiny_city(
    root: Path
    ) -> dict:
    """
    Writes the files step 06 would produce for a 5-intersection toy city, and returns a config pointing at them
    Args:
        root (Path): Empty temporary folder
    Returns:
        dict: Config with paths.app and paths.osmnx_cache inside root, city "Testville, Nowhere"
    Logic:
        A short dark street A-B-D and a longer lit detour A-C-E-D, ~150 m apart, near the Duomo
    """
    city_dir = root / "app" / "testville"
    city_dir.mkdir(parents=True)
    pos = {1: (45.4642, 9.1900), 2: (45.4642, 9.1920), 3: (45.4652, 9.1900), 4: (45.4642, 9.1940), 5: (45.4652, 9.1940)}
    edges = []
    for u, v, danger in [(1, 2, 0.9), (2, 4, 0.9), (1, 3, 0.1), (3, 5, 0.1), (5, 4, 0.1)]:
        line = LineString([(pos[u][1], pos[u][0]), (pos[v][1], pos[v][0])])
        length = gpd.GeoSeries([line], crs="EPSG:4326").to_crs("EPSG:32632").length.iloc[0]
        edges.append({"u": u, "v": v, "key": 0, "length": length, "name": f"Via {u}{v}", "danger": danger, "geometry": line})
    gpd.GeoDataFrame(edges, crs="EPSG:4326").to_parquet(city_dir / "edges.parquet")
    pd.DataFrame({"node": list(pos), "lat": [p[0] for p in pos.values()], "lon": [p[1] for p in pos.values()]}).to_parquet(city_dir / "nodes.parquet")
    (city_dir / "meta.json").write_text(json.dumps({"city_name": "Testville, Nowhere", "centre": {"lat": 45.4642, "lon": 9.19},
                                                    "bounds": [[9.18, 45.46], [9.20, 45.47]], "hexagons": 1, "walk_speed_m_per_min": 83.3}))
    gpd.GeoDataFrame({"score": [50], "up": ["bars nearby"], "down": ["no park"]}, geometry=[box(9.189, 45.463, 9.195, 45.466)], crs="EPSG:4326").to_file(city_dir / "hexagons.geojson", driver="GeoJSON")
    gpd.GeoDataFrame({"kind": ["city"]}, geometry=[box(9.18, 45.46, 9.20, 45.47)], crs="EPSG:4326").to_file(city_dir / "city.geojson", driver="GeoJSON")
    return {"paths": {"app": str(root / "app"), "osmnx_cache": str(root / "cache")}, "project": {"city_name": "Testville, Nowhere"}}


# === 3. TESTS ===

class TestServer(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.client = create_app(write_tiny_city(Path(cls.tmp.name))).test_client()
        cls.a, cls.b = "45.4642,9.19", "45.4642,9.194"

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_page_and_files(self):
        self.assertEqual(self.client.get("/").status_code, 200)
        self.assertIn(b"Night safety", self.client.get("/").data)
        self.assertEqual(self.client.get("/static/app.js").status_code, 200)
        self.assertEqual(self.client.get("/data/meta.json").status_code, 200)
        self.assertEqual(self.client.get("/data/hexagons.geojson").status_code, 200)

    def test_files_that_must_not_be_served(self):
        for url in ["/data/edges.parquet", "/data/../meta.json", "/data/%2e%2e/config.yaml", "/static/../server.py", "/static/missing.js"]:
            self.assertEqual(self.client.get(url).status_code, 404, url)

    def test_unknown_page_is_404_not_500(self):
        self.assertEqual(self.client.get("/does-not-exist").status_code, 404)

    def test_wrong_method_is_405_not_500(self):
        self.assertEqual(self.client.post(f"/api/route?from={self.a}&to={self.b}").status_code, 405)

    def test_good_route(self):
        r = self.client.get(f"/api/route?from={self.a}&to={self.b}&lambda=3")
        self.assertEqual(r.status_code, 200)
        d = r.get_json()
        self.assertGreaterEqual(d["safest"]["metres"], d["shortest"]["metres"])
        self.assertGreater(d["safest"]["avg_score"], d["shortest"]["avg_score"])
        self.assertEqual(d["safest"]["coords"][-1], d["shortest"]["coords"][-1])

    def test_lambda_defaults_and_zero(self):
        self.assertEqual(self.client.get(f"/api/route?from={self.a}&to={self.b}").status_code, 200)
        d = self.client.get(f"/api/route?from={self.a}&to={self.b}&lambda=0").get_json()
        self.assertTrue(d["same_route"])

    def test_bad_requests_get_a_message(self):
        bad = [
            "", f"from={self.a}", "from=abc&to=45.46,9.19", "from=45.46&to=45.46,9.19", "from=1,2,3&to=45.46,9.19",
            f"from={self.a}&to={self.a}", f"from={self.a}&to=40,9", "from=95,9&to=45.46,9.19", "from=nan,nan&to=45.46,9.19",
            "from=inf,9&to=45.46,9.19", f"from={self.a}&to={self.b}&lambda=nan", f"from={self.a}&to={self.b}&lambda=inf",
            f"from={self.a}&to={self.b}&lambda=-1", f"from={self.a}&to={self.b}&lambda=11", f"from={self.a}&to={self.b}&lambda=abc"
        ]
        for query in bad:
            r = self.client.get(f"/api/route?{query}")
            self.assertEqual(r.status_code, 400, query)
            self.assertIn("error", r.get_json(), query)

    def test_geocode(self):
        self.assertEqual(self.client.get("/api/geocode?q=").status_code, 400)
        self.assertEqual(self.client.get("/api/geocode?q=%20%20").status_code, 400)
        with mock.patch("app.server.ox.geocode", return_value=(45.465, 9.19)):
            d = self.client.get("/api/geocode?q=Piazza Gae Aulenti").get_json()
            self.assertEqual((d["lat"], d["lon"]), (45.465, 9.19))
        with mock.patch("app.server.ox.geocode", side_effect=Exception("not found")):
            self.assertEqual(self.client.get("/api/geocode?q=zzz").status_code, 400)

    def test_geocode_outside_the_city_is_refused(self):
        # Nominatim answered "Via Roma, Milan, Italy" with a Via Roma 30 km away, in another town
        with mock.patch("app.server.ox.geocode", return_value=(45.6019, 8.9101)):
            r = self.client.get("/api/geocode?q=Via Roma")
            self.assertEqual(r.status_code, 400)
            self.assertIn("outside", r.get_json()["error"])

    def test_inside_bounds_keeps_the_buffer(self):
        bounds = [[9.18, 45.46], [9.20, 45.47]]
        self.assertTrue(inside_bounds(45.465, 9.19, bounds))
        self.assertTrue(inside_bounds(45.475, 9.205, bounds))    # in the ~1 km margin, where streets are still mapped
        self.assertFalse(inside_bounds(45.50, 9.19, bounds))
        self.assertFalse(inside_bounds(45.465, 9.25, bounds))


class TestRunner(unittest.TestCase):

    def test_busy_port_is_detected(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            s.listen()
            port = s.getsockname()[1]
            self.assertFalse(port_is_free(port))

    def test_address_searches_do_not_count_as_map_downloads(self):
        # a fresh clone printed "downloads cached, about 3 min" after one address search in the app
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            self.assertFalse(has_cache(cache / "missing"))
            (cache / "a.json").write_text('[{"place_id": 1, "licence": "Data OpenStreetMap"}]')
            (cache / "b.json").write_text("[]")
            self.assertFalse(has_cache(cache))
            (cache / "c.json").write_text('{"version": 0.6, "generator": "Overpass API 0.7.62", "elements": []}')
            self.assertTrue(has_cache(cache))


class TestPrepare(unittest.TestCase):

    def test_danger_is_weighted_by_metres(self):
        street_hex = pd.DataFrame({"u": [1, 1], "v": [2, 2], "key": [0, 0], "h3_id": ["a", "b"], "metres": [80.0, 20.0]})
        scores = pd.DataFrame({"h3_id": ["a", "b"], "score": [0.0, 100.0]})
        self.assertAlmostEqual(prepare.edge_danger(street_hex, scores)["danger"].iloc[0], 0.8)

    def test_missing_map_files_are_listed(self):
        # another city's files must not count: only the configured city's folder is checked, file by file
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "meta.json").write_text("{}")
            self.assertEqual(missing_app_files(Path(tmp)), ["hexagons.geojson", "city.geojson", "edges.parquet", "nodes.parquet"])
            self.assertEqual(len(missing_app_files(Path(tmp) / "turin")), 5)

    def test_street_names_do_not_depend_on_order(self):
        # osmnx can return a joined street's names in any order; the result must be the same every run
        self.assertEqual(prepare.street_names(["Via B", "Via A"]), prepare.street_names(["Via A", "Via B"]))
        self.assertEqual(prepare.street_names(["Via B", "Via A", "Via B"]), ["Via A", "Via B"])
        self.assertEqual(prepare.street_names("Via A"), ["Via A"])
        self.assertEqual(prepare.street_names(float("nan")), [])

    def test_reasons_read_the_right_way(self):
        weights = {"police": {"feature": "dist", "weight": 1}, "nightclub": {"feature": "ring", "weight": -2}}
        scores = pd.DataFrame({"p_police": [0.1], "p_nightclub": [0.2], "centre_factor": [1.0]})
        r = prepare.hex_reasons(scores, weights)[0]
        # far from the police pulls the score down; few nightclubs push it up
        self.assertEqual(r["down"], ["far from the police"])
        self.assertEqual(r["up"], ["no nightclubs nearby"])


if __name__ == "__main__":
    unittest.main()
