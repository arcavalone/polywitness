const base = self.registration.scope;
const prefix = "polywitness-phone:" + base + ":";
const version = prefix + "c63a37267e2db117";
const files = [
  "index.html",
  "data.js",
  "venues.js",
  "pump.js",
  "examples.js",
  "overview.js",
  "install.js",
  "manifest.webmanifest",
  "180.png",
  "192.png",
  "512.png",
];
const allowed = new Set(files.map((name) => new URL(name, base).href));
self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(version).then((cache) => cache.addAll([...allowed])),
  );
});
self.addEventListener("activate", (event) => {
  event.waitUntil(
    (async () => {
      for (const key of await caches.keys())
        if (key.startsWith(prefix) && key !== version) await caches.delete(key);
      await self.clients.claim();
    })(),
  );
});
self.addEventListener("fetch", (event) => {
  if (event.request.method !== "GET") return;
  const url =
    event.request.url === base ? base + "index.html" : event.request.url;
  if (!allowed.has(url)) return;
  event.respondWith(
    caches
      .open(version)
      .then(async (cache) => (await cache.match(url)) || fetch(event.request)),
  );
});
