"""BESS ekonomik değerlendirmesi: fiyat senaryoları × yıpranma maliyeti (ECO-04, ECO-05, ECO-06).

SİMÜLASYONDUR, gerçekleşmiş finansal sonuç değildir. Rüzgâr olarak o günün kayıtlı gün öncesi ECMWF tahmini
(data/forecast, net) kullanılır; sayaç verisi gelince gerçek üretimle değiştirilecek.

Her kayıtlı gün için aynı MILP (bess.plan) farklı fiyat dizileriyle çözülür:

  opem        plan ve ödeme OPEM saatlik − trader payı (fiyat bilinerek; bugünkü bess.py planı)
  opem_ea     plan son 7 günün OPEM ortalamasıyla (fiyat bilinmeden), ödeme o günün OPEM'iyle
  ropex       plan ve ödeme ROPEX − trader payı. ROPEX teklif kapanışından SONRA açıklanır: bu bir üst sınırdır,
              gerçekte ulaşılamaz (geriye dönük yapay başarı olarak okunmamalı)
  ropex_ea    plan son 7 günün ROPEX ortalamasıyla, ödeme o günün ROPEX'iyle (gerçekçi ROPEX senaryosu)
  opem_ropex  plan OPEM'le, ödeme ROPEX'le (alıcı ROPEX öderse bugünkü planın getirisi)
  fixed       sabit 2,50 lei/kWh (manuel fiyat; trader payı düşülmez). Fiyat değişmediği için batarya
              çalışmaz, yalnızca yardımcı sistem gideri kalır

Yıpranma maliyeti (ECO-05) deşarj edilen MWh başına EUR olarak optimizasyonun içine girer (bess.plan `wear`):
çevrimin kazancı yıpranmayı karşılamıyorsa plan o çevrimi yapmaz. Üretici verisi (CRRC garanti çevrim sayısı,
sistem bedeli) gelene kadar WEAR_EUR senaryolarıyla hesaplanır; `wear_eur_per_mwh` bu veriler gelince
tek değere çevirir.

Gelir hesabı çevrim kaybını zaten içerir (deşarj = şarj × verim); kayıp MWh yalnızca bilgi olarak yazılır,
ikinci kez maliyet olarak düşülmez. Dengesizlik maliyeti değişimi sayaç verisi ve piyasa kuralları doğrulanana
kadar hesaplanmaz (None).

Çıktı: bess_econ.json. Elle: python bess_econ.py
"""
import json, os, sys
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import bess
import mdtime
import ropex
from margin import SPREAD_EUR, eur_mdl, spread_mdl

TZ = ZoneInfo("Europe/Chisinau")
WEAR_EUR = (0.0, 15.0, 30.0, 45.0)   # EUR / deşarj MWh; senaryo (CRRC verisi bekleniyor)
WEAR_MAIN = 0.0                       # bess.py günlük planında bugün kullanılan değer
FIXED_LEI = 2.50                      # manuel satış fiyatı, lei/kWh (değişmez; kullanıcı kararı)
AUX_KW = 0.0                          # yardımcı sistem (HVAC, BMS) ortalama tüketimi, kW; CRRC verisi bekleniyor
CAPEX_EUR = (800_000, 1_000_000, 1_250_000)  # geri dönüş süresi için senaryo; gerçek sistem bedeli bekleniyor
SCENARIOS = ("opem", "opem_ea", "ropex", "ropex_ea", "opem_ropex", "fixed")
EST_DAYS = 7
MULTI_H = (1, 2, 3)                   # çok günlük ufuk (gün)
MULTI_RESERVE = 0.45                  # dengesizlik rezervi senaryosu, MWh (kullanılabilir kapasitenin %10'u)


def wear_eur_per_mwh(capex_eur, cycles, cap_mwh=bess.E_MWH, dod=bess.USABLE, eol_soh=0.70):
    """Garanti çevrim sayısından deşarj MWh başına yıpranma bedeli (EUR/MWh).

    Ömür boyu deşarj = çevrim × kapasite × DoD × ortalama sağlık (başta 1, sonda eol_soh; doğrusal kayıp varsayımı).
    Örnek: 1,0 M EUR, 6.000 çevrim, %90 DoD, %70 ömür sonu → ≈ 43 EUR/MWh."""
    throughput = cycles * cap_mwh * dod * (1 + eol_soh) / 2
    return capex_eur / throughput


