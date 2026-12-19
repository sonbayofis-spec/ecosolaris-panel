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


if __name__ == "__main__":
    unittest.main()
