"""Santral operasyonları: BESS senaryo benzetimi, sınır denetimi, program revizyonları, kabul akışı."""
import json, os, shutil, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import ops, ops_bess  # noqa: E402

CFG = json.load(open(os.path.join(ROOT, "ops_config.json"), encoding="utf-8"))
RATE = 20.0


def params(**kw):
    p = ops_bess.params_from(CFG, RATE)
    p.update(kw)
    return p


def day(fc, act, price, dz=None, date="2026-11-01"):
    return {"date": date, "fc": fc, "act": act, "price_plan": price, "price_pay": price, "dez": dz}


class TestLimits(unittest.TestCase):
    def test_check_hour_flags(self):
        p = params()
        self.assertEqual(ops_bess.check_hour(p, 1.0, 0.5, 0.0, 1.0, 1.4, 0.5), [])
        self.assertIn("grid_charging", ops_bess.check_hour(p, 0.2, 0.5, 0.0, 1.0, 1.4, -0.3))
        self.assertIn("injection", ops_bess.check_hour(p, 2.0, 0.0, 2.1, 3.0, 1.0, 4.1))
        self.assertIn("pcs_discharge", ops_bess.check_hour(p, 0.0, 0.0, 2.5, 3.0, 0.5, 2.5))
        self.assertIn("soc", ops_bess.check_hour(p, 1.0, 1.0, 0.0, 4.7, 5.0, 0.0))
        self.assertIn("simultaneous", ops_bess.check_hour(p, 1.0, 0.5, 0.5, 2.0, 2.0, 1.0))

    def test_contract_limits_from_documents(self):
        p = params()
        self.assertEqual(p["inj_mw"], 3.96)          # aviz _006 ve sözleşme Ek 2
        self.assertFalse(p["grid_charging"])          # sözleşme md. 5.1.27, aviz _006


class TestScenarios(unittest.TestCase):
    def setUp(self):
        # akşam pahalı, gece ucuz; gerçek rüzgâr tahminden sapıyor
        self.price = [1000.0] * 8 + [3000.0] * 8 + [6000.0] * 8
        self.fc = [1.5] * 8 + [1.0] * 8 + [0.5] * 8
        self.act = [1.8] * 8 + [0.7] * 8 + [0.6] * 8
        self.dz = [-5000.0 if h % 2 else 5000.0 for h in range(24)]

    def test_no_battery_math(self):
        p = params(aux_mw=0.0)
        r, soc = ops_bess.run_day(p, "s0", self.fc, self.act, self.price, self.price, self.dz, p["soc_min"])
        self.assertAlmostEqual(r["sales_mdl"], sum(f * c for f, c in zip(self.fc, self.price)))
        self.assertAlmostEqual(r["imb_mdl"], sum((a - f) * d for a, f, d in zip(self.act, self.fc, self.dz)))
        self.assertEqual(r["discharge_mwh"], 0.0)

    def test_no_violations_and_energy_balance(self):
        for aux in (0.0, 0.04):
            p = params(aux_mw=aux)
            res = ops_bess.run(p, [day(self.fc, self.act, self.price, self.dz)] * 3)
            ec = p["rte"] ** 0.5
            for s in ops_bess.SCEN:
                self.assertEqual(res[s]["violations"], 0, s)
                t = res[s]["total"]
                # sayaç = rüzgâr − şarj + deşarj − yardımcı tüketim − kısıntı
                self.assertAlmostEqual(t["grid_mwh"], sum(self.act) * 3 - t["charge_mwh"] + t["discharge_mwh"]
                                       - t["aux_mwh"] - t["curtail"], places=2)
                # doluluk: başlangıç + şarj·√η − deşarj/√η = bitiş
                self.assertAlmostEqual(p["soc_min"] + t["charge_mwh"] * ec - t["discharge_mwh"] / ec, t["soc_end"], places=2)

    def test_arbitrage_earns_with_perfect_price(self):
        p = params(aux_mw=0.0, wear_mdl=0.0)
        res = ops_bess.run(p, [day(self.fc, self.fc, self.price, [0.0] * 24)])
        self.assertGreater(res["s1"]["total"]["added_vs_s0_mdl"], 0)

    def test_imbalance_reduction_cuts_deviation(self):
        p = params(aux_mw=0.0)
        res = ops_bess.run(p, [day(self.fc, self.act, self.price, self.dz)] * 2)
        self.assertLess(res["s2"]["total"]["dev_abs_mwh"], res["s1"]["total"]["dev_abs_mwh"])

    def test_charge_never_exceeds_real_wind(self):
        p = params(aux_mw=0.0)
        calm = [0.0] * 24
        r, _ = ops_bess.run_day(p, "s1", self.fc, calm, self.price, self.price, None, p["soc_min"])
        self.assertEqual(sum(r["c"]), 0.0)
        self.assertEqual(r["violations"], [])


