"""48 saatlik günlük plan (13.12.2026): ertesi günle birlikte çözüm, devreden doluluk, donmuş program, gün içi öneri."""
import json, os, shutil, sys, tempfile, unittest
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
import bess, bess_intraday

EC = bess.RTE ** 0.5
CAP = bess.E_MWH * bess.USABLE
WIND = [1.6] * 24
# Bugün akşam ucuz, yarın sabah pahalı: enerjiyi ertesi güne taşımak kârlı.
TODAY = [3000.0] * 24
TOM = [3000.0] * 6 + [9000.0] * 4 + [3000.0] * 14


class Plan48(unittest.TestCase):
    def test_carry_to_next_day(self):
        r24 = bess.day_plan("2026-12-10", WIND, TODAY, "opem", 300.0, horizon_days=1)
        r48 = bess.day_plan("2026-12-10", WIND, TODAY, "opem", 300.0, ahead=(WIND, TOM, "est"))
        self.assertEqual(r24["horizon_h"], 24)
        self.assertEqual(r48["horizon_h"], 48)
        self.assertEqual(r48["ahead_price_src"], "est")
        self.assertAlmostEqual(r24["soc_end"], 0.0, places=2)
        self.assertGreater(r48["soc_end"], 1.0)                  # yarının sabahına enerji bırakır
        self.assertLessEqual(r48["soc_end"], CAP + 1e-6)
        # nakit akışı bugün eksi, ama devreden enerji yarının satış fiyatıyla değerlenir
        self.assertLess(r48["extra_cash_mdl"], 0)
        self.assertGreater(r48["extra_mdl"], 0)
        self.assertAlmostEqual(r48["carry_out_mdl"], r48["soc_end"] * EC * (9000 - 300), delta=r48["soc_end"] * 30 + 2)
        # ertesi gün devreden enerjiyle başlar, satar ve gün sonunda boş biter
        nxt = bess.day_plan("2026-12-11", WIND, TOM, "est", 300.0, soc0=r48["soc_end"])
        self.assertAlmostEqual(nxt["soc0"], r48["soc_end"], places=3)
        self.assertGreater(sum(nxt["discharge"][6:10]), r48["soc_end"] * EC - 0.05)
        self.assertAlmostEqual(nxt["soc_end"], 0.0, places=2)
        # iki gün toplamı (nakit) 24 saatlik planların toplamından az olamaz
        a = r24["extra_mdl"] + bess.day_plan("2026-12-11", WIND, TOM, "est", 300.0, horizon_days=1)["extra_mdl"]
        self.assertGreaterEqual(r48["extra_cash_mdl"] + nxt["extra_cash_mdl"], a - 5)

    def test_rules_hold(self):
        r = bess.day_plan("2026-12-10", WIND, TODAY, "opem", 300.0, soc0=1.0, ahead=(WIND, TOM, "opem"))
        s = r["soc0"]
        for h in range(24):
            c, d = r["charge"][h], r["discharge"][h]
            self.assertLessEqual(c, min(bess.P_MW, WIND[h]) + 1e-3)
            self.assertLessEqual(WIND[h] - c + d, bess.LIMIT_MW + 1e-3)
            self.assertFalse(c > 1e-4 and d > 1e-4)
            s += c * EC - d / EC
            self.assertGreaterEqual(s, -1e-3); self.assertLessEqual(s, CAP + 1e-3)
        self.assertLessEqual(sum(r["charge"]) * EC, CAP + 1e-3)   # günde bir çevrim
        self.assertAlmostEqual(r["loss_mwh"], round(sum(r["charge"]) * (1 - EC) + sum(r["discharge"]) * (1 / EC - 1), 2))

    def test_end_fixed(self):
        r = bess.day_plan("2026-12-10", WIND, TODAY, "opem", 300.0, ahead=(WIND, TOM, "opem"), end_fixed=0.0)
        self.assertEqual(r["horizon_h"], 24)
        self.assertAlmostEqual(r["soc_end"], 0.0, places=2)
        r = bess.day_plan("2026-12-10", WIND, TODAY, "opem", 300.0, end_fixed=2.0, carry_price=8000.0)
        self.assertAlmostEqual(r["soc_end"], 2.0, places=2)
        self.assertEqual(r["carry_out_mdl"], round(2.0 * EC * 8000.0))

    def test_dst_day_falls_back(self):
        r = bess.day_plan("2027-03-28", [1.0] * 23, [2000.0] * 23, "opem", 300.0, ahead=([1.0] * 24, [2000.0] * 24, "est"))
        self.assertEqual(r["horizon_h"], 23)

    def test_end_soc_and_program_soc0(self):
        rec = bess.day_plan("2026-12-10", WIND, TODAY, "opem", 300.0, ahead=(WIND, TOM, "est"))
        snap = bess.snapshot(rec, datetime(2026, 12, 9, 9, 0, tzinfo=bess.TZ))
        self.assertEqual(snap["soc0"], rec["soc0"])
        self.assertAlmostEqual(bess.end_soc(snap), rec["soc_end"], places=2)
        self.assertEqual(bess.end_soc(None), 0.0)


