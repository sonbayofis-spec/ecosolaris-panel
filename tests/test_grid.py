import json, os, sys, tempfile, unittest
from datetime import datetime
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import grid_log

# 10.12.2026 ~23:18 Moldova saatinde load5.php'nin gerçek yanıtı
SAMPLE = "0,28.1,17,201.5,0,81.4,0,0,0,0,265.3,709.6,381.4,343.3,17,0.9,0.2,20,0.8,328.2,69.9,258.3,49.98"


class GridTests(unittest.TestCase):
    def test_parse_gercek_yanit(self):
        d = grid_log.parse(SAMPLE)
        self.assertEqual(d["eolian"], 20.0)
        self.assertEqual(d["solar"], 0.2)
        self.assertEqual(d["consum"], 709.6)
        self.assertEqual(d["freq"], 49.98)
        self.assertEqual(len(d["raw"]), 23)

    def test_reddeder(self):
        self.assertIsNone(grid_log.parse(""))
        self.assertIsNone(grid_log.parse("1,2,3"))
        self.assertIsNone(grid_log.parse(SAMPLE.replace("49.98", "12")))          # frekans mantıksız
        self.assertIsNone(grid_log.parse(SAMPLE.replace(",20,0.8,", ",90,0.8,")))  # üretim toplamı tutmuyor
        self.assertIsNone(grid_log.parse(SAMPLE.replace("328.2", "100")))          # sold tutmuyor
        self.assertIsNone(grid_log.parse(SAMPLE.replace("0.9", "abc")))

    def test_append_ayni_dakika_iki_kez_yazmaz(self):
        d = grid_log.parse(SAMPLE)
        now = datetime(2026, 12, 10, 23, 18, tzinfo=ZoneInfo("Europe/Chisinau"))
        with tempfile.TemporaryDirectory() as tmp:
            p = grid_log.append(d, now, tmp)
            grid_log.append(d, now, tmp)
            day = json.load(open(p, encoding="utf-8"))
            self.assertEqual(len(day), 1)
            self.assertEqual(day[0]["t"], "2026-12-10T23:18")
            grid_log.append(d, now.replace(hour=0, minute=10, day=11), tmp)
            self.assertEqual(len(os.listdir(tmp)), 2)


if __name__ == "__main__":
    unittest.main()
