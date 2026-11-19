const CACHE_VERSION = "shelf-static-v18";
const IMAGE_CACHE = "shelf-images-v1";
const OFFLINE_URL = "/static/offline.html";
const PRECACHE = [
  "/manifest.webmanifest",
  "/downloads",
  "/offline-reader",
  "/static/style.css",
  "/static/offline-db.js",
  "/static/app.js",
  "/static/index.js",
  "/static/library.js",
  "/static/downloads.js",
  "/static/reader.js",
  "/static/reader.js?v=18",
  "/static/offline.html",
  "/static/favicon.svg",
  "/static/icons/icon-192.png",
  "/static/icons/icon-512.png",
  "/static/icons/icon-maskable-512.png",
  "/static/icons/apple-touch-icon.png",
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    (async () => {
      const cache = await caches.open(CACHE_VERSION);
      await Promise.allSettled(PRECACHE.map((url) => cache.add(url)));
      await self.skipWaiting();
    })()
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    (async () => {
      const keys = await caches.keys();
      await Promise.all(
        keys
          .filter((key) => key !== CACHE_VERSION && key !== IMAGE_CACHE)
          .map((key) => caches.delete(key))
      );
      await self.clients.claim();
    })()
  );
});

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;

  const url = new URL(request.url);
  if (url.origin !== self.location.origin) {
    if (
      request.destination === "image" &&
      (url.hostname === "gutenberg.org" ||
        url.hostname.endsWith(".gutenberg.org"))
    ) {
      event.respondWith(cacheFirstImage(request));
    }
    return;
  }

  if (request.mode === "navigate") {
    event.respondWith(networkFirst(request));
    return;
  }

  if (
    url.pathname.startsWith("/static/") ||
    url.pathname === "/manifest.webmanifest"
  ) {
    event.respondWith(networkFirstStatic(request));
  }
});

async function networkFirst(request) {
  try {
    return await fetch(request);
  } catch (_error) {
    const cachedNavigation = await caches.match(request, {
      ignoreSearch: true,
    });
    if (cachedNavigation) return cachedNavigation;

    const downloadsPage = await caches.match("/downloads");
    if (downloadsPage) return downloadsPage;

    const offlinePage = await caches.match(OFFLINE_URL);
    if (offlinePage) return offlinePage;

    return new Response("You are offline.", {
      status: 503,
      headers: { "Content-Type": "text/plain; charset=utf-8" },
    });
  }
}

async function cacheFirstImage(request) {
  const cache = await caches.open(IMAGE_CACHE);
  const cached = await cache.match(request);
  if (cached) return cached;

  try {
    const response = await fetch(request);
    if (response.type === "opaque" || response.ok) {
      cache.put(request, response.clone());
    }
    return response;
  } catch (_error) {
    return new Response(
      '<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1"></svg>',
      { headers: { "Content-Type": "image/svg+xml" } }
    );
  }
}

async function networkFirstStatic(request) {
  const cache = await caches.open(CACHE_VERSION);
  try {
    const response = await fetch(request);
    if (response.ok) {
      cache.put(request, response.clone());
    }
    return response;
  } catch (_error) {
    const cached = await cache.match(request);
    if (cached) return cached;
    return new Response("", {
      status: 504,
      headers: { "Content-Type": "text/plain; charset=utf-8" },
    });
  }
}

async function staleWhileRevalidate(request) {
  const cache = await caches.open(CACHE_VERSION);
  const cached = await cache.match(request);
  const network = fetch(request)
    .then((response) => {
      if (response.ok) {
        cache.put(request, response.clone());
      }
      return response;
    })
    .catch(() => cached);
  return cached || network;
}
