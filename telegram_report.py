"""Ecosolaris saat başı Telegram raporu / hourly Telegram report / raport orar Telegram.

GitHub Actions her saat çalıştırır. Open-Meteo'dan ECMWF, ICON ve GFS tahminini çeker,
paneldeki hesabın aynısıyla V90-2.0 MW üretimini bulur ve Telegram'a gönderir.

Uyarılar (aynı çalıştırmada, yalnızca gerektiğinde ayrı mesaj olarak):
  - Fırtına ya da buzlanma 3 saat sonra başlıyorsa: "⚠️ Ecosolaris uyarısı"
    (türbinin durabileceği fırtına, yani ≥ 24 m/s ya da hamle ≥ 32 m/s, gece de sesli gelir)
  - Her sabah 08:00 raporunda: önümüzdeki 3 günün fırtına, buzlanma ve en uzun sakin bakım penceresi
  Eşikler: fırtına = ECMWF göbek hızı ≥ 20 m/s, herhangi bir model ≥ 22 m/s ya da 10 m hamlesi ≥ 25 m/s;
  buzlanma = göbekte ≈ 0,5 °C altı ve yağış ≥ 0,1 mm ya da nem ≥ %95 (en az 2 saat);
  sakin pencere = 08:00–18:00 arasında en az 4 saat rüzgâr 3,5 m/s altında.

Gizli değişkenler (Settings -> Secrets and variables -> Actions -> Secrets):
  TELEGRAM_BOT_TOKEN  BotFather'ın verdiği anahtar
  TELEGRAM_CHAT_ID    alıcı(lar): "123456" ya da dil ile "123456:tr,789012:en,-100345:ro"
                      dil verilmezse Türkçe gönderilir.
İsteğe bağlı değişken (Variables): PRICE_LEI (varsayılan 2.50)
"""
import json, math, os, sys, time, urllib.error, urllib.parse, urllib.request
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from margin import SPREAD_EUR, eur_mdl, price_assumed, spread_mdl
import mdtime

URL = ("https://api.open-meteo.com/v1/forecast?latitude=46.8932&longitude=28.6946"
       "&hourly=wind_speed_10m,wind_speed_80m,wind_speed_100m,wind_speed_120m,wind_speed_180m,wind_direction_100m,temperature_2m"
       "&wind_speed_unit=ms&timezone=Europe%2FChisinau&forecast_days=3"
       "&models=ecmwf_ifs025,icon_seamless,gfs_seamless")
WX_URL = ("https://api.open-meteo.com/v1/forecast?latitude=46.8932&longitude=28.6946"
          "&hourly=temperature_2m,relative_humidity_2m,precipitation,wind_gusts_10m"
          "&wind_speed_unit=ms&timezone=Europe%2FChisinau&forecast_days=4")
PANEL = "https://sonbayofis-spec.github.io/ecosolaris-panel/"
CACHE = os.path.join(".cache", "open_meteo.json")   # son başarılı hava verisi (iş akışında actions/cache ile taşınır)
CACHE_MAX_H = 6                                      # bundan eski kayıtla rapor gönderilmez
STALE = {"tr": "ℹ️ Hava verisi {t} kaydından; kaynak şu an yanıt vermiyor.",
         "en": "ℹ️ Weather data from the {t} snapshot; the source is not responding right now.",
         "ro": "ℹ️ Date meteo din înregistrarea de la {t}; sursa nu răspunde momentan."}
SITE, RHO, NET, HUB, R = 1.14, 1.198, 0.92, 105, 45
NORM = [14.55, 14.07, 14.64, 11.92, 9.16, 8.5, 7.42, 7.44, 9.54, 11.19, 12.38, 14.15]  # aylık normal gün, MWh net: annual.json aylık P50 / gün sayısı (ERA5 2001–2025)
PC = [(3, 0), (3.5, 42), (4, 93), (4.5, 145), (5, 211), (5.5, 284), (6, 391), (6.5, 492), (7, 601), (7.5, 732), (8, 885),
      (8.5, 1088), (9, 1247), (9.5, 1430), (10, 1594), (10.5, 1743), (11, 1861), (11.5, 1948), (12, 1993), (12.5, 2000), (25, 2000)]
MODELS = {"e": "ecmwf_ifs025", "i": "icon_seamless", "g": "gfs_seamless"}
LEVELS = [("10m", 10), ("80m", 80), ("100m", 100), ("120m", 120), ("180m", 180)]
SLICES = [(z, math.sqrt(R * R - (z - HUB) ** 2)) for z in range(60, 151, 5) if R * R - (z - HUB) ** 2 > 0]
ELEV = 176
# Hava yoğunluğu saatlik hesaplanır (panelle aynı): standart atmosfer basıncı ve o saatin sıcaklığı.
# Sıcaklık yoksa RHO kullanılır. Güç eğrisi 1,225 kg/m³ içindir; hız küp kökle ölçeklenir.
HUBP = 101325 * (1 - 2.25577e-5 * (ELEV + HUB)) ** 5.25588


def dens_factor(tc):
    rho = HUBP / (287.05 * (tc - 0.0065 * HUB + 273.15)) if isinstance(tc, (int, float)) and -50 < tc < 50 else RHO
    return (rho / 1.225) ** (1 / 3)


