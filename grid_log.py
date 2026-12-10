"""Moldelectrica "Starea sistemului energetic" sayfasının anlık verisini saatte bir kaydeder (rüzgâr/güneş dahil).

Neden: Moldova'da santral bazında üretim yayınlayan bir portal yok. Moldelectrica sistem durumu sayfası ise ülke geneli anlık
rüzgâr (Eolian) ve güneş (Solar) MW değerini gösteriyor. Sayfa değerleri https://moldelectrica.md/utils/load5.php adresinden
çekiyor; yanıt virgülle ayrılmış 23 sayıdır (10.12.2026'da tarayıcıda görüldü). Bu betik o sayıları saatlik arşive yazar ki
panelin rüzgâr tahmini, ülke genelindeki gerçek rüzgâr üretimiyle karşılaştırılabilsin.

Sınırlar: (1) Bu ülke toplamıdır (≈256 MW rüzgâr), Ecosolaris türbininin 105 m göbeğindeki üretimi değildir; ×1,14 katsayısını
kalibre etmez. (2) Değer anlıktır, saatlik ortalama değil. (3) Moldelectrica operatif rapor sayfası bilgiyi "ticari amaçla
kullanılamaz" diye işaretliyor; bu veri yalnızca dahili analiz içindir, müşteriye sunulacaksa önce yazılı izin alınmalı.
(4) İlk 11 sayının anlamı bilinmiyor; ham olarak saklanır.

Alan sırası (12 son sayı), toplamlarla doğrulandı: üretim = termo+hidro+biyogaz+güneş+rüzgâr, sold = tüketim − üretim,
sold = MD-UA + MD-RO akışı.

Çıktı: data/grid/YYYY-MM-DD.json (Moldova günü), her çalışmada bir kayıt eklenir. Başarısızlık raporu etkilemez.
"""
import json, os, sys, urllib.request
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

URL = "https://moldelectrica.md/utils/load5.php"
MD = ZoneInfo("Europe/Chisinau")
DIR = os.path.join("data", "grid")
KEEP_DAYS = 400
N = 23
# 11. indisten itibaren: adlandırılmış alanlar (MW; frekans Hz)
NAMES = ["consum", "generare", "termo", "hidro", "biogaz", "solar", "eolian", "bess", "sold", "md_ua", "md_ro", "freq"]
START = N - len(NAMES)


def parse(txt):
    """Yanıtı doğrular, {t:..} dışındaki alanları döndürür. Geçersizse None."""
    parts = [p.strip() for p in (txt or "").strip().split(",")]
    if len(parts) != N:
        return None
    try:
        v = [float(p) for p in parts]
    except ValueError:
        return None
    d = dict(zip(NAMES, v[START:]))
    if not (45.0 <= d["freq"] <= 55.0):
        return None
    if min(d["consum"], d["generare"], d["termo"], d["hidro"], d["biogaz"], d["solar"], d["eolian"]) < -1.0:
        return None
    if abs(d["generare"] - (d["termo"] + d["hidro"] + d["biogaz"] + d["solar"] + d["eolian"])) > 1.5:
        return None
    if abs(d["sold"] - (d["consum"] - d["generare"])) > 1.5:
        return None
    d["raw"] = v
    return d


def fetch():
    req = urllib.request.Request(URL, headers={"User-Agent": "ecosolaris-panel/1.0 (dahili analiz)"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read().decode("utf-8", "replace")


def append(rec, now, directory=DIR):
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, f"{now:%Y-%m-%d}.json")
    day = []
    if os.path.exists(path):
        try:
            day = json.load(open(path, encoding="utf-8"))
        except ValueError:
            day = []
    t = now.strftime("%Y-%m-%dT%H:%M")
    if day and day[-1].get("t") == t:
        return path
    day.append({"t": t, **rec})
    with open(path, "w", encoding="utf-8") as f:
        json.dump(day, f, ensure_ascii=False)
    return path


def prune(directory=DIR, now=None):
    now = now or datetime.now(MD)
    cut = (now - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%d")
    if not os.path.isdir(directory):
        return
    for n in os.listdir(directory):
        if n.endswith(".json") and n[:10] < cut:
            os.remove(os.path.join(directory, n))


def main():
    try:
        rec = parse(fetch())
    except Exception as e:
        print("Moldelectrica verisi alınamadı:", e)
        return 1
    if rec is None:
        print("Moldelectrica yanıtı doğrulanamadı; kayıt yapılmadı.")
        return 1
    now = datetime.now(MD)
    append(rec, now)
    prune(now=now)
    print(f"Kaydedildi {now:%H:%M}: rüzgâr {rec['eolian']} MW, güneş {rec['solar']} MW, tüketim {rec['consum']} MW")
    return 0


if __name__ == "__main__":
    sys.exit(main())
