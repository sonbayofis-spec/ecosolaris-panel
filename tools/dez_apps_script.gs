/**
 * Moldelectrica DEZ fiyatlarını (MD_DEZ_PRICE, MD_DEZ_VOLUME) her gün depoya yükler.
 *
 * Neden: Moldelectrica GitHub sunucularına 403 veriyor; Google Apps Script farklı adreslerden çıkar.
 * Ne yapar: son 7 günü Moldelectrica'nın veri adresinden düz metin olarak okur, satırları denetler ve
 * data/dez/auto.csv olarak depoya yazar. Dosya değişince takip.yml çalışır, dez.py yeni saatleri işler
 * (düzelen değerler data/dez/revisions.json'a eklenir).
 *
 * Kurulum (bir kez):
 *  1. script.google.com > Yeni proje, bu dosyanın içeriğini yapıştır.
 *  2. Proje ayarları > Komut dosyası özellikleri: GH_TOKEN = yalnızca bu depo için, "Contents: Read and write"
 *     izinli ince ayarlı GitHub anahtarı (cron-tetik anahtarından ayrı).
 *  3. Bir kez dezYukle'yi elle çalıştır (izin ister), Günlük kaydında "yüklendi" ya da "değişiklik yok" görünmeli.
 *  4. Tetikleyiciler > Tetikleyici ekle: dezYukle, zamana bağlı, günlük, 06:00–07:00 ve isteğe bağlı 18:00–19:00.
 */
var REPO = "sonbayofis-spec/ecosolaris-panel";
var PATH = "data/dez/auto.csv";

function fmt_(d) { return Utilities.formatDate(d, "Europe/Chisinau", "yyyy-MM-dd"); }

function dezYukle() {
  var token = PropertiesService.getScriptProperties().getProperty("GH_TOKEN");
  if (!token) throw new Error("GH_TOKEN tanımlı değil");
  var now = new Date(), from = new Date(now.getTime() - 6 * 864e5);
  var url = "https://moldelectrica.md/utils/archive3.php?id=-3&date1=" + fmt_(from) + "&date2=" + fmt_(now);
  var r = UrlFetchApp.fetch(url, {muteHttpExceptions: true, headers: {"User-Agent": "Mozilla/5.0"}});
  if (r.getResponseCode() !== 200) throw new Error("Moldelectrica " + r.getResponseCode());
  var lines = r.getContentText("UTF-8").split(/\r?\n/).filter(function (l) {
    return /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}-\d{2}:\d{2};-?[\d.,]+;-?[\d.,]+/.test(l);
  });
  if (lines.length < 24) throw new Error("Beklenen satırlar yok (" + lines.length + ")");
  var body = lines.join("\n") + "\n";
  var api = "https://api.github.com/repos/" + REPO + "/contents/" + PATH;
  var h = {Authorization: "Bearer " + token, Accept: "application/vnd.github+json"};
  var cur = UrlFetchApp.fetch(api + "?ref=main", {headers: h, muteHttpExceptions: true}), sha = null;
  if (cur.getResponseCode() === 200) {
    var j = JSON.parse(cur.getContentText());
    sha = j.sha;
    if (Utilities.newBlob(Utilities.base64Decode(j.content.replace(/\n/g, ""))).getDataAsString() === body) {
      Logger.log("değişiklik yok"); return;
    }
  }
  var payload = {message: "DEZ fiyatları (Apps Script)", branch: "main",
                 content: Utilities.base64Encode(body, Utilities.Charset.UTF_8)};
  if (sha) payload.sha = sha;
  var put = UrlFetchApp.fetch(api, {method: "put", headers: h, contentType: "application/json",
                                    payload: JSON.stringify(payload), muteHttpExceptions: true});
  if (put.getResponseCode() >= 300) throw new Error("GitHub " + put.getResponseCode() + " " + put.getContentText());
  Logger.log("yüklendi: " + lines.length + " saat");
}
