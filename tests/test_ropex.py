"""ROPEX (OPCOM PZU) okuma, doğrulama ve Moldova saatine eşleme."""
import json, os, sys, tempfile, unittest
from datetime import date, datetime
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ropex

# OPCOM'un 28.10.2026 teslim günü için gerçek saatlik (PT60) dışa aktarımı; günlük ortalama 311,4 EUR/MWh
REAL_28 = [242.92, 267.86, 257.53, 283.79, 283.28, 331.81, 336.66, 321.80, 298.22, 287.47, 294.76, 300.39,
           308.72, 291.77, 304.61, 355.45, 332.15, 338.73, 356.25, 353.35, 399.58, 351.56, 331.36, 243.09]
# 25.10.2026 (saat dilimi geçişi): 25 saat
REAL_25 = [257.89, 241.57, 242.87, 237.23, 226.79, 226.51, 245.47, 243.84, 201.70, 135.59, 133.85, 147.93, 153.15,
           157.44, 178.04, 217.39, 298.73, 339.31, 296.19, 283.72, 297.96, 274.51, 269.47, 264.08, 240.81]


def csv_text(vals, res="PT60M"):
    lines = ['"Interval","Average Price [Euro/MWh]","Resolution"']
    lines += [f'"{i}","{v:.2f}","{res}"' for i, v in enumerate(vals, 1)]
    return "\n".join(lines) + "\n"


class ParseTest(unittest.TestCase):
    def test_real_day(self):
        v = ropex.parse_csv(csv_text(REAL_28))
        self.assertEqual(v, REAL_28)
        self.assertAlmostEqual(sum(v) / 24, 311.4, 1)  # Economica: 28.10.2026 ≈ 311 EUR/MWh

    def test_25_hour_day(self):
        self.assertEqual(len(ropex.parse_csv(csv_text(REAL_25))), 25)

    def test_rejects(self):
        self.assertIsNone(ropex.parse_csv(""))
        self.assertIsNone(ropex.parse_csv(None))
        self.assertIsNone(ropex.parse_csv("<html>Pagina nu a fost gasita</html>"))
        self.assertIsNone(ropex.parse_csv(csv_text(REAL_28[:20])))  # eksik saat
        self.assertIsNone(ropex.parse_csv(csv_text(REAL_28, res="PT15M")))  # yanlış çözünürlük
        self.assertIsNone(ropex.parse_csv(csv_text(REAL_28[:23] + [5000.0])))  # sınır dışı
        self.assertIsNone(ropex.parse_csv(csv_text(REAL_28[:23] + [-900.0])))
        bad = csv_text(REAL_28).replace('"5","283.28"', '"6","283.28"')  # sıra bozuk
        self.assertIsNone(ropex.parse_csv(bad))
        self.assertIsNone(ropex.parse_csv(csv_text(REAL_28).replace("Average Price [Euro/MWh]", "Average Price [Lei/MWh]")))

    def test_bom_and_negative_price(self):
        v = REAL_28[:23] + [-12.5]
        self.assertEqual(ropex.parse_csv("﻿" + csv_text(v))[-1], -12.5)


class MappingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, d, vals):
        with open(os.path.join(self.dir, f"{d.isoformat()}.json"), "w") as f:
            json.dump(vals, f)

    def test_moldova_hour_uses_cet_interval_of_same_number(self):
        # Moldova saati CET+1: yerel saat h, aynı numaralı CET aralığıdır (h=0 → bir önceki günün son aralığı)
        self.put(date(2026, 11, 9), [100 + i for i in range(24)])      # aralık i → 100+i-1
        self.put(date(2026, 11, 10), [200 + i for i in range(24)])
        self.put(date(2026, 11, 11), [300 + i for i in range(24)])
        p = ropex.local_day(date(2026, 11, 10), self.dir)
        self.assertEqual(p[0], 123)       # 9 Kasım'ın 24. aralığı
        self.assertEqual(p[1], 200)       # 10 Kasım aralık 1
        self.assertEqual(p[5], 204)
        self.assertEqual(p[23], 222)      # aralık 23
        self.assertEqual(len(p), 24)

    def test_summer_offset_is_the_same(self):
        self.put(date(2026, 7, 14), [10 + i for i in range(24)])
        self.put(date(2026, 7, 15), [50 + i for i in range(24)])
        p = ropex.local_day(date(2026, 7, 15), self.dir)
        self.assertEqual((p[0], p[1], p[23]), (33, 50, 72))

    def test_missing_neighbour_gives_none(self):
        self.put(date(2026, 11, 10), [1.0] * 24)
        self.assertIsNone(ropex.local_day(date(2026, 11, 10), self.dir))  # 9 Kasım yok → saat 0 bilinmiyor

    def test_dst_days_mapped_to_real_hours(self):
        # Yaz saati günleri atlanmaz: Moldova gününün gerçek saatleri kadar değer, UTC üzerinden doğru aralığa eşlenir.
        for k, n in ((24, 24), (25, 25), (26, 24)):
            self.put(date(2026, 10, k), [100 * (k - 23) + i for i in range(n)])
        p = ropex.local_day(date(2026, 10, 25), self.dir)  # 25 saatlik gün
        self.assertEqual(p, [123] + [200 + i for i in range(24)])
        for k, n in ((27, 24), (28, 23), (29, 24)):
            self.put(date(2027, 3, k), [100 * (k - 26) + i for i in range(n)])
        p = ropex.local_day(date(2027, 3, 28), self.dir)  # 23 saatlik gün
        self.assertEqual(p, [123] + [200 + i for i in range(22)])

    def test_day_after_dst_uses_25_hour_neighbour(self):
        # 26 Ekim'in 00:00 saati, 25 Ekim CET gününün 25. değil 24. saatine (23:00–24:00 CET) denk gelir
        self.put(date(2026, 10, 25), [1000 + i for i in range(25)])
        self.put(date(2026, 10, 26), [2000 + i for i in range(24)])
        p = ropex.local_day(date(2026, 10, 26), self.dir)
        self.assertEqual(p[1], 2000)
        self.assertIn(p[0], [1000 + i for i in range(25)])


