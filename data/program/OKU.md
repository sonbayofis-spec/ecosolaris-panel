# Onaylı program (trader / PRE)

Trade Energo Plus ile uzlaşılan ve Moldelectrica'ya bildirilen **son onaylı** saatlik programı bu klasöre yükleyin
(GitHub'da klasörü açın → **Add file → Upload files** → **Commit changes**). `Üretim takibi` iş akışı çalışır,
`ops.json` ve panelin Operasyon bölümü güncellenir; program revizyonları `data/ops/revisions/GÜN.json`'a zaman damgasıyla eklenir.

- Biçim: CSV, ilk sütun tarih-saat (aralığın başı, Moldova saati), ikinci sütun enerji. Başlıkta `MWh` ya da `kWh` yazsın.
  Örnek: `saat,mwh` / `2027-01-05 10:00,1.25`
- Aynı gün için düzeltilmiş program gelirse yeni dosya olarak yükleyin (`2027-01-05_v2.csv`); ada göre sonraki geçerlidir,
  önceki sürüm revizyon geçmişinde kalır.
- Yüklenen program yoksa panel kendi planını (09:30 / 15:00'te donan) "Veri bekleniyor" etiketiyle gösterir.