class Files(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)
        self.cwd = os.getcwd(); os.chdir(self.d); self.addCleanup(os.chdir, self.cwd)
        os.makedirs(bess.FC_DIR); os.makedirs(bess.OUT_DIR)

    def test_wind_ahead_from_after(self):
        rec = {"net": 0.92, "kw": {"e": [1000.0] * 24}, "times": [f"{h:02d}:00" for h in range(24)],
               "after": {"date": "2026-12-12", "e": [500.0] * 24}}
        json.dump(rec, open(os.path.join(bess.FC_DIR, "2026-12-11.json"), "w"))
        self.assertEqual(bess.wind_ahead("2026-12-12"), [0.46] * 24)
        self.assertEqual(bess.wind_ahead("2026-12-11"), [0.92] * 24)   # kendi kaydı varsa o
        self.assertIsNone(bess.wind_ahead("2026-12-13"))

    def test_start_soc_from_final_program(self):
        rec = bess.day_plan("2026-12-10", WIND, TODAY, "opem", 300.0, ahead=(WIND, TOM, "est"))
        early = bess.day_plan("2026-12-10", WIND, TODAY, "opem", 300.0, horizon_days=1)
        t = datetime(2026, 12, 9, 9, 0, tzinfo=bess.TZ)
        out = {**early, "final": bess.snapshot(rec, t)}   # son plan boş bitiyor, ama bildirilen (final) program dolu bitiyor
        json.dump(out, open(os.path.join(bess.OUT_DIR, "2026-12-10.json"), "w"))
        self.assertAlmostEqual(bess.start_soc("2026-12-11"), rec["soc_end"], places=2)
        self.assertEqual(bess.start_soc("2026-12-20"), 0.0)


class Intraday(unittest.TestCase):
    def test_revise_keeps_program_end_soc(self):
        r48 = bess.day_plan("2026-12-10", WIND, TODAY, "opem", 300.0, ahead=(WIND, TOM, "est"))
        rec = {**r48, "final": bess.snapshot(r48, datetime(2026, 12, 9, 14, 0, tzinfo=bess.TZ))}
        rv = bess_intraday.revise(rec, [x * 0.9 for x in WIND], 8, 20.0, penalty_eur=(250.0, 40.0))
        self.assertIsNotNone(rv)
        s = rec["soc0"] + sum(c * EC - d / EC for c, d in zip(rv["charge"], rv["discharge"]))
        self.assertAlmostEqual(s, r48["soc_end"], delta=0.02)

    def test_revise_with_carry_in(self):
        rec = bess.day_plan("2026-12-11", WIND, TOM, "opem", 300.0, soc0=2.0)
        rv = bess_intraday.revise(rec, WIND, 3, 20.0, penalty_eur=100.0)
        self.assertLess(rv["deviation_keep_mwh"], 0.02)
        self.assertLess(rv["deviation_revised_mwh"], 0.02)


if __name__ == "__main__":
    unittest.main()
