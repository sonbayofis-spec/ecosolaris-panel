"""Ecosolaris BESS günlük planı (şarj / deşarj saatleri ve teslim programı).

Girdi: data/forecast/YYYY-MM-DD.json (gün öncesi ECMWF tahmini, kW) ve data/prices/YYYY-MM-DD.json (OPEM PZU, MDL/MWh).
Çıktı: bess.json (panel ve Telegram okur) ve data/bess/YYYY-MM-DD.json (o gün için verilen son plan).

Kurallar (sözleşme 038/03 ve bağlantı koşulları):
- Batarya yalnızca türbinin ürettiği enerjiyle şarj olur; şebekeden çekiş yok.
- Sayaçta (Pilon-95) şebekeye verilen güç 3,96 MW'ı geçemez: rüzgâr − şarj + deşarj ≤ 3,96.
- Satış fiyatı = saatlik piyasa fiyatı − spread (15 EUR/MWh, BNM kuruyla MDL'ye çevrilir).
- Günde en fazla bir tam çevrim.
- Ufuk 48 saat (13.12.2026, kullanıcı kararı): gün için plan, ertesi günün tahmini ve fiyatıyla (yayınlanmadıysa
  7 gün ortalaması) birlikte çözülür, yalnızca ilk 24 saat o günün planıdır. Gün, önceki günün bildirilen programının
  bitiş doluluğuyla başlar (`soc0`) ve ertesi güne enerji bırakabilir (`soc_end`). Ertesi günün tahmini yoksa ya da
  günlerden biri yaz saati günüyse eski kurala döner: 24 saat, gün sonunda boş (`horizon_h` = 24).

Ertesi günün OPEM fiyatı henüz yayınlanmadıysa plan, son 7 günün saatlik ortalamasıyla yapılır ("est");
fiyat yayınlanınca aynı gün yeniden hesaplanır ("opem").

Kullanılabilir kapasite ve çevrim verimi üretici verisi gelene kadar VARSAYIMDIR (USABLE, RTE).
Panel plan gösterir; bataryayı yönetmez.
"""
import json, os, sys, urllib.request, xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import mdtime

TZ = ZoneInfo("Europe/Chisinau")
FC_DIR = os.path.join("data", "forecast")
PRICE_DIR = os.path.join("data", "prices")
OUT_DIR = os.path.join("data", "bess")

P_MW = 2.1          # kullanıcı kararı (25.11.2026): 2,1 MW sabit. CRRC nominal 2,5 MW (0,5C), ortak sistemde ölçülen tavan 2,05–2,16 MW; PCS sınırı CRRC'den gelince güncelle
E_MWH = 5.016       # batarya kapasitesi (CRRC CESS-L5016)
USABLE = 0.90       # kullanılabilir pay (varsayım)
RTE = 0.88          # gidiş-dönüş verimi (varsayım)
LIMIT_MW = 3.96     # sayaçta şebekeye verilebilecek en yüksek güç
from margin import SPREAD_EUR, EUR_MDL_FALLBACK  # trader payı: tek kaynak margin.py
WEAR = 0.0          # MDL / satılan MWh; batarya yıpranma payı (üretici verisi gelince)
Q = 0.02            # hesap adımı, MWh
BNM = "https://www.bnm.md/en/official_exchange_rates?get_xml=1&date={d}"


def eur_rate(day):
    """BNM resmî EUR kuru; alınamazsa (None, yedek)."""
    try:
        req = urllib.request.Request(BNM.format(d=day.strftime("%d.%m.%Y")), headers={"User-Agent": "ecosolaris-panel"})
        root = ET.fromstring(urllib.request.urlopen(req, timeout=30).read())
        for v in root.iter("Valute"):
            if v.findtext("CharCode") == "EUR":
                r = float(v.findtext("Value")) / float(v.findtext("Nominal") or 1)
                if 10 < r < 40:
                    return r, "bnm"
    except Exception as e:  # ağ, biçim
        print(f"BNM kuru alınamadı: {e}", file=sys.stderr)
    return EUR_MDL_FALLBACK, "fallback"


