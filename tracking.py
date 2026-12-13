"""Ecosolaris tahmin ↔ gerçek üretim takibi.

Girdiler
  actual.csv          saatlik (ya da 30/15 dk) gerçek üretim, kWh. Sütunlar: saat (yerel, aralığın başı), kwh.
                      Örnek:  2026-11-02 14:00,812.5   (ayraç , ya da ;  — ; kullanılırsa ondalık virgüldür)
  data/meter/*.csv    sayaç/operatör dosyaları (aynı biçim, ay ay ayrı dosya olabilir). actual.csv ile birleştirilir;
                      aynı saat iki dosyada varsa ada göre sonraki dosya geçerlidir (düzeltme dosyası "_duzeltme" gibi
                      sonra gelen bir adla yüklenebilir). Sütun kW ise (ortalama güç) aralık süresiyle kWh'e çevrilir.
  downtime.csv        duruş/bakım kaydı: baslangic,bitis,neden (yerel saat). Bu saatler karşılaştırmadan ve
                      kalibrasyondan çıkarılır; kayıtlı tahmine göre kaçan üretim tahmin edilir.
  data/forecast/*.json  forecast_log.py'nin her sabah kaydettiği gün öncesi tahminler (kW)
  OPEM PZU fiyatları  https://www.opem.md/tranzactionare-rezultate/RezultatePZU/export/csv?Data=YYYY-MM-DD
                      (yalnızca gerçek üretimi olan günler için indirilir, data/prices/ altında saklanır)

Çıktı: tracking.json  (panel okur)

Hata = tahmin − gerçek. Artı: tahmin fazla (bildirilen üretim gerçekleşmedi, eksik/deficit sapma),
eksi: tahmin az (gerçek üretim bildirilenden fazla, fazla/surplus sapma).
"Referans maliyet" sapmanın PZU saatlik fiyatıyla çarpımıdır; gerçek dengeleme fiyatı değildir.
"""
import argparse, csv, glob, io, json, math, os, random, re, sys, urllib.request
from collections import defaultdict
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

CAP_KW = 2000.0
TZ = ZoneInfo("Europe/Chisinau")
MODELS = ["e", "i", "g"]
PZU = "https://www.opem.md/tranzactionare-rezultate/RezultatePZU/export/csv?Data={d}&lang=ro"


def parse_time(s):
    s = s.strip().replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%d.%m.%Y %H:%M", "%d.%m.%Y %H:%M:%S", "%d/%m/%Y %H:%M"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            pass
    return None


def read_actual(path):
    """Saat başına toplam kWh döndürür: {(tarih, 'SS'): kwh}. Eksik aralıklı saatler atlanır."""
    if not os.path.exists(path):
        return {}, 0
    try:
        text = open(path, encoding="utf-8-sig").read()
    except UnicodeDecodeError:
        text = open(path, encoding="cp1251").read()  # Moldova/Romanya Excel dışa aktarımları
    lines = [l for l in text.splitlines() if l.strip() and not l.lstrip().startswith("#")]
    if not lines:
        return {}, 0
    semi = ";" in lines[0]
    rows = list(csv.reader(lines, delimiter=";" if semi else ","))
    head = [c.strip().lower() for c in rows[0]]
    tcol, vcol, scale, power = 0, 1, 1.0, False
    for k, c in enumerate(head):
        if re.search(r"time|saat|zaman|data|date|ora", c):
            tcol = k
        if re.search(r"kwh|mwh|uretim|üretim|energy|energ", c):
            vcol = k
            if "mwh" in c:
                scale = 1000.0
    if not any(re.search(r"kwh|mwh|uretim|üretim|energy|energ", c) for c in head):
        for k, c in enumerate(head):  # yalnızca güç sütunu varsa (kW, MW): ortalama güç × aralık süresi
            if re.search(r"(^|[^a-z])(kw|mw)([^a-z]|$)|putere|power|güç", c):
                vcol, power = k, True
                scale = 1000.0 if re.search(r"(^|[^a-z])mw([^a-z]|$)", c) else 1.0
    body = rows[1:] if parse_time(rows[0][tcol]) is None else rows
    cell = defaultdict(list)
    for r in body:
        if len(r) <= max(tcol, vcol):
            continue
        t = parse_time(r[tcol])
        v = r[vcol].strip()
        v = v.replace(",", ".") if semi else v.replace(",", "")
        try:
            kwh = float(v) * scale
        except ValueError:
            continue
        if t is None or not math.isfinite(kwh):
            continue
        cell[(t.strftime("%Y-%m-%d"), t.strftime("%H"))].append((t.minute, kwh))
    out, skipped = {}, 0
    for key, items in cell.items():
        mins = sorted({m for m, _ in items})
        step = 60 if len(mins) == 1 else min(b - a for a, b in zip(mins, mins[1:]))
        if len(items) == 60 // max(step, 1) and len(mins) == len(items):
            out[key] = sum(k for _, k in items) * (step / 60 if power else 1)
        else:
            skipped += 1
    return out, skipped


