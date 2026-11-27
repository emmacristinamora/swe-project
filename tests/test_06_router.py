# tests/test_06_router.py


# === 1. IMPORTS ===

# general
import unittest

# third party
import networkx as nx
import numpy as np

# internal
from src.router import WalkNetwork, add_segment, plan_routes, to_local_xy


# === 2. HELPERS ===

ORIGIN = (45.4642, 9.1900)


def ladder_network() -> WalkNetwork:
    """
    Builds a small network: a short dark street (A-B-D) and a longer lit detour (A-C-E-D)
    Returns:
        WalkNetwork: ready for plan_routes
    """
    pos = {"A": (45.4642, 9.1900), "B": (45.4642, 9.1920), "D": (45.4642, 9.1940),
           "C": (45.4652, 9.1900), "E": (45.4652, 9.1940)}
    xy = to_local_xy(np.array([p[0] for p in pos.values()]), np.array([p[1] for p in pos.values()]), ORIGIN)
    coord = {k: (p[1], p[0]) for k, p in pos.items()}
    g = nx.Graph()
    for u, v, danger in [("A", "B", 0.9), ("B", "D", 0.9), ("A", "C", 0.1), ("C", "E", 0.1), ("E", "D", 0.1)]:
        length = float(np.hypot(*(xy[list(pos).index(u)] - xy[list(pos).index(v)])))
        add_segment(g, u, v, {"length": length, "danger": danger, "name": f"{u}{v}", "coords": [coord[u], coord[v]], "start": u})
    lonlat = np.array([coord[k] for k in pos])
    return WalkNetwork(g, np.array(list(pos)), xy, lonlat, ORIGIN)


# === 3. TESTS ===

class TestRouter(unittest.TestCase):

    def setUp(self):
        self.net = ladder_network()
        self.a, self.d = (45.4642, 9.1900), (45.4642, 9.1940)

    def test_lambda_zero_is_the_shortest_path(self):
        r = plan_routes(self.net, self.a, self.d, 0)
        expected = nx.shortest_path_length(self.net.graph, "A", "D", weight="length")
        self.assertAlmostEqual(r["shortest"]["metres"], round(expected))
        self.assertTrue(r["same_route"])

    def test_safest_is_longer_but_safer(self):
        r = plan_routes(self.net, self.a, self.d, 3)
        self.assertFalse(r["same_route"])
        self.assertGreaterEqual(r["safest"]["metres"], r["shortest"]["metres"])
        self.assertGreater(r["safest"]["avg_score"], r["shortest"]["avg_score"])
        self.assertGreaterEqual(r["extra_minutes"], 0)
        # the route's shape runs from A to D
        self.assertEqual(tuple(r["safest"]["coords"][0]), (9.19, 45.4642))
        self.assertEqual(tuple(r["safest"]["coords"][-1]), (9.194, 45.4642))

    def test_shapes_stored_backwards_are_drawn_the_right_way(self):
        # osmnx can store a street's shape from v to u; the route must still be drawn from A to D without jumps
        for u, v, d in self.net.graph.edges(data=True):
            for seg in d["options"]:
                seg["coords"] = seg["coords"][::-1]
                seg["start"] = v if seg["start"] == u else u
        r = plan_routes(self.net, self.a, self.d, 3)
        coords = r["safest"]["coords"]
        self.assertEqual(tuple(coords[0]), (9.19, 45.4642))
        self.assertEqual(tuple(coords[-1]), (9.194, 45.4642))
        steps = [abs(coords[i + 1][0] - coords[i][0]) + abs(coords[i + 1][1] - coords[i][1]) for i in range(len(coords) - 1)]
        self.assertLess(max(steps), 0.005)

    def test_parallel_segments_pick_the_cheapest_for_lambda(self):
        # two segments join A and B: a short risky one (kept by lambda 0) and a slightly longer safe one,
        # bent through a middle point (kept by lambda > 0); in Milan this happens 23 times at lambda 3
        g = nx.Graph()
        a, b, mid = (9.1900, 45.4642), (9.1920, 45.4642), (9.1910, 45.4645)
        add_segment(g, "A", "B", {"length": 48.0, "danger": 0.62, "name": "risky", "coords": [a, b], "start": "A"})
        add_segment(g, "A", "B", {"length": 50.5, "danger": 0.14, "name": "safe", "coords": [a, mid, b], "start": "A"})
        lonlat = np.array([a, b])
        xy = to_local_xy(lonlat[:, 1], lonlat[:, 0], ORIGIN)
        net = WalkNetwork(g, np.array(["A", "B"]), xy, lonlat, ORIGIN)
        r = plan_routes(net, (a[1], a[0]), (b[1], b[0]), 3)
        self.assertEqual(r["shortest"]["metres"], 48)
        self.assertEqual(r["safest"]["metres"], 50)
        self.assertEqual(len(r["safest"]["coords"]), 3)
        self.assertEqual(r["safest"]["avg_score"], 86)
        self.assertFalse(r["same_route"])
        # with lambda 0 both searches take the short segment
        self.assertTrue(plan_routes(net, (a[1], a[0]), (b[1], b[0]), 0)["same_route"])

    def test_bad_requests_raise_clear_errors(self):
        with self.assertRaises(ValueError):
            plan_routes(self.net, self.a, self.a, 3)
        with self.assertRaises(ValueError):
            plan_routes(self.net, (40.0, 9.0), self.d, 3)
        with self.assertRaises(ValueError):
            plan_routes(self.net, self.a, self.d, 99)
        with self.assertRaises(ValueError):
            plan_routes(self.net, (95.0, 9.0), self.d, 3)


if __name__ == "__main__":
    unittest.main()
