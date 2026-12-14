"""Aşama 2: çok günlük plan (ECO-08), program kayıtları ve gün içi öneri (ECO-07)."""
import glob, os, sys, unittest
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
import bess, bess_econ, bess_intraday

EC = bess.RTE ** 0.5
CAP = bess.E_MWH * bess.USABLE


def real_days(n=8):
    out = []
    for f in sorted(glob.glob(os.path.join(bess.FC_DIR, "2026-*.json")))[-n - 2:-2]:
        d = os.path.basename(f)[:-5]
        w, p = bess.wind_mwh(d), bess_econ.opem_day(d)
        if w and p and len(w) == 24:
            out.append((d, w, [x - 300.0 for x in p]))
    return out


def value(c, d, p, wear=0.0):
    return sum((y - x) * z for x, y, z in zip(c, d, p)) - sum(d) * wear


class MultiDay(unittest.TestCase):
    def test_single_day_equals_daily_plan(self):
        for d, w, p in real_days(5):
            c, dd = bess.plan(w, p)
            cm, dm, soc = bess.plan_multi(w, p)
            self.assertAlmostEqual(value(c, dd, p), value(cm, dm, p), delta=2)

    def test_carry_and_limits(self):
        days = real_days(3)
        w = days[0][1] + days[1][1]
        p = days[0][2] + days[1][2]
        cm, dm, soc = bess.plan_multi(w, p, soc0=1.0, soc_min=0.45, end_min=0.45)
        for h in range(48):
            self.assertLessEqual(cm[h], min(bess.P_MW, w[h]) + 1e-6)
            self.assertLessEqual(w[h] - cm[h] + dm[h], bess.LIMIT_MW + 1e-6)
            self.assertGreaterEqual(soc[h], 0.45 - 1e-6)
            self.assertLessEqual(soc[h], CAP + 1e-6)
        self.assertGreaterEqual(soc[-1], 0.45 - 1e-6)
        for s in (0, 24):
            self.assertLessEqual(sum(cm[s:s + 24]) * EC, CAP + 1e-6, "günde bir çevrim")
        # 48 saatlik plan, iki ayrı günlük plandan kötü olamaz (aynı fiyatlarla)
        daily = sum(value(*bess.plan(w[s:s + 24], p[s:s + 24]), p[s:s + 24]) for s in (0, 24))
        cm0, dm0, _ = bess.plan_multi(w, p)
        self.assertGreaterEqual(value(cm0, dm0, p), daily - 2)

    def test_sim_horizon1_matches_daily(self):
        rate = 20.0
        days = [(d, w) for d, w, _ in real_days(6)]
        r = bess_econ.multi_day_sim(days, rate, horizon=1)
        base = sum(bess_econ.econ(w, [x - 15 * rate for x in bess_econ.opem_day(d)],
                                  [x - 15 * rate for x in bess_econ.opem_day(d)], 0.0)["extra"] for d, w in days)
        self.assertAlmostEqual(r["extra"], base, delta=3 * len(days))


class Programs(unittest.TestCase):
    def rec(self, x):
        return {"date": "2026-12-14", "price_src": "est", "forecast_issued": "x", "charge": [x], "discharge": [0], "grid": [x], "extra_mdl": 1}

    def test_first_kept_notified_frozen(self):
        tz = bess.TZ
        t1 = datetime(2026, 12, 13, 8, 0, tzinfo=tz)
        t2 = datetime(2026, 12, 13, 9, 20, tzinfo=tz)
        t3 = datetime(2026, 12, 13, 11, 0, tzinfo=tz)
        p1 = bess.programs(None, self.rec(1.0), t1)
        p2 = bess.programs(p1, self.rec(2.0), t2)
        p3 = bess.programs(p2, self.rec(3.0), t3)
        self.assertEqual(p3["first"]["grid"], [1.0], "ilk plan değişmez")
        self.assertEqual(p2["notified"]["grid"], [2.0], "bildirimden önce güncellenir")
        self.assertEqual(p3["notified"]["grid"], [2.0], "PZU kapısından (09:30) sonra donar")
        self.assertEqual(p3["final"]["grid"], [3.0], "fiziksel bildirime (15:00) kadar güncellenir")
        p4 = bess.programs(p3, self.rec(4.0), datetime(2026, 12, 13, 15, 10, tzinfo=tz))
        self.assertEqual(p4["final"]["grid"], [3.0], "15:00'ten sonra donar")
        self.assertEqual(p4["notify_deadline"], "2026-12-13T09:30")
        self.assertEqual(p4["final_deadline"], "2026-12-13T15:00")

    def test_late_first_plan(self):
        p = bess.programs(None, self.rec(5.0), datetime(2026, 12, 13, 12, 0, tzinfo=bess.TZ))
        self.assertTrue(p["notified"].get("late"))
        p2 = bess.programs(p, self.rec(6.0), datetime(2026, 12, 13, 13, 0, tzinfo=bess.TZ))
        self.assertEqual(p2["notified"]["grid"], [5.0])


