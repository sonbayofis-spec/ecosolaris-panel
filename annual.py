"""Uzun dönem yıllık üretim tahmini (P50 / P90) → annual.json

Kaynak: ERA5 yeniden analizi (Open-Meteo arşivi), saatlik 10 m ve 100 m rüzgâr + 2 m sıcaklık, tam yıllar.
Her saat panelle AYNI hesaptan geçer (telegram_report.compute: saha katsayısı ×1,14, profil, rotor eşdeğer hızı,
hava yoğunluğu, V90 güç eğrisi), sonra net verim %92.

ERA5'te yalnızca 10 m ve 100 m var; tahminlerde 80/120/180 m de var. Yalnızca 10+100 m ile kurulan profil, rotorun
üst yarısını biraz fazla buluyor: 45 günlük kayıtlı ECMWF tahmininde (data/forecast, raw) iki yolla hesap yapıldı,
10+100 m sonucu ortalama %2,3 yüksek çıktı. PROFILE_CORR bunu düzeltir.

P50: yılların ortalaması. P90 (1 yıl): P50 − 1,282·σ (σ = yıllar arası standart sapma).
P90 (10 yıl ortalaması): P50 − 1,282·σ/√10. Bu yalnızca HAVA (yıldan yıla rüzgâr) belirsizliğidir. Saha katsayısı
belirsizliği ayrıca senaryo olarak verilir (×1,05 ve ×1,25); en büyük belirsizlik odur ve gerçek üretimle daralacak.

Çalıştırma:  python annual.py            (veriyi indirir; Open-Meteo arşivi saatte istek sınırı uygular)
             python annual.py --cache D  (D klasöründeki era_YYYY.json dosyalarını kullanır/yazar)
"""
import json, math, os, statistics, sys
from datetime import datetime
from zoneinfo import ZoneInfo

import telegram_report as T

FIRST, LAST = 2001, 2025          # tam yıllar
CHUNK = 5                         # istek başına yıl
PROFILE_CORR = 1 / 1.023          # yalnızca 10+100 m profil düzeltmesi (bkz. üst açıklama)
SCEN = [1.05, 1.25]               # saha katsayısı senaryoları
Z90 = 1.2816
# Tek türbinde arıza/bakım duruşunun yıldan yıla oynaklığı (enerjiye oran). Kaggle: 3× Vestas V100 2 MW,
# 2020–2024, 15 türbin-yıl, teknik duruş kaybının standart sapması %4,7 (12.12.2026). Yalnızca P90 "duruş dahil" satırında.
AVAIL_SD = 0.047
# Tüm riskler dahil P90 (13.12.2026, ECO-11; Excel "Hassasiyet" sayfasıyla aynı): saha katsayısı ×1,05–×1,25 senaryo
# aralığı ve net verim %87–93 aralığı ≈ P5–P95 kabul edilip σ'ya çevrilir (aralık/2/1,645), rüzgâr ve duruşla karesel toplanır.
LOSS_SD = (0.93 - 0.87) / 2 / 1.645 / 0.92


def p90_all(p50, sd, scen):
    """(tek yıl, 10 yıl) tüm riskler dahil P90. 10 yılda rüzgâr ve duruş √10 ile küçülür, saha ve kayıp küçülmez."""
    site = (scen["1.25"] - scen["1.05"]) / 2 / 1.645 / p50
    one = math.sqrt((sd / p50) ** 2 + AVAIL_SD ** 2 + site ** 2 + LOSS_SD ** 2)
    ten = math.sqrt((sd / p50) ** 2 / 10 + AVAIL_SD ** 2 / 10 + site ** 2 + LOSS_SD ** 2)
    return round(p50 * (1 - Z90 * one), 1), round(p50 * (1 - Z90 * ten), 1), round(site, 4)
URL = ("https://archive-api.open-meteo.com/v1/archive?latitude=46.8932&longitude=28.6946"
       "&start_date={a}-01-01&end_date={b}-12-31&hourly=wind_speed_10m,wind_speed_100m,temperature_2m"
       "&wind_speed_unit=ms&models=era5&timezone=Europe%2FChisinau")
OUT = "annual.json"


def load(cache=None):
    """Tüm yılların saatlik verisini tek sözlükte birleştirir: time, wind_speed_10m_era5, wind_speed_100m_era5, temperature_2m_era5."""
    h = {"time": [], "wind_speed_10m_era5": [], "wind_speed_100m_era5": [], "temperature_2m_era5": []}
    for a in range(FIRST, LAST + 1, CHUNK):
        b = min(a + CHUNK - 1, LAST)
        path = os.path.join(cache, f"era_{a}.json") if cache else None
        if path and os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                d = json.load(f)
        else:
            d = T.fetch_json(URL.format(a=a, b=b), timeout=120)
            if path:
                os.makedirs(cache, exist_ok=True)
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(d, f)
        x = d["hourly"]
        h["time"] += x["time"]
        h["wind_speed_10m_era5"] += x["wind_speed_10m"]
        h["wind_speed_100m_era5"] += x["wind_speed_100m"]
        h["temperature_2m_era5"] += x["temperature_2m"]
    return h