def plan(wind, price, p_mw=P_MW, cap=E_MWH * USABLE, rte=RTE, limit=LIMIT_MW, wear=WEAR, q=Q):
    """wind: saatlik MWh (=ortalama MW), price: saatlik net fiyat (MDL/MWh). (şarj, deşarj) listelerini döndürür.

    Kesin çözüm: karma tamsayılı doğrusal program (scipy.optimize.milp). Aynı kısıtlar altında günlük geliri en çoğa
    çıkarır; şarj/deşarj aynı saatte olamaz (saat başına bir ikili değişken). scipy yoksa ya da çözüm alınamazsa
    açgözlü eşleştirmeye (plan_greedy) düşer. Test, iki yöntemi karşılaştırır (tests/test_bess.py).
    """
    try:
        import numpy as np
        from scipy.optimize import milp, LinearConstraint, Bounds
    except ImportError:
        return plan_greedy(wind, price, p_mw, cap, rte, limit, wear, q)
    n = len(wind)
    ec = rte ** 0.5
    cmax = [min(p_mw, max(w, 0.0)) for w in wind]
    # değişkenler: c[0..n-1], d[0..n-1], z[0..n-1] (z=1: o saat şarj saati)
    obj = np.concatenate([np.array(price, float), -(np.array(price, float) - wear), np.zeros(n)])
    A, lo, hi = [], [], []
    def row(c=None, d=None, z=None):
        r = np.zeros(3 * n)
        for k, (blk, v) in enumerate(((0, c), (n, d), (2 * n, z))):
            if v is not None:
                r[blk:blk + n] = v
        return r
    for h in range(n):
        tri = np.array([1.0 if k <= h else 0.0 for k in range(n)])
        A.append(row(c=ec * tri, d=-tri / ec)); lo.append(0.0); hi.append(cap)       # doluluk 0..cap
        e = np.zeros(n); e[h] = 1.0
        A.append(row(c=-e, d=e)); lo.append(-np.inf); hi.append(limit - wind[h])       # sayaç sınırı
        A.append(row(c=e, z=-cmax[h] * e)); lo.append(-np.inf); hi.append(0.0)         # şarj ancak şarj saatinde
        A.append(row(d=e, z=p_mw * e)); lo.append(-np.inf); hi.append(p_mw)           # deşarj ancak şarj saati değilse
    A.append(row(c=np.full(n, ec))); lo.append(-np.inf); hi.append(cap)               # günde bir çevrim
    A.append(row(c=np.full(n, ec), d=np.full(n, -1.0 / ec))); lo.append(0.0); hi.append(0.0)  # gün sonu boş
    ub = np.concatenate([cmax, np.full(n, p_mw), np.ones(n)])
    res = milp(obj, constraints=LinearConstraint(np.array(A), lo, hi), integrality=np.concatenate([np.zeros(2 * n), np.ones(n)]),
               bounds=Bounds(np.zeros(3 * n), ub))
    if res.status != 0 or res.x is None:
        return plan_greedy(wind, price, p_mw, cap, rte, limit, wear, q)
    c = [float(round(max(x, 0.0), 6)) for x in res.x[:n]]
    d = [float(round(max(x, 0.0), 6)) for x in res.x[n:2 * n]]
    if sum(c) * ec < 1e-4 or sum(d) < 1e-4:
        return [0.0] * n, [0.0] * n
    return c, d


