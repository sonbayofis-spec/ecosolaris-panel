"""Uzun dönem yıllık üretim (annual.py) ve ortak raporu (report.py). Ağ gerekmez."""
import json, math, os, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import annual
import telegram_report as tr


def synth(years, v100=7.0, v10=5.0, temp=10.0):
    """Sabit rüzgârlı sahte ERA5 verisi (tam yıllar, saatlik)."""
    t = []
    for y in years:
        n = 8784 if y % 4 == 0 else 8760
        for i in range(n):
            d, h = divmod(i, 24)
            m = 1 + min(11, d * 12 // (366 if n == 8784 else 365))
            t.append(f"{y}-{m:02d}-01T{h:02d}:00")
    n = len(t)
    return {"time": t, "wind_speed_10m_era5": [v10] * n, "wind_speed_100m_era5": [v100] * n, "temperature_2m_era5": [temp] * n}


class Annual(unittest.TestCase):
    def setUp(self):
        self.old = (annual.FIRST, annual.LAST)
        annual.FIRST, annual.LAST = 2001, 2003

    def tearDown(self):
        annual.FIRST, annual.LAST = self.old

    def test_same_calc_as_panel(self):
        h = synth([2001, 2002, 2003])
        _, mwh = annual.hourly_mwh(h, tr.SITE)
        _, kw = tr.compute(h, "era5")
        self.assertAlmostEqual(mwh[0], kw[0] * tr.NET * annual.PROFILE_CORR / 1000, places=9)
        self.assertEqual(tr.SITE, 1.14)  # senaryo hesabı katsayıyı geri koymalı

    def test_build_constant_wind(self):
        h = synth([2001, 2002, 2003])
        annual.validate(h)
        r = annual.build(h)
        self.assertEqual(len(r["years"]), 3)
        self.assertAlmostEqual(r["p50"], sum(y["mwh"] for y in r["years"]) / 3, places=0)
        self.assertLessEqual(r["p90_1y"], r["p90_10y"])
        self.assertLessEqual(r["p90_10y"], r["p50"])
        self.assertAlmostEqual(sum(m["p50"] for m in r["months"]), r["p50"], delta=1)
        self.assertLess(r["scenarios"]["1.05"], r["p50"])
        self.assertGreater(r["scenarios"]["1.25"], r["p50"])
        self.assertTrue(0 < r["cf_p50"] < 1)

    def test_validate_rejects_bad(self):
        h = synth([2001, 2002, 2003])
        h["wind_speed_100m_era5"][5] = 80
        with self.assertRaises(ValueError):
            annual.validate(h)
        with self.assertRaises(ValueError):
            annual.validate({k: v[:1000] for k, v in synth([2001, 2002, 2003]).items()})


class Report(unittest.TestCase):
    def test_workbook_all_languages(self):
        import report
        A = {"p50": 4100, "sd": 290, "cov": 0.07, "p90_1y": 3725, "p90_10y": 3983, "p10_1y": 4480, "cf_p50": 0.234,
             "min": {"year": 2018, "mwh": 3601}, "max": {"year": 2023, "mwh": 4622}, "last10_mean": 4200,
             "scenarios": {"1.05": 3300, "1.25": 5100}, "source": "ERA5", "updated": "2026-12-10 23:00",
             "method": {"site": 1.14, "net": 0.92, "profile_corr": 0.9775},
             "months": [{"m": i + 1, "p50": 340, "p90": 250, "min": 200, "max": 500} for i in range(12)],
             "years": [{"year": 2001 + i, "mwh": 4000 + i, "cf": 0.23, "hub_ms": 6.0} for i in range(25)]}
        days = [{"date": "2026-11-01", "mwh": 10.0, "opem": 3.0, "on": 30000.0, "rn": 35000.0},
                {"date": "2026-11-02", "mwh": 5.0, "opem": None, "on": None, "rn": None}]
        with tempfile.TemporaryDirectory() as d:
            for lang in report.L:
                p = os.path.join(d, f"{lang}.xlsx")
                report.build(lang, A, days, 20.0).save(p)
                self.assertGreater(os.path.getsize(p), 5000)
        for lang in report.L:  # her dilde aynı anahtarlar
            self.assertEqual(set(report.L[lang]), set(report.L["tr"]))
            self.assertEqual(len(report.L[lang]["v"]), len(report.L["tr"]["v"]))


if __name__ == "__main__":
    unittest.main()


class AllRisks(unittest.TestCase):
    def test_p90_all_matches_saved_and_excel(self):
        import json, annual
        A = json.load(open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "annual.json"), encoding="utf-8"))
        one, ten, site = annual.p90_all(A["p50"], A["sd"], A["scenarios"])
        self.assertEqual(one, A["p90_1y_all"])
        self.assertEqual(ten, A["p90_10y_all"])
        self.assertLess(one, A["p90_1y_av"])      # daha çok risk → daha düşük P90
        self.assertLess(one, ten)
