"""Santral operasyonları (panel bölümü s-ops) için tek dosya: ops.json.

1. Rüzgâr üretimi ve dengesizlik: gün gün beklenen üretim (kayıtlı ECMWF gün öncesi tahmini) ve model aralığı
   (ECMWF/ICON/GFS en düşük–en yüksek), trader/PRE'ye bildirilen son program, sayaçtan gerçekleşen net enerji, sapma;
   fiyatlar ayrı ayrı: OPEM piyasa fiyatı, sözleşme fiyatı (ROPEX_DAM_H × kur − 180 lei/MWh, margin.SPREAD_LEI; 038/03 metninde 15 EUR), Moldelectrica
   tahmini dengesizlik fiyatı (DEZ) ve Ecosolaris'e kesilen nihai bedel (fatura; yoksa "Veri bekleniyor").
   Program revizyonları zaman damgasıyla data/ops/revisions/GÜN.json'da birikir (yalnızca eklenir, silinmez).
2. BESS üç senaryo (ops_bess): kabul dönemi üzerinde, sınır denetimiyle.
3. Saha verisi ve entegrasyon: her kaynağın son veri zamanı ve durumu (canli / dosya / bekleniyor / simulasyon).
4. Kabul testi: ilk kapanmış dönem sayaç + onaylı program + faturayla; yoksa data/sim örnek verisiyle "simulasyon".

Girdiler yalnızca okunur; hiçbir cihaza ya da dış sisteme yazılmaz. Sözleşme/teknik değerler ops_config.json'dan.
"""
import csv, glob, json, os, sys
from datetime import date, datetime, timedelta

import bess, margin, mdtime, ops_bess, ropex, tracking

ROOT = os.path.dirname(os.path.abspath(__file__))
TZ = bess.TZ
REV_DIR = os.path.join("data", "ops", "revisions")
PROG_DIR = os.path.join("data", "program")      # trader/PRE onaylı program yüklemeleri (saat,mwh)
INV_DIR = os.path.join("data", "invoices")      # alıcı faturaları (ay;kwh;tutar_lei;kur)
SIM_DIR = os.path.join("data", "sim")
KEEP_REV_DAYS = 60
MODES = ("canli", "dosya", "bekleniyor", "simulasyon")


