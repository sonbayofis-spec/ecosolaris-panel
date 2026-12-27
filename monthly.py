"""Aylık ortak özeti → data/monthly/YYYY-MM.json, reports/aylik/ecosolaris_YYYY-MM_<dil>.xlsx, Telegram.

Geçen ayın üretimi, OPEM ve ROPEX net geliri (trader payı düşülmüş), manuel fiyatla gelir, uzun dönem normale
(annual.json aylık P50/P90) göre durum, en rüzgârlı/en sakin gün ve duruşlar.

Üretim: günün 24 (23/25) saatinin tamamı için sayaç verisi varsa (actual.csv + data/meter) ÖLÇÜM, yoksa sabah
kaydedilen gün öncesi TAHMİN (data/forecast). Hangi günün hangisi olduğu dosyada ve mesajda yazar.
Gelir hesabı panelin Arşiv bölümü ve report.py ile aynıdır (saatlik fiyat × saatlik üretim, trader payı margin.py).

Dengesizlik riski (13.12.2026): Moldelectrica DEZ fiyatlarıyla (data/dez). Sayaç verisi olan günde ölçülen bedel
(imbalance.json, taahhüt − gerçek); olmayan günde TAHMİNİ risk: her saat beklenen tahmin sapması (ERR_BINS) ×
|gün öncesi net fiyat − DEZ|. Sapma yönü bilinmediği için saatlerin yarısı zararlı sayılır; hepsi ters yöndeyse
"kötü durum". Lehe sapmaların kazancı düşülmez (yalnızca maliyet). Dengesizliğin üreticiye DEZ ile aynen yansıdığı varsayılır (Model A, doğrulanmadı); DEZ operatif fiyattır.

Kullanım
  python monthly.py                 geçen ay, yalnızca dosyaları üretir
  python monthly.py 2026-11         belirli ay
  python monthly.py --due           gönderim zamanı geldiyse 0, gelmediyse 1 ile çıkar (iş akışı için, hızlı)
  python monthly.py --send          geçen ayı üretir ve Telegram'a gönderir (bir kez; data/monthly/sent.json)
Ortam: TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID ("id" ya da "id:dil"), PRICE_LEI (manuel fiyat, varsayılan 2,50).
MONTHLY_DRY=1: göndermeden yazdırır.
"""
import calendar, json, os, sys, urllib.request, uuid
from datetime import datetime
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.abspath(__file__))
TZ = ZoneInfo("Europe/Chisinau")
SEND_DAY_MAX, SEND_HOUR = 3, 9   # ayın 1'i 09:00'dan itibaren; 3'üne kadar gitmediyse yine dener
PANEL = "https://sonbayofis-spec.github.io/ecosolaris-panel/"
# Saatlik gün öncesi tahmin hatası: (tahmin MWh, ortalama |tahmin − gerçek| MWh). 27.10–7.12.2026, 42 gün / 1.008 saat
# kayıtlı ECMWF tahmini ile aynı saatlerin ERA5 100 m üretim hesabı (annual.py ile aynı) karşılaştırıldı; toplam sapma
# tahminin %23'ü, fazla ve eksik dengeli (81 / 74 MWh). ERA5 gerçek rüzgârdan düzgündür: gerçek hata büyük olasılıkla
# daha yüksektir. Sayaç verisi gelince tracking ile yeniden ölçülmeli.
ERR_BINS = [(0.076, 0.062), (0.381, 0.149), (0.894, 0.201), (1.557, 0.204)]

