const CACHE_NAME = "ukid-ai-shell-v2";
const APP_SHELL = [
    "/",
    "/static/offline.html",
    "/static/site.webmanifest",
    "/static/icons/ukid-ai.svg",
    "/static/js/app.js",
    "/static/js/live-audio-processor.js"
];

self.addEventListener("install", event => {
    event.waitUntil(
        caches.open(CACHE_NAME)
            .then(cache => cache.addAll(APP_SHELL))
            .then(() => self.skipWaiting())
    );
});

self.addEventListener("activate", event => {
    event.waitUntil(
        caches.keys()
            .then(keys => Promise.all(
                keys
                    .filter(key => key.startsWith("ukid-ai-shell-") && key !== CACHE_NAME)
                    .map(key => caches.delete(key))
            ))
            .then(() => self.clients.claim())
    );
});

self.addEventListener("fetch", event => {
    const request = event.request;
    const url = new URL(request.url);
    if (
        request.method !== "GET" ||
        url.origin !== self.location.origin ||
        url.pathname.startsWith("/api/") ||
        ["/chat", "/reset", "/health", "/ready"].includes(url.pathname)
    ) return;

    if (request.mode === "navigate") {
        event.respondWith(
            fetch(request)
                .then(response => {
                    if (response.ok && url.pathname === "/") {
                        const copy = response.clone();
                        caches.open(CACHE_NAME).then(cache => cache.put("/", copy));
                    }
                    return response;
                })
                .catch(async () =>
                    (await caches.match(request)) ||
                    (await caches.match("/")) ||
                    (await caches.match("/static/offline.html"))
                )
        );
        return;
    }

    if (url.pathname.startsWith("/static/") || url.pathname === "/service-worker.js") {
        event.respondWith(
            fetch(request)
                .then(response => {
                    if (response.ok) {
                        const copy = response.clone();
                        caches.open(CACHE_NAME).then(cache => cache.put(request, copy));
                    }
                    return response;
                })
                .catch(() => caches.match(request))
        );
    }
});