L = {
    "tr": {"mon": ["Oca", "Şub", "Mar", "Nis", "May", "Haz", "Tem", "Ağu", "Eyl", "Eki", "Kas", "Ara"],
           "month": ["Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık"],
           "days": ["Pzt", "Sal", "Çar", "Per", "Cum", "Cmt", "Paz"],
           "dirs": ["kuzey", "kuzeydoğu", "doğu", "güneydoğu", "güney", "güneybatı", "batı", "kuzeybatı"],
           "now": "Şimdi", "of_cap": "kapasite %{p}", "next3": "Sonraki saatler", "h24": "Önümüzdeki 24 saat", "today": "Bugün", "dfull": ["Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar"], "proj": "💰 <b>{d} için tahmini brüt satış</b>: ≈{lei} lei ({lo}–{hi}) · {e} MWh",
           "expected": "beklenen üretim", "conf": "Tahmin güvenilirliği", "levels": ["Yüksek", "Orta", "Düşük"],
           "times": "{m} ortalamasının {x} katı", "pct": "{m} ortalamasına göre %{p}", "lo": "{m} ayı normal üretiminden %{d} az", "hi": "{m} ayı normal üretiminden %{d} fazla", "eq": "{m} ayı normal üretimi düzeyinde", "gross": "brüt satış",
           "stop": "{n} saat rüzgâr yetersiz, üretim yok", "link": "Paneli aç",
           "pr": "hava belirsizliği (P10–P90): {lo}–{hi} MWh · ortanca {mid}", "opem": "OPEM − trader payıyla: {lei} lei (ort. {p} lei/kWh, referans)", "ropex": "ROPEX − trader payıyla: {lei} lei (ort. {p} lei/kWh, referans)", "opem27": "OPEM − trader payıyla: {lei} lei (ort. {p} lei/kWh, 2027 varsayım: OPEM − 180 lei/MWh, ek sözleşme bekleniyor)", "ropex27": "ROPEX − trader payıyla: {lei} lei (ort. {p} lei/kWh, karşılaştırma)", "dec": ","},
    "en": {"mon": ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
           "month": ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"],
           "days": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
           "dirs": ["north", "north-east", "east", "south-east", "south", "south-west", "west", "north-west"],
           "now": "Now", "of_cap": "{p}% of capacity", "next3": "Next hours", "h24": "Next 24 hours", "today": "Today", "dfull": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"], "proj": "💰 <b>Projected gross sales, {d}</b>: ≈{lei} lei ({lo}–{hi}) · {e} MWh",
           "expected": "expected output", "conf": "Forecast confidence", "levels": ["High", "Medium", "Low"],
           "times": "{x}× a normal {m} day", "pct": "{p}% of a normal {m} day", "lo": "{d}% below normal {m} output", "hi": "{d}% above normal {m} output", "eq": "in line with normal {m} output", "gross": "gross sales",
           "stop": "{n} h too calm to produce", "link": "Open panel",
           "pr": "weather uncertainty (P10–P90): {lo}–{hi} MWh · median {mid}", "opem": "At OPEM day-ahead prices less trader margin: {lei} lei (avg {p} lei/kWh, reference)", "ropex": "At ROPEX day-ahead prices less trader margin: {lei} lei (avg {p} lei/kWh, reference)", "opem27": "At OPEM day-ahead prices less trader margin: {lei} lei (avg {p} lei/kWh, 2027 assumption: OPEM − 180 lei/MWh, contract addendum pending)", "ropex27": "At ROPEX day-ahead prices less trader margin: {lei} lei (avg {p} lei/kWh, comparison)", "dec": "."},
    "ro": {"mon": ["ian", "feb", "mar", "apr", "mai", "iun", "iul", "aug", "sep", "oct", "noi", "dec"],
           "month": ["ianuarie", "februarie", "martie", "aprilie", "mai", "iunie", "iulie", "august", "septembrie", "octombrie", "noiembrie", "decembrie"],
           "days": ["Lun", "Mar", "Mie", "Joi", "Vin", "Sâm", "Dum"],
           "dirs": ["nord", "nord-est", "est", "sud-est", "sud", "sud-vest", "vest", "nord-vest"],
           "now": "Acum", "of_cap": "{p}% din capacitate", "next3": "Orele următoare", "h24": "Următoarele 24 de ore", "today": "Azi", "dfull": ["luni", "marți", "miercuri", "joi", "vineri", "sâmbătă", "duminică"], "proj": "💰 <b>Vânzări brute estimate, {d}</b>: ≈{lei} lei ({lo}–{hi}) · {e} MWh",
           "expected": "producție estimată", "conf": "Încredere în prognoză", "levels": ["ridicată", "medie", "scăzută"],
           "times": "de {x} ori o zi normală de {m}", "pct": "{p}% dintr-o zi normală de {m}", "lo": "cu {d}% sub producția normală din {m}", "hi": "cu {d}% peste producția normală din {m}", "eq": "la nivelul producției normale din {m}", "gross": "vânzări brute",
           "stop": "{n} ore fără vânt suficient", "link": "Deschide panoul",
           "pr": "incertitudine meteo (P10–P90): {lo}–{hi} MWh · mediană {mid}", "opem": "La prețurile OPEM pentru ziua următoare, minus marja traderului: {lei} lei (medie {p} lei/kWh, referință)", "ropex": "La prețurile ROPEX pentru ziua următoare, minus marja traderului: {lei} lei (medie {p} lei/kWh, referință)", "opem27": "La prețurile OPEM pentru ziua următoare, minus marja traderului: {lei} lei (medie {p} lei/kWh, ipoteză 2027: OPEM − 180 lei/MWh, act adițional în așteptare)", "ropex27": "La prețurile ROPEX pentru ziua următoare, minus marja traderului: {lei} lei (medie {p} lei/kWh, comparație)", "dec": ","},
}

