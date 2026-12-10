"""Moldova saati ve yaz saati (DST) günleri için ortak yardımcılar.

Sözleşme: bir güne ait saatlik dizi (OPEM fiyatı, ROPEX, kayıtlı tahmin, BESS planı) o günün GERÇEK duvar saatlerini
sırayla tutar. Normal gün 24, Mart'taki geçiş günü 23 (03:00 yok), Ekim'deki geri dönüş günü 25 (03:00 iki kez) değerdir.
İki dizi aynı günün dizisiyse sıra numarasıyla eşlenir; saat etiketinden (HH) dizin üretilmez.

Open-Meteo, yanıtın tamamında TEK bir UTC farkı kullanır (`utc_offset_seconds`; yaz saati geçişini izlemez, 72 saatlik
yanıt geçiş gününü de 24 saat gösterir). `relabel` bu etiketleri gerçek Moldova saatine çevirir.
"""
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Chisinau")


def _d(d):
    return d if isinstance(d, date) else date.fromisoformat(str(d)[:10])


def day_start_utc(d):
    d = _d(d)
    return datetime(d.year, d.month, d.day, tzinfo=TZ).astimezone(timezone.utc)


def hours_in_day(d):
    """Moldova gününün saat sayısı: 23, 24 ya da 25."""
    d = _d(d)
    return round((day_start_utc(d + timedelta(days=1)) - day_start_utc(d)).total_seconds() / 3600)


def utc_hours(d):
    """Günün her gerçek saatinin başlangıcı (UTC), sırayla."""
    t0 = day_start_utc(d)
    return [t0 + timedelta(hours=k) for k in range(hours_in_day(d))]


def local_hours(d):
    """Günün saatlerinin duvar saati (0–23), sırayla. Ör. Mart geçişi: [0, 1, 2, 4, ...], Ekim: [0, 1, 2, 3, 3, 4, ...]."""
    return [t.astimezone(TZ).hour for t in utc_hours(d)]


def fit_day(p24, d):
    """24 saatlik bir saat-profili (ör. son günlerin saatlik ortalaması) günün gerçek saatlerine yayılır."""
    return [p24[h] for h in local_hours(d)]


def relabel(times, utc_offset_seconds):
    """Open-Meteo etiketlerini ('YYYY-MM-DDTHH:MM', yanıt boyunca sabit UTC farkıyla) gerçek Moldova saatine çevirir.
    Ekim geri dönüşünde 03:00 etiketi iki kez görünür; Mart geçişinde 03:00 hiç yoktur."""
    off = timedelta(seconds=utc_offset_seconds or 0)
    out = []
    for s in times:
        u = (datetime.fromisoformat(s) - off).replace(tzinfo=timezone.utc)
        out.append(u.astimezone(TZ).strftime("%Y-%m-%dT%H:%M"))
    return out


def day_index(times, day):
    """Gerçek saatle etiketlenmiş dizide `day` gününe ait konumlar (sırayla)."""
    day = str(day)[:10]
    return [i for i, s in enumerate(times) if s[:10] == day]


def full_day(times, day):
    """Dizide gün eksiksiz mi: gerçek saat sayısı kadar konum."""
    return len(day_index(times, day)) == hours_in_day(day)