def plan_multi(wind, price, soc0=0.0, soc_min=0.0, soc_max=None, end_min=0.0, end_max=None, day_len=24,
               p_mw=P_MW, rte=RTE, limit=LIMIT_MW, wear=WEAR, end_value=0.0, cycle_cap=None):
    """Çok günlük plan (ECO-08): 24/48/72 saat ufuk, değişken başlangıç doluluğu, alt/üst doluluk sınırı, ertesi güne
    enerji aktarımı. Kısıtlar plan() ile aynı (yalnızca türbinden şarj, sayaç ≤ limit, şarj/deşarj aynı saatte yok);
    "günde bir çevrim" her `day_len` saatlik dilimde şarj (bataryaya giren) ≤ cycle_cap. soc_min > 0 dengesizlik için
    rezerv bırakır. end_value: ufuk sonunda bataryada kalan MWh'nin değeri (MDL/MWh; 0 = boşaltmaya çalışır).
    (şarj, deşarj, doluluk) döndürür; scipy yoksa ya da çözülemezse None."""
    try:
        import numpy as np
        from scipy.optimize import milp, LinearConstraint, Bounds
    except ImportError:
        return None
    n = len(wind)
    soc_max = E_MWH * USABLE if soc_max is None else soc_max
    end_max = soc_max if end_max is None else end_max
    cycle_cap = soc_max if cycle_cap is None else cycle_cap
    ec = rte ** 0.5
    cmax = [min(p_mw, max(w, 0.0)) for w in wind]
    pr = np.array(price, float)
    obj = np.concatenate([pr - end_value * ec, -(pr - wear) + end_value / ec, np.zeros(n)])
    A, lo, hi = [], [], []
    def row(c=None, d=None, z=None):
        r = np.zeros(3 * n)
        for blk, v in ((0, c), (n, d), (2 * n, z)):
            if v is not None:
                r[blk:blk + n] = v
        return r
    for h in range(n):
        tri = np.array([1.0 if k <= h else 0.0 for k in range(n)])
        A.append(row(c=ec * tri, d=-tri / ec)); lo.append(soc_min - soc0); hi.append(soc_max - soc0)
        e = np.zeros(n); e[h] = 1.0
        A.append(row(c=-e, d=e)); lo.append(-np.inf); hi.append(limit - wind[h])
        A.append(row(c=e, z=-cmax[h] * e)); lo.append(-np.inf); hi.append(0.0)
        A.append(row(d=e, z=p_mw * e)); lo.append(-np.inf); hi.append(p_mw)
    for s in range(0, n, day_len):
        blk = np.zeros(n); blk[s:s + day_len] = ec
        A.append(row(c=blk)); lo.append(-np.inf); hi.append(cycle_cap)
    A.append(row(c=np.full(n, ec), d=np.full(n, -1.0 / ec))); lo.append(end_min - soc0); hi.append(end_max - soc0)
    ub = np.concatenate([cmax, np.full(n, p_mw), np.ones(n)])
    res = milp(obj, constraints=LinearConstraint(np.array(A), lo, hi),
               integrality=np.concatenate([np.zeros(2 * n), np.ones(n)]), bounds=Bounds(np.zeros(3 * n), ub))
    if res.status != 0 or res.x is None:
        return None
    c = [float(round(max(x, 0.0), 6)) for x in res.x[:n]]
    d = [float(round(max(x, 0.0), 6)) for x in res.x[n:2 * n]]
    soc, s = [], soc0
    for h in range(n):
        s += c[h] * ec - d[h] / ec
        soc.append(round(s, 6))
    return c, d, soc


