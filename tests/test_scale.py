import re
import unittest
from pathlib import Path

from sensrand.scale import STOPS, move, position, step, stop_at


class ScaleTest(unittest.TestCase):
    def test_positions(self):
        self.assertEqual((position(0.1), position(0.2), position(1), position(5), position(10)),
                         (0, 0, 0.5, 1, 1))
        for s in STOPS:
            self.assertEqual(stop_at(position(s)), s)
        self.assertEqual((stop_at(-3), stop_at(3)), (0.2, 5))
        self.assertTrue(position(0.6) < position(0.62) < position(0.65))

    def test_ends_cannot_cross(self):
        self.assertEqual(move(0.6, 1.6, "min", 3), (1.6, 1.6))
        self.assertEqual(move(0.6, 1.6, "max", 0.2), (0.6, 0.6))
        self.assertEqual(move(0.6, 1.6, "max", 2), (0.6, 2))

    def test_arrow_keys(self):
        self.assertEqual((step(1, 1), step(1, -1), step(0.62, 1), step(0.62, -1)), (1.1, 0.95, 0.65, 0.6))
        self.assertEqual((step(5, 1), step(0.2, -1), step(8, 1), step(0.1, -1)), (5, 0.2, 8, 0.1))

    def test_the_page_has_the_same_stops(self):
        page = (Path(__file__).parent.parent / "lobby/index.html").read_text(encoding="utf-8")
        self.assertEqual(tuple(map(float, re.search(r"STOPS=\[(.*?)\]", page)[1].split(","))), STOPS)