class MainTest(unittest.TestCase):
    def run_main(self, fetch, today, out_dir, out_file, now=None):
        with mock.patch.object(ropex, "fetch_day", side_effect=fetch):
            return ropex.main(ddir=out_dir, out=out_file, today=today, now=now or datetime(2026, 10, 24, 15, 0, tzinfo=ropex.MD))

    def test_today_present_ok_tomorrow_missing_ok(self):
        with tempfile.TemporaryDirectory() as tmp:
            ddir, out = os.path.join(tmp, "r"), os.path.join(tmp, "ropex.json")

            def fetch(d):
                if d > date(2026, 10, 24):
                    return None  # yarın henüz yayınlanmadı
                return [100.0 + d.day] * (25 if d == date(2026, 10, 25) else 24)

            rc = self.run_main(fetch, date(2026, 10, 24), ddir, out)
            self.assertEqual(rc, 0)
            with open(out) as fh:
                j = json.load(fh)
            self.assertEqual(j["unit"], "EUR/MWh")
            self.assertIn("2026-10-24", j["days"])
            self.assertNotIn("2026-10-25", j["days"])  # 25 saatlik gün atlanır
            self.assertEqual(len(j["days"]["2026-10-24"]), 24)
            self.assertEqual(j["days"]["2026-10-24"][0], 123.0)  # 23 Ekim CET'in son aralığı
            self.assertEqual(j["days"]["2026-10-24"][1], 124.0)

    def test_today_missing_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc = self.run_main(lambda d: None, date(2026, 10, 24), os.path.join(tmp, "r"), os.path.join(tmp, "ropex.json"))
            self.assertEqual(rc, 1)

    def test_updated_stamp_kept_when_nothing_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            ddir, out = os.path.join(tmp, "r"), os.path.join(tmp, "ropex.json")
            f = lambda d: [50.0] * (25 if d == date(2026, 10, 25) else 24)
            self.run_main(f, date(2026, 10, 24), ddir, out, now=datetime(2026, 10, 24, 15, 0, tzinfo=ropex.MD))
            with open(out) as fh:
                first = json.load(fh)["updated"]
            self.run_main(f, date(2026, 10, 24), ddir, out, now=datetime(2026, 10, 24, 18, 0, tzinfo=ropex.MD))
            with open(out) as fh:
                self.assertEqual(json.load(fh)["updated"], first)

    def test_old_days_stay_in_output(self):
        # Eski günler düşerse Arşiv'in geçmiş ay toplamları her gün küçülür (21.12.2026'da Kasım 25 güne inmişti)
        with tempfile.TemporaryDirectory() as tmp:
            ddir, out = os.path.join(tmp, "r"), os.path.join(tmp, "ropex.json")
            f = lambda d: [50.0] * (25 if d == date(2026, 10, 25) else 24)
            self.run_main(f, date(2027, 2, 15), ddir, out, now=datetime(2027, 2, 15, 15, 0, tzinfo=ropex.MD))
            with open(out) as fh:
                days = json.load(fh)["days"]
            self.assertEqual(sum(d.startswith("2026-11") for d in days), 30)

    def test_stored_days_not_refetched(self):
        with tempfile.TemporaryDirectory() as tmp:
            ddir, out = os.path.join(tmp, "r"), os.path.join(tmp, "ropex.json")
            f = lambda d: [50.0] * (25 if d == date(2026, 10, 25) else 24)
            self.run_main(f, date(2026, 10, 24), ddir, out)
            calls = []

            def f2(d):
                calls.append(d)
                return None

            self.run_main(f2, date(2026, 10, 24), ddir, out)
            self.assertTrue(all(d > date(2026, 10, 24) for d in calls))  # yalnızca yayınlanmamış günler yeniden denenir


if __name__ == "__main__":
    unittest.main()
