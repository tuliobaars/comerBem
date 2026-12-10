// sw.js: service worker for the installable web app (served by comerbem/app.py, which fills in the
// version and the list of app-shell files). Strategy:
//   app shell (html, js, css, fonts, icons)  -> cache, refreshed in the background
//   api/catalogo?v=<version>                 -> cache first (immutable per version): the catalog works offline
//   other api/*                              -> network only (household data lives in the page's storage)
//   page navigations                         -> network, falling back to the cached shell when offline
"use strict";
const VERSAO = "__VERSAO__";
const ARQUIVOS = /*__ARQUIVOS__*/ [];
const SHELL = `comerbem-shell-${VERSAO}`;
const CATALOGO = "comerbem-catalogo";
const BASE = new URL("./", self.location).pathname;

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(SHELL).then((c) => c.addAll(ARQUIVOS.map((a) => BASE + a))).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys()
    .then((nomes) => Promise.all(nomes.filter((n) => n.startsWith("comerbem-shell-") && n !== SHELL).map((n) => caches.delete(n))))
    .then(() => self.clients.claim()));
});

async function catalogo(req) {
  const cache = await caches.open(CATALOGO);
  const hit = await cache.match(req);
  if (hit) return hit;
  const resp = await fetch(req);
  if (resp.ok) {
    for (const k of await cache.keys()) await cache.delete(k);   // keep only the current version
    await cache.put(req, resp.clone());
  }
  return resp;
}

async function shell(req) {
  const cache = await caches.open(SHELL);
  const hit = await cache.match(req, { ignoreSearch: true });
  const rede = fetch(req).then((resp) => { if (resp.ok) cache.put(req, resp.clone()); return resp; }).catch(() => null);
  return hit || (await rede) || new Response("", { status: 504 });
}

self.addEventListener("fetch", (e) => {
  const req = e.request;
  const url = new URL(req.url);
  if (req.method !== "GET" || url.origin !== self.location.origin || !url.pathname.startsWith(BASE)) return;
  const rel = url.pathname.slice(BASE.length);
  if (rel === "api/catalogo") { e.respondWith(catalogo(req)); return; }
  if (rel.startsWith("api/")) return;
  if (req.mode === "navigate") {
    e.respondWith(fetch(req).catch(() => caches.open(SHELL).then((c) => c.match(BASE + "index.html"))));
    return;
  }
  e.respondWith(shell(req));
});
