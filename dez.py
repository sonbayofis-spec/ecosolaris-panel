"""Moldelectrica dengesizlik fiyatları (DEZ, "Prețurile DEZ") → data/dez/YYYY-MM.json ve dez.json (özet).

Kaynak: https://moldelectrica.md/ro/electricity/dis_prices . Sayfa veriyi
  /utils/archive3.php?id=-3&date1=YYYY-MM-DD&date2=YYYY-MM-DD   (düz metin, en çok 7 gün)
  /utils/archive3.php?id=3&date1=..&date2=..&lang=ro            ("Export" düğmesi, zip içinde CSV)
adreslerinden okur. Satır: "2026-12-12 10:00-11:00;-7933.33;20.95" = Moldova saati aralığı; tek dengesizlik fiyatı
(MDL/MWh, ANRE 853 md. 225/236/238); sistem dengesizliği (MWh, artı = sistemde fazla enerji). Fiyat ve dengesizlik
0,00;0,00 olan saat henüz hesaplanmamış demektir, boş sayılır. Yaz saati günleri (Mart/Ekim geçişi) arşivde yoktur.

Fiyatlar OPERATİF ve TAHMİNİDİR ("Prețul operativ are caracter estimativ"); nihai uzlaştırma fiyatı sonradan değişebilir.
Sistem fazlayken fiyat ≈ −8.000 (yazın −10.000), açıkken +5.344 ya da +8.000 MDL/MWh; gün öncesi fiyatla ilgisi zayıftır.

Erişim: Moldelectrica GitHub sunucularına 403 veriyor (grid_log.py ile görüldü). Bu yüzden üç yol var:
  1. Sayfadaki "Export" ile inen CSV'yi (zip'ten çıkarıp) GitHub web "Upload files" ile data/dez/ klasörüne yükle;
     takip.yml çalışır ve bu betik dosyayı aylık JSON'a işler (aynı saat iki kez gelirse sonraki geçerli).
  2. Kendi bilgisayarında: python dez.py --fetch 2026-12-01 2026-12-13
  3. İş akışı her gün son 10 günü çekmeyi dener (continue-on-error); 403 alırsa yalnızca yüklenen dosyaları işler.

Özet (dez.json): son STATS_DAYS günde, saatlik OPEM − trader payı ile birlikte, 1 MWh fazla/eksik teslimin ortalama
bedeli. bess_intraday ve imbalance bunu kullanır. Sapma bedeli = (gerçek − program) × (gün öncesi net fiyat − DEZ).
"""
import csv, glob, hashlib, io, json, os, sys, urllib.request, zipfile
from datetime import date, datetime, timedelta

import mdtime
from margin import SPREAD_EUR, eur_mdl

DIR = os.path.join("data", "dez")
PRICE_DIR = os.path.join("data", "prices")
SUMMARY = "dez.json"
REV_FILE = "revisions.json"     # MD_DEZ_REV: değişen operatif fiyatların eski/yeni değeri (silinmez)
SEEN_FILE = "processed.json"    # işlenmiş yükleme dosyalarının özeti: aynı dosya ikinci kez uygulanmaz
URL = "https://moldelectrica.md/utils/archive3.php?id=-3&date1={a}&date2={b}"
STATS_DAYS = 30
# dez.json yoksa ya da yeterli gün yoksa kullanılan değerler (23.10–13.12.2026, 1.211 saat, OPEM − 15 EUR, 20,19 MDL/EUR):
# yalnızca maliyet sayılır (sistemle ters yönde sapma gelir getirir ama buna güvenilmez).
FALLBACK = {"surplus_cost_eur": 242.0, "short_cost_eur": 39.0}
MIN_HOURS = 120


def parse(text):
    """Düz metin ya da Export CSV'si → {(gün, 'HH'): (fiyat, sistem_mwh)}. Başlık, BOM ve ondalık virgül tolere edilir."""
    out = {}
    for row in csv.reader(io.StringIO(text.lstrip("﻿")), delimiter=";"):
        if len(row) < 3 or len(row[0]) < 13 or not row[0][:4].isdigit():
            continue
        try:
            day = date.fromisoformat(row[0][:10]).isoformat()
            hh = int(row[0][11:13])
            p = float(row[1].replace(",", ".").replace(" ", ""))
            i = float(row[2].replace(",", ".").replace(" ", ""))
        except ValueError:
            continue
        if not 0 <= hh <= 23 or abs(p) > 50000:
            continue
        if p == 0 and i == 0:
            continue  # henüz hesaplanmamış saat
        out[(day, f"{hh:02d}")] = (p, i)
    return out


