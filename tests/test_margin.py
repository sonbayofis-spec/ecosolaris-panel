"""Trader payı: tek kaynak (margin.py). OPEM 180 lei/MWh, ROPEX 15 EUR/MWh (sözleşme)."""
import json, os, re, sys, tempfile, unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import margin


class MarginTest(unittest.TestCase):
    def test_values(self):
        self.assertEqual(margin.spread_mdl(), 180.0)
        self.assertEqual(margin.SPREAD_EUR, 15.0)

    def test_panel_and_config_match(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        html = open(os.path.join(root, "index.html"), encoding="utf-8").read()
        self.assertEqual(float(re.search(r"SPR_LEI=(\d+)", html).group(1)), margin.SPREAD_LEI)
        self.assertEqual(float(re.search(r"SPR_ROPEX=(\d+)", html).group(1)), margin.SPREAD_EUR)
        cfg = json.load(open(os.path.join(root, "ops_config.json"), encoding="utf-8"))["contract"]
        self.assertEqual(cfg["spread_2027_lei"]["value"], margin.SPREAD_LEI)
        self.assertEqual(cfg["spread_eur"]["value"], margin.SPREAD_EUR)
        # metinlerdeki "OPEM − N lei/MWh" aynı değeri yazmalı
        for f in ("index.html", "monthly.py", "telegram_report.py", "bess_telegram.py"):
            txt = open(os.path.join(root, f), encoding="utf-8").read()
            self.assertEqual(set(re.findall(r"OPEM − (\d+) lei/MWh", txt)), {f"{margin.SPREAD_LEI:g}"}, f)
            self.assertNotIn("OPEM − 15 EUR", txt)

    def test_reads_rate_from_bess_json(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "bess.json"), "w") as f:
                json.dump({"params": {"eur_mdl": 20.1}}, f)
            self.assertAlmostEqual(margin.eur_mdl(d), 20.1)

    def test_falls_back_when_missing_or_absurd(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertAlmostEqual(margin.eur_mdl(d), margin.EUR_MDL_FALLBACK)
            with open(os.path.join(d, "bess.json"), "w") as f:
                json.dump({"params": {"eur_mdl": 3.0}}, f)
            self.assertAlmostEqual(margin.eur_mdl(d), margin.EUR_MDL_FALLBACK)


if __name__ == "__main__":
    unittest.main()
