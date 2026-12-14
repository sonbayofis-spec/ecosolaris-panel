"""Veri kaynakları kataloğu (sources.py), BNM kur arşivi (fx.py), DEZ düzeltme kaydı ve DEZ gecikme uyarısı."""
import json, os, sys, tempfile, unittest
from datetime import date, datetime
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
import data_alerts, dez, fx, sources


class Fx(unittest.TestCase):
    def test_update_archive_and_lookup(self):
        with tempfile.TemporaryDirectory() as t:
            calls = []
            def get(d):
                calls.append(d)
                return None if d.weekday() == 6 else 20.0 + d.day / 100
            r, n = fx.update(date(2026, 12, 14), back=3, d=t, get=get)
            self.assertAlmostEqual(r, 20.14)
            self.assertEqual(n, 3)  # 13.12 pazar: kur yok
            self.assertEqual(fx.on(date(2026, 12, 13), d=t), (20.12, "2026-12-12"))
            calls.clear()
            fx.update(date(2026, 12, 14), back=3, d=t, get=get)
            self.assertEqual(calls, [date(2026, 12, 13), date(2026, 12, 14)], "arşivde olan geçmiş gün yeniden çekilmez")

    def test_bad_network(self):
        with tempfile.TemporaryDirectory() as t:
            def get(d):
                raise OSError("403")
            self.assertEqual(fx.update(date(2026, 12, 14), back=1, d=t, get=get), (None, 0))


class DezRevisions(unittest.TestCase):
    def test_revision_logged_once_and_files_once(self):
        with tempfile.TemporaryDirectory() as t:
            old = dez.DIR
            dez.DIR = t
            try:
                dez.store({("2026-12-12", "05"): (-7925.0, 4.1)}, src="a")
                dez.store({("2026-12-12", "06"): (5344.14, -0.6)}, src="a")  # yeni saat: düzeltme değil
                self.assertEqual(dez.revisions(), [])
                dez.store({("2026-12-12", "05"): (-8000.0, 4.3)}, src="b", at="2026-12-14T06:00")
                dez.store({("2026-12-12", "05"): (-8000.0, 4.3)}, src="b")  # aynı değer: yeni kayıt yok
                rv = dez.revisions()
                self.assertEqual(len(rv), 1)
                self.assertEqual((rv[0]["p_old"], rv[0]["p_new"], rv[0]["src"]), (-7925.0, -8000.0, "b"))
                self.assertEqual(dez.day_prices("2026-12-12")[5], -8000.0)
                # yüklenen dosya yalnızca ilk görüldüğünde uygulanır
                with open(os.path.join(t, "x.csv"), "w") as f:
                    f.write("2026-12-12 05:00-06:00;-7000.00;1.00\n")
                cwd = os.getcwd()
                os.chdir(t)
                try:
                    dez.DIR = "."
                    dez.main([])
                    self.assertEqual(dez.day_prices("2026-12-12")[5], -7000.0)
                    dez.store({("2026-12-12", "05"): (-7100.0, 1.0)}, src="moldelectrica")
                    dez.main([])
                    self.assertEqual(dez.day_prices("2026-12-12")[5], -7100.0, "eski CSV düzeltmeyi ezmez")
                finally:
                    os.chdir(cwd)
            finally:
                dez.DIR = old


class Catalog(unittest.TestCase):
    def test_repo_catalog(self):
        cwd = os.getcwd()
        try:
            src = {x["code"]: x for x in sources.build()}
        finally:
            os.chdir(cwd)
        self.assertEqual(set(src), {"MD_DEZ_PRICE", "MD_DEZ_VOLUME", "MD_DEZ_FINAL", "MD_DEZ_REV", "MD_DAM", "RO_DAM",
                                    "EUR_MDL", "EC_DEZ", "MD_REG"})
        self.assertGreaterEqual(src["MD_DEZ_PRICE"]["last"], "2026-12-13T")
        self.assertGreaterEqual(src["MD_DAM"]["last"], "2026-12-14")
        self.assertEqual(src["EUR_MDL"]["method"], "otomatik")
        self.assertEqual(src["MD_REG"]["method"], "elle")


class DezAlert(unittest.TestCase):
    def test_stale_dez(self):
        now = datetime(2026, 12, 17, 11, 0, tzinfo=ZoneInfo("Europe/Chisinau"))
        s = {"sources": [{"code": "MD_DEZ_PRICE", "last": "2026-12-13T23"}]}
        keys = [k for k, _ in data_alerts.due(now, None, None, None, set(), s)]
        self.assertEqual(keys, ["dez:2026-12-17"])
        s["sources"][0]["last"] = "2026-12-15T23"
        self.assertEqual(data_alerts.due(now, None, None, None, set(), s), [])
        self.assertEqual(data_alerts.due(now, None, None, None, set()), [], "katalog yoksa uyarı yok")


if __name__ == "__main__":
    unittest.main()