A = {
    "tr": {"head_daily": "🛠 <b>Ecosolaris · önümüzdeki 3 gün</b>", "head_now": "⚠️ <b>Ecosolaris uyarısı</b>",
           "ice": "🧊 <b>Buzlanma riski</b>: {w}. Göbekte sıcaklık 0 °C civarı ve nem/yağış var; kanatlarda buz tutabilir, türbin durabilir.",
           "storm": "🌪 <b>Kuvvetli rüzgâr</b>: {w}, en yüksek {v} m/s (hamle {g} m/s). Türbin bu hızda tam güçte çalışır; 25 m/s üzerinde güvenlik için durur.",
           "calm": "🔧 <b>Bakıma uygun sakin pencere</b>: {w}. Rüzgâr 3,5 m/s altında, üretim kaybı yok denecek kadar az.",
           "soon": "{h} saat sonra başlıyor", "hours": "{n} saat",
           "c_now": "UYARI · 3 SAAT SONRA", "c_daily": "ÖNÜMÜZDEKİ 3 GÜN",
           "h_storm": "Kuvvetli rüzgâr · tam güç", "h_cut": "Fırtına · türbin durabilir", "h_ice": "Buzlanma riski", "h_calm": "Bakıma uygun sakin pencere",
           "b_storm": "En yüksek {v} m/s, yerde hamle {g} m/s. Türbin bu hızlarda tam güçte (2 MW) çalışır; 25 m/s durma eşiğine yaklaştığı için takip edin.",
           "b_cut": "En yüksek {v} m/s, yerde hamle {g} m/s. 25 m/s'nin üzerinde türbin güvenlik için durur ve bu saatlerde üretim olmaz; rüzgâr 20 m/s altına inince yeniden başlar.",
           "b_ice": "Göbekte sıcaklık 0 °C civarında, nem ya da yağış var. Kanatlarda buz tutabilir; türbin kendini durdurabilir, sahada buz düşmesine dikkat.",
           "b_calm": "Rüzgâr 3,5 m/s altında; üretim kaybı neredeyse sıfır. Planlı bakım için en uygun zaman.",
           "foot": "Eşikler: fırtına ≥ 20 m/s göbek · buzlanma ≈ 0 °C + nem/yağış · sakin < 3,5 m/s (08–18)"},
    "en": {"head_daily": "🛠 <b>Ecosolaris · next 3 days</b>", "head_now": "⚠️ <b>Ecosolaris alert</b>",
           "ice": "🧊 <b>Icing risk</b>: {w}. Near 0 °C at hub height with moisture or precipitation; ice may form on the blades and stop the turbine.",
           "storm": "🌪 <b>Strong wind</b>: {w}, up to {v} m/s (gusts {g} m/s). The turbine runs at full power here; above 25 m/s it shuts down for safety.",
           "calm": "🔧 <b>Calm window for maintenance</b>: {w}. Wind below 3.5 m/s, almost no lost output.",
           "soon": "starts in {h} h", "hours": "{n} h",
           "c_now": "ALERT · IN 3 HOURS", "c_daily": "NEXT 3 DAYS",
           "h_storm": "Strong wind · full power", "h_cut": "Storm · turbine may stop", "h_ice": "Icing risk", "h_calm": "Calm window for maintenance",
           "b_storm": "Up to {v} m/s, ground gusts {g} m/s. The turbine runs at full power (2 MW) at these speeds; watch it, as it is close to the 25 m/s cut-out.",
           "b_cut": "Up to {v} m/s, ground gusts {g} m/s. Above 25 m/s the turbine stops for safety and produces nothing; it restarts once the wind drops below 20 m/s.",
           "b_ice": "Near 0 °C at hub height with moisture or precipitation. Ice may form on the blades and stop the turbine; watch for falling ice on site.",
           "b_calm": "Wind below 3.5 m/s, almost no lost output. Best time for planned maintenance.",
           "foot": "Thresholds: storm ≥ 20 m/s at hub · icing ≈ 0 °C + moisture/precipitation · calm < 3.5 m/s (08–18)"},
    "ro": {"head_daily": "🛠 <b>Ecosolaris · următoarele 3 zile</b>", "head_now": "⚠️ <b>Alertă Ecosolaris</b>",
           "ice": "🧊 <b>Risc de givraj</b>: {w}. În jur de 0 °C la butuc, cu umezeală sau precipitații; pe pale se poate forma gheață, turbina se poate opri.",
           "storm": "🌪 <b>Vânt puternic</b>: {w}, până la {v} m/s (rafale {g} m/s). La această viteză turbina merge la putere maximă; peste 25 m/s se oprește pentru siguranță.",
           "calm": "🔧 <b>Fereastră liniștită pentru mentenanță</b>: {w}. Vânt sub 3,5 m/s, pierdere de producție aproape zero.",
           "soon": "începe în {h} ore", "hours": "{n} ore",
           "c_now": "ALERTĂ · ÎN 3 ORE", "c_daily": "URMĂTOARELE 3 ZILE",
           "h_storm": "Vânt puternic · putere maximă", "h_cut": "Furtună · turbina se poate opri", "h_ice": "Risc de givraj", "h_calm": "Fereastră liniștită pentru mentenanță",
           "b_storm": "Până la {v} m/s, rafale la sol {g} m/s. La aceste viteze turbina merge la putere maximă (2 MW); urmăriți, fiind aproape de pragul de oprire de 25 m/s.",
           "b_cut": "Până la {v} m/s, rafale la sol {g} m/s. Peste 25 m/s turbina se oprește pentru siguranță și nu produce; repornește când vântul scade sub 20 m/s.",
           "b_ice": "În jur de 0 °C la butuc, cu umezeală sau precipitații. Pe pale se poate forma gheață și turbina se poate opri; atenție la gheața care cade.",
           "b_calm": "Vânt sub 3,5 m/s, pierdere de producție aproape zero. Cel mai bun moment pentru mentenanță planificată.",
           "foot": "Praguri: furtună ≥ 20 m/s la butuc · givraj ≈ 0 °C + umezeală/precipitații · calm < 3,5 m/s (08–18)"},
}

def pw(v):
    if not v or v < 3.5 or v > 25:
        return 0.0
    for (a, pa), (b, pb) in zip(PC, PC[1:]):
        if v <= b:
            return pa + (pb - pa) * (v - a) / (b - a)
    return 0.0


def profile(lv):
    def u(z):
        for k in range(len(lv) - 1):
            (z1, u1), (z2, u2) = lv[k], lv[k + 1]
            if z <= z2 or k == len(lv) - 2:
                if u1 > 0.05 and u2 > 0.05:
                    a = math.log(u2 / u1) / math.log(z2 / z1)
                    a = min(max(a, 0), 0.6) if z > z2 else min(max(a, -0.3), 0.9)
                    return u1 * (z / z1) ** a
                return max(0.0, u1 + (u2 - u1) * (z - z1) / (z2 - z1))
        return lv[-1][1]
    return u


def validate_hourly(h):
    """Gelen veri mantıklı mı? Değilse ValueError: iş akışı kırmızı olur, bozuk veriyle rapor ya da kayıt üretilmez."""
    n = len(h.get("time", []))
    if n < 48:
        raise ValueError(f"Saat sayısı yetersiz: {n}")
    for key in MODELS.values():
        for name, _ in LEVELS:
            a = h.get(f"wind_speed_{name}_{key}")
            if a is None:
                continue
            if len(a) != n:
                raise ValueError(f"Uzunluk uyuşmuyor ({key}, {name})")
            if any(v is not None and not 0 <= v <= 60 for v in a):
                raise ValueError(f"Rüzgâr değeri 0–60 m/s dışında ({key}, {name})")
        t = h.get(f"temperature_2m_{key}")
        if t and any(v is not None and not -50 < v < 50 for v in t):
            raise ValueError(f"Sıcaklık −50…50 °C dışında ({key})")
    e = h.get(f"wind_speed_100m_{MODELS['e']}") or []
    k = min(72, n)
    if sum(v is not None for v in e[:k]) < 0.9 * k:
        raise ValueError("ECMWF 100 m verisi eksik")


def compute(h, key):
    hub, kw = [], []
    temps = h.get(f"temperature_2m_{key}") or []
    for i in range(len(h["time"])):
        lv = []
        for name, z in LEVELS:
            arr = h.get(f"wind_speed_{name}_{key}")
            if arr and arr[i] is not None:
                lv.append((z, arr[i] * SITE))
        if len(lv) < 2:
            hub.append(None); kw.append(0.0); continue
        u = profile(lv)
        s = sum(w * u(z) ** 3 for z, w in SLICES); w = sum(w for _, w in SLICES)
        hub.append(u(HUB)); kw.append(pw((s / w) ** (1 / 3) * dens_factor(temps[i] if i < len(temps) else None)))
    return hub, kw


def fmt(x, d, lang):
    s = f"{x:,.{d}f}"
    return s if L[lang]["dec"] == "." else s.replace(",", "X").replace(".", ",").replace("X", ".")


