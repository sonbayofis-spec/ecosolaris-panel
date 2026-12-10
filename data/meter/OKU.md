# Sayaç dosyaları

Operatörden (Moldelectrica / dağıtım şirketi) ya da sayaçtan gelen üretim dosyalarını bu klasöre yükleyin:
GitHub'da bu klasörü açın → **Add file → Upload files** → dosyayı sürükleyin → **Commit changes**.
Yükleme `Üretim takibi` iş akışını başlatır; birkaç dakika içinde panelde "Tahmin ve gerçek üretim" bölümü güncellenir.

- Biçim: CSV, ilk sütun tarih-saat (aralığın **başı**, Moldova saati), ikinci sütun enerji.
  Sütun başlığında `kWh` ya da `MWh` yazıyorsa birim ona göre alınır; yalnızca `kW` / `MW` (ortalama güç) varsa
  aralık süresiyle kWh'e çevrilir.
- 15, 30 ya da 60 dakikalık satırlar olabilir; aynı saatin satırları toplanır, eksik aralıklı saat atlanır.
- Ayraç `,` ya da `;` (noktalı virgülde ondalık virgüldür: `812,5`).
- Ay ay ayrı dosya olabilir (`2027-01.csv`, `2027-02.csv`). Aynı saat iki dosyada varsa **ada göre sonraki** dosya geçerlidir;
  düzeltme gelirse `2027-01_duzeltme.csv` gibi yükleyin.
- Excel (.xlsx) dosyasını önce "CSV olarak kaydet" ile çevirin.
- Türbin durduysa ya da bakımdaysa depo kökündeki `downtime.csv`'ye satır ekleyin.
