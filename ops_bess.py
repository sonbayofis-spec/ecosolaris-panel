"""Pojăreni BESS: üç işletme senaryosunun saat saat benzetimi (santral operasyonları bölümü).

  s0  Bataryasız işletme: program = gün öncesi rüzgâr tahmini, gerçekleşen = sayaç (bataryasız).
  s1  Bataryayla yalnız fiyat arbitrajı: gün öncesi planı (bess.plan_multi) programa yazılır; gerçek zamanda batarya
      planı izler (şarj ancak o saatteki gerçek rüzgârdan), rüzgâr sapması aynen dengesizliğe gider.
  s2  Arbitraj + dengesizlik azaltımı: plan alt/üst doluluk payı (imb_reserve) bırakır; gerçek zamanda batarya,
      gerçek rüzgârın tahminden sapmasını karşılayacak kadar fazladan şarj/deşarj eder (sınırlar içinde).

Üçü de aynı rüzgâr (tahmin + gerçekleşen), aynı fiyat dönemi ve aynı bağlantı koşullarıyla çalışır.
Ödeme kuralları (sözleşme 038/03): satış = bildirilen program × sözleşme fiyatı (ROPEX − 15 EUR/MWh, kurla MDL);
dengesizlik = (sayaç − program) × DEZ (Ecosolaris PRE, md. 5.1.24–5.1.25). Şarj yalnızca türbinden (şebekeden şarj
sözleşme ve avizle yasak), bu yüzden nakit şarj maliyeti 0; satılmayan rüzgârın değeri "fırsat maliyeti" olarak ayrıca
gösterilir (gelirde zaten yer alır, ikinci kez düşülmez). Yıpranma = deşarj MWh × yıpranma bedeli.

Her saat sınır denetiminden geçer (check_hour); ihlal sayısı ve örnekleri sonuçta döner.
"""
import bess

EPS = 1e-6


def params_from(cfg, rate):
    """ops_config.json 'bess' ve 'connection' bölümlerinden düz parametreler."""
    b, c = cfg["bess"], cfg["connection"]
    v = lambda s, k: s[k]["value"]
    e = v(b, "e_mwh")
    smin, smax = e * v(b, "soc_min_pct") / 100.0, e * v(b, "soc_max_pct") / 100.0
    return {
        "e_mwh": e, "soc_min": smin, "soc_max": smax, "pcs_mw": v(b, "pcs_mw"), "rte": v(b, "rte"),
        "aux_mw": v(b, "aux_kw") / 1000.0, "wear_mdl": v(b, "wear_eur_mwh") * rate,
        "max_cycles_day": v(b, "max_cycles_day"), "plan_cycles_day": v(b, "plan_cycles_day"),
        "reserve": v(b, "imb_reserve_mwh"), "inj_mw": v(c, "injection_mw"), "wd_mw": v(c, "withdrawal_mw"),
        "grid_charging": bool(cfg["contract"]["grid_charging"]["value"]),
    }


def check_hour(p, wind_real, c, d, soc_before, soc_after, grid):
    """Bir saatin ekipman ve bağlantı sınırları. İhlal adlarının listesi (boş = uygun)."""
    bad = []
    if c > p["pcs_mw"] + EPS:
        bad.append("pcs_charge")
    if d > p["pcs_mw"] + EPS:
        bad.append("pcs_discharge")
    if c > EPS and d > EPS:
        bad.append("simultaneous")
    if not p["grid_charging"] and c > max(wind_real, 0.0) + EPS:
        bad.append("grid_charging")
    if soc_after < p["soc_min"] - EPS or soc_after > p["soc_max"] + EPS:
        bad.append("soc")
    if grid > p["inj_mw"] + EPS:
        bad.append("injection")
    if grid < -(p["wd_mw"] + p["aux_mw"]) - EPS:   # çekiş yalnızca iç ihtiyaç kadar
        bad.append("withdrawal")
    return bad


def _plan(p, fc, price, soc0, lo, hi, end):
    """Gün öncesi plan: bess.plan_multi, doluluk [lo, hi], gün sonu `end`. Çözülemezse batarya boş kalır."""
    lo, hi = min(lo, soc0), max(hi, soc0)
    ec = p["rte"] ** 0.5
    r = bess.plan_multi(fc, price, soc0=soc0, soc_min=lo, soc_max=hi, end_min=end, end_max=max(end, lo),
                        day_len=len(fc), p_mw=p["pcs_mw"], rte=p["rte"], limit=p["inj_mw"], wear=p["wear_mdl"],
                        cycle_cap=p["plan_cycles_day"] * (p["soc_max"] - p["soc_min"]))
    if r is None:
        return [0.0] * len(fc), [0.0] * len(fc)
    return r[0], r[1]


