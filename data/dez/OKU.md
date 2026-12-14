# Moldelectrica dengesizlik fiyatları (DEZ)

Kaynak: https://moldelectrica.md/ro/electricity/dis_prices ("Prețurile DEZ"). Fiyatlar **operatif ve tahminidir**;
nihai uzlaştırmada değişebilir.

- `YYYY-MM.json`: `{gün: {"p": [24 saatlik fiyat, MDL/MWh], "i": [sistem dengesizliği, MWh]}}`, eksik saat `null`.
  `i` artı = sistemde fazla enerji (fiyat genelde ≈ −8.000), eksi = sistem açık (fiyat +5.344 ya da +8.000).
- Yeni veri eklemek: sayfada tarih aralığını seç (en çok 7 gün), **Export**'a bas, inen zip'i ya da içindeki CSV'yi
  GitHub'da bu klasöre "Upload files" ile yükle. `takip.yml` çalışır, `dez.py` dosyayı aylık JSON'a işler. CSV burada
  kalabilir. Her dosya yalnızca ilk görüldüğünde (ya da içeriği değişince) uygulanır (`processed.json`), böylece eski
  bir dosya sonradan gelen düzeltmenin üzerine yazmaz.
- Daha önce dolu bir saatin değeri değişirse eski ve yeni değer `revisions.json`'a eklenir (MD_DEZ_REV), silinmez.
- Otomatik yükleme: `tools/dez_apps_script.gs` (Google Apps Script) her gün son 7 günü `auto.csv` olarak yazar.
- Nihai (MD_DEZ_FINAL) ve düzeltilmiş aylık fiyatlar sayfanın arşiv tablosunda XLSX olarak, yaklaşık 2–3 ay sonra
  yayınlanır ("Preț dezechilibru pentru LUNA", "(corectat)"). Henüz işlenmiyor; son kontrol `data/sources_manual.json`.
- Kendi bilgisayarından: `python dez.py --fetch 2026-12-01 2026-12-13`
- Yaz saati geçiş günleri (Mart/Ekim) Moldelectrica arşivinde yok.