def summary(h, now, price):
    t = h["time"]
    res = {m: compute(h, k) for m, k in MODELS.items() if h.get(f"wind_speed_100m_{k}")}
    key = now.strftime("%Y-%m-%dT%H:00")
    i0 = t.index(key) if key in t else 0
    i1 = min(i0 + 24, len(t))
    hub, kw = res["e"]
    # Eksik saati olan alternatif model (ICON/GFS) aralığa girmez: eksik saat 0 kW sayılır, aralığı yanlış genişletirdi.
    e24 = {m: sum(k[i0:i1]) / 1000 * NET for m, (hb, k) in res.items()
           if m == "e" or all(x is not None for x in hb[i0:i1])}
    lo, hi = min(e24.values()), max(e24.values())
    spread = (hi - lo) / max(sum(e24.values()) / len(e24), 0.5)
    return {
        "hub": hub[i0], "kw": kw[i0],
        "next": [(t[j][11:16], hub[j], kw[j]) for j in range(i0 + 1, min(i0 + 4, len(t)))],
        "e": e24["e"], "lo": lo, "hi": hi, "lei": e24["e"] * 1000 * price, "llo": lo * 1000 * price, "lhi": hi * 1000 * price,
        "ratio": e24["e"] / NORM[now.month - 1], "agree": 0 if spread < 0.3 else 1 if spread < 0.6 else 2,
        "dir": round((h[f"wind_direction_100m_{MODELS['e']}"][i0] % 360) / 45) % 8,
        "stop": sum(1 for j in range(i0, i1) if kw[j] <= 0 and hub[j] is not None),
        "series": [kw[j] for j in range(i0, i1)], "hours": [t[j][11:13] for j in range(i0, i1)],
        **today_sales(t, res, now, price),
    }


def today_sales(t, res, now, price):
    day = now.strftime("%Y-%m-%d")
    idx = [j for j, x in enumerate(t) if x[:10] == day]
    if not idx:
        return {"td_e": 0.0, "td_lei": 0.0, "td_llo": 0.0, "td_lhi": 0.0}
    a, b = idx[0], idx[-1] + 1
    ed = {m: sum(k[a:b]) / 1000 * NET for m, (_, k) in res.items()}
    return {"td_e": ed["e"], "td_lei": ed["e"] * 1000 * price,
            "td_llo": min(ed.values()) * 1000 * price, "td_lhi": max(ed.values()) * 1000 * price}


ENS_URL = ("https://ensemble-api.open-meteo.com/v1/ensemble?latitude=46.8932&longitude=28.6946"
           "&hourly=wind_speed_10m,wind_speed_80m,wind_speed_100m,wind_speed_120m,wind_speed_180m,temperature_2m"
           "&models=ecmwf_ifs025&wind_speed_unit=ms&timezone=Europe%2FChisinau&forecast_days=7")


def fetch_json(url, timeout=30, tries=6, wait=45):
    """Veri okuma (GET): geçici ağ hatasında (zaman aşımı, bağlantı kopması, 5xx/429) bekleyip yeniden dener.
    4xx gibi kalıcı hatalarda ve son denemede hatayı olduğu gibi yükseltir. Open-Meteo saat başlarında birkaç dakika
    yanıt vermeyebiliyor (13.11.2026: 21:00 ve 21:03 UTC başarısız, 21:06 başarılı); varsayılan değerler ~7 dakikayı kapsar. Yalnızca okuma için; mesaj göndermede kullanılmaz."""
    for k in range(tries):
        try:
            return json.load(urllib.request.urlopen(url, timeout=timeout))
        except urllib.error.HTTPError as e:
            if e.code < 500 and e.code != 429 or k == tries - 1:
                raise
            err = e
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            if k == tries - 1:
                raise
            err = e
        print(f"Veri alınamadı ({err}); {wait} sn sonra yeniden denenecek ({k + 2}/{tries}).", file=sys.stderr)
        time.sleep(wait)


def fetch_hourly(url, **kw):
    """Open-Meteo saatlik verisi; zaman etiketleri gerçek Moldova saatine çevrilmiş (yaz saati geçişi, bkz. mdtime)."""
    d = fetch_json(url, **kw)
    h = d["hourly"]
    if "utc_offset_seconds" in d:
        h["time"] = mdtime.relabel(h["time"], d["utc_offset_seconds"])
    return h


def load_forecast(now, path=CACHE):
    """(saatlik veri, kayıt_saati | None). Canlı veri alınırsa önbelleğe yazar ve (h, None) döner.
    Kaynak yanıt vermezse (Open-Meteo, GitHub'ın paylaşılan IP'lerine sık sık 429 veriyor) en çok CACHE_MAX_H saatlik
    son başarılı kaydı kullanır ve kaydın saatini döndürür; o da yoksa hatayı yükseltir."""
    try:
        h = fetch_hourly(URL, tries=4, wait=30)
        validate_hourly(h)
    except Exception as e:
        try:
            with open(path, encoding="utf-8") as f:
                c = json.load(f)
            saved = datetime.fromisoformat(c["saved"])
            age = (now - saved).total_seconds() / 3600
            if not 0 <= age <= CACHE_MAX_H:
                raise ValueError(f"önbellek {age:.1f} saatlik")
            validate_hourly(c["hourly"])
        except Exception as e2:
            print(f"Önbellek kullanılamadı: {e2}", file=sys.stderr)
            raise e
        print(f"Canlı veri alınamadı ({e}); {saved:%H:%M} kaydı kullanılıyor.", file=sys.stderr)
        return c["hourly"], saved
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"saved": now.isoformat(timespec="minutes"), "hourly": h}, f, separators=(",", ":"))
    except OSError as e:
        print("Önbellek yazılamadı:", e, file=sys.stderr)
    return h, None


def ensemble_quantiles(now):
    """ECMWF'in 51 üyesi aynı hesaptan geçirilir; önümüzdeki 24 saatin üretiminde P10/P50/P90 (MWh). Paneldeki ile aynı yöntem."""
    h = fetch_hourly(ENS_URL, timeout=60, tries=2)
    t = h["time"]
    key = now.strftime("%Y-%m-%dT%H:00")
    if key not in t:
        return None
    i0 = t.index(key)
    i1 = i0 + 24
    if i1 > len(t):
        return None
    energies = []
    for m in range(51):
        sfx = "" if m == 0 else f"_member{m:02d}"
        hh = {"time": t}
        for name, _ in LEVELS:
            if h.get(f"wind_speed_{name}{sfx}"):
                hh[f"wind_speed_{name}_X"] = h[f"wind_speed_{name}{sfx}"]
        if h.get(f"temperature_2m{sfx}"):
            hh["temperature_2m_X"] = h[f"temperature_2m{sfx}"]
        if "wind_speed_100m_X" not in hh:
            continue
        _, kw = compute(hh, "X")
        energies.append(sum(kw[i0:i1]) / 1000 * NET)
    if len(energies) < 10:
        return None
    energies.sort()

    def q(p):
        x = (len(energies) - 1) * p
        lo, hi = int(x), min(int(x) + 1, len(energies) - 1)
        return energies[lo] + (energies[hi] - energies[lo]) * (x - lo)
    return {"p10": q(.1), "p50": q(.5), "p90": q(.9)}


def rel_vs_normal(x, month, ratio, f):
    """Normal güne göre farkı yönüyle yazar: '… normal üretiminden %60 az' (yüzde değil fark, karışmasın)."""
    pct = ratio * 100
    if pct < 97:
        return x["lo"].format(m=month, d=f(100 - pct, 0))
    if pct > 103:
        return x["hi"].format(m=month, d=f(pct - 100, 0))
    return x["eq"].format(m=month)