def read_meter(actual_path, meter_dir):
    """actual.csv ve data/meter/*.csv birleşimi. Aynı saat birden çok dosyadaysa ada göre sonraki dosya geçerli.
    Döner: (saatlik kWh, atlanan eksik saat, kaynak özeti)."""
    paths = [actual_path] + sorted(glob.glob(os.path.join(meter_dir, "*.csv")))
    out, skipped, files, over = {}, 0, [], 0
    for p in paths:
        got, sk = read_actual(p)
        skipped += sk
        if not got:
            continue
        over += sum(1 for k in got if k in out and abs(out[k] - got[k]) > 0.05)
        out.update(got)
        days = sorted({d for d, _ in got})
        files.append({"file": os.path.basename(p), "hours": len(got), "from": days[0], "to": days[-1]})
    return out, skipped, {"files": files, "overridden_hours": over}


def read_downtime(path):
    """downtime.csv: baslangic,bitis,neden. Döner: [(başlangıç, bitiş, neden)], yerel saat."""
    if not os.path.exists(path):
        return []
    lines = [l for l in open(path, encoding="utf-8-sig").read().splitlines() if l.strip() and not l.lstrip().startswith("#")]
    out = []
    for r in csv.reader(lines, delimiter=";" if lines and ";" in lines[0] else ","):
        if len(r) < 2:
            continue
        a, b = parse_time(r[0]), parse_time(r[1])
        if a is None or b is None or b <= a:
            continue
        out.append((a, b, ",".join(r[2:]).strip()))
    return out


def down_hours(events):
    """Duruşla kesişen her saat: {(tarih, 'SS')}. Saatin bir kısmı bile duruştaysa saat çıkarılır."""
    hrs = set()
    for a, b, _ in events:
        t = a.replace(minute=0, second=0)
        while t < b:
            hrs.add((t.strftime("%Y-%m-%d"), t.strftime("%H")))
            t += timedelta(hours=1)
    return hrs


SITES = [round(0.80 + 0.01 * k, 2) for k in range(71)]  # 0,80 … 1,50


def raw_kw(raw, site):
    """Kayıtlı ham ECMWF verisini (fc['raw']['e']) verilen saha katsayısıyla panelin hesabından geçirir (kW)."""
    import telegram_report as T
    n = len(raw.get("100m") or [])
    h = {"time": list(range(n))}
    for lvl in ("10m", "80m", "100m", "120m", "180m"):
        if raw.get(lvl):
            h[f"wind_speed_{lvl}_x"] = raw[lvl]
    if raw.get("temp"):
        h["temperature_2m_x"] = raw["temp"]
    old = T.SITE
    T.SITE = site
    try:
        return T.compute(h, "x")[1]
    finally:
        T.SITE = old


def calibrate(days, min_days=14, boot=400):
    """days: [(fc_kwh_by_site [len SITES], actual_kwh)] gün başına. Gerçek toplamı tutturan katsayı, günlerden
    yeniden örneklemeyle P10–P90 aralığı. Yalnızca öneridir, hesaba otomatik uygulanmaz."""
    if not days:
        return None
    def solve(sel):
        fc = [sum(d[0][k] for d in sel) for k in range(len(SITES))]
        act = sum(d[1] for d in sel)
        if act <= 0:
            return None
        for k in range(1, len(SITES)):
            if fc[k] >= act:
                lo, hi = fc[k - 1], fc[k]
                return SITES[k - 1] + (SITES[k] - SITES[k - 1]) * ((act - lo) / (hi - lo) if hi > lo else 0)
        return None  # aralık dışında (0,80 altı ya da 1,50 üstü)
    best = solve(days)
    rng = random.Random(1)
    bs = sorted(x for x in (solve([rng.choice(days) for _ in days]) for _ in range(boot)) if x is not None)
    q = lambda p: round(bs[min(len(bs) - 1, int(p * len(bs)))], 3) if bs else None
    k114 = SITES.index(1.14)
    fc114 = sum(d[0][k114] for d in days)
    act = sum(d[1] for d in days)
    return {"days": len(days), "min_days": min_days, "ready": len(days) >= min_days and best is not None,
            "site": round(best, 3) if best else None, "p10": q(0.10), "p90": q(0.90), "current": 1.14,
            "actual_mwh": round(act / 1000, 3), "forecast_mwh_114": round(fc114 / 1000, 3),
            "ratio_114": round(act / fc114, 3) if fc114 > 0 else None}


