"""Ortaklar için Excel raporu → reports/ecosolaris_rapor_<dil>.xlsx (tr, en, ro)

İçerik:
  1. Özet: uzun dönem yıllık üretim (P50 / P90, annual.json) ve gelir. Satış fiyatı ve kur sarı hücrelerde,
     Excel'de değiştirilince bütün gelirler formülle yeniden hesaplanır.
  2. Aylık dağılım (P50 / P90 / en kötü / en iyi ay) ve grafik.
  3. Yıllar: 25 yılın her biri ve grafik (yıldan yıla rüzgâr değişkenliği).
  4. Gerçekleşen piyasa: panelin Arşiv bölümüyle aynı hesap. Kayıtlı tahmin (data/forecast) × OPEM ve ROPEX
     saatlik fiyatı, trader payı düşülmüş. Sayaç yokken üretim TAHMİNDİR, ölçüm değil.
  5. Varsayımlar.
Hesap yapmaz, yalnızca annual.json, data/forecast, data/prices, ropex.json ve bess.json'u okur (panel gibi).
"""
import glob, json, os, sys
from datetime import datetime
from zoneinfo import ZoneInfo

from openpyxl import Workbook
from openpyxl.chart import BarChart, LineChart, Reference
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from margin import SPREAD_EUR, SPREAD_LEI, eur_mdl, spread_mdl
import mdtime

ROOT = os.path.dirname(os.path.abspath(__file__))
PRICE_DEFAULT = 2.50   # lei/kWh, panelin manuel satış fiyatı varsayılanı
NAVY, GREEN, GREY, YELLOW = "1F3A5F", "2E7D32", "F2F4F7", "FFF4C2"