def run_day(p, scen, fc, act, price_plan, price_pay, dez, soc):
    """Tek gün, tek senaryo. fc/act: saatlik rüzgâr MWh (tahmin / gerçekleşen), price_*: MDL/MWh, dez: MDL/MWh ya da
    None. soc: gün başı doluluk (MWh). Döner: (sonuç sözlüğü, gün sonu doluluk)."""
    n = len(fc)
    ec = p["rte"] ** 0.5
    aux = p["aux_mw"] if scen != "s0" else 0.0
    fcl = [min(max(x, 0.0), p["inj_mw"]) for x in fc]
    if scen == "s0":
        cp, dp = [0.0] * n, [0.0] * n
    elif scen == "s1":
        cp, dp = _plan(p, fcl, price_plan, soc, p["soc_min"], p["soc_max"], p["soc_min"])
    else:
        lo, hi = p["soc_min"] + p["reserve"], p["soc_max"] - p["reserve"]
        cp, dp = _plan(p, fcl, price_plan, soc, lo, hi, lo)
    prog = [fcl[h] - cp[h] + dp[h] - aux for h in range(n)]
    s0 = soc
    out = {"prog": [], "grid": [], "c": [], "d": [], "soc": [], "curtail": 0.0, "violations": [], "dez_missing": 0}
    for h in range(n):
        a = max(act[h], 0.0)
        if scen == "s2":
            x = (cp[h] - dp[h]) + (a - fcl[h])          # sapmayı karşılayacak net şarj (+) / deşarj (−)
            c = min(max(x, 0.0), a, p["pcs_mw"], max(p["soc_max"] - soc, 0.0) / ec)
            d = min(max(-x, 0.0), p["pcs_mw"], max(soc - p["soc_min"], 0.0) * ec)
        else:
            c = min(cp[h], a, p["pcs_mw"], max(p["soc_max"] - soc, 0.0) / ec)
            d = min(dp[h], p["pcs_mw"], max(soc - p["soc_min"], 0.0) * ec)
        g = a - c + d - aux
        if g > p["inj_mw"]:                              # bağlantı sınırı: rüzgâr kısılır
            out["curtail"] += g - p["inj_mw"]
            g = p["inj_mw"]
        s1 = soc + c * ec - d / ec
        bad = check_hour(p, a, c, d, soc, s1, g)
        if bad:
            out["violations"].append({"h": h, "what": bad})
        soc = s1
        out["prog"].append(prog[h]); out["grid"].append(g); out["c"].append(c); out["d"].append(d); out["soc"].append(soc)
    sales = sum(prog[h] * price_pay[h] for h in range(n))
    imb = 0.0
    for h in range(n):
        if dez is None or dez[h] is None:
            out["dez_missing"] += 1
            continue
        imb += (out["grid"][h] - prog[h]) * dez[h]
    sc, sd = sum(out["c"]), sum(out["d"])
    cyc = sd / ec / max(p["soc_max"] - p["soc_min"], EPS)
    if cyc > p["max_cycles_day"] + 1e-3:
        out["violations"].append({"h": None, "what": ["cycles"]})
    out.update({
        "sales_mdl": sales, "imb_mdl": imb, "wear_mdl": sd * p["wear_mdl"],
        "charge_mwh": sc, "discharge_mwh": sd, "loss_mwh": sc * (1 - ec) + sd * (1 / ec - 1),
        "charge_opp_mdl": sum(out["c"][h] * price_pay[h] for h in range(n)),
        "aux_mwh": aux * n, "prog_mwh": sum(prog), "grid_mwh": sum(out["grid"]),
        "dev_abs_mwh": sum(abs(out["grid"][h] - prog[h]) for h in range(n)), "cycles": cyc,
        "soc_start": s0, "soc_end": soc,
    })
    return out, soc


SCEN = ("s0", "s1", "s2")


def run(p, days):
    """days: [{date, fc, act, price_plan, price_pay, dez}] sırayla. Senaryo başına toplamlar ve günlük satırlar."""
    res = {}
    for s in SCEN:
        soc = p["soc_min"]
        tot = {k: 0.0 for k in ("sales_mdl", "imb_mdl", "wear_mdl", "charge_mwh", "discharge_mwh", "loss_mwh",
                                "charge_opp_mdl", "aux_mwh", "prog_mwh", "grid_mwh", "dev_abs_mwh", "curtail")}
        rows, viol, hours, dmiss, loss_val = [], [], 0, 0, 0.0
        for dd in days:
            r, soc = run_day(p, s, dd["fc"], dd["act"], dd["price_plan"], dd["price_pay"], dd["dez"], soc)
            for k in tot:
                tot[k] += r[k]
            avgp = sum(dd["price_pay"]) / len(dd["price_pay"])
            loss_val += r["loss_mwh"] * avgp
            hours += len(dd["fc"]); dmiss += r["dez_missing"]
            for v in r["violations"]:
                viol.append({"date": dd["date"], **v})
            rows.append({"date": dd["date"], "sales": round(r["sales_mdl"]), "imb": round(r["imb_mdl"]),
                         "wear": round(r["wear_mdl"]), "net": round(r["sales_mdl"] + r["imb_mdl"] - r["wear_mdl"]),
                         "prog_mwh": round(r["prog_mwh"], 3), "grid_mwh": round(r["grid_mwh"], 3),
                         "dev_mwh": round(r["dev_abs_mwh"], 3), "dis_mwh": round(r["discharge_mwh"], 3),
                         "cycles": round(r["cycles"], 2), "soc_end": round(r["soc_end"], 3),
                         "viol": len(r["violations"])})
        tot["loss_mdl"] = loss_val
        tot["net_mdl"] = tot["sales_mdl"] + tot["imb_mdl"] - tot["wear_mdl"]
        tot["soc_end"] = soc
        res[s] = {"total": {k: round(v, 3 if k.endswith("mwh") or k in ("curtail", "soc_end") else 0) for k, v in tot.items()},
                  "days": rows, "violations": len(viol), "violation_sample": viol[:10], "hours": hours,
                  "dez_missing_h": dmiss}
    base = res["s0"]["total"]["net_mdl"]
    for s in SCEN:
        res[s]["total"]["added_vs_s0_mdl"] = round(res[s]["total"]["net_mdl"] - base)
    return res
