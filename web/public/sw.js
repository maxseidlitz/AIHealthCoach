/* Baseline service worker: app shell only. API traffic is NEVER cached or intercepted.
 * Sources:
 *  - Service worker lifecycle/fetch: https://developer.mozilla.org/docs/Web/API/Service_Worker_API
 *  - Push event / showNotification: https://developer.mozilla.org/docs/Web/API/PushEvent
 *  - notificationclick + clients.openWindow: https://developer.mozilla.org/docs/Web/API/ServiceWorkerGlobalScope/notificationclick_event
 *  - Web Push on iOS (installed PWAs only, userVisibleOnly): https://webkit.org/blog/13878/web-push-for-web-apps-on-ios-and-ipados/
 * Bump CACHE when the shell list changes.
 */
const CACHE = "baseline-shell-v1";
const SHELL = ["/", "/manifest.webmanifest", "/icons/icon-192.png", "/icons/apple-touch-icon.png"];
// Server-side prefixes the worker must not touch (API, MCP, ingest, health).
const BYPASS = ["/api/", "/api", "/mcp", "/ingest", "/health"];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches
      .open(CACHE)
      .then((c) => c.addAll(SHELL))
      .then(() => self.skipWaiting()),
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim()),
  );
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  if (BYPASS.some((p) => url.pathname === p || url.pathname.startsWith(p.endsWith("/") ? p : p + "/"))) return;

  // Navigation: network first, cached shell when offline.
  if (req.mode === "navigate") {
    event.respondWith(
      fetch(req)
        .then((res) => {
          if (res.ok) {
            const copy = res.clone();
            caches.open(CACHE).then((c) => c.put("/", copy));
          }
          return res;
        })
        .catch(() => caches.match("/").then((r) => r || Response.error())),
    );
    return;
  }

  // Hashed build assets and icons: cache first.
  if (url.pathname.startsWith("/assets/") || url.pathname.startsWith("/icons/") || url.pathname === "/manifest.webmanifest") {
    event.respondWith(
      caches.match(req).then(
        (hit) =>
          hit ||
          fetch(req).then((res) => {
            if (res.ok) {
              const copy = res.clone();
              caches.open(CACHE).then((c) => c.put(req, copy));
            }
            return res;
          }),
      ),
    );
  }
});

self.addEventListener("push", (event) => {
  let title = "Baseline";
  let body = "";
  let target = "/";
  if (event.data) {
    try {
      const d = event.data.json();
      if (typeof d.title === "string") title = d.title;
      if (typeof d.body === "string") body = d.body;
      if (typeof d.url === "string" && d.url.startsWith("/") && !d.url.startsWith("//")) target = d.url;
    } catch (_) {
      body = event.data.text();
    }
  }
  event.waitUntil(
    self.registration.showNotification(title, {
      body,
      icon: "/icons/icon-192.png",
      badge: "/icons/icon-192.png",
      data: { url: target },
    }),
  );
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const target = (event.notification.data && event.notification.data.url) || "/";
  event.waitUntil(
    self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((list) => {
      for (const c of list) {
        if ("focus" in c) return c.focus();
      }
      return self.clients.openWindow(target);
    }),
  );
});