def validate(h):
    n = len(h["time"])
    if n < 8760 * (LAST - FIRST + 1) * 0.99:
        raise ValueError(f"Saat sayısı yetersiz: {n}")
    for k in ("wind_speed_10m_era5", "wind_speed_100m_era5"):
        a = h[k]
        if sum(v is None for v in a) > 0.01 * n:
            raise ValueError(f"{k}: eksik değer çok")
        if any(v is not None and not 0 <= v <= 60 for v in a):
            raise ValueError(f"{k}: 0–60 m/s dışında")


def hourly_mwh(h, site):
    old = T.SITE
    T.SITE = site
    try:
        hub, kw = T.compute(h, "era5")
    finally:
        T.SITE = old
    return hub, [k * T.NET * PROFILE_CORR / 1000 for k in kw]


def stats(vals):
    m = statistics.fmean(vals)
    s = statistics.stdev(vals) if len(vals) > 1 else 0.0
    return m, s


def build(h):
    t = h["time"]
    hub, mwh = hourly_mwh(h, T.SITE)
    years = list(range(FIRST, LAST + 1))
    ym = {(y, m): 0.0 for y in years for m in range(1, 13)}
    yh = {y: 0 for y in years}
    yw = {y: 0.0 for y in years}
    for i, ts in enumerate(t):
        y, m = int(ts[:4]), int(ts[5:7])
        if y not in yh:
            continue
        ym[(y, m)] += mwh[i]
        yh[y] += 1
        if hub[i] is not None:
            yw[y] += hub[i]
    rows = []
    for y in years:
        e = sum(ym[(y, m)] for m in range(1, 13))
        rows.append({"year": y, "mwh": round(e, 1), "cf": round(e / (2.0 * yh[y]), 4),
                     "hub_ms": round(yw[y] / yh[y], 2), "months": [round(ym[(y, m)], 1) for m in range(1, 13)]})
    tot = [r["mwh"] for r in rows]
    p50, sd = stats(tot)
    months = []
    for m in range(1, 13):
        v = sorted(ym[(y, m)] for y in years)
        mm, ms = stats(v)
        months.append({"m": m, "p50": round(mm, 1), "p90": round(max(mm - Z90 * ms, 0), 1),
                       "min": round(v[0], 1), "max": round(v[-1], 1)})
    scen = {}
    for s in SCEN:
        _, x = hourly_mwh(h, s)
        scen[f"{s:.2f}"] = round(sum(x) / len(years), 1)
    last10 = statistics.fmean(tot[-10:])
    all1, all10, site_sd = p90_all(p50, sd, scen)
    return {
        "updated": datetime.now(ZoneInfo("Europe/Chisinau")).strftime("%Y-%m-%d %H:%M"),
        "source": f"ERA5 (Open-Meteo arşivi), {FIRST}–{LAST}, saatlik 10 m + 100 m rüzgâr, 2 m sıcaklık",
        "method": {"site": T.SITE, "net": T.NET, "profile_corr": round(PROFILE_CORR, 4), "hub": T.HUB,
                   "rated_mw": 2.0, "z90": Z90, "years": len(years)},
        "p50": round(p50, 1), "sd": round(sd, 1), "cov": round(sd / p50, 4),
        "p90_1y": round(p50 - Z90 * sd, 1), "p90_10y": round(p50 - Z90 * sd / math.sqrt(10), 1),
        "p10_1y": round(p50 + Z90 * sd, 1),
        "p90_1y_av": round(p50 * (1 - Z90 * math.hypot(sd / p50, AVAIL_SD)), 1), "avail_sd": AVAIL_SD,
        "p90_1y_all": all1, "p90_10y_all": all10, "site_sd": site_sd, "loss_sd": round(LOSS_SD, 4),
        "cf_p50": round(p50 / (2.0 * 8766), 4),
        "min": min(rows, key=lambda r: r["mwh"]), "max": max(rows, key=lambda r: r["mwh"]),
        "last10_mean": round(last10, 1),
        "scenarios": scen,
        "months": months,
        "years": [{k: r[k] for k in ("year", "mwh", "cf", "hub_ms")} for r in rows],
        "year_months": {str(r["year"]): r["months"] for r in rows},
    }


def main():
    cache = sys.argv[sys.argv.index("--cache") + 1] if "--cache" in sys.argv else None
    h = load(cache)
    validate(h)
    res = build(h)
    res["min"] = {k: res["min"][k] for k in ("year", "mwh")}
    res["max"] = {k: res["max"][k] for k in ("year", "mwh")}
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)
    print(f"P50 {res['p50']:.0f} MWh/yıl, P90(1y) {res['p90_1y']:.0f}, P90(10y) {res['p90_10y']:.0f}, "
          f"KF {res['cf_p50']:.1%}, σ {res['cov']:.1%}, senaryolar {res['scenarios']}")


if __name__ == "__main__":
    main()