class Intraday(unittest.TestCase):
    def test_gate_90_minutes(self):
        t0 = datetime(2026, 12, 13, 0, 0, tzinfo=bess.TZ)
        at = lambda h, m: bess_intraday.first_open(datetime(2026, 12, 13, h, m, tzinfo=bess.TZ), t0, 24)
        self.assertEqual(at(14, 10), 16)   # 15:40'tan sonra başlayan ilk saat 16:00
        self.assertEqual(at(14, 30), 17)   # 16:00'ın kapısı tam 14:30'da kapanır
        self.assertEqual(at(23, 0), 24)

    def test_asymmetric_penalty_absorbs_surplus(self):
        rec, w = self.plan_rec()
        high = [min(x * 1.3, 3.0) for x in w]
        rv = bess_intraday.revise(rec, high, 6, 20.0, penalty_eur=(250.0, 40.0))
        # Öneri, gelir − asimetrik ceza ölçüsünde "hiçbir şey değiştirme"den kötü olamaz. Toplam sapma tek başına
        # ölçü değil: gün sonu doluluğuna uymak için birkaç kWh fazla sapma daha yüksek gelirle karşılanabilir
        # (14.12.2026 verisi: +0,001 MWh sapma, +431 lei gelir). Sapma yine de belirgin artmamalı.
        nt = rec.get("final") or rec.get("notified") or rec
        t, n = nt["grid"], len(nt["grid"])

        def score(g):
            up = sum(max(g[h] - t[h], 0.0) for h in range(6, n))
            dn = sum(max(t[h] - g[h], 0.0) for h in range(6, n))
            return sum(g[h] * rec["price"][h] for h in range(6, n)) - 20.0 * (250.0 * up + 40.0 * dn)

        ec = bess.RTE ** 0.5
        s, keep = nt.get("soc0", 0.0) or 0.0, []
        for h in range(n):
            c = min(nt["charge"][h], high[h]); s += c * ec
            d = min(nt["discharge"][h], s * ec); s -= d / ec
            keep.append(high[h] - c + d)
        self.assertGreaterEqual(score(rv["grid"]), score(keep) - 5)
        self.assertLessEqual(rv["deviation_revised_mwh"], rv["deviation_keep_mwh"] + 0.01)
        self.assertEqual(rv["penalty_eur"], [250.0, 40.0])

    def plan_rec(self):
        d, w, p = real_days(3)[-1]
        rec = bess.day_plan(d, w, [x + 300 for x in p], "opem", 300.0)
        return rec, w

    def test_same_wind_no_deviation(self):
        rec, w = self.plan_rec()
        rv = bess_intraday.revise(rec, w, 6, 20.0, penalty_eur=100.0)
        self.assertLess(rv["deviation_keep_mwh"], 0.02)  # plan dizileri 3 basamağa yuvarlı
        self.assertLess(rv["deviation_revised_mwh"], 0.02)

    def test_lower_wind_revision_reduces_deviation(self):
        rec, w = self.plan_rec()
        low = [x * 0.7 for x in w]
        pen = 100.0 * 20.0
        rv = bess_intraday.revise(rec, low, 6, 20.0, penalty_eur=100.0)
        # öneri, "hiçbir şey değiştirme"den kötü olamaz (gelir − ceza)
        self.assertGreaterEqual(rv["revenue_revised_mdl"] - pen * rv["deviation_revised_mwh"],
                                rv["revenue_keep_mdl"] - pen * rv["deviation_keep_mwh"] - 5)
        n = len(low)
        s = sum(rv["charge"][h] * EC - rv["discharge"][h] / EC for h in range(6))
        for h in range(6, n):
            c, d = rv["charge"][h], rv["discharge"][h]
            self.assertLessEqual(c, min(bess.P_MW, low[h]) + 1e-3, "şarj yalnızca türbinden")
            self.assertLessEqual(low[h] - c + d, bess.LIMIT_MW + 1e-3)
            s += c * EC - d / EC
            self.assertGreaterEqual(s, -1e-3)
            self.assertLessEqual(s, CAP + 1e-3)
        self.assertAlmostEqual(s, 0.0, delta=1e-2, msg="gün sonu boş")


if __name__ == "__main__":
    unittest.main()
