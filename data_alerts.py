"""Veri kopması uyarıları (Telegram).

Panelin Operasyon bölümündeki uyarıların Telegram karşılığı: yarının fiyatı ya da BESS planı beklenen saatte hâlâ
yoksa, ilk alıcıya aynı sorun için günde bir kez mesaj gider. `telegram.yml` saatlik raporun ardından çalıştırır;
gönderilen anahtarlar data/alerts/sent.json'da tutulur (iş akışı commit eder).

Ortam: TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID (ilk alıcı). ALERT_DRY=1: göndermeden yazdırır.
Saatler Moldova saatidir. Eşikler: OPEM 12:30 (sonuçlar teklif kapanışı 09:30'dan sonra gelir), ROPEX 17:00
(OPCOM ≈13:00 CET'te yayınlar), BESS planı 13:30; DEZ verisi 2 günden eskiyse 10:00 (sources.json).
"""
import json, os, sys, urllib.parse, urllib.request
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import mdtime

ROOT = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(ROOT, "data", "alerts", "sent.json")
KEEP_DAYS = 8
DEZ_MAX_DAYS = 2   # DEZ verisi (MD_DEZ_PRICE) bundan eskiyse günde bir uyarı, 10:00'dan sonra


def load(name, root=ROOT):
    try:
        with open(os.path.join(root, name), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def has_day(obj, day):
    d = (obj or {}).get("days", {}).get(day)
    return bool(d) and len(d) == mdtime.hours_in_day(day)


def due(now, prices, ropex, bess, sent, sources=None):
    """Gönderilmesi gereken uyarılar: [(anahtar, metin)]. `sent`: daha önce gönderilmiş anahtarlar."""
    tm = (now + timedelta(days=1)).strftime("%Y-%m-%d")
    hm = now.hour + now.minute / 60
    out = []
    if prices is not None and hm >= 12.5 and not has_day(prices, tm):
        out.append((f"opem:{tm}", f"⚠️ <b>Ecosolaris veri uyarısı</b>\nYarının ({tm}) OPEM fiyatı {now:%H:%M} itibarıyla hâlâ yok. "
                    "Fiyat görevi (cron-job.org → fiyat.yml) çalışmıyor olabilir; BESS planı bu yüzden tahmini fiyatla kalır."))
    if ropex is not None and hm >= 17 and not has_day(ropex, tm):
        out.append((f"ropex:{tm}", f"⚠️ <b>Ecosolaris veri uyarısı</b>\nYarının ({tm}) ROPEX fiyatı {now:%H:%M} itibarıyla hâlâ yok "
                    "(OPCOM ≈14:00 Moldova saatinde yayınlar). ROPEX iş akışını ve OPCOM erişimini kontrol et."))
    if bess is not None and hm >= 13.5 and tm not in (bess.get("days") or {}):
        out.append((f"bess:{tm}", f"⚠️ <b>Ecosolaris veri uyarısı</b>\nYarının ({tm}) BESS planı {now:%H:%M} itibarıyla hâlâ yok. "
                    "BESS iş akışını kontrol et."))
    dz = next((x for x in (sources or {}).get("sources", []) if x.get("code") == "MD_DEZ_PRICE"), None)
    td = now.strftime("%Y-%m-%d")
    if dz is not None and hm >= 10:
        last = (dz.get("last") or "")[:10]
        if not last or last < (now - timedelta(days=DEZ_MAX_DAYS)).strftime("%Y-%m-%d"):
            out.append((f"dez:{td}", f"⚠️ <b>Ecosolaris veri uyarısı</b>\nMoldelectrica DEZ fiyatının son verisi {last or 'yok'}. "
                        "Dengesizlik hesapları eski kalıyor; DEZ dosyasını data/dez'e yükle ya da otomatik çekmeyi kontrol et."))
    return [(k, m) for k, m in out if k not in sent]


def prune(sent, now):
    lim = (now - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%d")
    return sorted(k for k in sent if k.split(":", 1)[-1] >= lim)


def send(token, chat, msg):
    body = urllib.parse.urlencode({"chat_id": chat, "text": msg, "parse_mode": "HTML", "disable_web_page_preview": "true"}).encode()
    return json.load(urllib.request.urlopen(f"https://api.telegram.org/bot{token}/sendMessage", data=body, timeout=30)).get("ok", False)


def main(now=None, root=ROOT):
    now = now or datetime.now(ZoneInfo("Europe/Chisinau"))
    state = os.path.join(root, "data", "alerts", "sent.json")
    sent = set((load(os.path.join("data", "alerts", "sent.json"), root) or {}).get("sent", []))
    todo = due(now, load("prices.json", root), load("ropex.json", root), load("bess.json", root), sent, load("sources.json", root))
    if not todo:
        print("Veri uyarısı gerekmiyor.")
        return 0
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chats = [c.strip() for c in os.environ.get("TELEGRAM_CHAT_ID", "").split(",") if c.strip()]
    dry = bool(os.environ.get("ALERT_DRY"))
    failed = 0
    for key, msg in todo:
        if dry or not token or not chats:
            print(("[deneme] " if dry else "[anahtar yok] ") + msg)
            continue
        try:
            ok = send(token, chats[0].partition(":")[0], msg)
        except Exception as e:
            print("Gönderilemedi:", e, file=sys.stderr)
            ok = False
        print(("gönderildi " if ok else "GÖNDERİLEMEDİ ") + key)
        if ok:
            sent.add(key)
        else:
            failed += 1
    if not dry and token and chats:
        os.makedirs(os.path.dirname(state), exist_ok=True)
        with open(state, "w", encoding="utf-8") as f:
            json.dump({"sent": prune(sent, now)}, f, ensure_ascii=False, indent=1)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