def plan_revise(wind, price, target, soc0=0.0, penalty=0.0, wear=WEAR, p_mw=P_MW, rte=RTE, limit=LIMIT_MW,
                cap=E_MWH * USABLE, cycle_left=None, end_soc=0.0):
    """Gün içi yeniden plan (ECO-07): kalan saatler için güncel rüzgâr tahminiyle. `target`: o saatlere ait bildirilmiş
    teslim programı (MWh); bildirimden sapma MWh başına `penalty` (MDL) ile cezalandırılır (0 = yalnızca gelir).
    Bildirilen program DEĞİŞTİRİLMEZ; bu yalnızca öneri. Gün sonu doluluğu `end_soc` (programın bitişi; ertesi günün
    programı buna dayanır). (şarj, deşarj, şebeke) ya da None.
    `penalty` tek sayı ya da (fazla, eksik) çifti olabilir: Moldelectrica tek dengesizlik fiyatıyla fazla teslim çok
    daha pahalı (dez.penalties)."""
    try:
        import numpy as np
        from scipy.optimize import milp, LinearConstraint, Bounds
    except ImportError:
        return None
    n = len(wind)
    if n == 0:
        return [], [], []
    ec = rte ** 0.5
    cycle_left = cap if cycle_left is None else cycle_left
    cmax = [min(p_mw, max(w, 0.0)) for w in wind]
    pr = np.array(price, float)
    pen_up, pen_dn = penalty if isinstance(penalty, (tuple, list)) else (penalty, penalty)
    # değişkenler: c, d, z, u+ (fazla), u- (eksik)
    obj = np.concatenate([pr, -(pr - wear), np.zeros(n), np.full(n, pen_up), np.full(n, pen_dn)])
    A, lo, hi = [], [], []
    def row(c=None, d=None, z=None, up=None, um=None):
        r = np.zeros(5 * n)
        for blk, v in ((0, c), (n, d), (2 * n, z), (3 * n, up), (4 * n, um)):
            if v is not None:
                r[blk:blk + n] = v
        return r
    for h in range(n):
        tri = np.array([1.0 if k <= h else 0.0 for k in range(n)])
        A.append(row(c=ec * tri, d=-tri / ec)); lo.append(-soc0); hi.append(cap - soc0)
        e = np.zeros(n); e[h] = 1.0
        A.append(row(c=-e, d=e)); lo.append(-np.inf); hi.append(limit - wind[h])
        A.append(row(c=e, z=-cmax[h] * e)); lo.append(-np.inf); hi.append(0.0)
        A.append(row(d=e, z=p_mw * e)); lo.append(-np.inf); hi.append(p_mw)
        # wind − c + d − target = u+ − u-
        A.append(row(c=-e, d=e, up=-e, um=e)); lo.append(target[h] - wind[h]); hi.append(target[h] - wind[h])
    A.append(row(c=np.full(n, ec))); lo.append(-np.inf); hi.append(max(cycle_left, 0.0))
    A.append(row(c=np.full(n, ec), d=np.full(n, -1.0 / ec))); lo.append(end_soc - soc0); hi.append(end_soc - soc0)
    ub = np.concatenate([cmax, np.full(n, p_mw), np.ones(n), np.full(n, np.inf), np.full(n, np.inf)])
    res = milp(obj, constraints=LinearConstraint(np.array(A), lo, hi),
               integrality=np.concatenate([np.zeros(2 * n), np.ones(n), np.zeros(2 * n)]),
               bounds=Bounds(np.zeros(5 * n), ub))
    if res.status != 0 or res.x is None:
        return None
    c = [float(round(max(x, 0.0), 6)) for x in res.x[:n]]
    d = [float(round(max(x, 0.0), 6)) for x in res.x[n:2 * n]]
    return c, d, [round(wind[h] - c[h] + d[h], 6) for h in range(n)]


def plan_greedy(wind, price, p_mw=P_MW, cap=E_MWH * USABLE, rte=RTE, limit=LIMIT_MW, wear=WEAR, q=Q):
    """Yedek yöntem. Açgözlü eşleştirme: her adımda q MWh'yi en çok kazandıran (şarj saati → sonraki deşarj saati) çiftine verir;
    güç, rüzgâr, sayaç sınırı ve doluluk kısıtlarını korur.  Bazı dizilimlerde en iyi planı kaçırabilir (bkz. tests/test_bess.py).
    """
    n = len(wind)
    ec = rte ** 0.5
    c, d, soc = [0.0] * n, [0.0] * n, [0.0] * n   # soc[h]: h saatinin sonundaki doluluk
    stored = 0.0
    eps = 1e-9
    while stored + q * ec <= cap + eps:
        best, pair = eps, None
        for hc in range(n):
            if d[hc] > 0 or c[hc] + q > min(p_mw, max(wind[hc], 0.0)) + eps:
                continue
            for hd in range(hc + 1, n):
                g = (price[hd] - wear) * q * rte - price[hc] * q
                if g <= best or c[hd] > 0:
                    continue
                if d[hd] + q * rte > p_mw + eps or wind[hd] + d[hd] + q * rte > limit + eps:
                    continue
                if max(soc[hc:hd]) + q * ec > cap + eps:
                    continue
                best, pair = g, (hc, hd)
        if not pair:
            break
        hc, hd = pair
        c[hc] += q
        d[hd] += q * rte
        for h in range(hc, hd):
            soc[h] += q * ec
        stored += q * ec
    return c, d