def read_file(path):
    if path.lower().endswith(".zip"):
        with zipfile.ZipFile(path) as z:
            return "".join(read_bytes(z.read(n)) for n in z.namelist() if n.lower().endswith(".csv"))
    with open(path, "rb") as f:
        return read_bytes(f.read())


def read_bytes(b):
    for enc in ("utf-8-sig", "cp1250", "cp1251"):
        try:
            return b.decode(enc)
        except UnicodeDecodeError:
            pass
    return b.decode("latin-1")


def month_path(day):
    return os.path.join(DIR, day[:7] + ".json")


def load_month(ym):
    try:
        with open(os.path.join(DIR, ym + ".json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def store(rows, src="", at=None):
    """rows: parse() çıktısı. Aylık dosyalara yazar: {gün: {"p": [24], "i": [24]}} (eksik saat null). Değişen gün sayısı.

    Daha önce dolu bir saatin fiyatı ya da dengesizliği değişirse (Moldelectrica düzeltmesi) eski ve yeni değer
    revisions.json'a eklenir (MD_DEZ_REV); kayıt silinmez."""
    by_month = {}
    for (day, hh), v in rows.items():
        by_month.setdefault(day[:7], {}).setdefault(day, {})[hh] = v
    changed, revs = 0, []
    at = at or datetime.now(mdtime.TZ).strftime("%Y-%m-%dT%H:%M")
    for ym, days in sorted(by_month.items()):
        cur = load_month(ym)
        for day, hours in days.items():
            if mdtime.hours_in_day(day) != 24:
                continue  # yaz saati günü: arşiv vermiyor, 25 saatlik etiket ayrılamaz
            rec = cur.get(day) or {"p": [None] * 24, "i": [None] * 24}
            rec = {"p": list(rec["p"]), "i": list(rec["i"])}
            for hh, (p, i) in hours.items():
                h = int(hh)
                op, oi = rec["p"][h], rec["i"][h]
                if op is not None and (op, oi) != (p, i):
                    revs.append({"day": day, "h": h, "p_old": op, "p_new": p, "i_old": oi, "i_new": i, "at": at, "src": src})
                rec["p"][h], rec["i"][h] = p, i
            if cur.get(day) != rec:
                cur[day] = rec
                changed += 1
        os.makedirs(DIR, exist_ok=True)
        with open(os.path.join(DIR, ym + ".json"), "w", encoding="utf-8") as f:
            json.dump(dict(sorted(cur.items())), f, ensure_ascii=False, separators=(",", ":"))
    if revs:
        log = load_json(os.path.join(DIR, REV_FILE), [])
        log.extend(revs)
        with open(os.path.join(DIR, REV_FILE), "w", encoding="utf-8") as f:
            json.dump(log, f, ensure_ascii=False, indent=0)
    return changed


def load_json(p, default):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def revisions():
    return load_json(os.path.join(DIR, REV_FILE), [])


def day_prices(day):
    """Günün 24 saatlik DEZ fiyatı (MDL/MWh, eksik saat None) ya da None."""
    rec = load_month(day[:7]).get(day)
    return rec["p"] if rec else None


def fetch(d1, d2, timeout=30):
    """Moldelectrica'dan [d1, d2] aralığını 7 günlük parçalarla çeker. GitHub sunucularından 403 beklenir."""
    rows, d = {}, d1
    while d <= d2:
        e = min(d + timedelta(days=6), d2)
        req = urllib.request.Request(URL.format(a=d.isoformat(), b=e.isoformat()), headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            rows.update(parse(r.read().decode("utf-8", "replace")))
        d = e + timedelta(days=1)
    return rows


def opem_net(day, spread):
    try:
        with open(os.path.join(PRICE_DIR, f"{day}.json"), encoding="utf-8") as f:
            p = json.load(f)
    except (OSError, ValueError):
        return None
    return [x - spread for x in p] if len(p) == 24 else None


def stats(days=STATS_DAYS, today=None):
    """Son `days` günde DEZ ile OPEM net fiyatının karşılaştırması. 1 MWh fazla teslimin bedeli DA − DEZ, eksiğin DEZ − DA."""
    rate = eur_mdl()
    spread = SPREAD_EUR * rate
    today = today or datetime.now(mdtime.TZ).date()
    n = {"long": [], "short": []}
    costs_up, costs_dn, h_long = [], [], {}
    first = last = None
    for k in range(days, 0, -1):
        d = (today - timedelta(days=k)).isoformat()
        dez, da = day_prices(d), opem_net(d, spread)
        if not dez or not da:
            continue
        rec = load_month(d[:7]).get(d)
        for h in range(24):
            if dez[h] is None:
                continue
            first, last = first or d, d
            side = "long" if (rec["i"][h] or 0) > 0 else "short"
            n[side].append((dez[h], da[h]))
            costs_up.append(da[h] - dez[h]); costs_dn.append(dez[h] - da[h])
            h_long.setdefault(h, []).append(side == "long")
    hours = len(costs_up)
    if hours == 0:
        return {"hours": 0}
    mean = lambda xs: sum(xs) / len(xs) if xs else None
    r2 = lambda x: None if x is None else round(x / rate, 1)
    side = {}
    for s, xs in n.items():
        side[s] = {"share_pct": round(100 * len(xs) / hours, 1), "dez_mdl": round(mean([a for a, _ in xs]) or 0),
                   "da_net_mdl": round(mean([b for _, b in xs]) or 0)}
    return {
        "from": first, "to": last, "hours": hours, "eur_mdl": round(rate, 4), "spread_eur": SPREAD_EUR,
        "side": side,
        # ortalama (gelir ve gider birlikte): artı = maliyet
        "surplus_mean_eur": r2(mean(costs_up)), "short_mean_eur": r2(mean(costs_dn)),
        # yalnızca maliyet (sapmanın gelir getirdiği saatler 0): planlamada temkinli ceza
        "surplus_cost_eur": r2(mean([max(x, 0) for x in costs_up])), "short_cost_eur": r2(mean([max(x, 0) for x in costs_dn])),
        "long_share_by_hour_pct": [round(100 * sum(v) / len(v)) if (v := h_long.get(h)) else None for h in range(24)],
    }


def penalties():
    """(fazla, eksik) EUR/MWh sapma bedeli: dez.json özetinden; yetersizse FALLBACK. Gün içi plan cezası olarak kullanılır."""
    try:
        with open(SUMMARY, encoding="utf-8") as f:
            s = json.load(f).get("stats") or {}
    except (OSError, ValueError):
        s = {}
    if (s.get("hours") or 0) >= MIN_HOURS and s.get("surplus_cost_eur") is not None:
        return s["surplus_cost_eur"], s["short_cost_eur"], "dez"
    return FALLBACK["surplus_cost_eur"], FALLBACK["short_cost_eur"], "varsayilan"


def main(argv):
    # Yüklenen dosyalar yalnızca ilk görüldüklerinde uygulanır (içerik özetiyle); böylece eski bir CSV, sonradan çekilen
    # düzeltilmiş değerin üzerine her çalışmada yeniden yazılmaz.
    seen_p = os.path.join(DIR, SEEN_FILE)
    seen = load_json(seen_p, {})
    ch, seen_new = 0, dict(seen)
    for p in sorted(glob.glob(os.path.join(DIR, "*.csv")) + glob.glob(os.path.join(DIR, "*.zip"))):
        with open(p, "rb") as f:
            h = hashlib.sha1(f.read()).hexdigest()
        name = os.path.basename(p)
        if seen.get(name) == h:
            continue
        got = parse(read_file(p))
        print(f"{name}: {len(got)} saat")
        ch += store(got, src=name) if got else 0
        seen_new[name] = h
    if seen_new != seen:
        os.makedirs(DIR, exist_ok=True)
        with open(seen_p, "w", encoding="utf-8") as f:
            json.dump(dict(sorted(seen_new.items())), f, ensure_ascii=False, indent=0)
    if "--fetch" in argv:
        rest = [a for a in argv if a != "--fetch"]
        d2 = date.fromisoformat(rest[1]) if len(rest) > 1 else datetime.now(mdtime.TZ).date()
        d1 = date.fromisoformat(rest[0]) if rest else d2 - timedelta(days=10)
        try:
            got = fetch(d1, d2)
            print(f"Moldelectrica: {len(got)} saat")
            ch += store(got, src="moldelectrica") if got else 0
        except Exception as e:  # 403 (GitHub), ağ hatası: yüklenen dosyalarla devam
            print(f"Moldelectrica'dan alınamadı: {e}")
    s = stats()
    old = {}
    try:
        with open(SUMMARY, encoding="utf-8") as f:
            old = json.load(f)
    except (OSError, ValueError):
        pass
    out = {"source": "Moldelectrica, Prețurile DEZ (operatif, tahmini)", "stats_days": STATS_DAYS, "stats": s}
    if {k: v for k, v in old.items() if k != "updated"} != out:
        out = {"updated": datetime.now(mdtime.TZ).strftime("%Y-%m-%dT%H:%M"), **out}
        with open(SUMMARY, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    print(f"{ch} gün güncellendi; özet {s.get('hours', 0)} saat.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
