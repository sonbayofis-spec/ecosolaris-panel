/* Çevrimdışı önbellek kaldırıldı (1.12.2026). Eskiden kurulmuş sürüm bu dosyayı alınca önbelleği siler ve kendini kaldırır.
   Bu dosyayı silme: kullanıcıların tarayıcısındaki eski kayıt güncellenebilmek için sw.js'i yeniden okur. */
self.addEventListener("install", function () { self.skipWaiting(); });
self.addEventListener("activate", function (e) {
  e.waitUntil(
    caches.keys().then(function (ks) { return Promise.all(ks.map(function (k) { return caches.delete(k); })); })
      .then(function () { return self.registration.unregister(); })
  );
});