HORIZON_DAYS = 2   # 48 saatlik plan (ECO-08; kullanıcı kararı 13.12.2026). 1 = eski günlük plan (gün sonunda boş)


def day_plan(day, wind, price, src, spread, issued=None, soc0=0.0, ahead=None, horizon_days=None, end_fixed=None,
             carry_price=None):
    """Günün planı. soc0: gün başındaki doluluk (MWh, önceki günün programından). ahead: (rüzgâr, ham fiyat, kaynak)
    ertesi gün için; verilirse 48 saatlik ufukla çözülür ve günün sonunda bataryada enerji kalabilir. end_fixed: gün
    sonu doluluğu sabit (bugünün programı donmuşsa onun bitişi; ertesi günün planı buna dayanır). carry_price: gün
    sonunda kalan enerjinin satılacağı net fiyat (MDL/MWh) bilinmiyorsa (end_fixed) dışarıdan verilir."""
    horizon_days = HORIZON_DAYS if horizon_days is None else horizon_days
    net = [p - spread for p in price]
    n = len(wind)
    cap = E_MWH * USABLE
    soc0 = min(max(soc0 or 0.0, 0.0), cap)
    res, horizon, ahead_src = None, n, None
    if end_fixed is not None:
        e = min(max(end_fixed, 0.0), cap)
        res = plan_multi(list(wind), net, soc0=soc0, end_min=e, end_max=e, day_len=n)
    elif horizon_days >= 2 and ahead and n == 24 and len(ahead[0]) == 24 and len(ahead[1]) == 24:
        res = plan_multi(list(wind) + list(ahead[0]), net + [p - spread for p in ahead[1]], soc0=soc0, day_len=24)
        if res:
            horizon, ahead_src = 48, ahead[2]
    if res is None and soc0 > 1e-6:
        res = plan_multi(list(wind), net, soc0=soc0, day_len=n)   # devreden enerjiyle 24 saat, gün sonunda boş
    if res and horizon == 48:
        d2, p2 = res[1][n:], [p - spread for p in ahead[1]]
        if sum(d2) > 1e-6:
            carry_price = sum(a * b for a, b in zip(d2, p2)) / sum(d2)
    if res:
        c, d = res[0][:n], res[1][:n]
    else:
        c, d = plan(wind, net)
        soc0 = 0.0   # çözücü yok: eski açgözlü plan boş başlar
    grid = [wind[h] - c[h] + d[h] for h in range(n)]
    ec = RTE ** 0.5
    soc, s = [], soc0
    for h in range(n):
        s += c[h] * ec - d[h] / ec
        soc.append(max(s, 0.0))
    base = sum(w * p for w, p in zip(wind, net))
    total = sum(g * p for g, p in zip(grid, net))
    soc_end = soc[-1] if soc else soc0
    soc_end = 0.0 if soc_end < 0.005 else soc_end
    # Devreden enerji: gün başında bataryada olan, o günün satış saatlerinin ortalama fiyatıyla; gün sonunda kalan,
    # 48 saatlik planda satılacağı saatlerin ortalama fiyatıyla değerlenir. Böylece ertesi gün için şarj eden gün eksi
    # görünmez. extra_cash_mdl yalnızca o günün nakit akışı.
    dprice = sum(a * b for a, b in zip(d, net)) / sum(d) if sum(d) > 1e-6 else max(net)
    v_in = soc0 * ec * dprice
    v_out = soc_end * ec * (carry_price if carry_price is not None else dprice)
    r3 = lambda a: [round(x, 3) for x in a]
    return {"date": day, "price_src": src, "forecast_issued": issued, "wind": r3(wind), "price": [round(p, 1) for p in net],
            "charge": r3(c), "discharge": r3(d), "grid": r3(grid), "soc": r3(soc),
            # 48 saatlik plan: gün başı/sonu doluluğu ve devreden enerjinin değeri (bkz. yukarı).
            "horizon_h": horizon, "ahead_price_src": ahead_src, "soc0": round(soc0, 3), "soc_end": round(soc_end, 3),
            "carry_in_mdl": round(v_in), "carry_out_mdl": round(v_out), "extra_cash_mdl": round(total - base),
            "base_mdl": round(base), "extra_mdl": round(total - base + v_out - v_in), "sold_mwh": round(sum(d), 2),
            "charged_mwh": round(sum(c), 2), "peak_mw": round(max(grid), 2),
            # ECO-06: çevrim kaybı (dönüşümde kaybolan, gelirde zaten var, bilgi), eşdeğer tam çevrim, yıpranma senaryoları
            "loss_mwh": round(sum(c) * (1 - ec) + sum(d) * (1 / ec - 1), 2), "efc": round(sum(d) / E_MWH, 3), "econ": wear_econ(wind, net, spread / SPREAD_EUR if spread else None),
            # Duvar saati (0–23), satır başına: yaz saati günlerinde 23/25 satır olur (Mart: 03 yok, Ekim: 03 iki kez).
            "hours": mdtime.local_hours(day) if len(wind) == mdtime.hours_in_day(day) else list(range(len(wind)))}