T = {
 "tr": dict(
  mon=["Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık"],
  head="📊 <b>{m} aylık özeti</b> · Ecosolaris Pojăreni",
  prod="Üretim: <b>{v} MWh</b> ({src})", src_fc="sabah kaydedilen tahmin", src_act="sayaç ölçümü", src_mix="{a} gün sayaç, {f} gün tahmin",
  norm="Uzun dönem normali (P50) {p} MWh: <b>{d}</b> · kötü ay (P90) {q} MWh", cover="Kapsam: {n}/{N} gün kayıtlı; normal bu günlere oranlandı.",
  rev="Gelir (trader payı düşülmüş):", opem="OPEM net: <b>{v} lei</b> (ort. {p} lei/kWh)", ropex="ROPEX net: <b>{v} lei</b> (ort. {p} lei/kWh)",
  man="Sabit fiyatla ({p} lei/kWh): {v} lei", diff="ROPEX − OPEM: {v} lei",
  best="En rüzgârlı gün: {d} · {v} MWh", worst="En sakin gün: {d} · {v} MWh",
  down="Duruş/bakım: {e} kayıt, {h} saat, kaçan üretim ≈ {v} MWh", nodown="Duruş/bakım kaydı yok.",
  note="ROPEX'in alıcının fiilen kullandığı endeks olduğu henüz doğrulanmadı.",
  note27="2027 varsayım: OPEM − 180 lei/MWh, ek sözleşme bekleniyor. ROPEX yalnızca karşılaştırma.", link="Panel", xlsx="Ayrıntılı tablo ekte (Excel).",
  sheet="Özet", sheet2="Günlük", s_title="Ecosolaris Pojăreni · {m} aylık özeti", s_made="Hazırlanma: {d}",
  k=["Kalem", "Değer", "Açıklama"], r_prod="Üretim (MWh)", r_p50="Uzun dönem normali P50 (MWh, kayıtlı günlere oranlı)",
  r_p90="Kötü ay P90 (MWh, oranlı)", r_vs="Normale göre", r_days="Kayıtlı gün", r_act="Sayaç ölçümlü gün", r_opem="OPEM net gelir (lei)",
  r_ropex="ROPEX net gelir (lei)", r_man="Sabit fiyatla gelir (lei)", r_eur="OPEM net gelir (EUR)", r_down="Duruş (saat)", r_lost="Duruşta kaçan üretim (MWh)",
  r_fx="EUR/MDL kuru", r_spread_o="OPEM trader payı (lei/MWh)", r_spread="ROPEX trader payı (EUR/MWh)", r_price="Sabit satış fiyatı (lei/kWh)",
  d=["Tarih", "Üretim (MWh)", "Kaynak", "OPEM ort. (lei/kWh)", "OPEM net gelir (lei)", "ROPEX net gelir (lei)", "Sabit fiyatla (lei)", "Duruş (saat)", "Dengesizlik riski (lei)"],
  fc="tahmin", act="sayaç", tot="Toplam",
  imb="Dengesizlik riski (tahmini, DEZ fiyatlarıyla): ≈ <b>{v} lei</b> maliyet{p}; sapmaların hepsi ters yönde olsaydı {m} lei",
  imb_s="Tahmin sapması ≈ {e} MWh · {d} gün DEZ verisi. Lehe sapmaların kazancı düşülmedi; sayaç olmadığı için sapma geçmiş tahmin hatasından.",
  imb_act="Ölçülen dengesizlik bedeli: <b>{v} lei</b> ({d} gün, sayaç)", imb_pct=" (OPEM net gelirin %{p})", imb_none="Dengesizlik riski: bu ay için DEZ fiyatı yok.",
  r_imb="Dengesizlik riski, maliyet (lei)", r_imb_max="Dengesizlik riski, kötü durum (lei)", r_imb_mwh="Beklenen tahmin sapması (MWh)",
  r_imb_act="Ölçülen dengesizlik bedeli (lei)", r_imb_days="DEZ verisi olan gün",
  n_imb="Her saat beklenen sapma × |OPEM net − DEZ|; yön bilinmediği için saatlerin yarısı zararlı sayıldı, lehe saatlerin kazancı düşülmedi.", n_imb_max="Tüm sapmalar sistemle ters yönde olsaydı.",
  n_imb_mwh="42 günlük tahmin ↔ ERA5 karşılaştırmasından; gerçek hata daha büyük olabilir.", n_imb_act="Sayaç günleri: taahhüt edilen program − gerçek üretim, DEZ ile.",
  foot2="Dengesizlik: Moldelectrica DEZ (operatif) fiyatları; dengesizliğin üreticiye aynen yansıdığı varsayıldı, alıcıyla paylaşım doğrulanmadı.",
  foot="Üretim sayaç ölçümü yoksa her sabah 09:30'dan önce kaydedilen gün öncesi tahmindir. Net gelir: saatlik fiyattan trader payı düşülmüş. Normal: 2001–2025 ERA5 ile aynı hesap (annual.json).",
 ),
 "en": dict(
  mon=["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"],
  head="📊 <b>{m} monthly summary</b> · Ecosolaris Pojăreni",
  prod="Output: <b>{v} MWh</b> ({src})", src_fc="forecast saved each morning", src_act="meter reading", src_mix="{a} days metered, {f} days forecast",
  norm="Long-term normal (P50) {p} MWh: <b>{d}</b> · poor month (P90) {q} MWh", cover="Coverage: {n}/{N} days recorded; the normal is scaled to these days.",
  rev="Income (net of trader margin):", opem="OPEM net: <b>{v} lei</b> (avg {p} lei/kWh)", ropex="ROPEX net: <b>{v} lei</b> (avg {p} lei/kWh)",
  man="At the fixed price ({p} lei/kWh): {v} lei", diff="ROPEX − OPEM: {v} lei",
  best="Windiest day: {d} · {v} MWh", worst="Calmest day: {d} · {v} MWh",
  down="Downtime/maintenance: {e} entries, {h} hours, output missed ≈ {v} MWh", nodown="No downtime recorded.",
  note="ROPEX has not yet been confirmed as the index the buyer actually uses.",
  note27="2027 assumption: OPEM − 180 lei/MWh, contract addendum pending. ROPEX is shown for comparison only.", link="Panel", xlsx="Detailed table attached (Excel).",
  sheet="Summary", sheet2="Daily", s_title="Ecosolaris Pojăreni · {m} monthly summary", s_made="Prepared: {d}",
  k=["Item", "Value", "Note"], r_prod="Output (MWh)", r_p50="Long-term normal P50 (MWh, scaled to recorded days)",
  r_p90="Poor month P90 (MWh, scaled)", r_vs="Versus normal", r_days="Recorded days", r_act="Metered days", r_opem="OPEM net income (lei)",
  r_ropex="ROPEX net income (lei)", r_man="Income at fixed price (lei)", r_eur="OPEM net income (EUR)", r_down="Downtime (hours)", r_lost="Output missed in downtime (MWh)",
  r_fx="EUR/MDL rate", r_spread_o="OPEM trader margin (lei/MWh)", r_spread="ROPEX trader margin (EUR/MWh)", r_price="Fixed sale price (lei/kWh)",
  d=["Date", "Output (MWh)", "Source", "OPEM avg (lei/kWh)", "OPEM net income (lei)", "ROPEX net income (lei)", "At fixed price (lei)", "Downtime (hours)", "Imbalance risk (lei)"],
  fc="forecast", act="meter", tot="Total",
  imb="Imbalance risk (estimated, DEZ prices): ≈ <b>{v} lei</b> cost{p}; {m} lei if every deviation went the wrong way",
  imb_s="Forecast deviation ≈ {e} MWh · {d} days of DEZ data. Gains from favourable deviations are not netted; no meter yet, so the deviation comes from past forecast error.",
  imb_act="Measured imbalance cost: <b>{v} lei</b> ({d} days, meter)", imb_pct=" ({p}% of OPEM net income)", imb_none="Imbalance risk: no DEZ prices for this month.",
  r_imb="Imbalance risk, cost (lei)", r_imb_max="Imbalance risk, worst case (lei)", r_imb_mwh="Expected forecast deviation (MWh)",
  r_imb_act="Measured imbalance cost (lei)", r_imb_days="Days with DEZ data",
  n_imb="Hourly expected deviation × |OPEM net − DEZ|; direction unknown, so half the hours count as losses; gains in favourable hours are not netted.", n_imb_max="If every deviation went against the system.",
  n_imb_mwh="From a 42-day forecast vs ERA5 comparison; the real error may be larger.", n_imb_act="Metered days: committed schedule − actual output, at DEZ.",
  foot2="Imbalance: Moldelectrica DEZ (operational) prices; assumes the imbalance is passed to the producer in full; the split with the buyer is not confirmed.",
  foot="Without meter data, output is the day-ahead forecast saved each morning before 09:30. Net income: hourly price minus the trader margin. Normal: same calculation on ERA5 2001–2025 (annual.json).",
 ),
 "ro": dict(
  mon=["ianuarie", "februarie", "martie", "aprilie", "mai", "iunie", "iulie", "august", "septembrie", "octombrie", "noiembrie", "decembrie"],
  head="📊 <b>Rezumatul lunii {m}</b> · Ecosolaris Pojăreni",
  prod="Producție: <b>{v} MWh</b> ({src})", src_fc="prognoza salvată dimineața", src_act="citire contor", src_mix="{a} zile contor, {f} zile prognoză",
  norm="Normala pe termen lung (P50) {p} MWh: <b>{d}</b> · lună slabă (P90) {q} MWh", cover="Acoperire: {n}/{N} zile înregistrate; normala e raportată la aceste zile.",
  rev="Venit (după marja traderului):", opem="OPEM net: <b>{v} lei</b> (medie {p} lei/kWh)", ropex="ROPEX net: <b>{v} lei</b> (medie {p} lei/kWh)",
  man="La prețul fix ({p} lei/kWh): {v} lei", diff="ROPEX − OPEM: {v} lei",
  best="Cea mai vântoasă zi: {d} · {v} MWh", worst="Cea mai calmă zi: {d} · {v} MWh",
  down="Opriri/mentenanță: {e} înregistrări, {h} ore, producție pierdută ≈ {v} MWh", nodown="Nicio oprire înregistrată.",
  note="Nu s-a confirmat încă faptul că ROPEX este indicele folosit efectiv de cumpărător.",
  note27="Ipoteză 2027: OPEM − 180 lei/MWh, act adițional în așteptare. ROPEX doar pentru comparație.", link="Panou", xlsx="Tabelul detaliat este atașat (Excel).",
  sheet="Rezumat", sheet2="Zilnic", s_title="Ecosolaris Pojăreni · rezumatul lunii {m}", s_made="Întocmit: {d}",
  k=["Element", "Valoare", "Notă"], r_prod="Producție (MWh)", r_p50="Normala P50 (MWh, raportată la zilele înregistrate)",
  r_p90="Lună slabă P90 (MWh, raportat)", r_vs="Față de normală", r_days="Zile înregistrate", r_act="Zile cu contor", r_opem="Venit net OPEM (lei)",
  r_ropex="Venit net ROPEX (lei)", r_man="Venit la preț fix (lei)", r_eur="Venit net OPEM (EUR)", r_down="Opriri (ore)", r_lost="Producție pierdută în opriri (MWh)",
  r_fx="Curs EUR/MDL", r_spread_o="Marja traderului OPEM (lei/MWh)", r_spread="Marja traderului ROPEX (EUR/MWh)", r_price="Preț fix de vânzare (lei/kWh)",
  d=["Data", "Producție (MWh)", "Sursa", "OPEM medie (lei/kWh)", "Venit net OPEM (lei)", "Venit net ROPEX (lei)", "La preț fix (lei)", "Opriri (ore)", "Risc dezechilibru (lei)"],
  fc="prognoză", act="contor", tot="Total",
  imb="Risc de dezechilibru (estimat, prețuri DEZ): ≈ <b>{v} lei</b> cost{p}; {m} lei dacă toate abaterile ar fi în sens nefavorabil",
  imb_s="Abaterea prognozei ≈ {e} MWh · {d} zile cu date DEZ. Câștigul din abaterile favorabile nu e scăzut; fără contor, abaterea vine din eroarea istorică a prognozei.",
  imb_act="Cost de dezechilibru măsurat: <b>{v} lei</b> ({d} zile, contor)", imb_pct=" ({p}% din venitul net OPEM)", imb_none="Risc de dezechilibru: nu există prețuri DEZ pentru această lună.",
  r_imb="Risc de dezechilibru, cost (lei)", r_imb_max="Risc de dezechilibru, cel mai rău caz (lei)", r_imb_mwh="Abaterea așteptată a prognozei (MWh)",
  r_imb_act="Cost de dezechilibru măsurat (lei)", r_imb_days="Zile cu date DEZ",
  n_imb="Abaterea orară așteptată × |OPEM net − DEZ|; direcția nu se știe, deci jumătate din ore sunt pierderi; câștigul din orele favorabile nu e scăzut.", n_imb_max="Dacă toate abaterile ar fi în sens opus sistemului.",
  n_imb_mwh="Din comparația de 42 de zile prognoză ↔ ERA5; eroarea reală poate fi mai mare.", n_imb_act="Zile cu contor: programul notificat − producția reală, la prețul DEZ.",
  foot2="Dezechilibru: prețuri DEZ Moldelectrica (operative); se presupune că dezechilibrul trece integral la producător; împărțirea cu cumpărătorul nu e confirmată.",
  foot="Fără date de contor, producția este prognoza pentru ziua următoare salvată dimineața înainte de 09:30. Venit net: prețul orar minus marja traderului. Normala: același calcul pe ERA5 2001–2025 (annual.json).",
 ),
}


