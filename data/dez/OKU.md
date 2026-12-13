# Moldelectrica dengesizlik fiyatları (DEZ)

Kaynak: https://moldelectrica.md/ro/electricity/dis_prices ("Prețurile DEZ"). Fiyatlar **operatif ve tahminidir**;
nihai uzlaştırmada değişebilir.

- `YYYY-MM.json`: `{gün: {"p": [24 saatlik fiyat, MDL/MWh], "i": [sistem dengesizliği, MWh]}}`, eksik saat `null`.
  `i` artı = sistemde fazla enerji (fiyat genelde ≈ −8.000), eksi = sistem açık (fiyat +5.344 ya da +8.000).
- Yeni veri eklemek: sayfada tarih aralığını seç (en çok 7 gün), **Export**'a bas, inen zip'i ya da içindeki CSV'yi
  GitHub'da bu klasöre "Upload files" ile yükle. `takip.yml` çalışır, `dez.py` dosyayı aylık JSON'a işler. CSV burada
  kalabilir; aynı saat iki kez gelirse sonraki geçerli olur.
- Kendi bilgisayarından: `python dez.py --fetch 2026-12-01 2026-12-13`
- Yaz saati geçiş günleri (Mart/Ekim) Moldelectrica arşivinde yok.