def fetch_pzu(date):
    """OPEM PZU sonucunu indirir: (fiyatlar MDL/MWh, hacimler MWh) ya da None. Saat sayısı 23–25 olabilir (saat dilimi günleri)."""
    try:
        req = urllib.request.Request(PZU.format(d=date), headers={"User-Agent": "ecosolaris-panel"})
        txt = urllib.request.urlopen(req, timeout=60).read().decode("utf-8-sig")
        prices, vols, on = [], [], False
        for r in csv.reader(io.StringIO(txt)):
            if r and r[0].strip() == "Interval":
                on = True
                continue
            if on and r and r[0].strip().isdigit():
                prices.append(float(r[1].replace(",", "")))
                try:
                    vols.append(float(r[2].replace(",", "")))
                except (IndexError, ValueError):
                    vols.append(None)
        if len(prices) < 23:
            return None
        return prices, vols
    except Exception as e:
        print(f"PZU fiyatı alınamadı ({date}): {e}", file=sys.stderr)
        return None


def save_volumes(date, vols, vol_dir):
    if vol_dir and vols and all(v is not None for v in vols):
        os.makedirs(vol_dir, exist_ok=True)
        json.dump(vols, open(os.path.join(vol_dir, f"{date}.json"), "w", encoding="utf-8"))


def load_prices(date, price_dir, fetch=True, vol_dir=None):
    path = os.path.join(price_dir, f"{date}.json")
    if os.path.exists(path):
        return json.load(open(path, encoding="utf-8"))
    if not fetch:
        return None
    got = fetch_pzu(date)
    if not got:
        return None
    prices, vols = got
    os.makedirs(price_dir, exist_ok=True)
    json.dump(prices, open(path, "w", encoding="utf-8"))
    save_volumes(date, vols, vol_dir)
    return prices