L = {
 "tr": dict(
  sheets=["Özet", "Aylık", "Yıllar", "Gerçekleşen", "Varsayımlar"],
  title="Ecosolaris Pojăreni rüzgâr türbini: üretim ve gelir raporu",
  sub="Vestas V90-2.0 MW, göbek 105 m, Pojăreni (Moldova). Hazırlanma: {d}",
  inputs="Girdiler (sarı hücreleri değiştirebilirsiniz)", price="Satış fiyatı (lei/kWh)", fx="EUR/MDL kuru",
  lt="Uzun dönem yıllık üretim (25 yıllık rüzgâr verisi)", c_case="Durum", c_mwh="MWh/yıl", c_cf="Kapasite faktörü",
  c_lei="Gelir, satış fiyatıyla (lei/yıl)", c_eur="Gelir, satış fiyatıyla (EUR/yıl)", c_opem="Gelir, OPEM fiyatıyla (lei/yıl)",
  opem_in="OPEM net ortalama (lei/kWh)", opem_n="Kayıtlı {n} günün ({a}–{b}) üretim ağırlıklı OPEM fiyatı, trader payı düşülmüş. Yalnızca bu dönemi kapsar, tam yılın ortalaması değildir.", c_mean="Açıklama",
  p50="P50 (beklenen)", p50_d="Ortalama yıl; yılların yarısı bunun üstünde",
  p90_10="P90 (10 yıl ortalaması)", p90_10d="10 yılın ortalamasının %90 olasılıkla aşacağı değer",
  p90_1="P90 (tek yıl)", p90_1d="Kötü rüzgâr yılı; 10 yılda 1 bunun altına iner",
  p90_1av="P90 (tek yıl, duruşlar dahil)", p90_1avd="Rüzgâra ek olarak arıza/bakım duruşu oynaklığı (σ %4,7, Kaggle: Vestas V100 verisi)",
  p10_1="P10 (tek yıl)", p10_1d="İyi rüzgâr yılı; 10 yılda 1 bunun üstüne çıkar",
  worst="En kötü yıl ({y})", best="En iyi yıl ({y})", hist="Geçmiş veride gerçekleşen",
  last10="Son 10 yıl ortalaması", sc="Saha katsayısı belirsizliği (en büyük belirsizlik)",
  s_lo="Düşük senaryo (×1,05)", s_lo_d="Rüzgâr modelin dediğinden daha zayıfsa",
  s_hi="Yüksek senaryo (×1,25)", s_hi_d="Rüzgâr modelin dediğinden daha güçlüyse",
  s_base="Temel (×1,14)", warn="Not: Sayaç henüz yok; tüm üretim değerleri modeldir. P90 yalnızca yıldan yıla rüzgâr değişkenliğini kapsar; saha katsayısı belirsizliği yukarıdaki senaryolardadır ve gerçek üretim gelince daralacaktır.",
  m_title="Aylık üretim dağılımı (MWh)", m_month="Ay", m_p50="P50", m_p90="P90", m_min="En kötü", m_max="En iyi", m_lei="P50 gelir (lei)", m_share="Yıl içindeki pay",
  months=["Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık"],
  y_title="Yıllara göre üretim (aynı türbin, geçmiş rüzgârla)", y_year="Yıl", y_mwh="MWh", y_cf="Kapasite faktörü", y_hub="Göbek rüzgârı (m/s)", y_lei="Gelir (lei)", y_avg="Ortalama",
  a_title="Gerçekleşen piyasa fiyatlarıyla gelir (sabah kaydedilen tahminle)", a_mon="Aylık özet", a_day="Günlük",
  a_m="Ay", a_d="Gün", a_fc="Tahmin (MWh)", a_opem="OPEM ort. (lei/kWh)", a_on="OPEM net gelir (lei)", a_rn="ROPEX net gelir (lei)", a_df="ROPEX − OPEM (lei)", a_man="Manuel fiyatla (lei)",
  a_date="Tarih", a_note="Üretim sayaç ölçümü değil, her sabah 09:30'dan önce kaydedilen tahmindir. Net gelir: saatlik fiyattan trader payı (OPEM {o} lei/MWh, ROPEX {s} EUR/MWh) düşülmüş. ROPEX alıcının fiilen kullandığı endeks olarak henüz doğrulanmadı.",
  a_tot="Toplam",
  v_title="Varsayımlar ve yöntem",
  v=[("Türbin", "Vestas V90-2.0 MW, rotor 90 m, göbek 105 m, rakım 176 m"),
     ("Rüzgâr verisi", "{src}"),
     ("Hesap", "Panel ve Telegram raporuyla aynı: rüzgâr profili, rotor eşdeğer hızı, saatlik hava yoğunluğu, V90 güç eğrisi"),
     ("Saha katsayısı", "×{site} (rüzgâr hızına). Ölçüme değil modellere dayanır; ±0,05 ≈ ±%14 üretim"),
     ("Net verim", "%{net} (elektrik kayıpları, erişilebilirlik)"),
     ("Profil düzeltmesi", "ERA5'te yalnızca 10 m ve 100 m var; 45 günlük kayıtlı tahminle karşılaştırılarak ×{pc} uygulandı"),
     ("P90", "P50 − 1,282 × σ (σ = yıllar arası standart sapma, %{cov}). 10 yıllık P90 için σ/√10"),
     ("Satış fiyatı", "Özet sayfasındaki sarı hücre (panel varsayılanı 2,50 lei/kWh)"),
     ("Kur", "BNM, BESS planındaki son kur"),
     ("Gerçekleşen", "OPEM PZU ve OPCOM ROPEX_DAM_H saatlik fiyatları, trader payı OPEM {o} lei/MWh, ROPEX {s} EUR/MWh"),
     ("Uyarı", "Sayaç verisi gelince saha katsayısı kalibre edilecek ve bu rapor yeniden üretilecek")]),
 "en": dict(
  sheets=["Summary", "Monthly", "Years", "Market actuals", "Assumptions"],
  title="Ecosolaris Pojăreni wind turbine: production and revenue report",
  sub="Vestas V90-2.0 MW, hub 105 m, Pojăreni (Moldova). Prepared: {d}",
  inputs="Inputs (you can change the yellow cells)", price="Sales price (lei/kWh)", fx="EUR/MDL rate",
  lt="Long-term annual production (25 years of wind data)", c_case="Case", c_mwh="MWh/year", c_cf="Capacity factor",
  c_lei="Revenue at sales price (lei/year)", c_eur="Revenue at sales price (EUR/year)", c_opem="Revenue at OPEM prices (lei/year)",
  opem_in="OPEM net average (lei/kWh)", opem_n="Production-weighted OPEM price over {n} logged days ({a}–{b}), net of the trader fee. Covers only this period, not a full-year average.", c_mean="Meaning",
  p50="P50 (expected)", p50_d="Average year; half of the years are above it",
  p90_10="P90 (10-year average)", p90_10d="Exceeded by the 10-year average with 90% probability",
  p90_1="P90 (single year)", p90_1d="Poor wind year; 1 year in 10 falls below it",
  p90_1av="P90 (single year, incl. downtime)", p90_1avd="Adds year-to-year fault/maintenance downtime variability to wind (σ 4.7%, Kaggle: Vestas V100 data)",
  p10_1="P10 (single year)", p10_1d="Good wind year; 1 year in 10 rises above it",
  worst="Worst year ({y})", best="Best year ({y})", hist="Occurred in the historical data",
  last10="Last 10 years average", sc="Site factor uncertainty (the largest uncertainty)",
  s_lo="Low case (×1.05)", s_lo_d="If the wind is weaker than the model says",
  s_hi="High case (×1.25)", s_hi_d="If the wind is stronger than the model says",
  s_base="Base (×1.14)", warn="Note: no meter yet; all production figures are modelled. P90 covers only year-to-year wind variability; site factor uncertainty is in the cases above and will narrow once actual production is available.",
  m_title="Monthly production (MWh)", m_month="Month", m_p50="P50", m_p90="P90", m_min="Worst", m_max="Best", m_lei="P50 revenue (lei)", m_share="Share of year",
  months=["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"],
  y_title="Production by year (same turbine, historical wind)", y_year="Year", y_mwh="MWh", y_cf="Capacity factor", y_hub="Hub wind (m/s)", y_lei="Revenue (lei)", y_avg="Average",
  a_title="Revenue at actual market prices (with the forecast logged each morning)", a_mon="Monthly summary", a_day="Daily",
  a_m="Month", a_d="Days", a_fc="Forecast (MWh)", a_opem="OPEM avg (lei/kWh)", a_on="OPEM net revenue (lei)", a_rn="ROPEX net revenue (lei)", a_df="ROPEX − OPEM (lei)", a_man="At manual price (lei)",
  a_date="Date", a_note="Production is not metered; it is the forecast logged each morning before 09:30. Net revenue: trader fee (OPEM {o} lei/MWh, ROPEX {s} EUR/MWh) deducted from the hourly price. ROPEX is not yet confirmed as the index the buyer actually uses.",
  a_tot="Total",
  v_title="Assumptions and method",
  v=[("Turbine", "Vestas V90-2.0 MW, rotor 90 m, hub 105 m, elevation 176 m"),
     ("Wind data", "{src}"),
     ("Calculation", "Same as the panel and Telegram report: wind profile, rotor-equivalent speed, hourly air density, V90 power curve"),
     ("Site factor", "×{site} (on wind speed). Based on models, not measurement; ±0.05 ≈ ±14% production"),
     ("Net efficiency", "{net}% (electrical losses, availability)"),
     ("Profile correction", "ERA5 has only 10 m and 100 m; ×{pc} applied after comparison with 45 days of logged forecasts"),
     ("P90", "P50 − 1.282 × σ (σ = year-to-year standard deviation, {cov}%). σ/√10 for the 10-year P90"),
     ("Sales price", "Yellow cell on the Summary sheet (panel default 2.50 lei/kWh)"),
     ("Exchange rate", "BNM, latest rate in the BESS plan"),
     ("Actuals", "OPEM PZU and OPCOM ROPEX_DAM_H hourly prices, trader fee OPEM {o} lei/MWh, ROPEX {s} EUR/MWh"),
     ("Caveat", "Once meter data arrives the site factor will be calibrated and this report regenerated")]),
 "ro": dict(
  sheets=["Rezumat", "Lunar", "Ani", "Piață realizat", "Ipoteze"],
  title="Ecosolaris Pojăreni, turbină eoliană: raport de producție și venituri",
  sub="Vestas V90-2.0 MW, butuc 105 m, Pojăreni (Moldova). Întocmit: {d}",
  inputs="Date de intrare (puteți modifica celulele galbene)", price="Preț de vânzare (lei/kWh)", fx="Curs EUR/MDL",
  lt="Producție anuală pe termen lung (25 de ani de date de vânt)", c_case="Caz", c_mwh="MWh/an", c_cf="Factor de capacitate",
  c_lei="Venit la prețul de vânzare (lei/an)", c_eur="Venit la prețul de vânzare (EUR/an)", c_opem="Venit la prețurile OPEM (lei/an)",
  opem_in="Medie netă OPEM (lei/kWh)", opem_n="Prețul OPEM ponderat cu producția pe {n} zile înregistrate ({a}–{b}), după comisionul traderului. Acoperă doar această perioadă, nu media unui an întreg.", c_mean="Semnificație",
  p50="P50 (așteptat)", p50_d="An mediu; jumătate din ani sunt peste",
  p90_10="P90 (media pe 10 ani)", p90_10d="Depășit de media pe 10 ani cu probabilitate de 90%",
  p90_1="P90 (un singur an)", p90_1d="An slab de vânt; 1 an din 10 scade sub",
  p90_1av="P90 (un singur an, cu opriri)", p90_1avd="Adaugă variabilitatea anuală a opririlor pentru avarii/mentenanță (σ 4,7%, Kaggle: date Vestas V100)",
  p10_1="P10 (un singur an)", p10_1d="An bun de vânt; 1 an din 10 urcă peste",
  worst="Cel mai slab an ({y})", best="Cel mai bun an ({y})", hist="Realizat în datele istorice",
  last10="Media ultimilor 10 ani", sc="Incertitudinea coeficientului de amplasament (cea mai mare)",
  s_lo="Scenariu scăzut (×1,05)", s_lo_d="Dacă vântul e mai slab decât spune modelul",
  s_hi="Scenariu ridicat (×1,25)", s_hi_d="Dacă vântul e mai puternic decât spune modelul",
  s_base="De bază (×1,14)", warn="Notă: contorul nu e încă instalat; toate valorile de producție sunt modelate. P90 acoperă doar variabilitatea vântului de la an la an; incertitudinea coeficientului de amplasament e în scenariile de mai sus și se va restrânge când vom avea producția reală.",
  m_title="Producția lunară (MWh)", m_month="Luna", m_p50="P50", m_p90="P90", m_min="Cea mai slabă", m_max="Cea mai bună", m_lei="Venit P50 (lei)", m_share="Pondere în an",
  months=["Ianuarie", "Februarie", "Martie", "Aprilie", "Mai", "Iunie", "Iulie", "August", "Septembrie", "Octombrie", "Noiembrie", "Decembrie"],
  y_title="Producția pe ani (aceeași turbină, vântul istoric)", y_year="An", y_mwh="MWh", y_cf="Factor de capacitate", y_hub="Vânt la butuc (m/s)", y_lei="Venit (lei)", y_avg="Media",
  a_title="Venit la prețurile reale ale pieței (cu prognoza înregistrată dimineața)", a_mon="Rezumat lunar", a_day="Zilnic",
  a_m="Luna", a_d="Zile", a_fc="Prognoză (MWh)", a_opem="OPEM medie (lei/kWh)", a_on="Venit net OPEM (lei)", a_rn="Venit net ROPEX (lei)", a_df="ROPEX − OPEM (lei)", a_man="La prețul manual (lei)",
  a_date="Data", a_note="Producția nu e măsurată; e prognoza înregistrată în fiecare dimineață înainte de 09:30. Venit net: comisionul traderului (OPEM {o} lei/MWh, ROPEX {s} EUR/MWh) scăzut din prețul orar. ROPEX nu e încă confirmat ca indicele folosit efectiv de cumpărător.",
  a_tot="Total",
  v_title="Ipoteze și metodă",
  v=[("Turbină", "Vestas V90-2.0 MW, rotor 90 m, butuc 105 m, altitudine 176 m"),
     ("Date de vânt", "{src}"),
     ("Calcul", "Același ca în panou și raportul Telegram: profil de vânt, viteză echivalentă pe rotor, densitatea aerului orară, curba de putere V90"),
     ("Coeficient de amplasament", "×{site} (la viteza vântului). Bazat pe modele, nu pe măsurători; ±0,05 ≈ ±14% producție"),
     ("Randament net", "{net}% (pierderi electrice, disponibilitate)"),
     ("Corecție de profil", "ERA5 are doar 10 m și 100 m; s-a aplicat ×{pc} după comparația cu 45 de zile de prognoze înregistrate"),
     ("P90", "P50 − 1,282 × σ (σ = abaterea standard de la an la an, {cov}%). σ/√10 pentru P90 pe 10 ani"),
     ("Preț de vânzare", "Celula galbenă din foaia Rezumat (implicit în panou 2,50 lei/kWh)"),
     ("Curs", "BNM, ultimul curs din planul BESS"),
     ("Realizat", "Prețurile orare OPEM PZU și OPCOM ROPEX_DAM_H, comision trader OPEM {o} lei/MWh, ROPEX {s} EUR/MWh"),
     ("Avertisment", "Când vin datele contorului, coeficientul de amplasament va fi calibrat și raportul regenerat")]),
}
# Ondalık ayraç ve binlik ayırıcıyı Excel kendi dil ayarına göre gösterir; biçimler evrenseldir.
F_INT, F_1, F_2, F_PCT = "#,##0", "#,##0.0", "#,##0.00", "0.0%"

