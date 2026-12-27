"""Telegram raporundaki ROPEX referansı (ropex_today)."""
import json, os, sys, tempfile, unittest
from unittest import mock
from datetime import datetime
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import margin, telegram_report as tr

FIX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "open_meteo.json")
NOW = datetime(2026, 10, 28, 12, 0, tzinfo=ZoneInfo("Europe/Chisinau"))


def write(d, days):
    with open(os.path.join(d, "ropex.json"), "w") as f:
        json.dump({"days": days}, f)


class RopexTodayTest(unittest.TestCase):
    def setUp(self):
        with open(FIX, encoding="utf-8") as f:
            self.h = json.load(f)["hourly"]

    def test_flat_price_gives_price_minus_spread_times_rate(self):
        with tempfile.TemporaryDirectory() as d:
            write(d, {"2026-10-28": [100.0] * 24})
            r = tr.ropex_today(self.h, NOW, d)
        self.assertIsNotNone(r)
        # ortalama lei/kWh = (100 EUR × kur − 180 lei) / 1000
        self.assertAlmostEqual(r["ropex_avg"], (100 * margin.eur_mdl() - margin.SPREAD_LEI) / 1000, places=6)
        self.assertGreater(r["ropex_lei"], 0)

    def test_missing_day_or_short_day_is_skipped(self):
        with tempfile.TemporaryDirectory() as d:
            write(d, {})
            self.assertIsNone(tr.ropex_today(self.h, NOW, d))
            write(d, {"2026-10-28": [100.0] * 23})
            self.assertIsNone(tr.ropex_today(self.h, NOW, d))

    def test_extras_survives_missing_file(self):
        # ropex.json yoksa ya da bozuksa rapor o satır olmadan gider
        with mock.patch.object(tr, "ensemble_quantiles", lambda now: None):  # ağa çıkma
            self.assertIsInstance(tr.extras(self.h, NOW), dict)


if __name__ == "__main__":
    unittest.main()
