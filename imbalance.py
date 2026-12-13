"""Dengesizlik analizi (ECO-10). Sayaç verisi gelene kadar "bekliyor" yazar; veri gelince kendiliğinden çalışır.

Her gün için (yalnızca sayaç verisi günün tüm saatlerini kapsıyorsa, 24 saatlik günler):
  taahhüt  = PZU teklif kapısında (önceki gün 09:30) alıcıya verilen program (data/bess/GÜN.json notified.grid; yoksa
             plan grid; o da yoksa gün öncesi tahmin). `final` (15:00 fiziksel bildirim programı) varsa ayrıca hesaplanır.
  tahmin   = gün öncesi ECMWF tahmini (data/forecast, net)
  gerçek   = sayaç (actual.csv + data/meter, tracking.read_meter)
  sapma    = gerçek − taahhüt (artı = fazla teslim)
  uzlaştırma = Σ sapma × DEZ  (Moldelectrica tek dengesizlik fiyatı, data/dez; artı = alınan, eksi = ödenen)
  bedel    = Σ sapma × (gün öncesi net fiyat − DEZ)
             = tam isabetli tahmine (gerçek üretimin tamamı gün öncesi fiyatla satılsaydı) göre kayıp; eksi ise kazanç.
             Gün öncesi net fiyat = OPEM saatlik − trader payı.
  BESS ile önlenebilir = gerçek rüzgâr önceden bilinseydi bataryanın kapatabileceği sapma (üst sınır, bess_intraday.revise)
  ve bunun arbitraj gelirine etkisi (arbitraj ↔ dengesizlik tercihi).

DEZ fiyatı OPERATİF ve tahminidir (nihai uzlaştırmada değişebilir). Hesap, dengesizliğin üreticiye bu fiyatla aynen
yansıtıldığını varsayar (Model A); alıcıyla sözleşmedeki paylaşım (A/B/C) doğrulanmadı. DEZ'i olmayan saat bedele girmez
(`dez_missing_h`). Batarya devreye girene kadar sayaç türbin çıkışı sayılır (EMS verisi gelince ayrılacak).
Simülasyondur, fatura değildir. Çıktı: imbalance.json.
"""
import json, os, sys
from datetime import datetime

import bess
import bess_econ
import dez
import mdtime
import tracking
from margin import SPREAD_EUR, eur_mdl

TZ = bess.TZ


def settle(actual, committed, price, dz):
    """(bedel MDL, uzlaştırma MDL, DEZ'li saat sayısı). dz: saatlik DEZ (None = yok)."""
    cost = sett = 0.0
    hours = 0
    for h in range(len(actual)):
        if dz is None or h >= len(dz) or dz[h] is None:
            continue
        dev = actual[h] - committed[h]
        cost += dev * (price[h] - dz[h])
        sett += dev * dz[h]
        hours += 1
    return cost, sett, hours


def day_imbalance(day, actual, committed, forecast, price, rec=None, rate=20.0, dz=None, final=None):
    n = len(actual)
    sur = [max(actual[h] - committed[h], 0.0) for h in range(n)]
    sho = [max(committed[h] - actual[h], 0.0) for h in range(n)]
    cost, sett, hrs = settle(actual, committed, price, dz)
    out = {
        "committed_mwh": round(sum(committed), 3), "forecast_mwh": round(sum(forecast), 3), "actual_mwh": round(sum(actual), 3),
        "surplus_mwh": round(sum(sur), 3), "shortfall_mwh": round(sum(sho), 3),
        "cost_mdl": round(cost) if hrs else None, "settlement_mdl": round(sett) if hrs else None,
        "dez_hours": hrs, "dez_missing_h": n - hrs,
        "forecast_error_mwh": round(sum(abs(actual[h] - forecast[h]) for h in range(n)), 3),
        "committed_src": None, "bess": None,
    }
    if final and len(final) == n:
        c2, s2, _ = settle(actual, final, price, dz)
        out["final_mwh"] = round(sum(final), 3)
        out["cost_final_mdl"] = round(c2) if hrs else None
    if rec and rec.get("grid") and len(rec["grid"]) == n:
        import bess_intraday
        rv = bess_intraday.revise({**rec, "price": price}, actual, 0, rate)
        if rv:
            out["bess"] = {"deviation_keep_mwh": rv["deviation_keep_mwh"], "deviation_best_mwh": rv["deviation_revised_mwh"],
                           "avoidable_mwh": rv["avoided_mwh"],
                           "arbitrage_change_mdl": rv["revenue_revised_mdl"] - rv["revenue_keep_mdl"]}
    return out


def main(out_path="imbalance.json"):
    meter, _, _ = tracking.read_meter("actual.csv", os.path.join("data", "meter"))
    rate = eur_mdl()
    spread = SPREAD_EUR * rate
    days_with = sorted({d for d, _ in meter})
    res = {}
    for day in days_with:
        if mdtime.hours_in_day(day) != 24:
            continue  # yaz saati günü: actual.csv çift saati ayıramaz
        hh = [f"{h:02d}" for h in range(24)]
        if not all((day, h) in meter for h in hh):
            continue
        actual = [meter[(day, h)] / 1000.0 for h in hh]
        op = bess_econ.opem_day(day)
        fc = bess.wind_mwh(day)
        if not op or not fc:
            continue
        price = [p - spread for p in op]
        rec = bess.load_json(os.path.join(bess.OUT_DIR, f"{day}.json"))
        if rec and rec.get("notified"):
            committed, src = rec["notified"]["grid"], "notified"
        elif rec and rec.get("grid"):
            committed, src = rec["grid"], "plan"
        else:
            committed, src = fc, "forecast"
        final = (rec or {}).get("final", {}).get("grid")
        r = day_imbalance(day, actual, committed, fc, price, rec, rate, dez.day_prices(day), final)
        r["committed_src"] = src
        res[day] = r
    tot = {k: round(sum(r[k] or 0 for r in res.values()), 3) for k in
           ("committed_mwh", "actual_mwh", "surplus_mwh", "shortfall_mwh", "cost_mdl", "settlement_mdl",
            "forecast_error_mwh", "dez_missing_h")} if res else {}
    up, dn, psrc = dez.penalties()
    out = {"updated": datetime.now(TZ).strftime("%Y-%m-%dT%H:%M"), "simulation": True,
           "status": "ok" if res else "bekliyor (sayaç verisi yok)",
           "params": {"price": "Moldelectrica DEZ (operatif)", "penalty_eur": {"surplus": up, "short": dn, "src": psrc},
                      "spread_eur": SPREAD_EUR, "eur_mdl": round(rate, 4), "notify": "09:30", "final": "15:00"},
           "note": "Bedel = sapma × (OPEM − trader payı − DEZ); dengesizliğin üreticiye DEZ ile aynen yansıdığı varsayılır, sözleşmedeki paylaşım doğrulanmadı. DEZ operatif fiyattır. BESS satırı gerçek rüzgârı önceden bilmeyi varsayar (üst sınır).",
           "days": res, "total": tot}
    old = bess.load_json(out_path) or {}
    if {k: v for k, v in old.items() if k != "updated"} == {k: v for k, v in out.items() if k != "updated"}:
        print("Değişiklik yok.")
        return 0
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    print(f"{len(res)} gün: {out['status']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
