"""SCADA ve BESS EMS kayıtlarını okuma (ECO-15). YALNIZCA OKUR: hiçbir cihaza komut göndermez, ağa bağlanmaz.

Dosyalar elle (GitHub web "Upload files") yüklenir:
  data/scada/*.csv  Vestas SCADA dışa aktarımı: zaman, rüzgâr hızı (m/s), güç (kW), [durum/arıza kodu], [yön]
  data/ems/*.csv    CRRC EMS/BMS dışa aktarımı: zaman, SOC (%), güç (kW; + deşarj, − şarj ya da ayrı sütunlar)
Biçim henüz bilinmiyor; sütunlar başlıktaki adlardan tanınır (TR/EN/RO/RU yaygın adlar). Tanınmayan dosya
atlanır ve scada.json'da "tanınmadı" diye listelenir. Örnek ve biçim notu: data/scada/OKU.md.

Çıktı: scada.json (saatlik özet + veri kalitesi). Hesaba henüz girmez; saha katsayısı kalibrasyonu ve
dengesizlik analizi (gerçek SOC, bataryasız türbin üretimi) için hazırlıktır.
"""
import csv, glob, json, os, re, sys
from datetime import datetime

TZ_NOTE = "Moldova saati, aralığın başı"
CUT_IN = 3.5

ALIAS = {
    "time": r"time|timestamp|date|data|saat|zaman|время|ora",
    "wind": r"wind.?speed|vânt|vant|rüzgâr|ruzgar|ws\b|скорость",
    "power": r"active.?power|power|putere|güç|guc|мощн|\bp\b|kw",
    "status": r"status|state|durum|stare|fault|alarm|код|error",
    "dir": r"direction|yön|yon|direcţ|direct|направ",
    "soc": r"\bsoc\b|state.?of.?charge|şarj durumu|doluluk",
    "charge": r"charg|şarj|incarc|încărc|заряд",
    "discharge": r"discharg|deşarj|desarj|descarc|разряд",
}
OK_STATUS = re.compile(r"^(ok|run|running|normal|production|0|10|çalışıyor|functionare)$", re.I)


def _num(s):
    s = (s or "").strip().replace(" ", "").replace(" ", "")
    if not s:
        return None
    if s.count(",") == 1 and s.count(".") <= 1 and s.rfind(",") > s.rfind("."):
        s = s.replace(".", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def _time(s):
    s = (s or "").strip()
    for f in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M", "%d.%m.%Y %H:%M:%S", "%d.%m.%Y %H:%M",
              "%d/%m/%Y %H:%M", "%d/%m/%Y %H:%M:%S"):
        try:
            return datetime.strptime(s, f)
        except ValueError:
            pass
    return None


def read_table(path):
    try:
        text = open(path, encoding="utf-8-sig").read()
    except UnicodeDecodeError:
        text = open(path, encoding="cp1251").read()
    lines = [l for l in text.splitlines() if l.strip() and not l.lstrip().startswith("#")]
    if len(lines) < 2:
        return None, []
    rows = list(csv.reader(lines, delimiter=";" if ";" in lines[0] else ","))
    head = [c.strip().lower() for c in rows[0]]
    cols = {}
    # özel adlar önce (discharge, charge'dan önce; soc, power'dan önce)
    for key in ("time", "discharge", "charge", "soc", "wind", "status", "dir", "power"):
        for k, c in enumerate(head):
            if k in cols.values():
                continue
            if re.search(ALIAS[key], c):
                cols[key] = k
                break
    return cols, rows[1:]


def hourly(rows, cols, fields):
    """{saat: {alan: [değerler]}}; saat = 'YYYY-MM-DD HH'."""
    out = {}
    for r in rows:
        t = _time(r[cols["time"]]) if cols["time"] < len(r) else None
        if not t:
            continue
        h = out.setdefault(t.strftime("%Y-%m-%d %H"), {f: [] for f in fields})
        for f in fields:
            if f in cols and cols[f] < len(r):
                v = r[cols[f]].strip() if f == "status" else _num(r[cols[f]])
                if v not in (None, ""):
                    h[f].append(v)
    return out


