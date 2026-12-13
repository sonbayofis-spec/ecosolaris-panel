"""Gün içi BESS yeniden planlama önerisi (ECO-07) ve BESS ile önlenebilecek sapma (ECO-10 simülasyonu).

Saatlik Telegram iş akışında raporun ardından çalışır; ağdan veri çekmez, raporun yazdığı son ECMWF tahminini
(.cache/open_meteo.json) okur. Bugün için:
  1. İlk gün öncesi tahmin       data/forecast/GÜN.json (kw.e)
  2. İlk BESS planı              data/bess/GÜN.json → first
  3. Bildirilen teslim programı  data/bess/GÜN.json → notified (grid)  [bildirim saati doğrulanmadı]
  4. Güncel üretim tahmini       bu dosya → current
  5. Revize öneri                bu dosya → revised (bildirilen program değişmez; yalnızca öneri)
  6. Gerçekleşen teslim          sayaç verisi gelince (tracking) → actual, şimdilik None
Kapı kapanışı: şimdiki saatten GATE_H saat sonrasına kadar olan saatler değiştirilemez sayılır (varsayım).
Şimdiki doluluk ölçülmediği için bildirilen planın o saate kadarki doluluğu varsayılır (EMS bağlanınca gerçek SOC).

Çıktı: data/bess/intraday/GÜN.json. Güncel tahmin toplamı son kayda göre %2'den az değiştiyse dosya yazılmaz.
"""
import json, os, sys
from datetime import datetime

import bess
import mdtime
from margin import eur_mdl

TZ = bess.TZ
CACHE = os.path.join(".cache", "open_meteo.json")
OUT = os.path.join("data", "bess", "intraday")
GATE_H = 1              # şimdiki saatten sonra değiştirilemeyen saat sayısı (varsayım; piyasa kuralı doğrulanmadı)
PENALTY_EUR = 30.0      # bildirimden sapma cezası, EUR/MWh (varsayım; dengesizlik fiyatı doğrulanmadı)
MIN_CHANGE = 0.02


def current_wind(h, day):
    """Güncel ECMWF tahmininden günün saatlik net üretimi (MWh), günün gerçek saatleri sırayla; yetersizse None."""
    import telegram_report as tr
    if not h.get("wind_speed_100m_" + tr.MODELS["e"]):
        return None
    _, kw = tr.compute(h, tr.MODELS["e"])
    idx = mdtime.day_index(h["time"], day)
    if len(idx) != mdtime.hours_in_day(day):
        return None
    return [max(kw[i], 0.0) * tr.NET / 1000.0 for i in idx]


def revise(rec, wind_now, start, rate, penalty_eur=PENALTY_EUR):
    """rec: data/bess/GÜN.json. start: ilk değiştirilebilir saat (sıra numarası). Öneri ve sapma özetini döndürür."""
    nt = rec.get("notified") or rec
    c0, d0, target = nt["charge"], nt["discharge"], nt["grid"]
    price = rec["price"]
    n = len(target)
    ec = bess.RTE ** 0.5
    # Hiçbir şey yapılmazsa: bildirilen batarya programı aynen uygulanır, ama şarj rüzgârı, deşarj bataryadaki enerjiyi aşamaz
    keep_c, keep_d, s, socs = [], [], 0.0, []
    for h in range(n):
        c = min(c0[h], max(wind_now[h], 0.0))
        s += c * ec
        d = min(d0[h], s * ec)
        s -= d / ec
        keep_c.append(c); keep_d.append(d); socs.append(s)
    keep_grid = [wind_now[h] - keep_c[h] + keep_d[h] for h in range(n)]
    soc = socs[start - 1] if start > 0 else 0.0
    used = sum(keep_c[h] * ec for h in range(start))
    r = bess.plan_revise(wind_now[start:], price[start:], target[start:], soc0=max(soc, 0.0),
                         penalty=penalty_eur * rate, cycle_left=bess.E_MWH * bess.USABLE - used)
    if r is None:
        return None
    c, d, grid = r
    rev_grid = keep_grid[:start] + grid
    dev = lambda g: sum(abs(g[h] - target[h]) for h in range(start, n))
    rev = lambda g: sum(g[h] * price[h] for h in range(start, n))
    return {
        "from_index": start, "hours": rec.get("hours"),
        "charge": [round(x, 3) for x in keep_c[:start] + c], "discharge": [round(x, 3) for x in keep_d[:start] + d],
        "grid": [round(x, 3) for x in rev_grid],
        "deviation_keep_mwh": round(dev(keep_grid), 3), "deviation_revised_mwh": round(dev(rev_grid), 3),
        "avoided_mwh": round(dev(keep_grid) - dev(rev_grid), 3),
        "revenue_keep_mdl": round(rev(keep_grid)), "revenue_revised_mdl": round(rev(rev_grid)),
        "penalty_eur": penalty_eur, "gate_h": GATE_H,
    }


def main(now=None):
    now = now or datetime.now(TZ)
    day = now.date().isoformat()
    rec = bess.load_json(os.path.join(bess.OUT_DIR, f"{day}.json"))
    if not rec or not rec.get("grid"):
        print(f"{day}: BESS planı yok.")
        return 0
    cache = bess.load_json(CACHE)
    if not cache:
        print("Güncel tahmin önbelleği yok.")
        return 0
    wind = current_wind(cache["hourly"], day)
    if not wind or len(wind) != len(rec["grid"]):
        print(f"{day}: güncel tahminde gün eksik.")
        return 0
    hours = mdtime.local_hours(day) if len(wind) == mdtime.hours_in_day(day) else list(range(len(wind)))
    # şimdiki saatin sıra numarası (yaz saati gününde etiket değil sıra)
    t0 = mdtime.day_start_utc(day)
    idx = int((now.astimezone(t0.tzinfo) - t0).total_seconds() // 3600)
    start = min(max(idx + 1 + GATE_H, 0), len(wind))
    path = os.path.join(OUT, f"{day}.json")
    old = bess.load_json(path) or {}
    prev = old.get("current", {}).get("wind")
    if prev and abs(sum(wind) - sum(prev)) <= MIN_CHANGE * max(sum(prev), 1e-6) and old.get("revised", {}).get("from_index", 99) >= start - 3:
        print(f"{day}: güncel tahmin %{MIN_CHANGE * 100:.0f}'den az değişti, yazılmadı.")
        return 0
    rv = revise(rec, wind, start, eur_mdl())
    if rv is None:
        print(f"{day}: çözüm bulunamadı.")
        return 0
    fc = bess.load_json(os.path.join(bess.FC_DIR, f"{day}.json")) or {}
    out = {
        "date": day, "updated": now.strftime("%Y-%m-%dT%H:%M"), "simulation": True, "hours": hours,
        "day_ahead": {"issued": fc.get("issued"), "wind": rec.get("wind")},
        "first": rec.get("first"), "notified": rec.get("notified"),
        "current": {"source_saved": cache.get("saved"), "wind": [round(x, 3) for x in wind]},
        "revised": rv, "actual": None,
        "note": "Öneri: bildirilen program değiştirilmez. Kapı kapanışı, ceza ve bildirim saati varsayım.",
    }
    os.makedirs(OUT, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    print(f"{day}: {start}. saatten itibaren öneri; sapma {rv['deviation_keep_mwh']} → {rv['deviation_revised_mwh']} MWh.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
