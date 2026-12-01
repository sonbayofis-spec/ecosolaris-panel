"""OPCOM gün öncesi piyasa (PZU / ROPEX_DAM_H) saatlik fiyatlarını indirir.

Neden: Trade Energo Plus sözleşmesi 038/03 Ek 4, satış fiyatını "OPCOM ROPEX_DAM_H − 15 EUR/MWh" olarak tanımlıyor
(Romanya piyasası, EUR/MWh). Panelin mevcut referansı OPEM PZU (Moldova, ayrı ve ince bir piyasa) kullanıyor; iki fiyat
aynı gün onlarca EUR/MWh ayrışabiliyor (28.10.2026: ROPEX ≈ 311, OPEM ≈ 221). Bu betik yalnızca yan yana göstermek için
ROPEX'i toplar; panelin varsayılanını, satış fiyatı girişini ve BESS planını DEĞİŞTİRMEZ.

Kaynak: OPCOM'un kendi dışa aktarımı, saatlik (PT60) CSV. Teslim günü CET'e göredir: "Interval" 1..N, interval i = CET
(i-1)–i saati. Moldova saati CET+1 olduğu için Moldova günü, bir önceki CET gününün son aralığı ile bu günün 1..23.
aralıklarından oluşur (saat dilimi geçişlerinde 23/25 saat; iki taraf aynı gece geçer). Bu eşleme UTC üzerinden yapılır.

Çıktı: data/ropex/YYYY-MM-DD.json (CET teslim günü, EUR/MWh, 23–25 değer) ve panelin okuduğu ropex.json
(Moldova günü → 24 değer; 23/25 saatlik günler `prices.py` gibi atlanır).
ROPEX yaklaşık 13:00 CET'te (≈14:00 Moldova) açıklanır; yani OPEM teklif kapanışından (09:30) ve sözleşmedeki bildirim
saatinden (10:00) sonra. Henüz yayınlanmamış gün boş yanıt döner ve hata sayılmaz.
"""
import csv, http.cookiejar, io, json, os, sys, urllib.error, urllib.request
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

URL = "https://www.opcom.ro/rapoarte-pzu-raportPIP-export-csv/{d:%d}/{d:%m}/{d:%Y}/en?resolution=60"
CET = ZoneInfo("Europe/Berlin")
MD = ZoneInfo("Europe/Chisinau")
DIR = os.path.join("data", "ropex")
FIRST = date(2026, 10, 22)  # panelde OPEM fiyatı olan ilk günden (23.10.2026) bir gün öncesi: Moldova gününün 00:00 saati bir önceki CET gününe düşer
KEEP_DAYS = 45
LO, HI = -500.0, 4000.0  # SDAC'ın uyumlaştırılmış fiyat sınırları (EUR/MWh)


def parse_csv(txt):
    """OPCOM PT60 CSV'sini doğrular: 23–25 ardışık saat, değerler sınırlar içinde. Geçersizse ya da boşsa None."""
    txt = (txt or "").strip().lstrip("﻿")
    if not txt:
        return None
    rows = list(csv.reader(io.StringIO(txt)))
    if not rows or [c.strip().lower() for c in rows[0][:2]] != ["interval", "average price [euro/mwh]"]:
        return None
    vals = []
    for i, r in enumerate(rows[1:], 1):
        if len(r) < 2 or not r[0].strip().isdigit() or int(r[0]) != i:
            return None
        if len(r) > 2 and r[2].strip() != "PT60M":
            return None
        try:
            v = float(r[1])
        except ValueError:
            return None
        if not (LO <= v <= HI):
            return None
        vals.append(round(v, 2))
    return vals if 23 <= len(vals) <= 25 else None


PAGE = "https://www.opcom.ro/grafice-ip-raportPIP-si-volumTranzactionat/en"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept": "text/csv,text/plain,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": PAGE,
}
_OPENER = None


def opener():
    """Çerez tutan tek oturum: önce sayfa açılır, dışa aktarım sonra istenir."""
    global _OPENER
    if _OPENER is None:
        _OPENER = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        try:
            _OPENER.open(urllib.request.Request(PAGE, headers={**HEADERS, "Accept": "text/html,*/*;q=0.8"}), timeout=60).read()
        except Exception as e:
            print(f"OPCOM sayfası açılamadı: {e}", file=sys.stderr)
    return _OPENER