def read_scada(paths):
    hours, files = {}, []
    for p in paths:
        cols, rows = read_table(p)
        if not cols or "time" not in cols or "power" not in cols:
            files.append({"file": os.path.basename(p), "status": "tanınmadı", "columns": cols})
            continue
        hb = hourly(rows, cols, ("wind", "power", "status"))
        for k, v in hb.items():
            n = len(v["power"])
            if not n:
                continue
            ok = [s for s in v["status"] if OK_STATUS.match(s)] if v["status"] else None
            wind = sum(v["wind"]) / len(v["wind"]) if v["wind"] else None
            hours[k] = {"kwh": round(sum(v["power"]) / n, 2),  # ortalama kW × 1 saat
                        "wind": round(wind, 2) if wind is not None else None, "n": n,
                        "avail": round(len(ok) / len(v["status"]), 3) if ok is not None else None}
        files.append({"file": os.path.basename(p), "status": "ok", "columns": cols, "hours": len(hb)})
    return hours, files


def read_ems(paths):
    hours, files = {}, []
    for p in paths:
        cols, rows = read_table(p)
        if not cols or "time" not in cols or not ({"soc", "power", "charge", "discharge"} & set(cols)):
            files.append({"file": os.path.basename(p), "status": "tanınmadı", "columns": cols})
            continue
        hb = hourly(rows, cols, ("soc", "power", "charge", "discharge"))
        for k, v in hb.items():
            rec = {"soc_end": v["soc"][-1] if v["soc"] else None}
            if v["charge"] or v["discharge"]:
                nc, nd = max(len(v["charge"]), 1), max(len(v["discharge"]), 1)
                rec["charge_kwh"] = round(sum(abs(x) for x in v["charge"]) / nc, 2)
                rec["discharge_kwh"] = round(sum(abs(x) for x in v["discharge"]) / nd, 2)
            elif v["power"]:
                n = len(v["power"])
                rec["discharge_kwh"] = round(sum(x for x in v["power"] if x > 0) / n, 2)   # + deşarj (varsayım)
                rec["charge_kwh"] = round(-sum(x for x in v["power"] if x < 0) / n, 2)
            hours[k] = rec
        files.append({"file": os.path.basename(p), "status": "ok", "columns": cols, "hours": len(hb)})
    return hours, files


def quality(sc):
    """Veri kalitesi: rüzgâr varken üretim yok (olası duruş/kısıt) saatleri, negatif güç."""
    stop = [k for k, v in sc.items() if v["wind"] is not None and v["wind"] >= CUT_IN + 1 and v["kwh"] < 20]
    neg = [k for k, v in sc.items() if v["kwh"] < -5]
    return {"hours": len(sc), "wind_no_power_hours": len(stop), "wind_no_power_sample": stop[:20], "negative_power_hours": len(neg)}


def main(root=".", out="scada.json"):
    sc, fs = read_scada(sorted(glob.glob(os.path.join(root, "data", "scada", "*.csv"))))
    em, fe = read_ems(sorted(glob.glob(os.path.join(root, "data", "ems", "*.csv"))))
    res = {"note": "Yalnızca okuma; cihazlara komut gönderilmez. Saat: " + TZ_NOTE + ".",
           "status": "ok" if sc or em else "bekliyor (SCADA/EMS dosyası yok)",
           "scada": {"files": fs, "quality": quality(sc), "hours": sc},
           "ems": {"files": fe, "hours": em}}
    old = None
    try:
        with open(out, encoding="utf-8") as f:
            old = json.load(f)
    except (OSError, ValueError):
        pass
    if old == res:
        print("Değişiklik yok.")
        return 0
    with open(out, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, separators=(",", ":"))
    print(f"SCADA {len(sc)} saat, EMS {len(em)} saat; {res['status']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