def jload(p, default=None):
    try:
        with open(os.path.join(ROOT, p), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def err_mwh(f):
    """Tahmin f MWh iken beklenen saatlik |sapma| (MWh), ERR_BINS arasında doğrusal."""
    if f <= ERR_BINS[0][0]:
        return ERR_BINS[0][1] * (0.5 + 0.5 * f / ERR_BINS[0][0])   # rüzgâr yokken de küçük sapma olur
    for (a, ea), (b, eb) in zip(ERR_BINS, ERR_BINS[1:]):
        if f <= b:
            return ea + (eb - ea) * (f - a) / (b - a)
    return ERR_BINS[-1][1]


def imbalance_risk(fc, da, dz):
    """fc: saatlik tahmin MWh, da: gün öncesi net fiyat (MDL/MWh), dz: DEZ (None = yok). (sapma MWh, beklenen lei,
    kötü durum lei, saat)."""
    e_sum = exp = worst = 0.0
    hours = 0
    for h in range(min(len(fc), len(da), len(dz))):
        if dz[h] is None or da[h] is None:
            continue
        e = err_mwh(fc[h])
        gap = abs(da[h] - dz[h])
        e_sum += e; exp += 0.5 * e * gap; worst += e * gap; hours += 1
    return e_sum, exp, worst, hours


def prev_month(now):
    y, m = (now.year, now.month - 1) if now.month > 1 else (now.year - 1, 12)
    return f"{y}-{m:02d}"


def compute(month, price, root=None):
    """Ayın günleri: üretim (sayaç varsa ölçüm, yoksa kayıtlı tahmin) × OPEM/ROPEX/sabit fiyat."""
    global ROOT
    if root:
        ROOT = root
    import mdtime, tracking
    from margin import SPREAD_EUR, eur_mdl, spread_mdl
    fx = eur_mdl(ROOT)
    m_lei = spread_mdl()  # OPEM'den düşülen pay, lei/MWh
    y, mo = map(int, month.split("-"))
    ndays = calendar.monthrange(y, mo)[1]
    actual, _, _ = tracking.read_meter(os.path.join(ROOT, "actual.csv"), os.path.join(ROOT, "data", "meter"))
    events = [e for e in tracking.read_downtime(os.path.join(ROOT, "downtime.csv"))
              if e[0].strftime("%Y-%m") <= month <= e[1].strftime("%Y-%m")]
    down = tracking.down_hours(events)
    ropex = (jload("ropex.json", {}) or {}).get("days", {})
    dez = jload(f"data/dez/{month}.json", {}) or {}
    measured = (jload("imbalance.json", {}) or {}).get("days", {})
    days, lost = [], 0.0
    for k in range(1, ndays + 1):
        d = f"{month}-{k:02d}"
        f = jload(f"data/forecast/{d}.json")
        n = mdtime.hours_in_day(d)
        kw = (f or {}).get("kw", {}).get("e")
        times = (f or {}).get("times") or []
        net = (f or {}).get("net") or 0.92
        fc = [(v or 0) / 1000 * net for v in kw] if kw and len(kw) == n else None
        labels = [t[:2] for t in times] if len(times) == n else [f"{h:02d}" for h in range(24)]
        act = None
        if n == 24 and all((d, h) in actual for h in labels):
            act = [actual[(d, h)] / 1000 for h in labels]
        mwh = act or fc
        if fc:
            lost += sum(fc[i] for i, h in enumerate(labels) if (d, h) in down)
        if not mwh:
            continue
        p = jload(f"data/prices/{d}.json")
        r = ropex.get(d)
        row = {"date": d, "mwh": round(sum(mwh), 3), "src": "act" if act else "fc",
               "down_h": sum(1 for h in labels if (d, h) in down), "fixed_lei": round(sum(mwh) * 1000 * price, 0),
               "opem_lei": None, "opem_avg": None, "ropex_lei": None, "ropex_avg": None,
               "imb_mwh": None, "imb_lei": None, "imb_max_lei": None, "imb_h": 0, "imb_src": None}
        if p and len(p) == n and all(v is not None for v in p):
            row["opem_lei"] = round(sum(e * (pp - m_lei) for e, pp in zip(mwh, p)), 0)
            row["opem_avg"] = round(row["opem_lei"] / (row["mwh"] * 1000), 4) if row["mwh"] > 0 else None
            mz = measured.get(d) if act else None
            dz = (dez.get(d) or {}).get("p")
            if mz and mz.get("cost_mdl") is not None:   # sayaç: ölçülen bedel (imbalance.py)
                row.update(imb_mwh=round(mz["surplus_mwh"] + mz["shortfall_mwh"], 3), imb_lei=mz["cost_mdl"],
                           imb_max_lei=None, imb_h=mz.get("dez_hours", 0), imb_src="act")
            elif fc and dz and n == 24:
                e, x, w, hrs = imbalance_risk(fc, [pp - m_lei for pp in p], dz)
                if hrs:
                    row.update(imb_mwh=round(e, 3), imb_lei=round(x), imb_max_lei=round(w), imb_h=hrs, imb_src="est")
        if r and len(r) == n and all(v is not None for v in r):
            row["ropex_lei"] = round(sum(e * (rr - SPREAD_EUR) * fx for e, rr in zip(mwh, r)), 0)
            row["ropex_avg"] = round(row["ropex_lei"] / (row["mwh"] * 1000), 4) if row["mwh"] > 0 else None
        days.append(row)
    A = jload("annual.json") or {}
    mon = next((x for x in A.get("months", []) if x["m"] == mo), None)
    n = len(days)
    tot = lambda k: round(sum(x[k] for x in days if x[k] is not None), 0) if any(x[k] is not None for x in days) else None
    mwh = round(sum(x["mwh"] for x in days), 3)
    out = {"month": month, "updated": datetime.now(TZ).strftime("%Y-%m-%dT%H:%M"), "days_in_month": ndays, "days": n,
           "metered_days": sum(1 for x in days if x["src"] == "act"), "mwh": mwh, "price_lei": price,
           "fx": fx, "spread_eur": SPREAD_EUR, "spread_lei": m_lei, "fixed_lei": tot("fixed_lei"), "opem_lei": tot("opem_lei"), "ropex_lei": tot("ropex_lei"),
           "opem_days": sum(1 for x in days if x["opem_lei"] is not None), "ropex_days": sum(1 for x in days if x["ropex_lei"] is not None),
           "p50": round(mon["p50"] * n / ndays, 1) if mon and n else None, "p90": round(mon["p90"] * n / ndays, 1) if mon and n else None,
           "downtime": {"events": len(events), "hours": sum(1 for d, _ in down if d.startswith(month)),
                        "lost_mwh": round(lost, 2), "list": [{"from": a.strftime("%Y-%m-%dT%H:%M"), "to": b.strftime("%Y-%m-%dT%H:%M"), "reason": w} for a, b, w in events]},
           "daily": days}
    est = [x for x in days if x["imb_src"] == "est"]
    act_i = [x for x in days if x["imb_src"] == "act"]
    out["imbalance"] = {
        "days": len(est) + len(act_i), "hours": sum(x["imb_h"] for x in days),
        "est_days": len(est), "est_mwh": round(sum(x["imb_mwh"] for x in est), 1) if est else None,
        "est_lei": round(sum(x["imb_lei"] for x in est)) if est else None,
        "est_max_lei": round(sum(x["imb_max_lei"] for x in est)) if est else None,
        "act_days": len(act_i), "act_lei": round(sum(x["imb_lei"] for x in act_i)) if act_i else None,
        "opem_lei_same_days": round(sum(x["opem_lei"] for x in days if x["imb_src"])) if any(x["imb_src"] for x in days) else None,
        "method": "DEZ (Moldelectrica, operatif); tahmini günlerde saatlik beklenen sapma (ERR_BINS) × |OPEM net − DEZ| × 0,5 (yalnızca zararlı saatler; lehe saatlerin kazancı düşülmedi), est_max_lei = hepsi ters yönde",
    }
    out["vs_p50"] = round((mwh / out["p50"] - 1) * 100, 1) if out["p50"] else None
    if days:
        b = max(days, key=lambda x: x["mwh"]); w = min(days, key=lambda x: x["mwh"])
        out["best"], out["worst"] = {"date": b["date"], "mwh": b["mwh"]}, {"date": w["date"], "mwh": w["mwh"]}
    return out


def fmt(x, d, lang):
    s = f"{x:,.{d}f}"
    return s if lang == "en" else s.replace(",", "X").replace(".", ",").replace("X", ".")


def mname(month, lang):
    y, m = map(int, month.split("-"))
    return f"{T[lang]['mon'][m - 1]} {y}"


def dname(d, lang):
    return f"{int(d[8:10])} {T[lang]['mon'][int(d[5:7]) - 1][:3]}"


def message(S, lang):
    x, f = T[lang], (lambda v, d=0: fmt(v, d, lang))
    pct = lambda v: (("%" if lang == "tr" else "") + ("+" if v > 0 else "−" if v < 0 else "") + f(abs(v), 1) + ("" if lang == "tr" else "%"))
    a, fcn = S["metered_days"], S["days"] - S["metered_days"]
    src = x["src_act"] if fcn == 0 else x["src_fc"] if a == 0 else x["src_mix"].format(a=a, f=fcn)
    L = [x["head"].format(m=mname(S["month"], lang)), "", "⚡ " + x["prod"].format(v=f(S["mwh"], 1), src=src)]
    if S.get("p50"):
        L.append("📈 " + x["norm"].format(p=f(S["p50"]), d=pct(S["vs_p50"]), q=f(S["p90"])))
    if S["days"] < S["days_in_month"]:
        L.append("ℹ️ " + x["cover"].format(n=S["days"], N=S["days_in_month"]))
    L += ["", "💰 " + x["rev"]]
    if S["opem_lei"] is not None:
        L.append("• " + x["opem"].format(v=f(S["opem_lei"]), p=f(S["opem_lei"] / max(1, sum(d["mwh"] for d in S["daily"] if d["opem_lei"] is not None) * 1000), 2)))
    if S["ropex_lei"] is not None:
        L.append("• " + x["ropex"].format(v=f(S["ropex_lei"]), p=f(S["ropex_lei"] / max(1, sum(d["mwh"] for d in S["daily"] if d["ropex_lei"] is not None) * 1000), 2)))
    if S["opem_lei"] is not None and S["ropex_lei"] is not None and S["opem_days"] == S["ropex_days"]:
        L.append("• " + x["diff"].format(v=("+" if S["ropex_lei"] >= S["opem_lei"] else "−") + f(abs(S["ropex_lei"] - S["opem_lei"]))))
    L.append("• " + x["man"].format(p=f(S["price_lei"], 2), v=f(S["fixed_lei"] or 0)))
    im = S.get("imbalance") or {}
    if im.get("days"):
        L.append("")
        base = im.get("opem_lei_same_days")
        if im.get("act_days"):
            L.append("⚖️ " + x["imb_act"].format(v=f(im["act_lei"]), d=im["act_days"]))
        if im.get("est_days"):
            pc = x["imb_pct"].format(p=f(100 * im["est_lei"] / base, 1)) if base and base > 0 and not im.get("act_days") else ""
            L.append("⚖️ " + x["imb"].format(v=f(im["est_lei"]), m=f(im["est_max_lei"]), p=pc))
            L.append("   " + x["imb_s"].format(e=f(im["est_mwh"], 1), d=im["est_days"]))
    elif "imbalance" in S:
        L += ["", "⚖️ " + x["imb_none"]]
    if S.get("best"):
        L += ["", "🌬 " + x["best"].format(d=dname(S["best"]["date"], lang), v=f(S["best"]["mwh"], 1)),
              "🍃 " + x["worst"].format(d=dname(S["worst"]["date"], lang), v=f(S["worst"]["mwh"], 1))]
    dt = S["downtime"]
    L.append("🔧 " + (x["down"].format(e=dt["events"], h=f(dt["hours"], 1), v=f(dt["lost_mwh"], 1)) if dt["events"] else x["nodown"]))
    from margin import price_assumed
    L += ["", "<i>" + x["note27" if price_assumed(S["month"]) else "note"] + "</i>"]
    L += [x["xlsx"], f'<a href="{PANEL}">{x["link"]} →</a>']
    return "\n".join(L)


def xlsx(S, lang, path):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    x = T[lang]
    wb = Workbook()
    ws = wb.active; ws.title = x["sheet"]
    navy = PatternFill("solid", fgColor="1F3A5F")
    head = lambda row: [setattr(c, "font", Font(bold=True, color="FFFFFF")) or setattr(c, "fill", navy) or
                        setattr(c, "alignment", Alignment(wrap_text=True, vertical="center")) for c in row]
    ws["A1"] = x["s_title"].format(m=mname(S["month"], lang)); ws["A1"].font = Font(bold=True, size=14)
    ws["A2"] = x["s_made"].format(d=S["updated"].replace("T", " "))
    ws.append([]); ws.append(x["k"]); head(ws[4])
    vs = S["vs_p50"] / 100 if S.get("vs_p50") is not None else None
    im = S.get("imbalance") or {}
    rows = [(x["r_prod"], S["mwh"], "#,##0.0", x["src_act"] if S["metered_days"] == S["days"] else x["src_fc"] if not S["metered_days"] else x["src_mix"].format(a=S["metered_days"], f=S["days"] - S["metered_days"])),
            (x["r_p50"], S.get("p50"), "#,##0", ""), (x["r_p90"], S.get("p90"), "#,##0", ""), (x["r_vs"], vs, "+0.0%;-0.0%", ""),
            (x["r_days"], f'{S["days"]}/{S["days_in_month"]}', None, ""), (x["r_act"], S["metered_days"], "0", ""),
            (x["r_opem"], S["opem_lei"], "#,##0", ""), (x["r_eur"], round(S["opem_lei"] / S["fx"], 0) if S["opem_lei"] is not None else None, "#,##0", ""),
            (x["r_ropex"], S["ropex_lei"], "#,##0", x["note"]), (x["r_man"], S["fixed_lei"], "#,##0", ""),
            (x["r_imb"], im.get("est_lei"), "#,##0", x["n_imb"]), (x["r_imb_max"], im.get("est_max_lei"), "#,##0", x["n_imb_max"]),
            (x["r_imb_mwh"], im.get("est_mwh"), "#,##0.0", x["n_imb_mwh"]), (x["r_imb_act"], im.get("act_lei"), "#,##0", x["n_imb_act"]),
            (x["r_imb_days"], f'{im.get("days", 0)}/{S["days"]}', None, ""),
            (x["r_down"], S["downtime"]["hours"], "#,##0.0", ""), (x["r_lost"], S["downtime"]["lost_mwh"], "#,##0.0", ""),
            (x["r_price"], S["price_lei"], "0.00", ""), (x["r_fx"], S["fx"], "0.0000", ""), (x["r_spread_o"], S.get("spread_lei"), "0", ""), (x["r_spread"], S["spread_eur"], "0.0", "")]
    for k, v, nf, note in rows:
        ws.append([k, v, note])
        if nf:
            ws.cell(ws.max_row, 2).number_format = nf
    ws.append([]); ws.append([x["foot"] + " " + x["foot2"]]); ws.cell(ws.max_row, 1).alignment = Alignment(wrap_text=True)
    ws.merge_cells(start_row=ws.max_row, start_column=1, end_row=ws.max_row, end_column=3); ws.row_dimensions[ws.max_row].height = 60
    for col, w in zip("ABC", (46, 16, 60)):
        ws.column_dimensions[col].width = w
    for row in ws.iter_rows(min_row=5, max_row=ws.max_row - 2):
        row[1].alignment = Alignment(horizontal="right")
        row[2].alignment = Alignment(wrap_text=True, vertical="top")
    d2 = wb.create_sheet(x["sheet2"])
    d2.append(x["d"]); head(d2[1]); d2.row_dimensions[1].height = 32
    for r in S["daily"]:
        d2.append([f'{r["date"][8:10]}.{r["date"][5:7]}.{r["date"][:4]}', r["mwh"], x["act"] if r["src"] == "act" else x["fc"],
                   r["opem_avg"], r["opem_lei"], r["ropex_lei"], r["fixed_lei"], r["down_h"] or None, r.get("imb_lei")])
    n = d2.max_row
    d2.append([x["tot"]] + [f"=SUM({c}2:{c}{n})" if c in "BEFGHI" else None for c in "BCDEFGHI"])
    for c in d2[d2.max_row]:
        c.font = Font(bold=True)
    for col, nf, w in zip("ABCDEFGHI", (None, "#,##0.00", None, "0.00", "#,##0", "#,##0", "#,##0", "0", "#,##0"), (12, 13, 11, 13, 16, 16, 15, 10, 15)):
        d2.column_dimensions[col].width = w
        if nf:
            for row in d2.iter_rows(min_row=2, min_col=ord(col) - 64, max_col=ord(col) - 64):
                row[0].number_format = nf
    for w in (ws, d2):
        w.page_setup.orientation = "landscape"
        w.page_setup.fitToWidth, w.page_setup.fitToHeight = 1, 0
        w.sheet_properties.pageSetUpPr.fitToPage = True
    os.makedirs(os.path.dirname(path), exist_ok=True)
    wb.save(path)
    return path


def build(month, price):
    S = compute(month, price)
    os.makedirs(os.path.join(ROOT, "data", "monthly"), exist_ok=True)
    with open(os.path.join(ROOT, "data", "monthly", f"{month}.json"), "w", encoding="utf-8") as f:
        json.dump(S, f, ensure_ascii=False, indent=1)
    files = {lang: xlsx(S, lang, os.path.join(ROOT, "reports", "aylik", f"ecosolaris_{month}_{lang}.xlsx")) for lang in T}
    return S, files


def sent_state():
    return set((jload(os.path.join("data", "monthly", "sent.json"), {}) or {}).get("sent", []))


def due(now):
    m = prev_month(now)
    return now.day <= SEND_DAY_MAX and (now.day > 1 or now.hour >= SEND_HOUR) and m not in sent_state(), m


def send_doc(token, chat, path, cap):
    bnd = uuid.uuid4().hex
    parts = [f'--{bnd}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
             for k, v in {"chat_id": chat, "caption": cap, "parse_mode": "HTML"}.items()]
    parts.append(f'--{bnd}\r\nContent-Disposition: form-data; name="document"; filename="{os.path.basename(path)}"\r\n'
                 f'Content-Type: application/vnd.openxmlformats-officedocument.spreadsheetml.sheet\r\n\r\n'.encode() + open(path, "rb").read() + b"\r\n")
    parts.append(f"--{bnd}--\r\n".encode())
    req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendDocument", data=b"".join(parts),
                                 headers={"Content-Type": f"multipart/form-data; boundary={bnd}"})
    return json.load(urllib.request.urlopen(req, timeout=60)).get("ok", False)