def opem_today(h, now):
    """Günün üretimini OPEM PZU saatlik fiyatından trader payı düşerek değerlendirir (referans). prices.json depoda her gün güncellenir."""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "prices.json")
    days = json.load(open(path, encoding="utf-8")).get("days", {})
    day = now.strftime("%Y-%m-%d")
    pr = days.get(day)
    n = mdtime.hours_in_day(day)  # 23/24/25: fiyat ve tahmin günün gerçek saatleriyle sırayla eşlenir
    idx = mdtime.day_index(h["time"], day)
    if not pr or len(pr) != n or len(idx) != n:
        return None
    _, kw = compute(h, MODELS["e"])
    m = spread_mdl()  # trader payı OPEM'den düşülür (margin.SPREAD_LEI)
    mdl = sum(kw[j] / 1000 * NET * (pr[k] - m) for k, j in enumerate(idx))
    e = sum(kw[j] for j in idx) / 1000 * NET
    return {"opem_lei": mdl, "opem_avg": mdl / (e * 1000) if e > 0 else None}


def ropex_today(h, now, root=None):
    """Günün üretimini OPCOM ROPEX_DAM_H (EUR/MWh) saatlik fiyatından trader payı düşerek değerlendirir (referans, sözleşme Ek 4).
    ropex.json depoda ropex.py ile güncellenir; gün için veri yoksa None."""
    path = os.path.join(root or os.path.dirname(os.path.abspath(__file__)), "ropex.json")
    days = json.load(open(path, encoding="utf-8")).get("days", {})
    day = now.strftime("%Y-%m-%d")
    pr = days.get(day)
    n = mdtime.hours_in_day(day)
    idx = mdtime.day_index(h["time"], day)
    if not pr or len(pr) != n or len(idx) != n:
        return None
    _, kw = compute(h, MODELS["e"])
    fx = eur_mdl()
    mdl = sum(kw[j] / 1000 * NET * (pr[k] - SPREAD_EUR) * fx for k, j in enumerate(idx))
    e = sum(kw[j] for j in idx) / 1000 * NET
    return {"ropex_lei": mdl, "ropex_avg": mdl / (e * 1000) if e > 0 else None}


def extras(h, now):
    """Rapora eklenen isteğe bağlı bilgiler; biri alınamazsa rapor onsuz gider."""
    out = {}
    for fn, arg in ((ensemble_quantiles, (now,)), (opem_today, (h, now)), (ropex_today, (h, now))):
        try:
            r = fn(*arg)
            if r:
                out.update(r)
        except Exception as e:
            print(f"{fn.__name__} hesaplanamadı:", e, file=sys.stderr)
    return out


def runs(flags, t, min_len=1):
    """Ardışık True saat blokları: [(başlangıç indeksi, bitiş indeksi hariç)]."""
    out, a = [], None
    for j, f in enumerate(flags + [False]):
        if f and a is None:
            a = j
        elif not f and a is not None:
            if j - a >= min_len:
                out.append((a, j))
            a = None
    return out


def alerts(h, wx, now):
    t = h["time"]
    res = {m: compute(h, k) for m, k in MODELS.items() if h.get(f"wind_speed_100m_{k}")}
    key = now.strftime("%Y-%m-%dT%H:00")
    i0 = t.index(key) if key in t else 0
    end = min(i0 + 72, len(t))
    wt = wx.get("time", [])
    pos = {x: j for j, x in enumerate(wt)}
    def w(name, j):
        k = pos.get(t[j]); arr = wx.get(name) or []
        return arr[k] if k is not None and k < len(arr) else None
    hub = {m: r[0] for m, r in res.items()}
    ice, storm, calm, smax = [], [], [], {}
    for j in range(len(t)):
        tc, rh, pr, gu = w("temperature_2m", j), w("relative_humidity_2m", j), w("precipitation", j), w("wind_gusts_10m", j)
        th = None if tc is None else tc - 0.65  # 105 m'de yaklaşık sıcaklık
        ice.append(th is not None and th <= 0.5 and ((pr or 0) >= 0.1 or (rh or 0) >= 95))
        hv = [v[j] for v in hub.values() if v[j] is not None]
        top = max(hv) if hv else 0
        storm.append((hub["e"][j] or 0) >= 20 or top >= 22 or (gu or 0) >= 25)
        smax[j] = (top, gu or 0)
        hr = int(t[j][11:13])
        calm.append(8 <= hr < 18 and (hub["e"][j] or 0) < 3.5 and top < 4.5)
    def lim(bl):
        return [(a, b) for a, b in bl if b > i0 and a < end]
    return {"t": t, "i0": i0, "smax": smax,
            "ice": lim(runs(ice, t, 2)), "storm": lim(runs(storm, t, 1)), "calm": lim(runs(calm, t, 4)),
            "ice_flags": ice, "storm_flags": storm}


def span(t, a, b, lang):
    x = L[lang]
    da = datetime.fromisoformat(t[a]); db = datetime.fromisoformat(t[b - 1]) + timedelta(hours=1)
    s = f"{x['days'][da.weekday()]} {da.day} {x['mon'][da.month - 1]} {da:%H}:00–{db:%H}:00"
    return s + f" ({A[lang]['hours'].format(n=b - a)})"


def span_card(t, a, b, lang):
    x = L[lang]
    da = datetime.fromisoformat(t[a]); db = datetime.fromisoformat(t[b - 1]) + timedelta(hours=1)
    left = f"{x['days'][da.weekday()]} {da.day} {x['mon'][da.month - 1]} {da:%H}:00"
    right = f"{db:%H}:00" if db.date() == da.date() or db.hour == 0 and (db - da).days == 0 else f"{x['days'][db.weekday()]} {db.day} {x['mon'][db.month - 1]} {db:%H}:00"
    return f"{left} – {right} · {A[lang]['hours'].format(n=b - a)}"