thin = Side(style="thin", color="D0D5DD")
BOX = Border(left=thin, right=thin, top=thin, bottom=thin)


# Hassasiyet sayfası (ECO-11 P90 risk bileşenleri, ECO-12 finansal hassasiyet), 13.12.2026
H = {
 "tr": dict(
  sheet="Hassasiyet",
  r_title="P90 risk bileşenleri (yıllık üretim belirsizliği)",
  r_hdr=["Bileşen", "σ (P50'nin %'si)", "Panel P90'ına dahil mi", "Kaynak / varsayım"],
  r_rows=[("Yıldan yıla rüzgâr", "evet", "ERA5 2001–2025, yıllar arası standart sapma"),
          ("Teknik kullanılabilirlik (duruşlar)", "yalnızca \"duruşlar dahil\" satırında", "Kaggle Vestas V100 SCADA, yıllık duruş oynaklığı"),
          ("Saha katsayısı (×1,05–×1,25)", "hayır, senaryo", "Varsayım: aralık ≈ P5–P95 kabul edildi; ölçülmedi"),
          ("Elektriksel ve diğer kayıplar (net %87–93)", "hayır", "Varsayım: aralık ≈ P5–P95; Kaggle analizi")],
  r_tot1="Toplam σ, tek yıl", r_tot10="Toplam σ, 10 yıl ortalaması", r_p90_1="P90 tek yıl, tüm bileşenler (MWh)",
  r_p90_10="P90 10 yıl, tüm bileşenler (MWh)",
  r_note="Bileşenler bağımsız varsayılıp kareleri toplanır. 10 yıl ortalamasında rüzgâr ve duruş oynaklığı √10 ile küçülür, saha katsayısı ve kayıplar küçülmez. Sarı σ hücrelerini değiştirebilirsiniz. Bu tablo bağımsız enerji üretim ekspertizinin yerine geçmez.",
  s_title="Gelir hassasiyeti (yıllık, lei)", s_hdr=["Değişken", "Düşük", "Temel", "Yüksek", "Gelir, düşük", "Gelir, temel", "Gelir, yüksek", "Fark (yüksek − düşük)", "Not"],
  s_price="Satış fiyatı (lei/kWh)", s_prod="Yıllık üretim (MWh: P90 tek yıl / P50 / P10)", s_site="Saha katsayısı (MWh: ×1,05 / ×1,14 / ×1,25)",
  s_loss="Net verim (%87 / %92 / %93)", s_av="Kullanılabilirlik (duruş σ ±1,28)", s_imb="Dengesizlik maliyeti (gelirin %'si)",
  s_bess="BESS net katkısı (lei/yıl)", s_deg="BESS kapasite kaybı (ömür ortalaması)",
  n_price="Özet sayfasındaki fiyat temel", n_imb="Varsayım; mevzuat ve sözleşme doğrulanmadı", n_bess="Yalnızca piyasa endeksli satışta; sabit fiyatta batarya ek gelir getirmez. Düşük: fiyat bilinmeden + yıpranma 30 EUR/MWh; temel: fiyat bilinmeden; yüksek: OPEM fiyatı bilinerek. Simülasyon ({n} gün, yıla çevrildi)",
  n_deg="Temel BESS katkısı, kapasite kaybıyla (%15 ve %0)", n_gen="Varsayım",
  foot="Gelir: üretim × satış fiyatı (Özet sayfası). BESS satırları bu gelire eklenir. Rakamlar modeldir; sayaç verisi gelince yeniden hesaplanır."),
 "en": dict(
  sheet="Sensitivity",
  r_title="P90 risk components (annual production uncertainty)",
  r_hdr=["Component", "σ (% of P50)", "In the panel's P90", "Source / assumption"],
  r_rows=[("Year-to-year wind", "yes", "ERA5 2001–2025, inter-annual standard deviation"),
          ("Technical availability (downtime)", "only in the \"including downtime\" row", "Kaggle Vestas V100 SCADA, annual downtime variability"),
          ("Site factor (×1.05–×1.25)", "no, scenario", "Assumption: range taken as ≈ P5–P95; not measured"),
          ("Electrical and other losses (net 87–93%)", "no", "Assumption: range ≈ P5–P95; Kaggle analysis")],
  r_tot1="Total σ, single year", r_tot10="Total σ, 10-year average", r_p90_1="P90 single year, all components (MWh)",
  r_p90_10="P90 10 years, all components (MWh)",
  r_note="Components are assumed independent and added in quadrature. Over a 10-year average, wind and downtime variability shrink by √10; site factor and losses do not. You can change the yellow σ cells. This table does not replace an independent energy yield assessment.",
  s_title="Revenue sensitivity (annual, lei)", s_hdr=["Variable", "Low", "Base", "High", "Revenue, low", "Revenue, base", "Revenue, high", "Spread (high − low)", "Note"],
  s_price="Sales price (lei/kWh)", s_prod="Annual production (MWh: P90 single year / P50 / P10)", s_site="Site factor (MWh: ×1.05 / ×1.14 / ×1.25)",
  s_loss="Net efficiency (87% / 92% / 93%)", s_av="Availability (downtime σ ±1.28)", s_imb="Imbalance cost (% of revenue)",
  s_bess="BESS net contribution (lei/year)", s_deg="BESS capacity fade (lifetime average)",
  n_price="Base is the price on the Summary sheet", n_imb="Assumption; regulation and contract not verified", n_bess="Only with market-indexed sales; at a fixed price the battery adds no revenue. Low: price unknown + wear 30 EUR/MWh; base: price unknown; high: OPEM price known. Simulation ({n} days, annualised)",
  n_deg="Base BESS contribution with capacity fade (15% and 0%)", n_gen="Assumption",
  foot="Revenue: production × sales price (Summary sheet). BESS rows add to this revenue. Figures are modelled; they will be recalculated once meter data arrives."),
 "ro": dict(
  sheet="Senzitivitate",
  r_title="Componentele de risc P90 (incertitudinea producției anuale)",
  r_hdr=["Componentă", "σ (% din P50)", "Inclus în P90 din panou", "Sursă / ipoteză"],
  r_rows=[("Vântul de la an la an", "da", "ERA5 2001–2025, abaterea standard între ani"),
          ("Disponibilitate tehnică (opriri)", "doar în rândul \"cu opriri\"", "Kaggle Vestas V100 SCADA, variabilitatea anuală a opririlor"),
          ("Coeficientul de amplasament (×1,05–×1,25)", "nu, scenariu", "Ipoteză: intervalul ≈ P5–P95; nemăsurat"),
          ("Pierderi electrice și altele (net 87–93%)", "nu", "Ipoteză: interval ≈ P5–P95; analiza Kaggle")],
  r_tot1="σ total, un an", r_tot10="σ total, media pe 10 ani", r_p90_1="P90 un an, toate componentele (MWh)",
  r_p90_10="P90 10 ani, toate componentele (MWh)",
  r_note="Componentele se presupun independente și se adună pătratic. Pentru media pe 10 ani, variabilitatea vântului și a opririlor scade cu √10; coeficientul de amplasament și pierderile nu. Puteți modifica celulele galbene σ. Tabelul nu înlocuiește o expertiză independentă a producției.",
  s_title="Senzitivitatea veniturilor (anual, lei)", s_hdr=["Variabilă", "Scăzut", "Bază", "Ridicat", "Venit, scăzut", "Venit, bază", "Venit, ridicat", "Diferență (ridicat − scăzut)", "Notă"],
  s_price="Preț de vânzare (lei/kWh)", s_prod="Producție anuală (MWh: P90 un an / P50 / P10)", s_site="Coeficient de amplasament (MWh: ×1,05 / ×1,14 / ×1,25)",
  s_loss="Randament net (87% / 92% / 93%)", s_av="Disponibilitate (σ opriri ±1,28)", s_imb="Cost de dezechilibru (% din venit)",
  s_bess="Contribuția netă BESS (lei/an)", s_deg="Degradarea capacității BESS (media pe durata de viață)",
  n_price="Baza este prețul din foaia Rezumat", n_imb="Ipoteză; reglementarea și contractul neverificate", n_bess="Doar la vânzare indexată la piață; la preț fix bateria nu aduce venit suplimentar. Scăzut: preț necunoscut + uzură 30 EUR/MWh; bază: preț necunoscut; ridicat: preț OPEM cunoscut. Simulare ({n} zile, anualizat)",
  n_deg="Contribuția BESS de bază cu degradare (15% și 0%)", n_gen="Ipoteză",
  foot="Venit: producție × preț de vânzare (foaia Rezumat). Rândurile BESS se adaugă la acest venit. Cifrele sunt modelate; se recalculează când sosesc datele de contor."),
}
SIGMA_SITE = (1.25 - 1.05) / 2  # yalnızca belgeleme; σ MWh senaryolardan hesaplanır