def _load(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def opem_day(d):
    p = _load(os.path.join(bess.PRICE_DIR, f"{d}.json"))
    return [float(x) for x in p] if p and len(p) == mdtime.hours_in_day(d) else None


def ropex_day_mdl(d, rate):
    v = ropex.local_day(date.fromisoformat(d))
    return [x * rate for x in v] if v else None


def estimate(d, getter):
    """Günden önceki en çok EST_DAYS (24 saatlik) günün saatlik ortalaması, günün saatlerine yayılmış.
    Yalnızca o günden ÖNCE bilinen fiyatlar kullanılır."""
    prev, d0 = [], date.fromisoformat(d)
    for k in range(1, 15):
        q = getter((d0 - timedelta(days=k)).isoformat())
        if q and len(q) == 24:
            prev.append(q)
        if len(prev) == EST_DAYS:
            break
    if len(prev) < 3:
        return None
    return mdtime.fit_day([sum(x[h] for x in prev) / len(prev) for h in range(24)], d)


def econ(wind, plan_price, pay_price, wear_mdl, aux_kw=AUX_KW):
    """Tek gün, tek senaryo. Fiyatlar net (MDL/MWh). Plan `plan_price` ile yapılır, gelir `pay_price` ile ödenir."""
    c, d = bess.plan(wind, plan_price, wear=wear_mdl)
    n = len(wind)
    grid = [wind[h] - c[h] + d[h] for h in range(n)]
    base = sum(w * p for w, p in zip(wind, pay_price))
    withb = sum(g * p for g, p in zip(grid, pay_price))
    aux_mwh = aux_kw * n / 1000.0
    aux = aux_mwh * sum(pay_price) / n
    wear = sum(d) * wear_mdl
    extra = withb - base
    return {
        "base": round(base), "with": round(withb), "extra": round(extra),
        "charged": round(sum(c), 3), "discharged": round(sum(d), 3), "loss": round(sum(c) - sum(d), 3),
        "wear": round(wear), "aux": round(aux), "imbalance": None,
        "net": round(extra - wear - aux), "efc": round(sum(d) / bess.E_MWH, 3),
        "peak": round(max(grid), 3), "cycled": sum(d) > 1e-3,
        "_c": c, "_d": d,
    }


def day_scenarios(d, wind, rate, wears=WEAR_EUR):
    """{senaryo: {yıpranma EUR: econ}}; fiyatı olmayan senaryo atlanır."""
    s_op, s_rx = spread_mdl(), SPREAD_EUR * rate   # OPEM payı lei, ROPEX payı EUR (sözleşme)
    op = opem_day(d)
    rx = ropex_day_mdl(d, rate)
    op_e = estimate(d, opem_day)
    rx_e = estimate(d, lambda x: ropex_day_mdl(x, rate))
    net = lambda a, s: [p - s for p in a] if a else None
    fixed = [FIXED_LEI * 1000.0] * len(wind)
    pairs = {"opem": (net(op, s_op), net(op, s_op)), "opem_ea": (net(op_e, s_op), net(op, s_op)), "ropex": (net(rx, s_rx), net(rx, s_rx)),
             "ropex_ea": (net(rx_e, s_rx), net(rx, s_rx)), "opem_ropex": (net(op, s_op), net(rx, s_rx)), "fixed": (fixed, fixed)}
    out = {}
    for s, (pp, pay) in pairs.items():
        if not pp or not pay or len(pp) != len(wind) or len(pay) != len(wind):
            continue
        out[s] = {str(int(w)): econ(wind, pp, pay, w * rate) for w in wears}
    return out


def multi_day_sim(days, rate, horizon=2, wear_eur=0.0, reserve=0.0):
    """ECO-08 simülasyonu: art arda günlerde ufku `horizon` gün olan plan; her gün yalnızca ilk günün kararı uygulanır,
    doluluk ertesi güne taşınır. O günün fiyatı OPEM (bugünkü planla aynı bilgi), sonraki günler o güne kadar bilinen
    fiyatların 7 gün ortalaması. Rüzgâr: kayıtlı gün öncesi tahminler (sonraki günler için gerçekte daha uzun vadeli
    tahmin kullanılır; bu, sonucu biraz iyimser yapar). reserve: dengesizlik için sürekli tutulan alt doluluk (MWh).
    days: [(gün, rüzgâr)] ardışık, 24 saatlik. Döndürür: {extra, wear, net, discharged, days, end_soc}."""
    spread = spread_mdl()
    wear = wear_eur * rate
    soc, tot = reserve, {"extra": 0.0, "wear": 0.0, "discharged": 0.0, "days": 0}
    for k, (d, w) in enumerate(days):
        op = opem_day(d)
        if not op or len(op) != 24 or len(w) != 24:
            continue
        wind, price = list(w), [p - spread for p in op]
        for j in range(1, horizon):
            if k + j >= len(days):
                break
            nd, nw = days[k + j]
            if date.fromisoformat(nd) != date.fromisoformat(d) + timedelta(days=j):
                break   # ardışık değil: ufuk kısalır
            est = estimate(nd, lambda x: opem_day(x) if x <= d else None)
            if not est or len(est) != 24 or len(nw) != 24:
                break
            wind += list(nw)
            price += [p - spread for p in est]
        r = bess.plan_multi(wind, price, soc0=soc, soc_min=reserve, end_min=reserve, wear=wear)
        if r is None:
            continue
        c, dd, socs = r
        pay = [p - spread for p in op]
        tot["extra"] += sum((dd[h] - c[h]) * pay[h] for h in range(24))
        tot["wear"] += sum(dd[:24]) * wear
        tot["discharged"] += sum(dd[:24])
        tot["days"] += 1
        soc = socs[23]
        if k + 1 < len(days) and date.fromisoformat(days[k + 1][0]) != date.fromisoformat(d) + timedelta(days=1):
            soc = reserve   # kayıt boşluğu: taşınan enerji bilinmiyor, sıfırdan başla
    tot["net"] = tot["extra"] - tot["wear"]
    tot["end_soc"] = soc
    return {k: round(v, 3) if isinstance(v, float) else v for k, v in tot.items()}


def strip(r):
    return {k: v for k, v in r.items() if not k.startswith("_")}


def summarize(rows, key):
    """rows: [(gün, {senaryo:{yıpranma:econ}})] → {anahtar: {senaryo: {yıpranma: toplamlar}}}; yalnızca tüm
    senaryoları olan günler, böylece senaryolar aynı günler üzerinden karşılaştırılır."""
    agg = {}
    for d, sc in rows:
        k = key(d)
        for s, ws in sc.items():
            for w, r in ws.items():
                a = agg.setdefault(k, {}).setdefault(s, {}).setdefault(w, {"days": 0})
                a["days"] += 1
                for f in ("base", "with", "extra", "charged", "discharged", "loss", "wear", "aux", "net", "efc"):
                    a[f] = round(a.get(f, 0) + r[f], 3)
                a["cycled_days"] = a.get("cycled_days", 0) + int(r["cycled"])
    return agg


def main(today=None, out="bess_econ.json"):
    today = today or datetime.now(TZ).date()
    rate = eur_mdl()
    rows = []
    for f in sorted(os.listdir(bess.FC_DIR)):
        d = f[:-5]
        if not f.endswith(".json") or d >= today.isoformat():
            continue   # yalnızca geçmiş günler: bugün/yarın bess.json'da
        wind = bess.wind_mwh(d)
        if not wind:
            continue
        sc = day_scenarios(d, wind, rate)
        if not sc:
            continue
        rows.append((d, {s: {w: strip(r) for w, r in ws.items()} for s, ws in sc.items()}))
    full = [(d, sc) for d, sc in rows if all(s in sc for s in SCENARIOS)]
    total = summarize(full, lambda d: "all").get("all", {})
    annual = {}
    for s, ws in total.items():
        for w, a in ws.items():
            per_day = a["net"] / a["days"]
            annual.setdefault(s, {})[w] = {
                "net_year": round(per_day * 365), "efc_year": round(a["efc"] / a["days"] * 365, 1),
                "payback_years": {str(c): (round(c * rate / (per_day * 365), 1) if per_day > 0 else None) for c in CAPEX_EUR}}
    seq = [(d, bess.wind_mwh(d)) for d, _ in full]
    seq = [(d, w) for d, w in seq if w and len(w) == 24]
    multi = {}
    for h in MULTI_H:
        for w in (0.0, 30.0):
            for rv in (0.0, MULTI_RESERVE):
                multi[f"h{h * 24}_w{int(w)}_r{rv:g}"] = multi_day_sim(seq, rate, h, w, rv)
    res = {
        "updated": datetime.now(TZ).strftime("%Y-%m-%dT%H:%M"), "simulation": True,
        "note": "Simülasyon: kayıtlı gün öncesi tahmin ile; gerçekleşmiş gelir değildir. ropex = üst sınır (fiyat sonradan açıklanır).",
        "params": {"eur_mdl": round(rate, 4), "spread_eur": SPREAD_EUR, "spread_mdl": spread_mdl(), "wear_eur": list(WEAR_EUR), "wear_main": WEAR_MAIN,
                   "fixed_lei_kwh": FIXED_LEI, "aux_kw": AUX_KW, "capex_eur": list(CAPEX_EUR), "p_mw": bess.P_MW,
                   "e_mwh": bess.E_MWH, "usable": bess.USABLE, "rte": bess.RTE, "limit_mw": bess.LIMIT_MW},
        "days_compared": len(full), "first": full[0][0] if full else None, "last": full[-1][0] if full else None,
        "total": total, "annualized": annual,
        "multi_day": {"note": "ECO-08: ufuk 24/48/72 saat, doluluk ertesi güne taşınır; yalnızca 24 saatlik günler. "
                              "h24_w0_r0 günlük planla aynı olmalı (kontrol).", "reserve_mwh": MULTI_RESERVE, "runs": multi},
        "weekly": summarize(full, lambda d: "%d-W%02d" % date.fromisoformat(d).isocalendar()[:2]),
        "monthly": summarize(full, lambda d: d[:7]),
        "daily": {d: sc for d, sc in rows},
    }
    old = _load(out) or {}
    if {k: v for k, v in old.items() if k != "updated"} == json.loads(json.dumps({k: v for k, v in res.items() if k != "updated"})):
        print("Değişiklik yok, bess_econ.json yazılmadı.")
        return 0
    with open(out, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, separators=(",", ":"))
    print(f"{len(rows)} gün hesaplandı, {len(full)} gün tüm senaryolarla karşılaştırıldı ({res['first']} – {res['last']}).")
    for s in SCENARIOS:
        if s in total:
            print(f"  {s:11s} " + "  ".join(f"{w}€:{total[s][w]['net'] / total[s][w]['days']:8.0f}" for w in total[s]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