class TestRevisions(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.old = ops.REV_DIR
        ops.REV_DIR = self.tmp

    def tearDown(self):
        ops.REV_DIR = self.old
        shutil.rmtree(self.tmp)

    def test_append_only_with_timestamps(self):
        a = [{"ts": "2026-12-13T09:00", "src": "plan_first", "mwh": [1.0] * 24}]
        r1 = ops.update_revisions("2026-12-14", a, "2026-12-13T09:05")
        r2 = ops.update_revisions("2026-12-14", a, "2026-12-13T10:05")      # aynı program: eklenmez
        self.assertEqual(len(r1), 1); self.assertEqual(len(r2), 1)
        b = [{"ts": "2026-12-13T14:00", "src": "plan_first", "mwh": [1.2] * 24}]
        r3 = ops.update_revisions("2026-12-14", b, "2026-12-13T14:05")
        self.assertEqual([r["total_mwh"] for r in r3], [24.0, 28.8])
        self.assertEqual(r3[0]["recorded"], "2026-12-13T09:05")              # eski kayıt değişmez


class TestAcceptanceFlow(unittest.TestCase):
    def test_simulated_period_passes(self):
        tmp, old = tempfile.mkdtemp(), ops.REV_DIR
        ops.REV_DIR = os.path.join(tmp, "rev")
        try:
            out = ops.main(out_path=os.path.join(tmp, "ops.json"))
        finally:
            ops.REV_DIR = old
        acc = out["acceptance"]
        self.assertEqual(acc["mode"], "simulasyon")
        self.assertEqual(out["period_days"][0]["meter_mode"], "simulasyon")
        for c in acc["checks"]:
            self.assertTrue(c["ok"], c)
        for s in out["bess"]["scenarios"].values():
            self.assertEqual(s["violations"], 0)


if __name__ == "__main__":
    unittest.main()


class TestContractPrice2027(unittest.TestCase):
    """2026: ROPEX − trader payı (038/03). 2027 (CONTRACT_END sonrası, varsayım): OPEM − spread_2027_eur."""

    def test_index_switch(self):
        from unittest import mock
        op, rx, rate = [2000.0] * 24, [100.0] * 24, 20.0
        with mock.patch.object(ops, "opem", return_value=op), mock.patch.object(ops.ropex, "local_day", return_value=rx):
            cp26, r26 = ops.contract_price("2026-12-31", rate, 15.0)
            cp27, r27 = ops.contract_price("2027-01-01", rate, 15.0)
        self.assertEqual(ops.contract_index("2026-12-31"), "ropex")
        self.assertEqual(ops.contract_index("2027-01-01"), "opem")
        self.assertAlmostEqual(cp26[0], (100 - 15) * rate)
        self.assertAlmostEqual(cp27[0], 2000 - ops.AFTER["spread"] * rate)
        self.assertEqual(r27, rx)   # ROPEX karşılaştırma için yine döner

    def test_config_has_single_2027_spread(self):
        cfg = json.load(open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ops_config.json"), encoding="utf-8"))
        self.assertEqual(cfg["contract"]["price_2027"]["value"], "opem")
        self.assertEqual(cfg["contract"]["spread_2027_eur"]["value"], 15.0)