def send_msg(token, chat, text):
    import urllib.parse
    body = urllib.parse.urlencode({"chat_id": chat, "text": text, "parse_mode": "HTML", "disable_web_page_preview": "true"}).encode()
    return json.load(urllib.request.urlopen(f"https://api.telegram.org/bot{token}/sendMessage", data=body, timeout=30)).get("ok", False)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    now = datetime.now(TZ)
    price = float(os.environ.get("PRICE_LEI") or 2.50)
    if "--due" in argv:
        ok, m = due(now)
        print(("Aylık özet zamanı: " if ok else "Aylık özet gerekmiyor: ") + m)
        return 0 if ok else 1
    month = next((a for a in argv if len(a) == 7 and a[4] == "-"), prev_month(now))
    S, files = build(month, price)
    print(message(S, "tr").replace("<b>", "").replace("</b>", "").replace("<i>", "").replace("</i>", ""))
    if "--send" not in argv:
        return 0
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chats = [c.strip() for c in os.environ.get("TELEGRAM_CHAT_ID", "").split(",") if c.strip()]
    if os.environ.get("MONTHLY_DRY") or not token or not chats:
        print("[gönderilmedi: deneme ya da anahtar yok]")
        return 0
    failed = 0
    for c in chats:
        chat, _, lang = c.partition(":")
        lang = lang.lower() if lang.lower() in T else "tr"
        try:
            ok = send_msg(token, chat, message(S, lang)) and send_doc(token, chat, files[lang], mname(month, lang))
        except Exception as e:
            print("Gönderilemedi:", e, file=sys.stderr)
            ok = False
        print(("gönderildi " if ok else "GÖNDERİLEMEDİ ") + chat + " " + lang)
        failed += not ok
    if failed < len(chats):  # en az bir alıcıya gittiyse tekrar gönderme
        st = sent_state() | {month}
        with open(os.path.join(ROOT, "data", "monthly", "sent.json"), "w", encoding="utf-8") as f:
            json.dump({"sent": sorted(st)}, f)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
