# Alıcı faturaları ve teslim tutanakları

Sözleşme 038/03 md. 7.2'ye göre ayın ilk 15 gününde düzenlenen tutanak ve faturanın özetini bu klasöre CSV olarak yükleyin.
Panel, faturayı bildirilen program × (ROPEX − 15 EUR/MWh) × kur hesabıyla karşılaştırır (kabul testi).

- Biçim: `;` ayraçlı CSV, başlık `ay;kwh;tutar_lei;kur` (tutar KDV hariç, kur faturadaki/ödeme günündeki BNM kuru).
  Örnek: `2027-01;412500;1834250,00;20,35`
- Bir dosyada birden çok ay olabilir. Sayaç, onaylı program ve fatura üçü de tam olan ilk kapanmış ay kabul testinin
  dönemi olur; o zamana kadar panel `data/sim/` örnek verisiyle "Simülasyon" gösterir.