def fetch_day(d):
    """OPCOM'dan CET teslim günü `d` için saatlik fiyatlar (EUR/MWh) ya da None (yayınlanmamış / okunamadı)."""
    try:
        req = urllib.request.Request(URL.format(d=d), headers=HEADERS)
        txt = opener().open(req, timeout=60).read().decode("utf-8-sig")
    except urllib.error.HTTPError as e:
        print(f"ROPEX alınamadı ({d}): HTTP {e.code} {e.reason} · sunucu: {e.headers.get('Server')} · tür: {e.headers.get('Content-Type')}", file=sys.stderr)
        return None
    except Exception as e:
        print(f"ROPEX alınamadı ({d}): {e}", file=sys.stderr)
        return None
    vals = parse_csv(txt)
    if vals is None and txt.strip():
        print(f"ROPEX biçimi beklenmedik ({d}), atlandı", file=sys.stderr)
    return vals


def load_day(d, ddir=DIR):
    try:
        with open(os.path.join(ddir, f"{d.isoformat()}.json"), encoding="utf-8") as f:
            v = json.load(f)
        return v if isinstance(v, list) and 23 <= len(v) <= 25 else None
    except (OSError, ValueError):
        return None


def utc_hours(d, vals):
    """CET teslim günü `d` değerlerini {UTC saat başlangıcı (epoch sn): fiyat} olarak verir."""
    start = datetime(d.year, d.month, d.day, tzinfo=CET).astimezone(timezone.utc).timestamp()
    return {int(start + 3600 * i): v for i, v in enumerate(vals)}


def local_day(d, ddir=DIR):
    """Moldova günü `d` için 24 saatlik fiyat (EUR/MWh) ya da None: veri eksikse ya da gün 23/25 saatliyse."""
    t0 = datetime(d.year, d.month, d.day, tzinfo=MD).astimezone(timezone.utc)
    t1 = datetime((d + timedelta(days=1)).year, (d + timedelta(days=1)).month, (d + timedelta(days=1)).day, tzinfo=MD).astimezone(timezone.utc)
    if round((t1 - t0).total_seconds() / 3600) != 24:
        return None
    pool = {}
    for k in (-1, 0, 1):
        dd = d + timedelta(days=k)
        v = load_day(dd, ddir)
        if v:
            pool.update(utc_hours(dd, v))
    out = [pool.get(int(t0.timestamp()) + 3600 * h) for h in range(24)]
    return out if all(x is not None for x in out) else None


def updated_stamp(old, days, now):
    old = old or {}
    old_days = old.get("days") or {}
    changed = any(old_days.get(k) != v for k, v in days.items())
    return now if changed or not old.get("updated") else old["updated"]


def main(ddir=DIR, out="ropex.json", today=None, now=None):
    now = now or datetime.now(MD)
    today = today or now.date()
    os.makedirs(ddir, exist_ok=True)
    d = FIRST
    while d <= today + timedelta(days=2):  # yarın ve ertesi gün henüz yayınlanmamış olabilir
        if load_day(d, ddir) is None:
            v = fetch_day(d)
            if v:
                with open(os.path.join(ddir, f"{d.isoformat()}.json"), "w", encoding="utf-8") as f:
                    json.dump(v, f)
                print(f"{d}: {len(v)} saat, ort. {sum(v)/len(v):.1f} EUR/MWh")
        d += timedelta(days=1)
    days = {}
    for k in range(-KEEP_DAYS, 2):
        day = today + timedelta(days=k)
        if day < FIRST + timedelta(days=1):
            continue
        p = local_day(day, ddir)
        if p:
            days[day.isoformat()] = p
    try:
        with open(out, encoding="utf-8") as f:
            old = json.load(f)
    except (OSError, ValueError):
        old = None
    stamp = updated_stamp(old, days, now.strftime("%Y-%m-%dT%H:%M"))
    with open(out, "w", encoding="utf-8") as f:
        json.dump({"unit": "EUR/MWh", "source": "OPCOM ROPEX_DAM_H", "updated": stamp, "days": days}, f, ensure_ascii=False, separators=(",", ":"))
    print("yazıldı:", ", ".join(days) or "(boş)")
    # Bugünün fiyatı yayınlanmış olmalı; yoksa OPCOM biçimi değişmiş ya da erişilemiyor demektir (iş akışı kırmızı olur).
    return 0 if today.isoformat() in days else 1


if __name__ == "__main__":
    sys.exit(main())
