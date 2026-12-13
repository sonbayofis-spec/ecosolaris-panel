"""Moldelectrica dengesizlik fiyatları (dez.py)."""
import json, os, sys, tempfile, unittest
from datetime import date

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
import dez


class Parse(unittest.TestCase):
    def test_export_csv(self):
        txt = ("﻿Data/interval de timp;Preț de dezechilibru;Dezechilibru, MWh\n"
               "2026-12-12 00:00-01:00;-7925.00;10.90\n2026-12-12 15:00-16:00;8000,00;-2,73\n"
               "2026-12-13 23:00-24:00;0.00;0.00\nçöp;satır\n")
        r = dez.parse(txt)
        self.assertEqual(r[("2026-12-12", "00")], (-7925.0, 10.9))
        self.assertEqual(r[("2026-12-12", "15")], (8000.0, -2.73))
        self.assertNotIn(("2026-12-13", "23"), r, "0;0 = henüz hesaplanmamış saat")

    def test_store_and_read(self):
        with tempfile.TemporaryDirectory() as t:
            old = dez.DIR
            dez.DIR = t
            try:
                dez.store({("2026-12-12", "05"): (-7925.0, 4.1)})
                dez.store({("2026-12-12", "06"): (5344.14, -0.6)})
                p = dez.day_prices("2026-12-12")
                self.assertEqual((p[5], p[6], p[7]), (-7925.0, 5344.14, None))
                self.assertIsNone(dez.day_prices("2026-12-11"))
            finally:
                dez.DIR = old

    def test_repo_data_and_stats(self):
        p = dez.day_prices("2026-12-12")
        self.assertEqual(p[10], -7933.33)  # Moldelectrica sitesinde 13.12.2026'da okundu
        s = dez.stats(30, date(2026, 12, 14))
        self.assertGreater(s["hours"], 500)
        # sistem fazlayken fiyat eksi, açıkken artı
        self.assertLess(s["side"]["long"]["dez_mdl"], 0)
        self.assertGreater(s["side"]["short"]["dez_mdl"], 0)
        self.assertGreater(s["surplus_cost_eur"], s["short_cost_eur"])

    def test_penalties_fallback(self):
        with tempfile.TemporaryDirectory() as t:
            old = dez.SUMMARY
            dez.SUMMARY = os.path.join(t, "yok.json")
            try:
                self.assertEqual(dez.penalties()[2], "varsayilan")
            finally:
                dez.SUMMARY = old


if __name__ == "__main__":
    unittest.main()
