"""Trader payı (aracı ücreti). Tek kaynak; tüm betikler buradan okur.
- OPEM: MWh başına SPREAD_LEI lei düşülür (kullanıcı kararı 27.12.2026; önceden 15 EUR).
- ROPEX: imzalı sözleşme 038/03 Ek 4'teki SPREAD_EUR (yalnızca ROPEX fiyatından düşülür).
Panelde (index.html SPR_LEI) aynı değer varsayılandır, kullanıcı kendi tarayıcısında değiştirebilir (eco_spread_lei)."""
import json, os

SPREAD_LEI = 180.0       # lei/MWh, OPEM fiyatından düşülür
SPREAD_EUR = 15.0        # EUR/MWh, ROPEX fiyatından düşülür (sözleşme 038/03)
EUR_MDL_FALLBACK = 20.0  # BNM kuru okunamazsa
# Sözleşme 038/03 fiyatı (ROPEX_DAM_H − 15 EUR/MWh, BNM kuru) yalnızca 2026 için imzalı (Anexa 4 md. 1–2).
# Kullanıcı kararı 16.12.2026: alıcı 2027'de fiyatın büyük olasılıkla OPEM'e bağlanacağını söyledi; ek sözleşme
# gelene kadar bu tarihten sonraki günlerde sözleşme fiyatı OPEM − SPREAD_LEI varsayılır, ROPEX karşılaştırmadır
# (panelde CT_END, ops_config.json price_2027 / spread_2027_lei, aylık özet ve Telegram'da not). Ek sözleşme gelince güncelle.
CONTRACT_END = "2026-12-31"


def eur_mdl(root=None):
    """Güncel EUR/MDL kuru: bess.py'nin yazdığı bess.json'dan (BNM); okunamazsa yedek değer."""
    root = root or os.path.dirname(os.path.abspath(__file__))
    try:
        with open(os.path.join(root, "bess.json"), encoding="utf-8") as f:
            v = float(json.load(f)["params"]["eur_mdl"])
        return v if 15 < v < 30 else EUR_MDL_FALLBACK
    except Exception:
        return EUR_MDL_FALLBACK


def spread_mdl():
    """OPEM'den düşülen trader payı, MDL/MWh (kurdan bağımsız)."""
    return SPREAD_LEI


def price_assumed(day_or_month):
    """Gün ("YYYY-MM-DD") ya da ay ("YYYY-MM") imzalı fiyat döneminden sonraysa True: formül aynı, dayanak varsayım."""
    return str(day_or_month)[:10] > CONTRACT_END[:len(str(day_or_month)[:10])]