def alert_messages(al, now, lang):
    lang = lang if lang in A else "tr"
    a_, t, i0 = A[lang], al["t"], al["i0"]
    f = lambda v: fmt(v, 0, lang)
    def storm_line(a, b):
        v = max(al["smax"][j][0] for j in range(a, b)); g = max(al["smax"][j][1] for j in range(a, b))
        return a_["storm"].format(w=span(t, a, b, lang), v=f(v), g=f(g))
    def item(kind, a, b):
        if kind == "storm":
            v = max(al["smax"][j][0] for j in range(a, b)); g = max(al["smax"][j][1] for j in range(a, b))
            cut = v >= 24 or g >= 32  # durma eşiğine (25 m/s, 10 dk ortalama) ulaşma ihtimali
            key = "cut" if cut else "storm"
            return (key, a_["h_" + key], span_card(t, a, b, lang), a_["b_" + key].format(v=f(v), g=f(g)))
        return (kind, a_["h_" + kind], span_card(t, a, b, lang), a_["b_" + kind])
    msgs = []
    # 1) Acil: buzlanma ya da fırtına tam 3 saat sonra başlıyorsa (her olay için bir kez)
    k = i0 + 3
    urgent = []; uitems = []
    if k < len(t):
        for name in ("storm", "ice"):
            fl = al[name + "_flags"]
            if fl[k] and not fl[k - 1]:
                blk = next(((a, b) for a, b in runs(fl, t, 1) if a == k), None)
                if blk:
                    line = storm_line(*blk) if name == "storm" else a_["ice"].format(w=span(t, *blk, lang))
                    urgent.append((name, line + f" — {a_['soon'].format(h=3)}"))
                    uitems.append(item(name, *blk))
    if urgent:
        kind = uitems[0][0] if uitems else "storm"
        msgs.append((any(it[1] == a_["h_cut"] for it in uitems), "\n\n".join([a_["head_now"]] + [u[1] for u in urgent]),
                     {"kind": kind, "title": a_["c_now"], "items": uitems}))
    # 2) Her sabah 08:00 raporunda 3 günlük özet (yalnızca bir şey varsa)
    if now.hour == 8:
        lines = [storm_line(a, b) for a, b in al["storm"]]
        ditems = [item("storm", a, b) for a, b in al["storm"]]
        lines += [a_["ice"].format(w=span(t, a, b, lang)) for a, b in al["ice"]]
        ditems += [item("ice", a, b) for a, b in al["ice"]]
        if al["calm"]:
            a, b = max(al["calm"], key=lambda r: r[1] - r[0])
            lines.append(a_["calm"].format(w=span(t, a, b, lang)))
            ditems.append(item("calm", a, b))
        if lines:
            msgs.append((False, "\n\n".join([a_["head_daily"]] + lines), {"kind": "daily", "title": a_["c_daily"], "items": ditems[:5]}))
    return msgs


def bar(frac, n=10):
    k = max(0, min(n, round(frac * n)))
    return "▰" * k + "▱" * (n - k)


def message(s, now, lang):
    lang = lang if lang in L else "tr"
    x = L[lang]
    f = lambda v, d=1: fmt(v, d, lang)
    r100 = lambda v: f(round(v / 100) * 100, 0)
    cap = s["kw"] / 2000 * 100
    month = x["month"][now.month - 1]
    rel = (x["times"].format(m=month, x=f(s["ratio"], 1)) if s["ratio"] >= 1.15
           else rel_vs_normal(x, month, s["ratio"], f))
    conf_icon = ["🟢", "🟡", "🔴"][s["agree"]]
    rows = "\n".join(f"{hh}  {f(v):>5} m/s  {f(k, 0):>5} kW" for hh, v, k in s["next"])
    hash_ = "" if lang == "tr" else "#" + lang
    out = [
        f"🌬 <b>Ecosolaris</b> · {x['days'][now.weekday()]} {now.day} {x['mon'][now.month - 1]}, {now:%H}:00",
        "",
        f"<b>{x['now']}</b>: {f(s['hub'])} m/s, {x['dirs'][s['dir']]}",
        f"⚡ <b>{f(s['kw'], 0)} kW</b>  {bar(s['kw'] / 2000)}  {x['of_cap'].format(p=f(cap, 0))}",
        "",
        f"<b>{x['next3']}</b>",
        f"<pre>{rows}</pre>",
        f"<b>{x['h24']}</b>",
        f"📈 <b>{f(s['e'])} MWh</b> {x['expected']}",
        f"{conf_icon} {x['conf']}: {x['levels'][s['agree']]} ({f(math.floor(s['lo']), 0)}–{f(math.ceil(s['hi']), 0)} MWh)",
        f"📅 {rel}",
    ]
    if "p10" in s:
        out.insert(out.index(f"📅 {rel}"), "📊 " + x["pr"].format(lo=f(s["p10"]), hi=f(s["p90"]), mid=f(s["p50"])))
    if s["stop"]:
        out.append(f"⏸ {x['stop'].format(n=s['stop'])}")
    out += ["", x['proj'].format(d=f"{x['dfull'][now.weekday()]} ({now.day} {x['mon'][now.month - 1]})", lei=r100(s['td_lei']), lo=r100(s['td_llo']), hi=r100(s['td_lhi']), e=f(s['td_e']))]
    if "opem_lei" in s and s.get("opem_avg"):
        out.append("💱 " + x["opem27" if price_assumed(now.date().isoformat()) else "opem"].format(lei=r100(s["opem_lei"]), p=f(s["opem_avg"], 2)))
    if "ropex_lei" in s and s.get("ropex_avg"):
        out.append("💱 " + x["ropex27" if price_assumed(now.date().isoformat()) else "ropex"].format(lei=r100(s["ropex_lei"]), p=f(s["ropex_avg"], 2)))
    if s.get("stale"):
        out += ["", STALE[lang].format(t=f"{s['stale']:%H:%M}")]
    out += ["", f'<a href="{PANEL}{hash_}">{x["link"]} →</a>']
    return "\n".join(out)

CARD = {
    "tr": {"kicker": "RÜZGÂR · SAATLİK RAPOR", "stamp": "Rapor · {h}", "site": "Pojăreni · Vestas V90-2.0 MW · göbek 105 m",
           "now_l": "ŞİMDİ · {h}", "now_s": "{kw} kW  ·  kapasite %{cap}  ·  {dir}",
           "t1_l": "ÖNÜMÜZDEKİ 24 SAAT", "t1_s": "modeller {lo}–{hi} MWh",
           "t2_l": "{d} TAHMİNİ BRÜT SATIŞ", "t2_s": "{e} MWh · tahmin, tahsilat değil",
           "chart_l": "ÖNÜMÜZDEKİ 24 SAAT · TÜRBİN GÜCÜ (kW)",
           "foot_stop": "{n} saat rüzgâr 3,5 m/s altında, üretim yok", "foot_ok": "24 saatin tamamında üretim bekleniyor",
           "t1_s2": "hava belirsizliği P10–P90: {lo}–{hi} MWh", "t2_s2": "OPEM − trader payıyla: {lei} lei",
           "foot2": "ECMWF · ICON · GFS (Open-Meteo), saha düzeltmeli 105 m · fiyat {p} lei/kWh"},
    "en": {"kicker": "WIND · HOURLY REPORT", "stamp": "Report · {h}", "site": "Pojăreni · Vestas V90-2.0 MW · hub 105 m",
           "now_l": "NOW · {h}", "now_s": "{kw} kW  ·  {cap}% of capacity  ·  {dir}",
           "t1_l": "NEXT 24 HOURS", "t1_s": "models {lo}–{hi} MWh",
           "t2_l": "{d} PROJECTED GROSS SALES", "t2_s": "{e} MWh · projection, not revenue",
           "chart_l": "NEXT 24 HOURS · TURBINE POWER (kW)",
           "foot_stop": "{n} h with wind below 3.5 m/s, no output", "foot_ok": "Output expected in every hour",
           "t1_s2": "weather uncertainty P10–P90: {lo}–{hi} MWh", "t2_s2": "at OPEM less trader margin: {lei} lei",
           "foot2": "ECMWF · ICON · GFS (Open-Meteo), site-corrected 105 m · price {p} lei/kWh"},
    "ro": {"kicker": "VÂNT · RAPORT ORAR", "stamp": "Raport · {h}", "site": "Pojăreni · Vestas V90-2.0 MW · butuc 105 m",
           "now_l": "ACUM · {h}", "now_s": "{kw} kW  ·  {cap}% din capacitate  ·  {dir}",
           "t1_l": "URMĂTOARELE 24 DE ORE", "t1_s": "modele {lo}–{hi} MWh",
           "t2_l": "VÂNZĂRI BRUTE ESTIMATE, {d}", "t2_s": "{e} MWh · estimare, nu încasare",
           "chart_l": "URMĂTOARELE 24 DE ORE · PUTEREA TURBINEI (kW)",
           "foot_stop": "{n} ore cu vânt sub 3,5 m/s, fără producție", "foot_ok": "Producție estimată în fiecare oră",
           "t1_s2": "incertitudine meteo P10–P90: {lo}–{hi} MWh", "t2_s2": "la OPEM minus marja traderului: {lei} lei",
           "foot2": "ECMWF · ICON · GFS (Open-Meteo), corectat pentru amplasament, 105 m · preț {p} lei/kWh"},
}