def jload(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def r3(a):
    return None if a is None else [None if x is None else round(x, 3) for x in a]


# ---------- girdiler ----------
def forecast(day):
    """Kayıtlı gün öncesi tahmin: (ecmwf, düşük, yüksek, issued) MWh listeleri; yoksa None."""
    f = jload(os.path.join(bess.FC_DIR, f"{day}.json"))
    n = mdtime.hours_in_day(day)
    if not f or len((f.get("kw") or {}).get("e") or []) != n:
        return None
    net = f.get("net", 0.92)
    mods = [[max(k, 0.0) * net / 1000.0 for k in v] for v in f["kw"].values() if v and len(v) == n]
    e = [max(k, 0.0) * net / 1000.0 for k in f["kw"]["e"]]
    return e, [min(m[h] for m in mods) for h in range(n)], [max(m[h] for m in mods) for h in range(n)], f.get("issued")


# 2027 ve sonrası (margin.CONTRACT_END'den sonra): sözleşme fiyatı varsayımı OPEM − AFTER["spread"] lei/MWh (ops_config.json
# price_2027, spread_2027_lei; kullanıcı kararı 27.12.2026). main() ops_config'den doldurur.
AFTER = {"index": "opem", "spread": margin.SPREAD_LEI}


def contract_index(day):
    return "ropex" if not margin.price_assumed(day) else AFTER["index"]


def contract_price(day, rate, spread):
    """Sözleşme fiyatı MDL/MWh ve ROPEX EUR/MWh. 2026: ROPEX × kur − trader payı (spread, lei/MWh).
    CONTRACT_END sonrası (varsayım): OPEM − AFTER["spread"] lei/MWh. Fiyat yoksa (None, ROPEX ya da None)."""
    r = ropex.local_day(date.fromisoformat(day))
    if contract_index(day) == "opem":
        op = opem(day)
        return ([x - AFTER["spread"] for x in op] if op else None), (r or None)
    if not r:
        return None, None
    return [x * rate - spread for x in r], r


def opem(day):
    p = jload(os.path.join(bess.PRICE_DIR, f"{day}.json"))
    return [float(x) for x in p] if p and len(p) == mdtime.hours_in_day(day) else None


def dez(day):
    m = jload(os.path.join("data", "dez", f"{day[:7]}.json")) or {}
    v = (m.get(day) or {}).get("p")
    return v if v and len(v) == mdtime.hours_in_day(day) else None


def read_hourly_csv(path):
    """saat,değer CSV'si (tracking.read_actual biçimi; başlıktaki kWh/MWh birimi tanınır) → {(gün, 'HH'): MWh}."""
    got, _ = tracking.read_actual(path)
    return {key: v / 1000.0 for key, v in got.items()} if got else {}


def day_series(store, day):
    n = mdtime.hours_in_day(day)
    if n != 24:      # yaz saati günü: CSV saat etiketi 03:00'ı ayıramaz (tracking ile aynı kural)
        return None
    v = [store.get((day, f"{h:02d}")) for h in range(24)]
    return v if all(x is not None for x in v) else None


def meter_sources():
    real, _, info = tracking.read_meter(os.path.join(ROOT, "actual.csv"), os.path.join(ROOT, "data", "meter"))
    real = {k: v / 1000.0 for k, v in real.items()}
    sim = {}
    for p in sorted(glob.glob(os.path.join(SIM_DIR, "meter_*.csv"))):
        sim.update(read_hourly_csv(p))
    return real, sim, info


def program_sources():
    real, sim, files = {}, {}, []
    for p in sorted(glob.glob(os.path.join(PROG_DIR, "*.csv"))):
        got = read_hourly_csv(p)
        if got:
            real.update(got); files.append(os.path.basename(p))
    for p in sorted(glob.glob(os.path.join(SIM_DIR, "program_*.csv"))):
        sim.update(read_hourly_csv(p))
    return real, sim, files


def read_invoices(folder):
    out = {}
    for p in sorted(glob.glob(os.path.join(folder, "*.csv"))):
        with open(p, encoding="utf-8-sig") as f:
            rows = [l for l in f if l.strip() and not l.startswith("#")]
        for row in csv.DictReader(rows, delimiter=";"):
            try:
                out[row["ay"].strip()] = {"kwh": float(row["kwh"].replace(",", ".")),
                                          "lei": float(row["tutar_lei"].replace(",", ".")),
                                          "rate": float(row["kur"].replace(",", ".")) if row.get("kur") else None,
                                          "file": os.path.basename(p)}
            except (KeyError, ValueError):
                continue
    return out


# ---------- program revizyonları ----------
def revision_candidates(day, prog_real):
    """O güne ait bilinen programlar, kronolojik: gün öncesi tahmin, panel planı (ilk/bildirilen/nihai), yüklenen onaylı."""
    c = []
    fc = forecast(day)
    if fc:
        c.append({"ts": fc[3], "src": "forecast", "mwh": fc[0]})
    rec = jload(os.path.join(bess.OUT_DIR, f"{day}.json"))
    if rec:
        for k in ("first", "notified", "final"):
            g = (rec.get(k) or {}).get("grid")
            if g and len(g) == mdtime.hours_in_day(day):
                c.append({"ts": rec[k].get("issued"), "src": f"plan_{k}", "mwh": g})
    v = day_series(prog_real, day)
    if v:
        c.append({"ts": None, "src": "confirmed", "mwh": v})
    return c


def update_revisions(day, cands, now):
    """Yeni (kaynak, değer) çiftlerini zaman damgasıyla ekler; eskileri asla değiştirmez. Listeyi döndürür."""
    path = os.path.join(REV_DIR, f"{day}.json")
    old = jload(path, {"date": day, "revisions": []})
    revs = old["revisions"]
    changed = False
    for c in cands:
        vals = [round(x, 3) for x in c["mwh"]]
        last = next((r for r in reversed(revs) if r["src"] == c["src"]), None)
        if last and last["mwh"] == vals:
            continue
        revs.append({"n": len(revs) + 1, "src": c["src"], "ts": c["ts"] or now, "recorded": now,
                     "total_mwh": round(sum(vals), 3), "mwh": vals})
        changed = True
    if changed:
        os.makedirs(REV_DIR, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(old, f, ensure_ascii=False, separators=(",", ":"))
    return revs


# ---------- gün görünümü ----------
def build_day(day, rate, spread, meters, progs, sim_ok, now, revise=True):
    n = mdtime.hours_in_day(day)
    fc = forecast(day)
    real_m, sim_m = meters
    real_p, sim_p = progs
    m = day_series(real_m, day); m_mode = "dosya" if m else None
    if not m and sim_ok:
        m = day_series(sim_m, day); m_mode = "simulasyon" if m else None
    rec = jload(os.path.join(bess.OUT_DIR, f"{day}.json")) or {}
    p = day_series(real_p, day); p_src, p_mode = ("confirmed", "dosya") if p else (None, None)
    if not p:
        for k in ("final", "notified"):
            g = (rec.get(k) or {}).get("grid")
            if g and len(g) == n:
                p, p_src, p_mode = g, f"plan_{k}", "bekleniyor"   # panel planı; onaylı program bekleniyor
                break
    if not p and sim_ok:
        p = day_series(sim_p, day); p_src, p_mode = ("sim", "simulasyon") if p else (None, None)
    if not p and fc:
        p, p_src, p_mode = fc[0], "forecast", "bekleniyor"
    cp, rx = contract_price(day, rate, spread)
    op, dz = opem(day), dez(day)
    dev = [m[h] - p[h] for h in range(n)] if m and p else None
    tot = lambda a: round(sum(a), 3) if a else None
    money = lambda q, pr: round(sum(q[h] * pr[h] for h in range(n) if pr[h] is not None)) if q and pr else None
    out = {
        "date": day, "hours": n, "exp": r3(fc[0]) if fc else None, "lo": r3(fc[1]) if fc else None,
        "hi": r3(fc[2]) if fc else None, "fc_issued": fc[3] if fc else None,
        "prog": r3(p), "prog_src": p_src, "prog_mode": p_mode or "bekleniyor",
        "meter": r3(m), "meter_mode": m_mode or "bekleniyor", "dev": r3(dev),
        "price_index": contract_index(day), "opem": op, "ropex_eur": rx, "contract": [round(x, 1) for x in cp] if cp else None, "dez": dz,
        "tot": {"exp": tot(fc[0]) if fc else None, "lo": tot(fc[1]) if fc else None, "hi": tot(fc[2]) if fc else None,
                "prog": tot(p), "meter": tot(m), "dev_abs": round(sum(abs(x) for x in dev), 3) if dev else None,
                "dev": tot(dev)},
        "money": {
            "contract_mdl": money(p, cp),                                            # bildirilen × sözleşme fiyatı
            "opem_ref_mdl": money(p, [x - spread for x in op] if op else None),  # OPEM − trader payı (referans)
            "ropex_ref_mdl": money(p, [x * rate - spread for x in rx] if rx else None),  # ROPEX − trader payı (karşılaştırma)
            "imb_dez_mdl": money(dev, dz),                                           # (sayaç − program) × DEZ
            "imb_cost_mdl": money(dev, [None if dz[h] is None else cp[h] - dz[h] for h in range(n)] if cp and dz else None),
        },
    }
    if revise:
        out["revisions"] = [{k: r[k] for k in ("n", "src", "ts", "recorded", "total_mwh")}
                            for r in update_revisions(day, revision_candidates(day, real_p), now)]
    return out


# ---------- kabul dönemi ----------
def month_days(month):
    y, mo = map(int, month.split("-"))
    d = date(y, mo, 1)
    while d.month == mo:
        yield d.isoformat()
        d += timedelta(days=1)


def closed_months(today, back=12):
    y, m = today.year, today.month
    for _ in range(back):
        m -= 1
        if m == 0:
            y, m = y - 1, 12
        yield f"{y}-{m:02d}"


def pick_period(today, meters, progs, invoices):
    """İlk erişilebilir kapanmış ay: sayaç + onaylı program + fatura tam → gerçek. Yoksa simülasyon verisi olan ay."""
    real_m, _ = meters
    real_p, _ = progs
    for mo in sorted(closed_months(today)):
        days = list(month_days(mo))
        if mo in invoices and all(day_series(real_m, d) for d in days) and all(day_series(real_p, d) for d in days):
            return mo, "gercek"
    sims = sorted(os.path.basename(p)[6:13] for p in glob.glob(os.path.join(SIM_DIR, "meter_*.csv")))
    return (sims[-1], "simulasyon") if sims else (None, None)


def plan_price_est(day, rate, spread, back=7):
    """Planlama anında bilinen fiyat: önceki `back` günün sözleşme fiyatı saatlik ortalaması (ROPEX geç açıklanır)."""
    prev, d0 = [], date.fromisoformat(day)
    for k in range(1, 15):
        q, _ = contract_price((d0 - timedelta(days=k)).isoformat(), rate, spread)
        if q and len(q) == 24:
            prev.append(q)
        if len(prev) == back:
            break
    if len(prev) < 3:
        return None
    return mdtime.fit_day([sum(x[h] for x in prev) / len(prev) for h in range(24)], day)


def acceptance(period, mode, days_out, invoices, rate, spread, cfg):
    """Dönem toplamları, fatura karşılaştırması ve denetimler."""
    rows = [d for d in days_out if d["meter"] and d["prog"] and d["contract"]]
    inv_src = invoices.get(period) if mode == "gercek" else read_invoices(SIM_DIR).get(period)
    prog_mwh = sum(d["tot"]["prog"] for d in rows)
    contract = sum(d["money"]["contract_mdl"] for d in rows)
    checks = []
    checks.append({"id": "days", "ok": len(rows) == len(days_out), "v": f"{len(rows)}/{len(days_out)}"})
    bal = max((abs(sum(d["meter"]) - sum(d["prog"]) - sum(d["dev"])) for d in rows), default=0.0)
    checks.append({"id": "balance", "ok": bal < 0.02, "v": round(bal, 4)})   # saatlik değerler 3 basamağa yuvarlı
    inv = None
    if inv_src:
        r = inv_src.get("rate") or rate
        # kur farkı yalnızca EUR endeksine uygulanır; trader payı lei olarak sabittir
        fee = spread * prog_mwh
        calc_lei = (contract + fee) / rate * r - fee if rate and rows and contract_index(rows[0]["date"]) == "ropex" else contract
        inv = {"kwh": inv_src["kwh"], "lei": inv_src["lei"], "rate": r, "calc_kwh": round(prog_mwh * 1000),
               "calc_lei": round(calc_lei), "diff_lei": round(inv_src["lei"] - calc_lei),
               "diff_pct": round((inv_src["lei"] - calc_lei) / calc_lei * 100, 2) if calc_lei else None,
               "file": inv_src["file"], "mode": "dosya" if mode == "gercek" else "simulasyon"}
        checks.append({"id": "invoice_kwh", "ok": abs(inv["kwh"] - inv["calc_kwh"]) <= max(1.0, 0.001 * inv["kwh"]),
                       "v": round(inv["kwh"] - inv["calc_kwh"])})
        checks.append({"id": "invoice_lei", "ok": abs(inv["diff_pct"] or 0) <= 0.5, "v": inv["diff_pct"]})
    else:
        checks.append({"id": "invoice_lei", "ok": None, "v": None})
    dmiss = sum(1 for d in rows if not d["dez"])
    checks.append({"id": "dez", "ok": dmiss == 0, "v": dmiss})
    tot = lambda k: round(sum(d["tot"][k] for d in rows), 3)
    mon = lambda k: round(sum(d["money"][k] for d in rows if d["money"][k] is not None))
    return {"period": period, "mode": mode, "days": len(rows),
            "tot": {"exp": tot("exp"), "prog": tot("prog"), "meter": tot("meter"), "dev_abs": tot("dev_abs"),
                    "dev": tot("dev")},
            "money": {"contract_mdl": mon("contract_mdl"), "opem_ref_mdl": mon("opem_ref_mdl"),
                      "imb_dez_mdl": mon("imb_dez_mdl"), "imb_cost_mdl": mon("imb_cost_mdl")},
            "invoice": inv, "checks": checks}


def scenarios(period, mode, cfg, rate, spread, meters, progs):
    if not period:
        return None
    p = ops_bess.params_from(cfg, rate)
    use_perfect = cfg["bess"]["plan_price"]["value"] == "perfect"
    real_m, sim_m = meters
    days = []
    for d in month_days(period):
        fc = forecast(d)
        act = day_series(real_m if mode == "gercek" else sim_m, d)
        pay, _ = contract_price(d, rate, spread)
        pp = pay if use_perfect else plan_price_est(d, rate, spread)
        if not (fc and act and pay and pp):
            continue
        days.append({"date": d, "fc": fc[0], "act": act, "price_plan": pp, "price_pay": pay, "dez": dez(d)})
    if not days:
        return None
    res = ops_bess.run(p, days)
    return {"period": period, "mode": mode, "days": len(days), "params": {k: round(v, 4) if isinstance(v, float) else v
                                                                        for k, v in p.items()},
            "scenarios": res}


# ---------- entegrasyon durumu ----------
def last_time(store):
    if not store:
        return None
    d, h = max(store)
    return f"{d}T{h}:00"


def integration(meters, meter_info, progs, prog_files, invoices, now):
    real_m, sim_m = meters
    real_p, sim_p = progs
    sc = jload("scada.json", {}) or {}
    files_sc = (sc.get("scada") or {}).get("files") or []
    files_ems = (sc.get("ems") or {}).get("files") or []
    last_h = lambda hrs: max(hrs) if hrs else None
    pj, rj, dj = jload("prices.json", {}) or {}, jload("ropex.json", {}) or {}, jload("dez.json", {}) or {}
    dez_last = max((k for m in glob.glob(os.path.join("data", "dez", "*.json")) for k in (jload(m, {}) or {})), default=None)
    sim_sc = sorted(glob.glob(os.path.join(SIM_DIR, "scada_*.csv")))
    out = [
        {"id": "meter", "src": "Sayaç / dağıtım operatörü (data/meter, actual.csv)",
         "mode": "dosya" if real_m else ("simulasyon" if sim_m else "bekleniyor"),
         "last": last_time(real_m) or last_time(sim_m), "files": [f["file"] for f in meter_info.get("files", [])]},
        {"id": "scada", "src": "Vestas SCADA (data/scada, salt okunur)",
         "mode": "dosya" if files_sc else ("simulasyon" if sim_sc else "bekleniyor"),
         "last": last_h(list(((sc.get("scada") or {}).get("hours") or {}).keys())) if files_sc else
                 (f"{sim_sc[-1][-11:-4]}" if sim_sc else None),
         "files": [f.get("file") for f in files_sc] if files_sc else [os.path.basename(x) for x in sim_sc]},
        {"id": "ems", "src": "CRRC EMS/PCS (data/ems, salt okunur; onaylı veri noktaları bekleniyor)",
         "mode": "dosya" if files_ems else "bekleniyor",
         "last": last_h(list(((sc.get("ems") or {}).get("hours") or {}).keys())) if files_ems else None,
         "files": [f.get("file") for f in files_ems]},
        {"id": "program", "src": "Trader/PRE onaylı program (data/program)",
         "mode": "dosya" if real_p else ("simulasyon" if sim_p else "bekleniyor"),
         "last": last_time(real_p) or last_time(sim_p), "files": prog_files},
        {"id": "invoice", "src": "Alıcı faturası / tutanak (data/invoices)",
         "mode": "dosya" if invoices else ("simulasyon" if read_invoices(SIM_DIR) else "bekleniyor"),
         "last": max(invoices) if invoices else None, "files": sorted({v["file"] for v in invoices.values()})},
        {"id": "opem", "src": "OPEM PZU (opem.md, otomatik)", "mode": "canli" if pj.get("updated") else "bekleniyor",
         "last": pj.get("updated")},
        {"id": "ropex", "src": "OPCOM ROPEX_DAM_H (opcom.ro, otomatik)", "mode": "canli" if rj.get("updated") else "bekleniyor",
         "last": rj.get("updated")},
        {"id": "dez", "src": "Moldelectrica DEZ (dosyadan; GitHub'a 403)", "mode": "dosya" if dez_last else "bekleniyor",
         "last": dez_last, "updated": dj.get("updated")},
        {"id": "weather", "src": "Open-Meteo ECMWF/ICON/GFS (panel, canlı)", "mode": "canli", "last": None},
    ]
    return out


def config_view(cfg):
    out = {}
    for sec in ("contract", "connection", "bess"):
        out[sec] = {k: {"value": v.get("value"), "unit": v.get("unit"), "status": v.get("status"), "source": v.get("source"), "note": v.get("note")}
                    for k, v in cfg[sec].items()}
    out["ems_points"] = cfg.get("ems_points")
    return out


def main(today=None, out_path="ops.json"):
    os.chdir(ROOT)
    cfg = jload("ops_config.json")
    now_dt = datetime.now(TZ)
    today = today or now_dt.date()
    now = now_dt.strftime("%Y-%m-%dT%H:%M")
    rate = margin.eur_mdl()
    spread = float(cfg["contract"]["spread_lei"]["value"])
    c = cfg["contract"]
    if "price_2027" in c:
        AFTER["index"] = c["price_2027"]["value"]
    if "spread_2027_lei" in c:
        AFTER["spread"] = float(c["spread_2027_lei"]["value"])
    m_real, m_sim, m_info = meter_sources()
    p_real, p_sim, p_files = program_sources()
    meters, progs = (m_real, m_sim), (p_real, p_sim)
    invoices = read_invoices(INV_DIR)
    period, mode = pick_period(today, meters, progs, invoices)
    live_days = [(today + timedelta(days=k)).isoformat() for k in (-1, 0, 1)]
    days = {d: build_day(d, rate, spread, meters, progs, False, now) for d in live_days}
    per = []
    if period:
        for d in month_days(period):
            per.append(build_day(d, rate, spread, meters, progs, mode == "simulasyon", now, revise=(mode == "gercek")))
    # eski revizyon dosyalarına dokunulmaz; yalnızca son KEEP_REV_DAYS gün yazılır (yukarıda)
    acc = acceptance(period, mode, per, invoices, rate, spread, cfg) if period else None
    sc = scenarios(period, mode, cfg, rate, spread, meters, progs)
    if acc is not None and sc:
        viol = sum(v["violations"] for v in sc["scenarios"].values())
        acc["checks"].append({"id": "bess_limits", "ok": viol == 0, "v": viol})
    out = {
        "updated": now, "rate": round(rate, 4), "rate_src": "bnm (bess.json)", "spread_lei": spread,
        "config": config_view(cfg), "days": days, "period_days": per, "acceptance": acc, "bess": sc,
        "integration": integration(meters, m_info, progs, p_files, invoices, now),
    }
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    s = (sc or {}).get("scenarios") or {}
    print(f"ops.json: dönem {period} ({mode}), " + ", ".join(
        f"{k} net {v['total']['net_mdl']:,} lei, ek {v['total']['added_vs_s0_mdl']:,}, ihlal {v['violations']}" for k, v in s.items()))
    return out


if __name__ == "__main__":
    main(date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else None)
