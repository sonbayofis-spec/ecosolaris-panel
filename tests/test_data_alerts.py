"""Veri kopması uyarıları (data_alerts.py)."""
import json, os, sys, tempfile, unittest
from datetime import datetime
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import data_alerts as da

TZ = ZoneInfo("Europe/Chisinau")
DAY24 = [1.0] * 24


def at(h, m=0):
    return datetime(2026, 12, 1, h, m, tzinfo=TZ)


class DueTest(unittest.TestCase):
    def test_nothing_before_thresholds(self):
        none = {"days": {}}
        self.assertEqual(da.due(at(12, 0), none, none, none, set()), [])

    def test_opem_missing_after_1230(self):
        r = da.due(at(12, 30), {"days": {"2026-12-01": DAY24}}, None, None, set())
        self.assertEqual([k for k, _ in r], ["opem:2026-12-02"])

    def test_present_price_gives_no_alert(self):
        p = {"days": {"2026-12-02": DAY24}}
        self.assertEqual(da.due(at(18), p, {"days": {"2026-12-02": DAY24}}, {"days": {"2026-12-02": {}}}, set()), [])

    def test_short_day_counts_as_missing(self):
        r = da.due(at(13), {"days": {"2026-12-02": [1.0] * 23}}, None, None, set())
        self.assertEqual(len(r), 1)

    def test_ropex_and_bess_thresholds(self):
        e = {"days": {}}
        keys = [k for k, _ in da.due(at(17, 0), None, e, e, set())]
        self.assertEqual(sorted(keys), ["bess:2026-12-02", "ropex:2026-12-02"])
        self.assertEqual([k for k, _ in da.due(at(16, 59), None, e, e, set())], ["bess:2026-12-02"])

    def test_already_sent_is_not_repeated(self):
        e = {"days": {}}
        self.assertEqual(da.due(at(18), e, None, None, {"opem:2026-12-02"}), [])

    def test_missing_file_is_not_an_alert(self):
        # dosya okunamadıysa (None) o kontrol atlanır, yanlış alarm çıkmaz
        self.assertEqual(da.due(at(20), None, None, None, set()), [])

    def test_prune_keeps_recent(self):
        s = {"opem:2026-11-01", "opem:2026-12-02"}
        self.assertEqual(da.prune(s, at(12)), ["opem:2026-12-02"])


class MainTest(unittest.TestCase):
    def test_dry_run_writes_no_state(self):
        with tempfile.TemporaryDirectory() as d:
            for n in ("prices.json", "ropex.json", "bess.json"):
                with open(os.path.join(d, n), "w") as f:
                    json.dump({"days": {}}, f)
            os.environ["ALERT_DRY"] = "1"
            try:
                self.assertEqual(da.main(at(18), d), 0)
            finally:
                del os.environ["ALERT_DRY"]
            self.assertFalse(os.path.exists(os.path.join(d, "data", "alerts", "sent.json")))


if __name__ == "__main__":
    unittest.main()