def card_data(s, now, lang, price):
    x, c = L[lang], CARD[lang]
    f = lambda v, d=1: fmt(v, d, lang)
    r100 = lambda v: f(round(v / 100) * 100, 0)
    month = x["month"][now.month - 1]
    rel = (x["times"].format(m=month, x=f(s["ratio"], 1)) if s["ratio"] >= 1.15
           else rel_vs_normal(x, month, s["ratio"], f))
    return {
        "kicker": c["kicker"], "date": f"{now.day} {x['mon'][now.month - 1]} {now.year}", "stamp": c["stamp"].format(h=f"{now:%H:%M}"),
        "site": c["site"], "now_l": c["now_l"].format(h=f"{now:%H}:00"), "now_v": f"{f(s['hub'])} m/s",
        "now_s": c["now_s"].format(kw=f(s["kw"], 0), cap=f(s["kw"] / 20, 0), dir=x["dirs"][s["dir"]]), "now_kw": s["kw"],
        "t1_l": c["t1_l"], "t1_v": f(s["e"]), "t1_s": c["t1_s"].format(lo=f(math.floor(s["lo"]), 0), hi=f(math.ceil(s["hi"]), 0)),
        "t2_l": c["t2_l"].format(d=x["dfull"][now.weekday()].upper() if lang != "tr" else x["dfull"][now.weekday()].upper().replace("I", "I")),
        "t2_v": r100(s["td_lei"]), "t2_s": c["t2_s"].format(e=f(s["td_e"])),
        "t1_s2": c["t1_s2"].format(lo=f(s["p10"], 0), hi=f(s["p90"], 0)) if "p10" in s else "",
        "t2_s2": c["t2_s2"].format(lei=r100(s["opem_lei"])) if "opem_lei" in s else "",
        "agree": s["agree"], "conf": f"{x['conf']}: {x['levels'][s['agree']]}", "norm": rel,
        "chart_l": c["chart_l"], "kw": s["series"], "hours": s["hours"],
        "foot1": c["foot_stop"].format(n=s["stop"]) if s["stop"] else c["foot_ok"],
        "foot2": c["foot2"].format(p=fmt(price, 2, lang)),
    }


def get_card(s, now, lang, price):
    try:
        try:
            import matplotlib  # noqa: F401
        except ImportError:
            import subprocess
            subprocess.run([sys.executable, "-m", "pip", "install", "-q", "matplotlib"], check=True, timeout=180)
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import card
        return card.render(card_data(s, now, lang, price), lang)
    except Exception as e:
        print("Kart çizilemedi, düz metin gönderilecek:", e, file=sys.stderr)
        return None


def get_alert_card(spec, now, lang):
    try:
        try:
            import matplotlib  # noqa: F401
        except ImportError:
            import subprocess
            subprocess.run([sys.executable, "-m", "pip", "install", "-q", "matplotlib"], check=True, timeout=180)
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import card
        x = L[lang]
        d = dict(spec, stamp=f"{x['days'][now.weekday()]} {now.day} {x['mon'][now.month - 1]} · {now:%H:%M}", foot=A[lang]["foot"])
        return card.render_alert(d)
    except Exception as e:
        print("Uyarı kartı çizilemedi:", e, file=sys.stderr)
        return None


def caption(s, now, lang):
    x = L[lang]
    f = lambda v, d=1: fmt(v, d, lang)
    r100 = lambda v: f(round(v / 100) * 100, 0)
    hash_ = "" if lang == "tr" else "#" + lang
    conf_icon = ["🟢", "🟡", "🔴"][s["agree"]]
    lines = [
        f"🌬 <b>Ecosolaris</b> · {x['days'][now.weekday()]} {now.day} {x['mon'][now.month - 1]}, {now:%H}:00",
        f"{x['now']}: {f(s['hub'])} m/s · {f(s['kw'], 0)} kW",
        f"{x['h24']}: {f(s['e'])} MWh · {conf_icon} {x['levels'][s['agree']]}",
    ]
    if "p10" in s:
        lines.append("📊 " + x["pr"].format(lo=f(s["p10"]), hi=f(s["p90"]), mid=f(s["p50"])))
    lines.append(x['proj'].format(d=f"{x['dfull'][now.weekday()]}", lei=r100(s['td_lei']), lo=r100(s['td_llo']), hi=r100(s['td_lhi']), e=f(s['td_e'])))
    if "opem_lei" in s and s.get("opem_avg"):
        lines.append("💱 " + x["opem27" if price_assumed(now.date().isoformat()) else "opem"].format(lei=r100(s["opem_lei"]), p=f(s["opem_avg"], 2)))
    if "ropex_lei" in s and s.get("ropex_avg"):
        lines.append("💱 " + x["ropex27" if price_assumed(now.date().isoformat()) else "ropex"].format(lei=r100(s["ropex_lei"]), p=f(s["ropex_avg"], 2)))
    if s.get("stale"):
        lines.append(STALE[lang if lang in STALE else "tr"].format(t=f"{s['stale']:%H:%M}"))
    lines.append(f'<a href="{PANEL}{hash_}">{x["link"]} →</a>')
    return "\n".join(lines)


TG_WAITS = (5, 15, 30, 60)  # 5xx/ağ hatasında denemeler arası bekleme (sn); toplam ≈ 2 dk


class TelegramDown(Exception):
    """Telegram geçici olarak yanıt vermiyor (429, 5xx, ağ); tüm denemeler bitti."""


