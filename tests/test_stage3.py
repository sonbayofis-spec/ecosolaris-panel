"""Aşama 3 hazırlığı: dengesizlik (ECO-10) ve SCADA/EMS okuma (ECO-15)."""
import glob, json, os, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
import bess, bess_econ, imbalance, scada


class Imbalance(unittest.TestCase):
    def test_exact_delivery_no_cost(self):
        c = [1.0] * 24
        r = imbalance.day_imbalance("2026-12-01", c, c, c, [3000.0] * 24, dz=[-8000.0] * 24)
        self.assertEqual((r["surplus_mwh"], r["shortfall_mwh"], r["cost_mdl"], r["settlement_mdl"]), (0, 0, 0, 0))

    def test_single_price_formula(self):
        # 12 saat +0,2 MWh fazla (sistem fazlası, DEZ −8000), 12 saat −0,2 eksik (sistem açığı, DEZ +5344,14)
        a = [1.2] * 12 + [0.8] * 12
        dz = [-8000.0] * 12 + [5344.14] * 12
        r = imbalance.day_imbalance("2026-12-01", a, [1.0] * 24, [1.0] * 24, [4000.0] * 24, dz=dz)
        self.assertAlmostEqual(r["surplus_mwh"], 2.4, places=3)
        self.assertAlmostEqual(r["shortfall_mwh"], 2.4, places=3)
        exp_cost = 2.4 * (4000 + 8000) + (-2.4) * (4000 - 5344.14)
        self.assertAlmostEqual(r["cost_mdl"], exp_cost, delta=1)
        self.assertAlmostEqual(r["settlement_mdl"], 2.4 * -8000 + (-2.4) * 5344.14, delta=1)
        self.assertEqual((r["dez_hours"], r["dez_missing_h"]), (24, 0))

    def test_missing_dez_hours_not_costed(self):
        a = [1.5] * 24
        r = imbalance.day_imbalance("2026-12-01", a, [1.0] * 24, [1.0] * 24, [4000.0] * 24, dz=[None] * 20 + [-8000.0] * 4)
        self.assertEqual(r["dez_missing_h"], 20)
        self.assertAlmostEqual(r["cost_mdl"], 4 * 0.5 * 12000, delta=1)
        self.assertIsNone(imbalance.day_imbalance("2026-12-01", a, [1.0] * 24, [1.0] * 24, [4000.0] * 24)["cost_mdl"])

    def test_bess_avoidable_on_real_plan(self):
        f = sorted(glob.glob(os.path.join(bess.FC_DIR, "2026-12-*.json")))[-3]
        d = os.path.basename(f)[:-5]
        w, op = bess.wind_mwh(d), bess_econ.opem_day(d)
        rec = bess.day_plan(d, w, op, "opem", 300.0)
        price = [p - 300.0 for p in op]
        act = [x * 0.8 for x in w]
        r = imbalance.day_imbalance(d, act, rec["grid"], w, price, rec, 20.0)
        self.assertIsNotNone(r["bess"])
        self.assertGreaterEqual(r["bess"]["deviation_keep_mwh"], 0)

    def test_no_meter_waits(self):
        with tempfile.TemporaryDirectory() as t:
            out = os.path.join(t, "i.json")
            imbalance.main(out)
            st = json.load(open(out))["status"]
            # depoda sayaç verisi yoksa "bekliyor"
            if not glob.glob(os.path.join("data", "meter", "*.csv")):
                self.assertTrue(st.startswith("bekliyor"))


class Scada(unittest.TestCase):
    def write(self, d, name, text):
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, name), "w", encoding="utf-8") as f:
            f.write(text)

    def test_scada_and_ems(self):
        with tempfile.TemporaryDirectory() as t:
            self.write(os.path.join(t, "data", "scada"), "a.csv",
                       "Timestamp;WindSpeed;ActivePower;Status\n"
                       "2027-01-05 10:00;8,4;1200;OK\n2027-01-05 10:30;8,0;1000;OK\n"
                       "2027-01-05 11:00;9,0;0;Fault\n2027-01-05 11:30;9,2;0;Fault\n")
            self.write(os.path.join(t, "data", "ems"), "b.csv",
                       "Time,SOC,Charge kW,Discharge kW\n2027-01-05 10:00,50,0,1800\n2027-01-05 10:30,40,0,1600\n")
            self.write(os.path.join(t, "data", "ems"), "x.csv", "foo,bar\n1,2\n")
            out = os.path.join(t, "s.json")
            scada.main(t, out)
            r = json.load(open(out))
            h = r["scada"]["hours"]
            self.assertEqual(h["2027-01-05 10"]["kwh"], 1100.0)
            self.assertEqual(h["2027-01-05 10"]["avail"], 1.0)
            self.assertEqual(h["2027-01-05 11"]["avail"], 0.0)
            self.assertEqual(r["scada"]["quality"]["wind_no_power_hours"], 1)
            e = r["ems"]["hours"]["2027-01-05 10"]
            self.assertEqual(e["discharge_kwh"], 1700.0)
            self.assertEqual(e["soc_end"], 40.0)
            self.assertIn("tanınmadı", [f["status"] for f in r["ems"]["files"]])

    def test_read_only(self):
        src = open(os.path.join(ROOT, "scada.py"), encoding="utf-8").read()
        for bad in ("urllib", "requests", "socket", "modbus", "subprocess"):
            self.assertNotIn(bad, src, "scada.py yalnızca dosya okur")


if __name__ == "__main__":
    unittest.main()
