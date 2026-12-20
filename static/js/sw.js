const CACHE_NAME = 'mykeep-static-v2';
const STATIC_ASSETS = [
  '/static/css/fonts.css',
  '/static/css/tailwind.min.css',
  '/static/css/app.css',
  '/static/js/vendor/gsap.min.js',
  '/static/js/vendor/lenis.min.js',
  '/static/js/app.js',
  '/static/img/logo.svg',
  '/static/img/icon-192.png',
  '/static/img/icon-512.png',
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(STATIC_ASSETS)).then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (event) => {
  const { request } = event;
  if (request.method !== 'GET') return;

  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;

  // Serve static files from cache first, updating in the background
  if (url.pathname.startsWith('/static/')) {
    event.respondWith(
      caches.match(request).then((cached) => {
        const fetched = fetch(request)
          .then((response) => {
            if (response.ok) {
              const copy = response.clone();
              caches.open(CACHE_NAME).then((cache) => cache.put(request, copy));
            }
            return response;
          })
          .catch(() => cached);
        return cached || fetched;
      })
    );
    return;
  }

  // Network-first for HTML navigations with a simple offline fallback
  if (request.mode === 'navigate') {
    event.respondWith(
      fetch(request).catch(() =>
        new Response(
          '<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Offline · MyKeep</title><style>body{margin:0;min-height:100vh;display:grid;place-items:center;background:#09090B;color:#F5F5F7;font-family:-apple-system,BlinkMacSystemFont,sans-serif;text-align:center;padding:24px}h1{font-size:1.1rem;margin:0 0 8px}p{font-size:.875rem;color:#A1A1A6;margin:0 0 18px}button{background:#0A84FF;color:#fff;border:0;border-radius:8px;padding:10px 18px;font-size:.875rem;font-weight:500;cursor:pointer}</style></head><body><div><h1>You are offline</h1><p>Reconnect to your MyKeep server to view and update your subscriptions.</p><button onclick="location.reload()">Retry</button></div></body></html>',
          { status: 503, headers: { 'Content-Type': 'text/html; charset=utf-8' } }
        )
      )
    );
  }
});