def tg_post(url, data, headers, timeout, waits=TG_WAITS):
    """Telegram'a gönderir. 429'da Telegram'ın söylediği süre kadar (retry_after, en çok 60 sn), 5xx ve ağ
    hatalarında `waits` sırasıyla bekleyip yeniden dener. Denemeler biterse TelegramDown yükselir;
    diğer HTTP hataları (400, 401, 403) kalıcıdır, olduğu gibi yükselir."""
    for k in range(len(waits) + 1):
        last = k == len(waits)
        try:
            return json.load(urllib.request.urlopen(urllib.request.Request(url, data=data, headers=headers), timeout=timeout))
        except urllib.error.HTTPError as e:
            if e.code != 429 and e.code < 500:
                raise
            if last:
                raise TelegramDown(f"HTTP {e.code}") from e
            wait = waits[k]
            if e.code == 429:
                try:
                    wait = int(json.loads(e.read().decode()).get("parameters", {}).get("retry_after", wait))
                except Exception:
                    pass
            wait = min(max(wait, 1), 60)
            print(f"Telegram {e.code}, {wait} sn sonra yeniden deneniyor")
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            if last:
                raise TelegramDown(str(e)) from e
            wait = waits[k]
            print(f"Telegram'a ulaşılamadı ({e}), {wait} sn sonra yeniden deneniyor")
        time.sleep(wait)


def send_photo(token, chat, png, cap, quiet):
    import uuid
    bnd = uuid.uuid4().hex
    parts = []
    for k, v in {"chat_id": chat, "caption": cap, "parse_mode": "HTML", **({"disable_notification": "true"} if quiet else {})}.items():
        parts.append(f'--{bnd}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
    parts.append(f'--{bnd}\r\nContent-Disposition: form-data; name="photo"; filename="ecosolaris.png"\r\nContent-Type: image/png\r\n\r\n'.encode() + png + b"\r\n")
    parts.append(f"--{bnd}--\r\n".encode())
    return tg_post(f"https://api.telegram.org/bot{token}/sendPhoto", b"".join(parts),
                   {"Content-Type": f"multipart/form-data; boundary={bnd}"}, 60, waits=(5, 15)).get("ok", False)

def send(token, chat, text, quiet):
    fields = {"chat_id": chat, "text": text, "parse_mode": "HTML", "disable_web_page_preview": "true"}
    if quiet:
        fields["disable_notification"] = "true"
    body = urllib.parse.urlencode(fields).encode()
    return tg_post(f"https://api.telegram.org/bot{token}/sendMessage", body, {}, 30).get("ok", False)


ALERT_LANGS_DEFAULT = ["tr", "ro"]  # dil yazılmamış alıcıya uyarılar Türkçe + Romence gider


def alert_langs(lang_given):
    return [lang_given] if lang_given else ALERT_LANGS_DEFAULT


def test_alerts(token, chats, now):
    """Elle başlatılan test: örnek uyarı kartlarını 'TEST' işaretiyle gönderir, saatlik raporu göndermez."""
    t = [(now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=k)).strftime("%Y-%m-%dT%H:00") for k in range(12)]
    for c in chats:
      chat, _, given = c.partition(":")
      for lang in alert_langs(given.lower()):
        lang = lang if lang in A else "tr"
        a_ = A[lang]; f = lambda v, lang=lang: fmt(v, 0, lang)
        items = [("cut", a_["h_cut"], span_card(t, 3, 6, lang), a_["b_cut"].format(v=f(26), g=f(33))),
                 ("ice", a_["h_ice"], span_card(t, 8, 11, lang), a_["b_ice"])]
        spec = {"kind": "cut", "title": "TEST · " + a_["c_now"], "items": items}
        png = get_alert_card(spec, now, lang)
        cap = "🧪 TEST · " + a_["head_now"]
        ok = send_photo(token, chat, png, cap, False) if png else send(token, chat, cap, False)
        print(("TEST OK " if ok else "TEST HATA ") + chat + " " + lang)
    return 0


def main():
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chats = [c.strip() for c in os.environ.get("TELEGRAM_CHAT_ID", "").split(",") if c.strip()]
    if os.environ.get("TEST_ALERT", "").lower() in ("true", "1", "evet"):
        return test_alerts(token, chats, datetime.now(ZoneInfo("Europe/Chisinau")))
    price = float(os.environ.get("PRICE_LEI") or 2.50)
    now = datetime.now(ZoneInfo("Europe/Chisinau"))
    h, stale = load_forecast(now)
    s = summary(h, now, price)
    s.update(extras(h, now))
    s["stale"] = stale
    quiet = now.hour >= 23 or now.hour < 7
    if not token or not chats:
        print(message(s, now, "tr"))
        try:
            wx = fetch_hourly(WX_URL, tries=2)
            for _, m, _spec in alert_messages(alerts(h, wx, now), now, "tr"):
                print("\n" + m)
        except Exception as e:
            print("Uyarı verisi alınamadı:", e, file=sys.stderr)
        print("TELEGRAM_BOT_TOKEN veya TELEGRAM_CHAT_ID eksik; mesaj gönderilmedi.", file=sys.stderr)
        return 1
    try:
        wx = fetch_hourly(WX_URL, tries=2)
        al = alerts(h, wx, now)
    except Exception as e:  # uyarılar ana raporu asla durdurmasın
        print("Uyarı verisi alınamadı:", e, file=sys.stderr)
        al = None
    failed = down = 0
    for c in chats:
        chat, _, given = c.partition(":")
        given = given.lower()
        lang = given or "tr"
        lang = lang if lang in L else "tr"
        png = get_card(s, now, lang, price)
        ok = False
        if png:
            try:
                ok = send_photo(token, chat, png, caption(s, now, lang), quiet)
            except Exception as e:
                print("Fotoğraf gönderilemedi:", e, file=sys.stderr)
        if not ok:
            try:
                ok = send(token, chat, message(s, now, lang), quiet)
            except TelegramDown as e:
                # Telegram'ın kendi geçici arızası: iş kırmızı olmasın (hata e-postası ve İzleme uyarısı
                # gitmesin); bir sonraki saatlik rapor zaten gider. Kalıcı hatalar (401 vb.) kırmızı kalır.
                print(f"::warning::Telegram geçici olarak yanıt vermedi ({e}); bu saatin raporu gitmedi")
                down += 1
                continue
        print(("OK " if ok else "HATA ") + chat)
        failed += 0 if ok else 1
        for alang in (alert_langs(given) if al else []):
            for loud, msg, spec in alert_messages(al, now, alang):
                ok2 = False
                png = get_alert_card(spec, now, alang)
                if png:
                    try:
                        ok2 = send_photo(token, chat, png, msg.split("\n")[0], quiet and not loud)
                    except Exception as e:
                        print("Uyarı kartı gönderilemedi:", e, file=sys.stderr)
                if not ok2:
                    try:
                        ok2 = send(token, chat, msg, quiet and not loud)
                    except TelegramDown as e:
                        print(f"::warning::Uyarı gönderilemedi, Telegram yanıt vermedi ({e})")
                print(("UYARI OK " if ok2 else "UYARI HATA ") + chat)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
