# SCADA ve BESS EMS dosyaları (yalnızca okuma)

Vestas SCADA dışa aktarımlarını **bu klasöre**, CRRC EMS/BMS dışa aktarımlarını **`data/ems/`** klasörüne yükleyin:
GitHub'da klasörü açın → **Add file → Upload files** → dosyayı sürükleyin → **Commit changes**.
`Üretim takibi` iş akışı çalışır ve `scada.json` güncellenir. Panel bu verilerle **hiçbir cihaza komut göndermez**.

- Biçim: CSV (Excel'den "CSV olarak kaydet"), ilk satır başlık, zaman aralığın **başı**, Moldova saati.
- SCADA sütunları (adlar tanınır, sıra önemli değil): zaman, rüzgâr hızı (m/s), aktif güç (kW), isteğe bağlı durum/arıza kodu ve yön.
  Örnek: `Timestamp;WindSpeed;ActivePower;Status` / `2027-01-05 10:00;8,4;1210;OK`
- EMS sütunları: zaman, SOC (%), güç (kW, + deşarj / − şarj) ya da ayrı şarj ve deşarj sütunları.
  Örnek: `Time,SOC,Charge kW,Discharge kW` / `2027-01-05 10:00,63.5,0,1800`
- 10, 15 ya da 60 dakikalık satırlar olabilir; her saat ortalama güçten kWh'e çevrilir.
- Tanınmayan dosya atlanır, `scada.json`'da "tanınmadı" olarak listelenir; o durumda ilk birkaç satırı paylaşın, okuyucu uyarlanır.