def stats(pairs):
    """pairs: [(tahmin_kwh, gercek_kwh)]"""
    n = len(pairs)
    if not n:
        return None
    d = [f - a for f, a in pairs]
    fs, as_ = sum(f for f, _ in pairs), sum(a for _, a in pairs)
    return {"n": n, "forecast_mwh": round(fs / 1000, 3), "actual_mwh": round(as_ / 1000, 3),
            "bias_pct": round((fs / as_ - 1) * 100, 1) if as_ > 0 else None,
            "bias_kwh": round(sum(d) / n, 1), "mae_kwh": round(sum(map(abs, d)) / n, 1),
            "rmse_kwh": round(math.sqrt(sum(x * x for x in d) / n), 1),
            "nmae_pct": round(sum(map(abs, d)) / n / CAP_KW * 100, 2),
            "over_h": sum(1 for x in d if x > 0), "under_h": sum(1 for x in d if x < 0)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--actual", default="actual.csv")
    ap.add_argument("--forecast-dir", default=os.path.join("data", "forecast"))
    ap.add_argument("--price-dir", default=os.path.join("data", "prices"))
    ap.add_argument("--out", default="tracking.json")
    ap.add_argument("--meter-dir", default=os.path.join("data", "meter"))
    ap.add_argument("--downtime", default="downtime.csv")
    ap.add_argument("--no-fetch", action="store_true", help="OPEM fiyatlarını indirme")
    a = ap.parse_args()

    actual, skipped, src = read_meter(a.actual, a.meter_dir)
    events = read_downtime(a.downtime)
    down = down_hours(events)
    lost = defaultdict(float)  # (tarih, SS) → kayıtlı tahmine göre kaçan üretim, kWh
    pairs = {m: [] for m in MODELS + ["m"]}
    days, cal_days, excl = [], [], 0
    cost = {"hours": 0, "abs_mwh": 0.0, "cost_mdl": 0.0, "over_mdl": 0.0, "under_mdl": 0.0, "dez_hours": 0, "dez_cost_mdl": 0.0}
    try:  # Moldelectrica tek dengesizlik fiyatı (dez.py); yoksa yalnızca OPEM referansı
        import dez
        from margin import SPREAD_EUR, eur_mdl
        spread = SPREAD_EUR * eur_mdl()
    except Exception:
        dez = None
    for fp in sorted(glob.glob(os.path.join(a.forecast_dir, "*.json"))):
        fc = json.load(open(fp, encoding="utf-8"))
        date, net = fc["delivery"], fc.get("net", 0.92)
        # Ekim'de 03:00 iki kez yaşanır; actual.csv bu iki saati ayıramadığı için o saat karşılaştırılmaz.
        dup = {t[:2] for t in fc["times"] if fc["times"].count(t) > 1}
        if "e" in fc.get("kw", {}):
            for k, t in enumerate(fc["times"]):
                if (date, t[:2]) in down and t[:2] not in dup and k < len(fc["kw"]["e"]):
                    lost[(date, t[:2])] = fc["kw"]["e"][k] * net
        hours = [(k, t[:2]) for k, t in enumerate(fc["times"])
                 if (date, t[:2]) in actual and t[:2] not in dup and (date, t[:2]) not in down]
        excl += sum(1 for t in fc["times"] if (date, t[:2]) in actual and (date, t[:2]) in down)
        if not hours:
            continue
        prices = load_prices(date, a.price_dir, fetch=not a.no_fetch)
        dz = dez.day_prices(date) if dez else None
        day = {"date": date, "n": len(hours), "actual_mwh": round(sum(actual[(date, hh)] for _, hh in hours) / 1000, 3),
               "late": bool(fc.get("late"))}  # teklif kapanışından (09:30) sonra alınmış kayıt mı
        if any(d == date for d, _ in down):
            day["down"] = True
        raw = (fc.get("raw") or {}).get("e")
        if raw and raw.get("100m") and len(raw["100m"]) == len(fc["times"]):
            sel = [k for k, _ in hours]
            per = [sum(raw_kw(raw, st)[k] for k in sel) * net for st in SITES]
            cal_days.append((per, sum(actual[(date, hh)] for _, hh in hours)))
        day_pairs = {m: [] for m in MODELS + ["m"]}
        for k, hh in hours:
            act = actual[(date, hh)]
            f = {m: fc["kw"][m][k] * net for m in MODELS if m in fc["kw"]}
            if f:
                f["m"] = sum(f.values()) / len(f)
            for m, v in f.items():
                pairs[m].append((v, act)); day_pairs[m].append((v, act))
            if "e" in f and prices and k < len(prices):
                err = (f["e"] - act) / 1000
                c = abs(err) * prices[k]
                cost["hours"] += 1; cost["abs_mwh"] += abs(err); cost["cost_mdl"] += c
                cost["over_mdl" if err > 0 else "under_mdl"] += c
                if dz and k < len(dz) and dz[k] is not None and len(prices) == 24:
                    # sapma (gerçek − tahmin) × (OPEM − trader payı − DEZ): tahmin programmış gibi dengesizlik bedeli
                    cost["dez_hours"] += 1; cost["dez_cost_mdl"] += -err * (prices[k] - spread - dz[k])
        for m in MODELS + ["m"]:
            s = stats(day_pairs[m])
            if s:
                day[m] = s["forecast_mwh"]
                day["nmae_" + m] = s["nmae_pct"]
        days.append(day)

    ev = []
    for st, en, why in events:
        hs = down_hours([(st, en, why)])
        known = [lost[h] for h in hs if h in lost]
        ev.append({"from": st.strftime("%Y-%m-%dT%H:%M"), "to": en.strftime("%Y-%m-%dT%H:%M"), "reason": why,
                   "hours": round((en - st).total_seconds() / 3600, 2),
                   "lost_mwh": round(sum(known) / 1000, 3) if known else None, "lost_hours": len(known)})
    downtime = {"events": len(ev), "hours": round(sum(e["hours"] for e in ev), 2),
                "lost_mwh": round(sum(lost.values()) / 1000, 3), "excluded_hours": excl, "list": ev[-20:]}

    summary = {m: s for m in MODELS + ["m"] if (s := stats(pairs[m]))}
    best = min((m for m in MODELS if m in summary), key=lambda m: summary[m]["nmae_pct"], default=None)
    out = {"updated": datetime.now(TZ).strftime("%Y-%m-%dT%H:%M"), "capacity_kw": CAP_KW,
           "hours": summary.get("e", {}).get("n", 0), "skipped_partial_hours": skipped,
           "late_days": sum(1 for d in days if d.get("late")),
           "summary": summary, "best": best, "days": days[-30:],
           "ref_cost": {k: round(v, 1) if isinstance(v, float) else v for k, v in cost.items()},
           "sources": src, "downtime": downtime, "calibration": calibrate(cal_days)}
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    print(json.dumps({k: out[k] for k in ("updated", "hours", "skipped_partial_hours", "best", "calibration")}, ensure_ascii=False))
    print(json.dumps({"downtime": {k: downtime[k] for k in ("events", "hours", "lost_mwh", "excluded_hours")}}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