def wear_econ(wind, net, rate=None):
    """Yıpranma maliyeti senaryoları (bess_econ.WEAR_EUR, EUR/deşarj MWh): her biri için plan yeniden çözülür, çünkü
    yıpranma kârsız çevrimleri plandan çıkarır. {EUR: {extra, wear, net, discharged}} (MDL, MWh). Bilgi amaçlı;
    günlük planın kendisi WEAR ile yapılır."""
    import bess_econ
    from margin import eur_mdl
    rate = rate or eur_mdl()
    out = {}
    for w in bess_econ.WEAR_EUR:
        r = bess_econ.econ(wind, net, net, w * rate)
        out[str(int(w))] = {k: r[k] for k in ("extra", "wear", "net", "discharged")}
    return out


# Moldova saatleri (OPEM işlem takvimi 1.7.2026'dan; ANRE 853 md. 95). Hepsi teslimden önceki gün.
NOTIFY_H, NOTIFY_M = 9, 30  # PZU teklif kapısı: alıcıya verilen gün öncesi satış programı en geç bu anda donar
FINAL_H = 15                # Moldelectrica'ya fiziksel bildirim son saati: OPEM sonucu (09:40) bilinerek nihai program
# Trader programı 09:30'dan önce isteyebilir; 15:00'e kadar ikinci (güncel) program gönderme hakkı sözleşmeye bağlıdır.


def notify_deadline(day):
    d = datetime.fromisoformat(day).date() - timedelta(days=1)
    return datetime(d.year, d.month, d.day, NOTIFY_H, NOTIFY_M, tzinfo=TZ)


def final_deadline(day):
    d = datetime.fromisoformat(day).date() - timedelta(days=1)
    return datetime(d.year, d.month, d.day, FINAL_H, tzinfo=TZ)


def snapshot(rec, now):
    return {"issued": now.strftime("%Y-%m-%dT%H:%M"), "price_src": rec["price_src"], "forecast_issued": rec.get("forecast_issued"),
            "soc0": rec.get("soc0", 0.0), "charge": rec["charge"], "discharge": rec["discharge"], "grid": rec["grid"], "extra_mdl": rec["extra_mdl"]}


