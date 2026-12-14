"""Santral operasyonları kabul testi için ÖRNEK (simülasyon) veri üretir. Gerçek sayaç, onaylı program ya da fatura
gelmeden hesap akışını uçtan uca denemek içindir; çıktılar her yerde "Simülasyon" olarak işaretlenir.

Girdi: data/sim/era5_YYYY-MM.json (Open-Meteo ERA5 yeniden analizi, saha koordinatı; 10 m + 100 m rüzgâr, 2 m sıcaklık).
ERA5, sahanın "gerçekleşen" rüzgârı yerine kullanılır ve panelle aynı hesaptan geçer (telegram_report.compute,
×1,14 saha, %92 net, annual.PROFILE_CORR). Bu bir ölçüm değildir: ERA5 düzgündür, gerçek sapma daha büyük olabilir.

Çıktı (hepsi data/sim/ altında, gerçek veri klasörlerine YAZILMAZ):
  meter_YYYY-MM.csv     saat,kwh               örnek sayaç (bataryasız net üretim)
  scada_YYYY-MM.csv     Timestamp;WindSpeed;ActivePower;Status   örnek Vestas SCADA dışa aktarımı
  program_YYYY-MM.csv   saat,mwh               örnek onaylı program = kayıtlı gün öncesi ECMWF tahmini (data/forecast)
  invoice_YYYY-MM.csv   ay;kwh;tutar_lei;kur   örnek fatura: sözleşme 038/03 Ek 4 formülüyle (bildirilen × (ROPEX − 15) × kur)

Kullanım: python sim_data.py 2026-11
"""
import csv, json, os, sys
from datetime import date, timedelta

import annual, bess, margin, mdtime, ropex
import telegram_report as T

SIM = os.path.join("data", "sim")


def days_of(month):
    y, m = map(int, month.split("-"))
    d = date(y, m, 1)
    while d.month == m:
        yield d.isoformat()
        d += timedelta(days=1)


def era5_mwh(month):
    with open(os.path.join(SIM, f"era5_{month}.json"), encoding="utf-8") as f:
        e = json.load(f)
    h = {"time": e["time"], "wind_speed_10m_era5": e["w10"], "wind_speed_100m_era5": e["w100"], "temperature_2m_era5": e["t"]}
    hub, mwh = annual.hourly_mwh(h, T.SITE)
    return e["time"], hub, mwh


def build(month, rate=None):
    rate = rate or margin.eur_mdl()
    times, hub, mwh = era5_mwh(month)
    by_day = {}
    for t, v, u in zip(times, mwh, hub):
        by_day.setdefault(t[:10], []).append((t, v, u))
    meter, scada, prog, inv_kwh, inv_lei = [], [], [], 0.0, 0.0
    for d in days_of(month):
        rows = by_day.get(d) or []
        fc = bess.wind_mwh(d)
        rp = ropex.local_day(date.fromisoformat(d))
        if len(rows) != mdtime.hours_in_day(d) or not fc or not rp:
            continue
        for (t, v, u), f, r in zip(rows, fc, rp):
            meter.append((t.replace("T", " "), round(v * 1000, 1)))
            kw = v * 1000 / T.NET / annual.PROFILE_CORR   # SCADA türbin çıkışı (net kayıplardan önce)
            scada.append((t.replace("T", " "), f"{u:.2f}".replace(".", ","), f"{kw:.0f}", "OK"))
            prog.append((t.replace("T", " "), round(f, 4)))
            inv_kwh += f * 1000
            inv_lei += f * (r - margin.SPREAD_EUR) * rate
    os.makedirs(SIM, exist_ok=True)
    with open(os.path.join(SIM, f"meter_{month}.csv"), "w", encoding="utf-8", newline="") as fo:
        fo.write("# SIMULASYON: ERA5 ile uretilmis ornek sayac verisi (bataryasiz net uretim). Gercek olcum degildir.\n")
        w = csv.writer(fo); w.writerow(["saat", "kwh"]); w.writerows(meter)
    with open(os.path.join(SIM, f"scada_{month}.csv"), "w", encoding="utf-8", newline="") as fo:
        fo.write("# SIMULASYON: ERA5 ile uretilmis ornek Vestas SCADA disa aktarimi. Gercek olcum degildir.\n")
        w = csv.writer(fo, delimiter=";"); w.writerow(["Timestamp", "WindSpeed", "ActivePower", "Status"]); w.writerows(scada)
    with open(os.path.join(SIM, f"program_{month}.csv"), "w", encoding="utf-8", newline="") as fo:
        fo.write("# SIMULASYON: ornek onayli program = kayitli gun oncesi ECMWF tahmini (data/forecast).\n")
        w = csv.writer(fo); w.writerow(["saat", "mwh"]); w.writerows(prog)
    with open(os.path.join(SIM, f"invoice_{month}.csv"), "w", encoding="utf-8", newline="") as fo:
        fo.write("# SIMULASYON: ornek fatura, sozlesme 038/03 Ek 4 formuluyle (bildirilen x (ROPEX - 15 EUR/MWh) x kur).\n")
        w = csv.writer(fo, delimiter=";"); w.writerow(["ay", "kwh", "tutar_lei", "kur"])
        w.writerow([month, round(inv_kwh), round(inv_lei, 2), round(rate, 4)])
    return {"hours": len(meter), "meter_mwh": round(sum(v for _, v in meter) / 1000, 1),
            "program_mwh": round(inv_kwh / 1000, 1), "invoice_lei": round(inv_lei)}


if __name__ == "__main__":
    print(build(sys.argv[1] if len(sys.argv) > 1 else "2026-11"))