def jload(p, default=None):
    try:
        with open(os.path.join(ROOT, p), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def market_days():
    """Arşiv bölümüyle aynı: geçmiş günler, kayıtlı tahmin × OPEM / ROPEX saatlik fiyatı, trader payı düşülmüş."""
    fx = eur_mdl(ROOT)
    m = spread_mdl()
    ropex = (jload("ropex.json", {}) or {}).get("days", {})
    today = datetime.now(ZoneInfo("Europe/Chisinau")).strftime("%Y-%m-%d")
    out = []
    for path in sorted(glob.glob(os.path.join(ROOT, "data", "forecast", "*.json"))):
        d = os.path.basename(path)[:10]
        if d >= today:
            continue
        f = jload(os.path.relpath(path, ROOT))
        p = jload(f"data/prices/{d}.json")
        r = ropex.get(d)
        kw = (f or {}).get("kw", {}).get("e")
        n = mdtime.hours_in_day(d)  # yaz saati günü 23/25 saat; diziler sırayla eşlenir
        if not kw or len(kw) != n:
            continue
        net = f.get("net") or 0.92
        mwh = [(v or 0) / 1000 * net for v in kw]
        row = {"date": d, "mwh": sum(mwh), "opem": None, "on": None, "rn": None}
        if p and len(p) == n and all(v is not None for v in p):
            row["opem"] = sum(p) / 24 / 1000 - m / 1000
            row["on"] = sum(e * (pp - m) for e, pp in zip(mwh, p))
        if r and len(r) == n and all(v is not None for v in r):
            row["rn"] = sum(e * (rr - SPREAD_EUR) * fx for e, rr in zip(mwh, r))
        out.append(row)
    return out, fx


def fmt_d(iso):
    return f"{iso[8:10]}.{iso[5:7]}.{iso[:4]}"


def hdr(ws, row, labels, col=1):
    for i, s in enumerate(labels):
        c = ws.cell(row=row, column=col + i, value=s)
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor=NAVY)
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        c.border = BOX
    ws.row_dimensions[row].height = 46


