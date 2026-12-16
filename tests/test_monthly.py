"""Aylık ortak özeti (monthly.py): Arşiv/rapor hesabıyla aynı toplam, sayaç ve duruş, gönderim zamanı."""
import json, os, shutil, sys, tempfile, unittest
from datetime import datetime
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import monthly as M

TZ = ZoneInfo("Europe/Chisinau")


def mk(root, day, kw, price=None, ropex=None):
    os.makedirs(os.path.join(root, "data", "forecast"), exist_ok=True)
    os.makedirs(os.path.join(root, "data", "prices"), exist_ok=True)
    json.dump({"delivery": day, "net": 0.92, "times": [f"{h:02d}:00" for h in range(24)], "kw": {"e": kw}},
              open(os.path.join(root, "data", "forecast", f"{day}.json"), "w"))
    if price:
        json.dump(price, open(os.path.join(root, "data", "prices", f"{day}.json"), "w"))


class Monthly(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        shutil.copy(os.path.join(ROOT, "annual.json"), self.d)
        json.dump({"params": {"eur_mdl": 20.0}}, open(os.path.join(self.d, "bess.json"), "w"))
        self.addCleanup(shutil.rmtree, self.d)
        self.addCleanup(setattr, M, "ROOT", M.ROOT)

    def run_month(self):
        return M.compute("2026-11", 2.5, root=self.d)

    def test_forecast_and_revenue(self):
        mk(self.d, "2026-11-01", [1000.0] * 24, price=[2000.0] * 24)
        mk(self.d, "2026-11-02", [500.0] * 24)
        ropex = {"days": {"2026-11-01": [100.0] * 24}}
        json.dump(ropex, open(os.path.join(self.d, "ropex.json"), "w"))
        S = self.run_month()
        self.assertEqual(S["days"], 2)
        self.assertAlmostEqual(S["mwh"], 24 * 0.92 * 1.5, places=3)
        self.assertEqual(S["opem_lei"], round(24 * 0.92 * (2000 - 15 * 20)))   # trader payı 15 EUR × 20 lei
        self.assertEqual(S["ropex_lei"], round(24 * 0.92 * (100 - 15) * 20))
        self.assertEqual(S["fixed_lei"], round(24 * 0.92 * 1.5 * 1000 * 2.5))
        self.assertEqual(S["metered_days"], 0)
        p50 = next(x for x in json.load(open(os.path.join(ROOT, "annual.json")))["months"] if x["m"] == 11)["p50"]
        self.assertAlmostEqual(S["p50"], round(p50 * 2 / 30, 1))
        self.assertEqual(S["best"]["date"], "2026-11-01")
        txt = M.message(S, "tr")
        self.assertIn("2/30", txt)

    def test_meter_replaces_forecast_and_downtime(self):
        mk(self.d, "2026-11-03", [1000.0] * 24)
        rows = "".join(f"2026-11-03 {h:02d}:00,{700 if h != 5 else 0}\n" for h in range(24))
        open(os.path.join(self.d, "actual.csv"), "w").write("saat,kwh\n" + rows)
        open(os.path.join(self.d, "downtime.csv"), "w").write("baslangic,bitis,neden\n2026-11-03 05:00,2026-11-03 06:00,Bakım\n")
        S = self.run_month()
        self.assertEqual(S["metered_days"], 1)
        self.assertAlmostEqual(S["mwh"], 23 * 0.7, places=3)
        self.assertEqual(S["downtime"]["events"], 1)
        self.assertEqual(S["downtime"]["hours"], 1)
        self.assertAlmostEqual(S["downtime"]["lost_mwh"], 0.92, places=2)
        for lang in M.T:
            self.assertIn("1", M.message(S, lang))

    def test_2027_assumption_and_year_change(self):
        """1.1.2027: Aralık 2026 özeti zamanında; 2027 ayları aynı formülle hesaplanır, mesajda varsayım notu olur."""
        self.assertEqual(M.prev_month(datetime(2027, 1, 1, 9, 5, tzinfo=TZ)), "2026-12")
        mk(self.d, "2027-01-01", [1000.0] * 24, price=[2000.0] * 24)
        json.dump({"days": {"2027-01-01": [100.0] * 24}}, open(os.path.join(self.d, "ropex.json"), "w"))
        S = M.compute("2027-01", 2.5, root=self.d)
        self.assertEqual(S["ropex_lei"], round(24 * 0.92 * (100 - 15) * 20))
        for lang in M.T:
            self.assertIn(M.T[lang]["note27"], M.message(S, lang))
        mk(self.d, "2026-12-31", [1000.0] * 24)
        S = M.compute("2026-12", 2.5, root=self.d)
        for lang in M.T:
            self.assertNotIn(M.T[lang]["note27"], M.message(S, lang))

    def test_xlsx_all_languages(self):
        mk(self.d, "2026-11-01", [800.0] * 24, price=[2000.0] * 24)
        S = self.run_month()
        for lang in M.T:
            p = M.xlsx(S, lang, os.path.join(self.d, f"o_{lang}.xlsx"))
            self.assertTrue(os.path.getsize(p) > 3000)

    def test_due(self):
        M.ROOT = self.d
        self.assertFalse(M.due(datetime(2026, 12, 1, 8, 0, tzinfo=TZ))[0])
        ok, m = M.due(datetime(2026, 12, 1, 9, 10, tzinfo=TZ))
        self.assertTrue(ok); self.assertEqual(m, "2026-11")
        self.assertTrue(M.due(datetime(2027, 1, 2, 3, 0, tzinfo=TZ))[0])
        self.assertEqual(M.due(datetime(2027, 1, 2, 3, 0, tzinfo=TZ))[1], "2026-12")
        self.assertFalse(M.due(datetime(2026, 12, 4, 12, 0, tzinfo=TZ))[0])
        os.makedirs(os.path.join(self.d, "data", "monthly"), exist_ok=True)
        json.dump({"sent": ["2026-11"]}, open(os.path.join(self.d, "data", "monthly", "sent.json"), "w"))
        self.assertFalse(M.due(datetime(2026, 12, 1, 10, 0, tzinfo=TZ))[0])

    def test_imbalance_estimate_with_dez(self):
        mk(self.d, "2026-11-01", [1000.0] * 24, price=[2000.0] * 24)   # tahmin 0,92 MWh/saat
        mk(self.d, "2026-11-02", [1000.0] * 24, price=[2000.0] * 24)   # DEZ yok
        os.makedirs(os.path.join(self.d, "data", "dez"))
        dz = [-8000.0] * 12 + [5000.0] * 11 + [None]
        json.dump({"2026-11-01": {"p": dz, "i": [1.0] * 24}}, open(os.path.join(self.d, "data", "dez", "2026-11.json"), "w"))
        S = self.run_month()
        im = S["imbalance"]
        self.assertEqual((im["days"], im["est_days"], im["hours"]), (1, 1, 23))
        e = M.err_mwh(0.92)
        self.assertTrue(0.201 <= e <= 0.204)
        da = 2000 - 15 * 20
        exp = 0.5 * e * (12 * abs(da + 8000) + 11 * abs(da - 5000))
        self.assertAlmostEqual(im["est_lei"], round(exp), delta=2)
        self.assertAlmostEqual(im["est_max_lei"], round(2 * exp), delta=2)
        self.assertAlmostEqual(im["est_mwh"], round(23 * e, 1), places=1)
        self.assertEqual(im["opem_lei_same_days"], round(24 * 0.92 * da))
        for lang in M.T:
            txt = M.message(S, lang)
            self.assertIn("⚖️", txt)
            M.xlsx(S, lang, os.path.join(self.d, f"i_{lang}.xlsx"))

    def test_imbalance_measured_and_missing(self):
        mk(self.d, "2026-11-03", [1000.0] * 24, price=[2000.0] * 24)
        S = self.run_month()
        self.assertEqual(S["imbalance"]["days"], 0)
        self.assertIn("DEZ", M.message(S, "tr"))
        rows = "".join(f"2026-11-03 {h:02d}:00,800\n" for h in range(24))
        open(os.path.join(self.d, "actual.csv"), "w").write("saat,kwh\n" + rows)
        json.dump({"days": {"2026-11-03": {"cost_mdl": 1234, "surplus_mwh": 0.0, "shortfall_mwh": 2.88, "dez_hours": 24}}},
                  open(os.path.join(self.d, "imbalance.json"), "w"))
        S = self.run_month()
        im = S["imbalance"]
        self.assertEqual((im["act_days"], im["act_lei"], im["est_days"]), (1, 1234, 0))
        self.assertIn("1.234", M.message(S, "tr"))

    def test_err_bins_monotone(self):
        xs = [M.err_mwh(f / 10) for f in range(0, 21)]
        self.assertTrue(all(b >= a - 1e-9 for a, b in zip(xs, xs[1:])))
        self.assertGreater(xs[0], 0)


if __name__ == "__main__":
    unittest.main()
