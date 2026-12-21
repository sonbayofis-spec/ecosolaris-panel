"""BESS ekonomik değerlendirme (ECO-04/05/06) ve kabul kriterleri: enerji dengesi, SOC, sayaç sınırı, şarj kaynağı,
yıpranmanın karara girmesi, gelirin bağımsız hesapla tutması."""
import glob, json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
import bess, bess_econ

CAP = bess.E_MWH * bess.USABLE
EC = bess.RTE ** 0.5


def real_days(n=12):
    out = []
    for f in sorted(glob.glob(os.path.join(bess.FC_DIR, "2026-*.json")))[-n - 2:-2]:
        d = os.path.basename(f)[:-5]
        w, p = bess.wind_mwh(d), bess_econ.opem_day(d)
        if w and p:
            out.append((d, w, [x - 300.0 for x in p]))
    return out


class Invariants(unittest.TestCase):
    def check(self, wind, c, d):
        s = 0.0
        for h in range(len(wind)):
            self.assertLessEqual(c[h], min(bess.P_MW, wind[h]) + 1e-6, "şarj yalnızca türbinden")
            self.assertLessEqual(d[h], bess.P_MW + 1e-6)
            self.assertLessEqual(wind[h] - c[h] + d[h], bess.LIMIT_MW + 1e-6, "3,96 MW sayaç sınırı")
            self.assertGreaterEqual(wind[h] - c[h] + d[h], -1e-6, "şebekeden çekiş yok")
            s += c[h] * EC - d[h] / EC
            self.assertGreaterEqual(s, -1e-6, "SOC ≥ 0")
            self.assertLessEqual(s, CAP + 1e-6, "SOC ≤ kullanılabilir kapasite")
        self.assertAlmostEqual(s, 0.0, places=5, msg="gün sonu boş")
        self.assertAlmostEqual(sum(d), sum(c) * bess.RTE, places=4, msg="enerji dengesi: deşarj = şarj × verim")

    def test_all_scenarios_respect_limits(self):
        days = real_days()
        self.assertGreater(len(days), 5)
        for d, w, p in days:
            for wear in bess_econ.WEAR_EUR:
                r = bess_econ.econ(w, p, p, wear * 20.0)
                self.check(w, r["_c"], r["_d"])

    def test_revenue_independent(self):
        # Gelir: bağımsız toplam (rüzgâr − şarj + deşarj) × fiyat; kayıp ikinci kez düşülmez
        for d, w, p in real_days(5):
            r = bess_econ.econ(w, p, p, 0.0)
            grid = sum((a - b + c) * x for a, b, c, x in zip(w, r["_c"], r["_d"], p))
            self.assertAlmostEqual(r["with"], grid, delta=1)
            self.assertAlmostEqual(r["extra"], sum((c - b) * x for b, c, x in zip(r["_c"], r["_d"], p)), delta=1)
            self.assertEqual(r["net"], r["extra"] - r["wear"] - r["aux"])
            self.assertAlmostEqual(r["loss"], r["charged"] - r["discharged"], delta=0.002)  # üç değer de 3 haneye yuvarlı


class Wear(unittest.TestCase):
    def test_wear_never_increases_cycling_and_net_nonnegative(self):
        for d, w, p in real_days():
            prev = None
            for wear in bess_econ.WEAR_EUR:
                r = bess_econ.econ(w, p, p, wear * 20.0)
                self.assertGreaterEqual(r["net"], -1, f"{d}: kârsız çevrim yapılmamalı (yıpranma {wear})")
                if prev is not None:
                    self.assertLessEqual(r["discharged"], prev + 1e-3, "yıpranma arttıkça çevrim azalır/aynı kalır")
                prev = r["discharged"]

    def test_wear_blocks_marginal_cycle(self):
        w = [2.0] * 12 + [0.0] * 12
        p = [1000.0] * 12 + [1300.0] * 12      # 1300·0,88 − 1000 = 144 MDL/MWh kazanç (şarj MWh başına)
        self.assertGreater(bess_econ.econ(w, p, p, 0.0)["discharged"], 1)
        self.assertEqual(bess_econ.econ(w, p, p, 200.0)["discharged"], 0)  # 200 MDL/MWh yıpranma: çevrim kârsız

    def test_fixed_price_no_cycle(self):
        w = [1.0] * 24
        r = bess_econ.econ(w, [2500.0] * 24, [2500.0] * 24, 0.0)
        self.assertEqual(r["discharged"], 0)
        self.assertEqual(r["net"], 0)

    def test_wear_formula(self):
        v = bess_econ.wear_eur_per_mwh(1_000_000, 6000)
        self.assertAlmostEqual(v, 1_000_000 / (6000 * 5.016 * 0.9 * 0.85), places=6)


class Scenarios(unittest.TestCase):
    def test_estimate_uses_only_past(self):
        # tahmin, günün kendi fiyatını kullanmamalı
        d = real_days(3)[-1][0]
        seen = []
        bess_econ.estimate(d, lambda x: seen.append(x) or [1.0] * 24)
        self.assertTrue(seen and all(x < d for x in seen))

    def test_perfect_foresight_is_upper_bound(self):
        for d, w, _ in real_days(8):
            sc = bess_econ.day_scenarios(d, w, 20.0, wears=(0.0,))
            if "opem" in sc and "opem_ea" in sc:
                self.assertGreaterEqual(sc["opem"]["0"]["extra"], sc["opem_ea"]["0"]["extra"] - 1)
            if "ropex" in sc and "ropex_ea" in sc:
                self.assertGreaterEqual(sc["ropex"]["0"]["extra"], sc["ropex_ea"]["0"]["extra"] - 1)

    def test_day_plan_has_econ(self):
        d, w, p = real_days(3)[-1]
        rec = bess.day_plan(d, w, [x + 300 for x in p], "opem", 300.0)
        self.assertEqual(set(rec["econ"]), {str(int(x)) for x in bess_econ.WEAR_EUR})
        self.assertEqual(rec["econ"]["0"]["extra"], rec["extra_mdl"])
        self.assertAlmostEqual(rec["loss_mwh"], rec["charged_mwh"] - rec["sold_mwh"], places=1)


if __name__ == "__main__":
    unittest.main()
