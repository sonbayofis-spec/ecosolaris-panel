/* Ecosolaris panel: çevrimdışı kabuk. Önce ağ, olmazsa son kayıt (veri bayat kalmasın diye önbellek yalnızca yedek).
   Yalnızca aynı kaynaktan GET istekleri; Open-Meteo gibi dış istekler dokunulmadan geçer. Sürümü değiştirince eski önbellek silinir. */
var CACHE = "eco-v1";
var SHELL = ["./", "index.html", "manifest.webmanifest", "icon-192.png", "icon.svg"];

self.addEventListener("install", function (e) {
  e.waitUntil(caches.open(CACHE).then(function (c) { return c.addAll(SHELL); }).then(function () { return self.skipWaiting(); }));
});

self.addEventListener("activate", function (e) {
  e.waitUntil(caches.keys().then(function (ks) {
    return Promise.all(ks.filter(function (k) { return k !== CACHE; }).map(function (k) { return caches.delete(k); }));
  }).then(function () { return self.clients.claim(); }));
});

self.addEventListener("fetch", function (e) {
  var r = e.request;
  if (r.method !== "GET") return;
  var u = new URL(r.url);
  if (u.origin !== self.location.origin) return;
  e.respondWith(
    fetch(r).then(function (res) {
      if (res && res.ok) { var copy = res.clone(); caches.open(CACHE).then(function (c) { c.put(r, copy); }); }
      return res;
    }).catch(function () {
      return caches.match(r).then(function (hit) {
        return hit || (r.mode === "navigate" ? caches.match("index.html") : Response.error());
      });
    })
  );
});
