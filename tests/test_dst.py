"""Yaz saati (DST) günleri: Mart geçişi 23, Ekim dönüşü 25 saat. Ağ gerekmez."""
import json, os, sys, tempfile, unittest
from datetime import datetime
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import bess
import data_alerts
import mdtime
import telegram_report as tr

TZ = mdtime.TZ


class Mdtime(unittest.TestCase):
    def test_hours(self):
        self.assertEqual(mdtime.hours_in_day("2026-12-10"), 24)
        self.assertEqual(mdtime.hours_in_day("2027-03-28"), 23)
        self.assertEqual(mdtime.hours_in_day("2027-10-31"), 25)
        self.assertEqual(mdtime.hours_in_day("2026-10-25"), 25)
        self.assertEqual(mdtime.local_hours("2027-03-28")[:5], [0, 1, 2, 4, 5])
        self.assertEqual(mdtime.local_hours("2027-10-31")[:6], [0, 1, 2, 3, 3, 4])

    def test_relabel_fixed_offset(self):
        # Open-Meteo 27–29 Mart'ı UTC+2 sabit farkla, her gün 24 saat verir; gerçek saatle 28 Mart 23, 29 Mart 24 saat olur.
        t = [f"2027-03-{d:02d}T{h:02d}:00" for d in (27, 28, 29) for h in range(24)]
        r = mdtime.relabel(t, 7200)
        self.assertEqual(len(mdtime.day_index(r, "2027-03-28")), 23)
        self.assertNotIn("2027-03-28T03:00", r)
        self.assertEqual(len(mdtime.day_index(r, "2027-03-29")), 24)
        self.assertEqual(r[-1], "2027-03-30T00:00")  # sabit UTC+2 etiketi yaz saatinde bir saat ileri kayar
        self.assertEqual(r[:3], t[:3])  # kış saatinde değişmez

    def test_fit_day(self):
        p = list(range(24))
        self.assertEqual(mdtime.fit_day(p, "2027-03-28"), [0, 1, 2] + list(range(4, 24)))
        self.assertEqual(len(mdtime.fit_day(p, "2027-10-31")), 25)


class Consumers(unittest.TestCase):
    def test_opem_today_23h(self):
        day = "2027-03-28"
        t = mdtime.relabel([f"2027-03-{d:02d}T{h:02d}:00" for d in (28, 29) for h in range(24)], 7200)
        n = len(t)
        h = {"time": t}
        for name, _ in tr.LEVELS:
            h[f"wind_speed_{name}_{tr.MODELS['e']}"] = [8.0] * n
        h[f"temperature_2m_{tr.MODELS['e']}"] = [5.0] * n
        with tempfile.TemporaryDirectory() as d:
            json.dump({"days": {day: [2000.0] * 23}}, open(os.path.join(d, "prices.json"), "w"))
            with mock.patch("os.path.dirname", return_value=d), mock.patch.object(tr, "spread_mdl", return_value=300.0):
                r = tr.opem_today(h, datetime(2027, 3, 28, 12, tzinfo=TZ))
        self.assertIsNotNone(r)
        self.assertAlmostEqual(r["opem_avg"], 1.7, places=6)  # (2000 − 300) / 1000 lei/kWh

    def test_bess_estimated_price_25h(self):
        with tempfile.TemporaryDirectory() as d:
            for k in range(1, 8):
                json.dump([100.0 + h for h in range(24)], open(os.path.join(d, f"2027-10-{31 - k:02d}.json"), "w"))
            with mock.patch.object(bess, "PRICE_DIR", d):
                p, src = bess.price_for("2027-10-31")
        self.assertEqual(src, "est")
        self.assertEqual(len(p), 25)
        self.assertEqual(p[3], p[4])  # 03:00 iki kez

    def test_bess_plan_hours(self):
        r = bess.day_plan("2027-03-28", [1.0] * 23, [2000.0] * 23, "opem", 300.0)
        self.assertEqual(len(r["grid"]), 23)
        self.assertEqual(r["hours"][:4], [0, 1, 2, 4])

    def test_alert_has_day(self):
        self.assertTrue(data_alerts.has_day({"days": {"2027-03-28": [1] * 23}}, "2027-03-28"))
        self.assertFalse(data_alerts.has_day({"days": {"2027-03-28": [1] * 24}}, "2027-03-28"))


if __name__ == "__main__":
    unittest.main()
