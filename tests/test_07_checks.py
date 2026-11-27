# tests/test_07_checks.py


# === 1. IMPORTS ===

# general
import importlib
import unittest

# third party
import numpy as np

checks = importlib.import_module("src.07_check_zone_rosse")


# === 2. TESTS ===

class TestStreetNames(unittest.TestCase):

    def test_shortened_names_match(self):
        self.assertTrue(checks.names_match("Via Galvani", "Via Luigi Galvani"))
        self.assertTrue(checks.names_match("Via de Amicis", "Via Edmondo De Amicis"))
        self.assertTrue(checks.names_match("Piazza Duca d'Aosta", "Piazza Duca D’Aosta"))
        self.assertTrue(checks.names_match("Via Pioppete", "Via Pioppette"))          # typo in the notice
        self.assertTrue(checks.names_match("Via Vittorio Veneto", "Viale Vittorio Veneto"))
        self.assertTrue(checks.names_match("Corso di Porta Ticinese (lato numeri pari)", "Corso di Porta Ticinese"))

    def test_different_streets_do_not_match(self):
        self.assertFalse(checks.names_match("Via Tonale", "Piazza Tonale"))
        self.assertFalse(checks.names_match("Via Mora", "Via Morazzone"))
        self.assertFalse(checks.names_match("Via Larga", "Via Lecco"))


class TestAuc(unittest.TestCase):

    def test_auc_direction(self):
        a, _ = checks.auc(np.array([90, 95, 99]), np.array([10, 20, 30, 40]))
        self.assertAlmostEqual(a, 1.0)
        a, _ = checks.auc(np.array([1, 2]), np.array([50, 60]))
        self.assertAlmostEqual(a, 0.0)


if __name__ == "__main__":
    unittest.main()