def freeze(nt, rec, now, dl):
    """Son tarihten (dl) önceki son plan; sonra donar. Son tarihten sonra ilk kez hesaplandıysa `late: true`."""
    if nt and datetime.fromisoformat(nt["issued"]).replace(tzinfo=TZ) < dl:
        return nt if now >= dl else snapshot(rec, now)
    if now < dl:
        return snapshot(rec, now)
    return nt or {**snapshot(rec, now), "late": True}


def programs(old, rec, now):
    """ECO-07: günün ayrı programları. `first`: o gün için ilk hesaplanan plan, hiç değişmez. `notified`: PZU teklif
    kapısından (önceki gün 09:30) önceki son plan, yani gün öncesi satılan program; sonra donar. `final`: fiziksel bildirim
    son saatinden (önceki gün 15:00) önceki son plan; OPEM sonucu (09:40) bilinerek yapılır, sonra donar. Son tarihten
    sonra ilk kez hesaplanan günde plan `late: true` ile kaydedilir. Alıcıya fiilen bildirilen program farklıysa (elle)
    o esastır."""
    old = old or {}
    first = old.get("first") or snapshot(rec, now)
    dl, fl = notify_deadline(rec["date"]), final_deadline(rec["date"])
    return {"first": first, "notified": freeze(old.get("notified"), rec, now, dl),
            "final": freeze(old.get("final"), rec, now, fl),
            "notify_deadline": dl.strftime("%Y-%m-%dT%H:%M"), "final_deadline": fl.strftime("%Y-%m-%dT%H:%M")}


def load_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def wind_mwh(day):
    f = load_json(os.path.join(FC_DIR, f"{day}.json"))
    if not f or len((f.get("kw") or {}).get("e") or []) != mdtime.hours_in_day(day):  # yaz saati günü 23/25
        return None
    return [max(k, 0.0) * f.get("net", 0.92) / 1000.0 for k in f["kw"]["e"]]


def wind_ahead(day):
    """Ertesi günün rüzgârı (MWh): o günün kaydı varsa o, yoksa bir önceki günün kaydındaki `after` (forecast_log
    aynı sabah alınan tahminden 2. günü de yazar). Bulunamazsa None."""
    w = wind_mwh(day)
    if w:
        return w
    prev = (datetime.fromisoformat(day).date() - timedelta(days=1)).isoformat()
    f = load_json(os.path.join(FC_DIR, f"{prev}.json")) or {}
    a = f.get("after") or {}
    if a.get("date") != day or len(a.get("e") or []) != mdtime.hours_in_day(day):
        return None
    return [max(k, 0.0) * f.get("net", 0.92) / 1000.0 for k in a["e"]]


def end_soc(prog, soc0=0.0):
    """Programın (plan ya da first/notified/final kaydı) bitiş doluluğu, MWh."""
    if not prog or not prog.get("charge"):
        return 0.0
    ec = RTE ** 0.5
    s = prog.get("soc0", soc0) or 0.0
    s += sum(c * ec - d / ec for c, d in zip(prog["charge"], prog["discharge"]))
    return 0.0 if s < 0.005 else min(s, E_MWH * USABLE)


def carry_price_of(rec):
    """Bir günün satış saatlerinin ortalama net fiyatı (önceki günden devreden enerjinin değeri için)."""
    if not rec or sum(rec["discharge"]) < 1e-6:
        return None
    return sum(a * b for a, b in zip(rec["discharge"], rec["price"])) / sum(rec["discharge"])


def start_soc(day, mem=None):
    """Gün başı doluluğu: önceki günün uygulanacak programı (final, yoksa notified, yoksa son plan) bitişi."""
    prev = (datetime.fromisoformat(day).date() - timedelta(days=1)).isoformat()
    rec = load_json(os.path.join(OUT_DIR, f"{prev}.json")) or (mem or {}).get(prev)
    if not rec:
        return 0.0
    return end_soc(rec.get("final") or rec.get("notified") or rec, rec.get("soc0", 0.0))


