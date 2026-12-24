import io, json, os, sys, unittest, urllib.error
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import telegram_report as tr


def _err(code, body):
    return urllib.error.HTTPError("u", code, "x", {}, io.BytesIO(json.dumps(body).encode()))


class TgRetry(unittest.TestCase):
    def test_429_then_ok(self):
        calls = [_err(429, {"parameters": {"retry_after": 2}}), io.BytesIO(b'{"ok": true}')]
        def fake(req, timeout):
            r = calls.pop(0)
            if isinstance(r, Exception):
                raise r
            return r
        with mock.patch.object(tr.urllib.request, "urlopen", fake), mock.patch.object(tr.time, "sleep") as sl:
            self.assertTrue(tr.send("t", "c", "metin", False))
            sl.assert_called_once_with(2)

    def test_other_error_raises(self):
        def fake(req, timeout):
            raise _err(400, {})
        with mock.patch.object(tr.urllib.request, "urlopen", fake):
            with self.assertRaises(urllib.error.HTTPError):
                tr.send("t", "c", "metin", False)

    def _run(self, seq, fn):
        calls = list(seq)
        def fake(req, timeout):
            r = calls.pop(0)
            if isinstance(r, Exception):
                raise r
            return r
        with mock.patch.object(tr.urllib.request, "urlopen", fake), mock.patch.object(tr.time, "sleep") as sl:
            return fn(), sl, calls

    def test_502_retried_then_ok(self):
        ok, sl, _ = self._run([_err(502, {}), _err(502, {}), io.BytesIO(b'{"ok": true}')],
                              lambda: tr.send("t", "c", "m", False))
        self.assertTrue(ok)
        self.assertEqual([c.args[0] for c in sl.call_args_list], [5, 15])

    def test_network_error_retried(self):
        ok, sl, _ = self._run([urllib.error.URLError("unreachable"), io.BytesIO(b'{"ok": true}')],
                              lambda: tr.send("t", "c", "m", False))
        self.assertTrue(ok)

    def test_429_wait_capped_at_60(self):
        ok, sl, _ = self._run([_err(429, {"parameters": {"retry_after": 600}}), io.BytesIO(b'{"ok": true}')],
                              lambda: tr.send("t", "c", "m", False))
        sl.assert_called_once_with(60)

    def test_all_attempts_fail_raises_down(self):
        with self.assertRaises(tr.TelegramDown):
            self._run([_err(502, {})] * (len(tr.TG_WAITS) + 1), lambda: tr.send("t", "c", "m", False))

    def test_main_transient_failure_exits_zero(self):
        env = {"TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_CHAT_ID": "1"}
        down = mock.Mock(side_effect=tr.TelegramDown("HTTP 502"))
        with mock.patch.dict(os.environ, env), \
             mock.patch.object(tr, "load_forecast", return_value=({}, None)), \
             mock.patch.object(tr, "summary", return_value={}), mock.patch.object(tr, "extras", return_value={}), \
             mock.patch.object(tr, "fetch_hourly", side_effect=RuntimeError("yok")), \
             mock.patch.object(tr, "get_card", return_value=None), mock.patch.object(tr, "message", return_value="m"), \
             mock.patch.object(tr, "send", down):
            self.assertEqual(tr.main(), 0)

    def test_main_permanent_failure_still_red(self):
        env = {"TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_CHAT_ID": "1"}
        with mock.patch.dict(os.environ, env), \
             mock.patch.object(tr, "load_forecast", return_value=({}, None)), \
             mock.patch.object(tr, "summary", return_value={}), mock.patch.object(tr, "extras", return_value={}), \
             mock.patch.object(tr, "fetch_hourly", side_effect=RuntimeError("yok")), \
             mock.patch.object(tr, "get_card", return_value=None), mock.patch.object(tr, "message", return_value="m"), \
             mock.patch.object(tr, "send", side_effect=_err(401, {})):
            with self.assertRaises(urllib.error.HTTPError):
                tr.main()


if __name__ == "__main__":
    unittest.main()