def cell(ws, row, col, v, fmt=None, bold=False, fill=None):
    c = ws.cell(row=row, column=col, value=v)
    if fmt:
        c.number_format = fmt
    if bold:
        c.font = Font(bold=True)
    if fill:
        c.fill = PatternFill("solid", fgColor=fill)
    c.border = BOX
    return c


def widths(ws, w):
    for i, x in enumerate(w, 1):
        ws.column_dimensions[get_column_letter(i)].width = x


def build(lang, A, days, fx):
    t = L[lang]
    wb = Workbook()
    s1, s2, s3, s4, s5 = wb.active, *[wb.create_sheet() for _ in range(4)]
    for ws, n in zip((s1, s2, s3, s4, s5), t["sheets"]):
        ws.title = n
        ws.sheet_view.showGridLines = False
    now = datetime.now(ZoneInfo("Europe/Chisinau")).strftime("%d.%m.%Y")
    S = f"'{t['sheets'][0]}'"
    PRICE, FX, OPEM = f"{S}!$C$5", f"{S}!$C$6", f"{S}!$C$7"
    od = [d for d in days if d["on"] is not None and d["mwh"] > 0]
    opem_avg = sum(d["on"] for d in od) / (sum(d["mwh"] for d in od) * 1000) if od else None

    # ---- 1. Özet ----
    ws = s1
    ws["A1"] = t["title"]; ws["A1"].font = Font(bold=True, size=15, color=NAVY)
    ws["A2"] = t["sub"].format(d=now); ws["A2"].font = Font(italic=True, color="555555")
    ws["A4"] = t["inputs"]; ws["A4"].font = Font(bold=True)
    for r, (lab, v, fm) in enumerate([(t["price"], PRICE_DEFAULT, F_2), (t["fx"], round(fx, 4), "0.0000"),
                                      (t["opem_in"], round(opem_avg, 3) if opem_avg else None, F_2)], 5):
        ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=2)
        cell(ws, r, 1, lab)
        cell(ws, r, 3, v, fm, bold=True, fill=YELLOW)
    if od:
        ws.merge_cells(start_row=7, start_column=4, end_row=7, end_column=7)
        c = ws.cell(row=7, column=4, value=t["opem_n"].format(n=len(od), a=fmt_d(od[0]["date"]), b=fmt_d(od[-1]["date"])))
        c.font = Font(italic=True, size=9, color="555555"); c.alignment = Alignment(wrap_text=True, vertical="center")
        ws.row_dimensions[7].height = 28
    ws["A9"] = t["lt"]; ws["A9"].font = Font(bold=True, size=12, color=NAVY)
    hdr(ws, 10, [t["c_case"], t["c_mwh"], t["c_cf"], t["c_lei"], t["c_eur"], t["c_opem"], t["c_mean"]])
    sc = A["scenarios"]
    rows = [(t["p50"], A["p50"], t["p50_d"], True), (t["p90_10"], A["p90_10y"], t["p90_10d"], False),
            (t["p90_1"], A["p90_1y"], t["p90_1d"], False)] + (
           [(t["p90_1av"], A["p90_1y_av"], t["p90_1avd"], False)] if "p90_1y_av" in A else []) + [
            (t["p10_1"], A["p10_1y"], t["p10_1d"], False),
            (t["worst"].format(y=A["min"]["year"]), A["min"]["mwh"], t["hist"], False),
            (t["best"].format(y=A["max"]["year"]), A["max"]["mwh"], t["hist"], False),
            (t["last10"], A["last10_mean"], t["hist"], False)]
    r = 11
    for lab, v, d, b in rows:
        cell(ws, r, 1, lab, bold=b, fill="E8F5E9" if b else None)
        cell(ws, r, 2, v, F_INT, bold=b)
        cell(ws, r, 3, f"=B{r}/(2*8766)", F_PCT)
        cell(ws, r, 4, f"=B{r}*1000*{PRICE}", F_INT, bold=b)
        cell(ws, r, 5, f"=D{r}/{FX}", F_INT)
        cell(ws, r, 6, f'=IF(ISNUMBER({OPEM}),B{r}*1000*{OPEM},"")', F_INT, bold=b)
        cell(ws, r, 7, d)
        r += 1
    r += 1
    ws.cell(row=r, column=1, value=t["sc"]).font = Font(bold=True, size=12, color=NAVY)
    r += 1
    hdr(ws, r, [t["c_case"], t["c_mwh"], t["c_cf"], t["c_lei"], t["c_eur"], t["c_opem"], t["c_mean"]])
    r += 1
    for lab, v, d in [(t["s_lo"], sc.get("1.05"), t["s_lo_d"]), (t["s_base"], A["p50"], t["p50_d"]), (t["s_hi"], sc.get("1.25"), t["s_hi_d"])]:
        cell(ws, r, 1, lab); cell(ws, r, 2, v, F_INT); cell(ws, r, 3, f"=B{r}/(2*8766)", F_PCT)
        cell(ws, r, 4, f"=B{r}*1000*{PRICE}", F_INT); cell(ws, r, 5, f"=D{r}/{FX}", F_INT)
        cell(ws, r, 6, f'=IF(ISNUMBER({OPEM}),B{r}*1000*{OPEM},"")', F_INT); cell(ws, r, 7, d)
        r += 1
    r += 1
    ws.merge_cells(start_row=r, start_column=1, end_row=r + 2, end_column=7)
    c = ws.cell(row=r, column=1, value=t["warn"])
    c.alignment = Alignment(wrap_text=True, vertical="top"); c.font = Font(italic=True, color="8A4B00")
    widths(ws, [30, 11, 11, 16, 15, 16, 52])

    # ---- 2. Aylık ----
    ws = s2
    ws["A1"] = t["m_title"]; ws["A1"].font = Font(bold=True, size=13, color=NAVY)
    hdr(ws, 3, [t["m_month"], t["m_p50"], t["m_p90"], t["m_min"], t["m_max"], t["m_share"], t["m_lei"]])
    for i, m in enumerate(A["months"]):
        r = 4 + i
        cell(ws, r, 1, t["months"][i]); cell(ws, r, 2, m["p50"], F_INT); cell(ws, r, 3, m["p90"], F_INT)
        cell(ws, r, 4, m["min"], F_INT); cell(ws, r, 5, m["max"], F_INT)
        cell(ws, r, 6, f"=B{r}/B$16", F_PCT); cell(ws, r, 7, f"=B{r}*1000*{PRICE}", F_INT)
    cell(ws, 16, 1, t["a_tot"], bold=True); cell(ws, 16, 2, "=SUM(B4:B15)", F_INT, bold=True)
    cell(ws, 16, 6, "=SUM(F4:F15)", F_PCT, bold=True); cell(ws, 16, 7, "=SUM(G4:G15)", F_INT, bold=True)
    ch = BarChart(); ch.type = "col"; ch.title = t["m_title"]; ch.y_axis.title = "MWh"
    ch.add_data(Reference(ws, min_col=2, max_col=3, min_row=3, max_row=15), titles_from_data=True)
    ch.set_categories(Reference(ws, min_col=1, min_row=4, max_row=15))
    ch.series[0].graphicalProperties.solidFill = NAVY; ch.series[1].graphicalProperties.solidFill = "9DB4CF"
    ch.height, ch.width = 8.5, 18
    ws.add_chart(ch, "I3")
    widths(ws, [14, 10, 10, 11, 10, 12, 16])

    # ---- 3. Yıllar ----
    ws = s3
    ws["A1"] = t["y_title"]; ws["A1"].font = Font(bold=True, size=13, color=NAVY)
    hdr(ws, 3, [t["y_year"], t["y_mwh"], t["y_cf"], t["y_hub"], t["y_lei"]])
    Y = A["years"]
    for i, y in enumerate(Y):
        r = 4 + i
        cell(ws, r, 1, y["year"]); cell(ws, r, 2, y["mwh"], F_INT); cell(ws, r, 3, y["cf"], F_PCT)
        cell(ws, r, 4, y["hub_ms"], F_2); cell(ws, r, 5, f"=B{r}*1000*{PRICE}", F_INT)
    e = 3 + len(Y)
    cell(ws, e + 1, 1, t["y_avg"], bold=True)
    for col, fm in ((2, F_INT), (3, F_PCT), (4, F_2), (5, F_INT)):
        L_ = get_column_letter(col)
        cell(ws, e + 1, col, f"=AVERAGE({L_}4:{L_}{e})", fm, bold=True)
    ch = BarChart(); ch.type = "col"; ch.title = t["y_title"]; ch.y_axis.title = "MWh"; ch.legend = None
    ch.add_data(Reference(ws, min_col=2, min_row=3, max_row=e), titles_from_data=True)
    ch.set_categories(Reference(ws, min_col=1, min_row=4, max_row=e))
    ch.series[0].graphicalProperties.solidFill = NAVY
    ch.height, ch.width = 8.5, 20
    ws.add_chart(ch, "G3")
    widths(ws, [8, 10, 12, 12, 14])

    # ---- 4. Gerçekleşen ----
    ws = s4
    ws["A1"] = t["a_title"]; ws["A1"].font = Font(bold=True, size=13, color=NAVY)
    ws.merge_cells("A2:H2"); ws["A2"] = t["a_note"].format(s=f"{SPREAD_EUR:g}", o=f"{SPREAD_LEI:g}")
    ws["A2"].alignment = Alignment(wrap_text=True, vertical="top"); ws["A2"].font = Font(italic=True, color="555555")
    ws.row_dimensions[2].height = 45
    ws["A4"] = t["a_mon"]; ws["A4"].font = Font(bold=True, size=12)
    hdr(ws, 5, [t["a_m"], t["a_d"], t["a_fc"], t["a_on"], t["a_rn"], t["a_df"], t["a_man"]])
    mon = {}
    for d in days:
        if d["on"] is None or d["rn"] is None:
            continue
        o = mon.setdefault(d["date"][:7], [0, 0.0, 0.0, 0.0])
        o[0] += 1; o[1] += d["mwh"]; o[2] += d["on"]; o[3] += d["rn"]
    r = 6
    for k in sorted(mon):
        o = mon[k]
        cell(ws, r, 1, f"{t['months'][int(k[5:]) - 1]} {k[:4]}"); cell(ws, r, 2, o[0])
        cell(ws, r, 3, round(o[1], 2), F_1); cell(ws, r, 4, round(o[2]), F_INT); cell(ws, r, 5, round(o[3]), F_INT)
        cell(ws, r, 6, f"=E{r}-D{r}", F_INT, bold=True); cell(ws, r, 7, f"=C{r}*1000*{PRICE}", F_INT)
        r += 1
    if mon:
        cell(ws, r, 1, t["a_tot"], bold=True)
        for col, fm in ((2, None), (3, F_1), (4, F_INT), (5, F_INT), (6, F_INT), (7, F_INT)):
            L_ = get_column_letter(col)
            cell(ws, r, col, f"=SUM({L_}6:{L_}{r - 1})", fm, bold=True)
        r += 1
    r += 1
    ws.cell(row=r, column=1, value=t["a_day"]).font = Font(bold=True, size=12)
    r += 1
    hdr(ws, r, [t["a_date"], t["a_fc"], t["a_opem"], t["a_on"], t["a_rn"], t["a_df"], t["a_man"]])
    d0 = r + 1
    for d in days:
        r += 1
        cell(ws, r, 1, datetime.strptime(d["date"], "%Y-%m-%d").date(), "dd.mm.yyyy")
        cell(ws, r, 2, round(d["mwh"], 2), F_2)
        cell(ws, r, 3, None if d["opem"] is None else round(d["opem"], 3), "0.000")
        cell(ws, r, 4, None if d["on"] is None else round(d["on"]), F_INT)
        cell(ws, r, 5, None if d["rn"] is None else round(d["rn"]), F_INT)
        cell(ws, r, 6, f'=IF(AND(ISNUMBER(D{r}),ISNUMBER(E{r})),E{r}-D{r},"")', F_INT)
        cell(ws, r, 7, f"=B{r}*1000*{PRICE}", F_INT)
    if days:
        ch = LineChart(); ch.title = t["a_day"] + " (lei)"; ch.height, ch.width = 8, 20
        ch.add_data(Reference(ws, min_col=4, max_col=5, min_row=d0 - 1, max_row=r), titles_from_data=True)
        ch.set_categories(Reference(ws, min_col=1, min_row=d0, max_row=r))
        ch.x_axis.number_format = "dd.mm"
        ws.add_chart(ch, "I4")
    ws.freeze_panes = "A6"
    widths(ws, [16, 12, 14, 16, 16, 15, 16])

    # ---- 5. Varsayımlar ----
    ws = s5
    ws["A1"] = t["v_title"]; ws["A1"].font = Font(bold=True, size=13, color=NAVY)
    M = A["method"]
    fmtn = (lambda x, d: f"{x:.{d}f}") if lang == "en" else (lambda x, d: f"{x:.{d}f}".replace(".", ","))
    sub = dict(src=A["source"], site=fmtn(M["site"], 2), net=fmtn(M["net"] * 100, 0), pc=fmtn(M["profile_corr"], 3),
               cov=fmtn(A["cov"] * 100, 1), s=f"{SPREAD_EUR:g}", o=f"{SPREAD_LEI:g}")
    for i, (k, v) in enumerate(t["v"], 3):
        cell(ws, i, 1, k, bold=True)
        c = cell(ws, i, 2, v.format(**sub)); c.alignment = Alignment(wrap_text=True, vertical="top")
    widths(ws, [24, 100])


    # ---- 6. Hassasiyet (ECO-11, ECO-12) ----
    h = H[lang]
    ws = wb.create_sheet(h["sheet"]); ws.sheet_view.showGridLines = False
    ws["A1"] = h["r_title"]; ws["A1"].font = Font(bold=True, size=13, color=NAVY)
    hdr(ws, 3, h["r_hdr"])
    p50 = A["p50"]
    sc = A["scenarios"]
    sig = [A["cov"], A.get("avail_sd", 0.047),
           ((sc.get("1.25", p50) - sc.get("1.05", p50)) / 2 / 1.645) / p50,
           ((0.93 - 0.87) / 2 / 1.645) / 0.92]
    for i, ((lab, inc, src), sv) in enumerate(zip(h["r_rows"], sig)):
        r = 4 + i
        cell(ws, r, 1, lab); cell(ws, r, 2, round(sv, 4), F_PCT, fill=YELLOW); cell(ws, r, 3, inc); cell(ws, r, 4, src)
    cell(ws, 8, 1, h["r_tot1"], bold=True); cell(ws, 8, 2, "=SQRT(B4^2+B5^2+B6^2+B7^2)", F_PCT, bold=True)
    cell(ws, 9, 1, h["r_tot10"], bold=True); cell(ws, 9, 2, "=SQRT(B4^2/10+B5^2/10+B6^2+B7^2)", F_PCT, bold=True)
    cell(ws, 10, 1, h["r_p90_1"], bold=True); cell(ws, 10, 2, f"={p50}*(1-1.2816*B8)", F_INT, bold=True)
    cell(ws, 11, 1, h["r_p90_10"], bold=True); cell(ws, 11, 2, f"={p50}*(1-1.2816*B9)", F_INT, bold=True)
    ws.merge_cells("A12:D13")
    c = ws.cell(row=12, column=1, value=h["r_note"]); c.alignment = Alignment(wrap_text=True, vertical="top")
    c.font = Font(italic=True, size=9, color="555555"); ws.row_dimensions[12].height = 30

    ws["A16"] = h["s_title"]; ws["A16"].font = Font(bold=True, size=13, color=NAVY)
    hdr(ws, 17, h["s_hdr"])
    R = f"{p50}*1000*{PRICE}"
    BE = jload("bess_econ.json", {}) or {}
    an = BE.get("annualized", {})
    g = lambda s_, w: (an.get(s_, {}).get(w, {}) or {}).get("net_year")
    b_lo, b_base, b_hi = g("opem_ea", "30"), g("opem_ea", "0"), g("opem", "0")
    av = A.get("avail_sd", 0.047)
    rows = [
        (h["s_price"], 2.0, f"={PRICE}", 3.0, "={p50}*1000*{x}", F_2, h["n_price"]),
        (h["s_prod"], A["p90_1y"], p50, A["p10_1y"], "={x}*1000*" + PRICE, F_INT, ""),
        (h["s_site"], sc.get("1.05"), p50, sc.get("1.25"), "={x}*1000*" + PRICE, F_INT, ""),
        (h["s_loss"], round(p50 * 0.87 / 0.92, 1), p50, round(p50 * 0.93 / 0.92, 1), "={x}*1000*" + PRICE, F_INT, h["n_gen"]),
        (h["s_av"], round(p50 * (1 - 1.2816 * av), 1), p50, round(p50 * (1 + 1.2816 * av), 1), "={x}*1000*" + PRICE, F_INT, ""),
        (h["s_imb"], 0.05, 0.0, 0.0, "=" + R + "*(1-{x})", F_PCT, h["n_imb"]),
    ]
    if b_base is not None:
        rows.append((h["s_bess"], b_lo, b_base, b_hi, "=" + R + "+{x}", F_INT, h["n_bess"].format(n=BE.get("days_compared", 0))))
        rows.append((h["s_deg"], round(b_base * 0.85), b_base, b_base, "=" + R + "+{x}", F_INT, h["n_deg"]))
    for i, (lab, lo, base, hi, f, fm, note) in enumerate(rows):
        r = 18 + i
        cell(ws, r, 1, lab)
        for j, v in enumerate((lo, base, hi)):
            cell(ws, r, 2 + j, v, fm, fill=YELLOW if j != 1 or not str(v).startswith("=") else None)
        for j, col in enumerate("BCD"):
            x = f"{col}{r}"
            cell(ws, r, 5 + j, f.replace("{p50}", str(p50)).replace("{x}", x), F_INT, bold=(j == 1))
        cell(ws, r, 8, f"=G{r}-E{r}", F_INT)
        c = cell(ws, r, 9, note); c.alignment = Alignment(wrap_text=True, vertical="top")
    r = 18 + len(rows) + 1
    ws.merge_cells(start_row=r, start_column=1, end_row=r + 1, end_column=9)
    c = ws.cell(row=r, column=1, value=h["foot"]); c.alignment = Alignment(wrap_text=True, vertical="top")
    c.font = Font(italic=True, color="8A4B00")
    widths(ws, [44, 14, 14, 14, 16, 16, 16, 18, 60])

    for ws in wb.worksheets:
        ws.page_setup.orientation = "landscape"
        ws.page_setup.fitToWidth = 1
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.page_setup.fitToHeight = 0
    return wb


def main():
    A = jload("annual.json")
    if not A:
        sys.exit("annual.json yok: önce python annual.py")
    days, fx = market_days()
    os.makedirs(os.path.join(ROOT, "reports"), exist_ok=True)
    langs = [a for a in sys.argv[1:] if a in L] or list(L)
    for lang in langs:
        p = os.path.join(ROOT, "reports", f"ecosolaris_rapor_{lang}.xlsx")
        build(lang, A, days, fx).save(p)
        print(p)


if __name__ == "__main__":
    main()
