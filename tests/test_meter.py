"""Sayaç dosyaları (data/meter), duruş kaydı (downtime.csv) ve saha katsayısı kalibrasyonu."""
import contextlib, io, json, os, sys, tempfile, unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import tracking as tk

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def write(p, s):
    with open(p, "w", encoding="utf-8") as f:
        f.write(s)


def real_record():
    """Depodaki ham verisi olan son kayıtlı tahmin."""
    import glob
    for fp in sorted(glob.glob(os.path.join(ROOT, "data", "forecast", "*.json")), reverse=True):
        fc = json.load(open(fp, encoding="utf-8"))
        if (fc.get("raw") or {}).get("e") and len(fc["times"]) == 24:
            return fc
    raise unittest.SkipTest("ham verili kayıt yok")


class MeterFiles(unittest.TestCase):
    def test_power_column_is_converted_to_energy(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "m.csv")
            write(p, "Data;Putere kW\n" + "".join(f"02.11.2026 14:{m:02d};800\n" for m in (0, 15, 30, 45)))
            out, _ = tk.read_actual(p)
            self.assertAlmostEqual(out[("2026-11-02", "14")], 800.0)   # 4 × 800 kW × 15 dk = 800 kWh

    def test_meter_folder_merged_later_file_wins(self):
        with tempfile.TemporaryDirectory() as d:
            md = os.path.join(d, "meter"); os.makedirs(md)
            write(os.path.join(d, "actual.csv"), "saat,kwh\n2026-11-02 13:00,100\n")
            write(os.path.join(md, "2026-11.csv"), "saat,kwh\n2026-11-02 14:00,500\n2026-11-02 15:00,600\n")
            write(os.path.join(md, "2026-11_duzeltme.csv"), "saat,kwh\n2026-11-02 15:00,650\n")
            write(os.path.join(md, "OKU.md"), "csv değil")
            out, skipped, src = tk.read_meter(os.path.join(d, "actual.csv"), md)
            self.assertEqual(out, {("2026-11-02", "13"): 100.0, ("2026-11-02", "14"): 500.0, ("2026-11-02", "15"): 650.0})
            self.assertEqual(src["overridden_hours"], 1)
            self.assertEqual([f["file"] for f in src["files"]], ["actual.csv", "2026-11.csv", "2026-11_duzeltme.csv"])

    def test_cp1251_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "m.csv")
            with open(p, "wb") as f:
                f.write("Дата;Энергия kWh\n02.11.2026 14:00;812,5\n".encode("cp1251"))
            out, _ = tk.read_actual(p)
            self.assertEqual(out, {("2026-11-02", "14"): 812.5})


class Downtime(unittest.TestCase):
    def test_parse_and_hours(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "downtime.csv")
            write(p, "# yorum\nbaslangic,bitis,neden\n2026-11-02 08:30,2026-11-02 10:00,Bakım, yağ\n"
                     "02.11.2026 23:00,03.11.2026 01:00,Şebeke kesintisi\nbozuk,satır\n2026-11-05 10:00,2026-11-05 09:00,ters\n")
            ev = tk.read_downtime(p)
            self.assertEqual(len(ev), 2)
            self.assertEqual(ev[0][2], "Bakım, yağ")
            self.assertEqual(tk.down_hours(ev), {("2026-11-02", "08"), ("2026-11-02", "09"),
                                                 ("2026-11-02", "23"), ("2026-11-03", "00")})
            self.assertEqual(tk.read_downtime(os.path.join(d, "yok.csv")), [])


class Calibration(unittest.TestCase):
    def test_raw_recompute_matches_saved_forecast(self):
        fc = real_record()
        kw = tk.raw_kw(fc["raw"]["e"], 1.14)
        for a, b in zip(kw, fc["kw"]["e"]):
            self.assertAlmostEqual(a, b, delta=0.1)

    def test_recovers_known_site_factor_and_skips_downtime(self):
        fc = real_record()
        true = tk.raw_kw(fc["raw"]["e"], 1.21)
        with tempfile.TemporaryDirectory() as d:
            fdir, md = os.path.join(d, "forecast"), os.path.join(d, "meter")
            os.makedirs(fdir); os.makedirs(md)
            rows, dates = [], []
            for k in range(15):   # aynı ham günü 15 farklı tarihe kopyala
                date = f"2026-11-{k + 1:02d}"
                dates.append(date)
                rec = dict(fc, delivery=date)
                json.dump(rec, open(os.path.join(fdir, f"{date}.json"), "w"))
                for i, t in enumerate(fc["times"]):
                    v = true[i] * fc.get("net", 0.92)
                    if date == "2026-11-03" and t[:2] in ("10", "11"):
                        v = 0.0                                   # duruş: sayaç sıfır
                    rows.append(f"{date} {t},{v:.3f}")
            write(os.path.join(md, "2026-11.csv"), "saat,kwh\n" + "\n".join(rows) + "\n")
            write(os.path.join(d, "downtime.csv"), "baslangic,bitis,neden\n2026-11-03 10:00,2026-11-03 12:00,Bakım\n")
            out = os.path.join(d, "tracking.json")
            argv = ["tracking.py", "--actual", os.path.join(d, "yok.csv"), "--meter-dir", md, "--forecast-dir", fdir,
                    "--price-dir", os.path.join(d, "p"), "--downtime", os.path.join(d, "downtime.csv"), "--out", out, "--no-fetch"]
            with mock.patch.object(sys, "argv", argv), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(tk.main(), 0)
            j = json.load(open(out, encoding="utf-8"))
            cal = j["calibration"]
            self.assertTrue(cal["ready"])
            self.assertEqual(cal["days"], 15)
            self.assertAlmostEqual(cal["site"], 1.21, delta=0.006)
            self.assertEqual(j["hours"], 15 * 24 - 2)
            self.assertEqual(j["downtime"]["excluded_hours"], 2)
            self.assertEqual(j["downtime"]["events"], 1)
            exp = sum(fc["kw"]["e"][i] for i, t in enumerate(fc["times"]) if t[:2] in ("10", "11")) * 0.92 / 1000
            self.assertAlmostEqual(j["downtime"]["lost_mwh"], exp, places=2)
            self.assertTrue(next(x for x in j["days"] if x["date"] == "2026-11-03")["down"])

    def test_not_ready_below_min_days(self):
        days = [([1000.0 * (s / 1.14) ** 3 for s in tk.SITES], 1000.0)] * 5
        cal = tk.calibrate(days)
        self.assertFalse(cal["ready"])
        self.assertAlmostEqual(cal["site"], 1.14, delta=0.01)
        self.assertIsNone(tk.calibrate([]))

    def test_out_of_range(self):
        days = [([100.0] * len(tk.SITES), 1000.0)] * 20
        cal = tk.calibrate(days)
        self.assertFalse(cal["ready"])
        self.assertIsNone(cal["site"])


if __name__ == "__main__":
    unittest.main()
