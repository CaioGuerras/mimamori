// Service worker mínimo: deixa o painel instalável e mostra um aviso quando a rede cai.
// Nada da API fica guardado (os dados mudam a cada segundo).
const CACHE = "painel-v2";
const OFFLINE = `<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<body style="margin:0;height:100vh;display:grid;place-items:center;background:#0F0D13;color:#ECE8F2;font:16px system-ui;text-align:center">
<div><img src="app/icone-192.png" width=96 alt=""><p>Sem conexão com o painel.</p><p style="color:#A39DB0">Tenta de novo em instantes.</p>
<button onclick="location.reload()" style="font:inherit;padding:10px 18px;border-radius:12px;border:0;background:#B8ADDE;color:#0F0D13">Tentar de novo</button></div>`;
self.addEventListener("install", e => { e.waitUntil(caches.open(CACHE).then(c => c.add("app/icone-192.png"))); self.skipWaiting(); });
self.addEventListener("activate", e => e.waitUntil(self.clients.claim()));
self.addEventListener("fetch", e => {
  const r = e.request;
  if (r.mode === "navigate") {
    e.respondWith(fetch(r).catch(() => new Response(OFFLINE, {headers: {"Content-Type": "text/html; charset=utf-8"}})));
  } else if (r.url.endsWith("/app/icone-192.png")) {
    e.respondWith(caches.match(r).then(x => x || fetch(r)));
  }
});

// Avisos (Web Push): o painel manda {titulo, corpo, url, tag}, cifrado para este aparelho.
self.addEventListener("push", e => {
  let d = {};
  try { d = e.data ? e.data.json() : {}; } catch (_) { d = {corpo: e.data ? e.data.text() : ""}; }
  // A página aberta se atualiza na hora (e o teste confere que o aviso foi decifrado).
  self.clients.matchAll({type: "window"}).then(cs => cs.forEach(c => c.postMessage({tipo: "aviso", tag: d.tag || ""})));
  e.waitUntil(self.registration.showNotification(d.titulo || "Painel das IAs", {
    body: d.corpo || "", icon: "app/icone-192.png", badge: "app/selo-96.png", tag: d.tag || "painel",
    renotify: true, data: {url: d.url || "./"}, lang: "pt-BR",
  }));
});
self.addEventListener("notificationclick", e => {
  e.notification.close();
  const alvo = new URL(e.notification.data && e.notification.data.url || "./", self.registration.scope).href;
  e.waitUntil(self.clients.matchAll({type: "window", includeUncontrolled: true}).then(cs => {
    const c = cs.find(x => x.url.startsWith(self.registration.scope));
    if (c) return c.focus().then(w => (w || c).navigate ? (w || c).navigate(alvo) : null).catch(() => self.clients.openWindow(alvo));
    return self.clients.openWindow(alvo);
  }));
});
// O navegador pode trocar a inscrição sozinho: avisa o painel para não perder os avisos.
self.addEventListener("pushsubscriptionchange", e => {
  e.waitUntil((async () => {
    const k = await (await fetch("api/push/chave")).json();
    const sub = await self.registration.pushManager.subscribe({userVisibleOnly: true, applicationServerKey: k.chave});
    await fetch("api/push", {method: "POST", headers: {"Content-Type": "application/json", "X-Painel": "1"},
      body: JSON.stringify({op: "inscrever", sub: sub.toJSON(), aparelho: "renovado"})});
  })());
});