def price_for(day):
    """(fiyat listesi, kaynak). Yayınlanmışsa OPEM; değilse önceki en çok 7 (24 saatlik) günün saatlik ortalaması,
    günün gerçek saatlerine yayılmış (yaz saati günü 23/25 değer)."""
    p = load_json(os.path.join(PRICE_DIR, f"{day}.json"))
    if p and len(p) == mdtime.hours_in_day(day):
        return [float(x) for x in p], "opem"
    prev, d0 = [], datetime.fromisoformat(day).date()
    for k in range(1, 15):
        q = load_json(os.path.join(PRICE_DIR, f"{(d0 - timedelta(days=k)).isoformat()}.json"))
        if q and len(q) == 24:
            prev.append(q)
        if len(prev) == 7:
            break
    if len(prev) < 3:
        return None, None
    return mdtime.fit_day([sum(x[h] for x in prev) / len(prev) for h in range(24)], day), "est"


def main():
    now = datetime.now(TZ)
    rate, rate_src = eur_rate(now.date())
    spread = SPREAD_EUR * rate
    days = {}
    # Yarın önce: bugünün donmuş programı gün sonunda enerji bırakıyorsa onun değeri yarının satış fiyatıyla hesaplanır.
    for k in (1, 0):
        day = (now.date() + timedelta(days=k)).isoformat()
        w = wind_mwh(day)
        p, src = price_for(day)
        if not w or not p:
            print(f"{day}: {'tahmin' if not w else 'fiyat'} yok, plan yapılmadı")
            continue
        nd = (now.date() + timedelta(days=k + 1)).isoformat()
        nw, (npx, nsrc) = wind_ahead(nd), price_for(nd)
        ahead = (nw, npx, nsrc) if nw and npx else None
        # Bugünün programı (fiziksel bildirim, dün 15:00) donmuşsa gün sonu doluluğu onunla aynı kalır: yarının planı ona dayanır.
        cur = load_json(os.path.join(OUT_DIR, f"{day}.json")) or {}
        frozen = (cur.get("final") or cur.get("notified")) if now >= final_deadline(day) else None
        days[day] = day_plan(day, w, p, src, spread, (load_json(os.path.join(FC_DIR, f"{day}.json")) or {}).get("issued"),
                             soc0=start_soc(day, days), ahead=ahead,
                             end_fixed=end_soc(frozen, cur.get("soc0", 0.0)) if frozen and HORIZON_DAYS >= 2 else None,
                             carry_price=carry_price_of(days.get(nd)))
        r = days[day]
        print(f"{day}: fiyat={src}, ufuk {r['horizon_h']} saat, doluluk {r['soc0']}→{r['soc_end']} MWh, "
              f"satılan {r['sold_mwh']} MWh, ek gelir {r['extra_mdl']} MDL")
    days = dict(sorted(days.items()))
    params = {"p_mw": P_MW, "e_mwh": E_MWH, "usable": USABLE, "rte": RTE, "limit_mw": LIMIT_MW, "horizon_days": HORIZON_DAYS,
              "spread_eur": SPREAD_EUR, "eur_mdl": round(rate, 4), "eur_src": rate_src, "spread_mdl": round(spread, 1)}
    old = load_json("bess.json") or {}
    changed = old.get("days") != days or old.get("params") != params
    out = {"unit": "MWh, MDL/MWh", "updated": now.strftime("%Y-%m-%dT%H:%M") if changed or not old.get("updated") else old["updated"],
           "params": params, "days": days}
    with open("bess.json", "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    os.makedirs(OUT_DIR, exist_ok=True)
    for day, rec in days.items():
        path = os.path.join(OUT_DIR, f"{day}.json")
        out_day = {"params": params, **rec, **programs(load_json(path), rec, now)}
        with open(path, "w", encoding="utf-8") as f:
            json.dump(out_day, f, ensure_ascii=False, separators=(",", ":"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
