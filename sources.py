"""Piyasa veri kaynakları kataloğu → sources.json (panelde Operasyon > "Saha verisi ve entegrasyon" tablosu).

Kullanıcının veri kodlarıyla (14.12.2026) her kaynak için kurum, birim, sıklık, adres, alma yolu ve depodaki en son
verinin dönemi. Ağa çıkmaz, yalnızca depodaki dosyaları okur. Gecikme kararını panel kendi saatiyle verir (`expect`):
  {"kind": "day", "ahead": 1, "after_h": 13}  13:00'ten (Moldova) sonra yarının, önce bugünün verisi beklenir
  {"kind": "age_days", "max": 2}             son veri en çok 2 gün eski olmalı
  {"kind": "checked_days", "max": 31}        elle izlenen kaynak: en çok 31 günde bir kontrol edilmeli
Dosya yalnızca veri değişince değişir (oluşturulma zamanı yazılmaz), saatlik çalışmada boş commit olmaz.
Elle izlenen kaynakların son kontrol tarihi ve notu data/sources_manual.json'dadır.
"""
import glob, json, os, sys

ROOT = os.path.dirname(os.path.abspath(__file__))
OUT = "sources.json"
MANUAL = os.path.join("data", "sources_manual.json")

DEZ_URL = "https://www.moldelectrica.md/ro/electricity/dis_prices"
CATALOG = [
    {"code": "MD_DEZ_PRICE", "org": "Moldelectrica", "unit": "MDL/MWh", "freq": "hourly", "url": DEZ_URL,
     "method": "dosya", "expect": {"kind": "age_days", "max": 2}},
    {"code": "MD_DEZ_VOLUME", "org": "Moldelectrica", "unit": "MWh", "freq": "hourly", "url": DEZ_URL,
     "method": "dosya", "expect": {"kind": "age_days", "max": 2}},
    {"code": "MD_DEZ_FINAL", "org": "Moldelectrica", "unit": "MDL/MWh", "freq": "monthly", "url": DEZ_URL,
     "method": "elle", "expect": {"kind": "checked_days", "max": 31}},
    {"code": "MD_DEZ_REV", "org": "Moldelectrica", "unit": "MDL/MWh", "freq": "revision", "url": DEZ_URL,
     "method": "dosya", "expect": None},
    {"code": "MD_DAM", "org": "OPEM", "unit": "MDL/MWh", "freq": "daily", "url": "https://www.opem.md/",
     "method": "otomatik", "expect": {"kind": "day", "ahead": 1, "after_h": 13}},
    {"code": "RO_DAM", "org": "OPCOM", "unit": "EUR/MWh", "freq": "daily", "url": "https://www.opcom.ro/",
     "method": "otomatik", "expect": {"kind": "day", "ahead": 1, "after_h": 17}},
    {"code": "EUR_MDL", "org": "BNM", "unit": "MDL/EUR", "freq": "workday", "url": "https://www.bnm.md/",
     "method": "otomatik", "expect": {"kind": "age_days", "max": 1}},
    {"code": "EC_DEZ", "org": "Energocom", "unit": "MDL/MWh", "freq": "irregular", "url": "https://energocom.md/",
     "method": "elle", "expect": {"kind": "checked_days", "max": 31}},
    {"code": "MD_REG", "org": "ANRE", "unit": None, "freq": "on_change", "url": "https://anre.md/",
     "method": "elle", "expect": {"kind": "checked_days", "max": 31}},
]


def jload(p, default=None):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def full_days(obj):
    """prices.json / ropex.json: tüm saatleri dolu en son gün."""
    import mdtime
    ds = [d for d, v in ((obj or {}).get("days") or {}).items()
          if v and len(v) == mdtime.hours_in_day(d) and all(x is not None for x in v)]
    return max(ds) if ds else None


def dez_last(field):
    """data/dez: dolu son saat ("YYYY-MM-DDTHH") ve saat sayısı."""
    last, n = None, 0
    for p in sorted(glob.glob(os.path.join("data", "dez", "????-??.json"))):
        for d, rec in sorted((jload(p, {}) or {}).items()):
            for h, v in enumerate(rec.get(field) or []):
                if v is not None:
                    n += 1
                    last = f"{d}T{h:02d}"
    return last, n


def fx_last():
    best = None
    for p in glob.glob(os.path.join("data", "fx", "????.json")):
        for d, v in (jload(p, {}) or {}).items():
            if best is None or d > best[0]:
                best = (d, v)
    return best


def build():
    man = jload(MANUAL, {}) or {}
    pj, rj, dj = jload("prices.json", {}), jload("ropex.json", {}), jload("dez.json", {}) or {}
    revs = jload(os.path.join("data", "dez", "revisions.json"), []) or []
    out = []
    for c in CATALOG:
        e = dict(c)
        code = c["code"]
        m = man.get(code) or {}
        if code == "MD_DAM":
            e.update(last=full_days(pj), updated=(pj or {}).get("updated"), file="prices.json")
        elif code == "RO_DAM":
            e.update(last=full_days(rj), updated=(rj or {}).get("updated"), file="ropex.json")
        elif code in ("MD_DEZ_PRICE", "MD_DEZ_VOLUME"):
            last, n = dez_last("p" if code == "MD_DEZ_PRICE" else "i")
            e.update(last=last, hours=n, updated=dj.get("updated"), file="data/dez")
        elif code == "MD_DEZ_REV":
            e.update(last=revs[-1]["at"] if revs else None, count=len(revs), file="data/dez/revisions.json")
        elif code == "EUR_MDL":
            fl = fx_last()
            e.update(last=fl[0] if fl else None, value=fl[1] if fl else None, file="data/fx")
        for k in ("method", "checked", "note", "last_published"):
            if m.get(k) is not None:
                e[k] = m[k]
        out.append(e)
    return out


def main():
    os.chdir(ROOT)
    doc = {"sources": build()}
    if jload(OUT) != doc:
        with open(OUT, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=1)
        print("sources.json güncellendi")
    else:
        print("sources.json değişmedi")
    return 0


if __name__ == "__main__":
    sys.exit(main())
