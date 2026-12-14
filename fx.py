"""BNM resmî EUR/MDL kuru (veri kodu EUR_MDL) ve günlük arşivi → data/fx/YYYY.json.

Sözleşme 038/03 ödemeyi "ödeme günündeki BNM kuru" ile tanımlıyor; fatura kontrolü ve aylık hesaplar için her günün
kuru saklanır. bess.py her çalışmada bugünün kurunu `rate()` ile alır; bu da kuru arşive yazar ve son BACK_DAYS
günde eksik olanları tamamlar. BNM hafta sonu ve tatil günleri için de bir kur yayınlar (son iş gününün kuru).

Dosya: {"YYYY-MM-DD": kur, ...} (MDL / 1 EUR). Elle: python fx.py [YYYY-MM-DD YYYY-MM-DD]
"""
import json, os, sys, urllib.request, xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.abspath(__file__))
DIR = os.path.join(ROOT, "data", "fx")
URL = "https://www.bnm.md/en/official_exchange_rates?get_xml=1&date={d}"
FALLBACK = 20.0
BACK_DAYS = 10


def fetch(day, timeout=30):
    """O günün BNM EUR kuru ya da None."""
    req = urllib.request.Request(URL.format(d=day.strftime("%d.%m.%Y")), headers={"User-Agent": "ecosolaris-panel"})
    root = ET.fromstring(urllib.request.urlopen(req, timeout=timeout).read())
    for v in root.iter("Valute"):
        if v.findtext("CharCode") == "EUR":
            r = float(v.findtext("Value")) / float(v.findtext("Nominal") or 1)
            return r if 10 < r < 40 else None
    return None


def path(year, d=None):
    return os.path.join(d or DIR, f"{year}.json")


def load(year, d=None):
    try:
        with open(path(year, d), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save(rates, d=None):
    """rates: {gün: kur}. Yıllık dosyalara ekler; değişen gün sayısı."""
    d = d or DIR
    by_year, changed = {}, 0
    for k, v in rates.items():
        by_year.setdefault(k[:4], {})[k] = round(v, 4)
    for y, new in by_year.items():
        cur = load(y, d)
        diff = {k: v for k, v in new.items() if cur.get(k) != v}
        if diff:
            cur.update(diff)
            changed += len(diff)
            os.makedirs(d, exist_ok=True)
            with open(path(y, d), "w", encoding="utf-8") as f:
                json.dump(dict(sorted(cur.items())), f, ensure_ascii=False, indent=0)
    return changed


def on(day, d=None):
    """Arşivdeki kur: o gün yoksa en yakın önceki gün (en çok 7 gün geriye). (kur, gün) ya da (None, None)."""
    for k in range(8):
        x = day - timedelta(days=k)
        v = load(str(x.year), d).get(x.isoformat())
        if v:
            return v, x.isoformat()
    return None, None


def update(today, back=BACK_DAYS, d=None, get=fetch):
    """Bugün ve son `back` günde arşivde olmayan kurları çeker. (bugünün kuru ya da None, eklenen gün sayısı)."""
    got = {}
    for k in range(back, -1, -1):
        x = today - timedelta(days=k)
        if load(str(x.year), d).get(x.isoformat()) and k:
            continue
        try:
            r = get(x)
        except Exception as e:  # ağ, biçim
            print(f"BNM kuru alınamadı ({x}): {e}", file=sys.stderr)
            r = None
        if r:
            got[x.isoformat()] = r
    n = save(got, d) if got else 0
    return got.get(today.isoformat()), n


def rate(today=None):
    """bess.py için: (bugünün kuru, kaynak). BNM alınamazsa arşivdeki son kur ("bnm-arsiv"), o da yoksa yedek."""
    today = today or datetime.now(ZoneInfo("Europe/Chisinau")).date()
    r, _ = update(today)
    if r:
        return r, "bnm"
    r, _ = on(today)
    return (r, "bnm-arsiv") if r else (FALLBACK, "fallback")


if __name__ == "__main__":
    a = sys.argv[1:]
    if len(a) == 2:
        d1, d2 = date.fromisoformat(a[0]), date.fromisoformat(a[1])
        print(update(d2, (d2 - d1).days))
    else:
        print(rate())
