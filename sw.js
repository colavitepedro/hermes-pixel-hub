/* Service worker do painel: guarda a casca e a última resposta boa do estado. */
const SHELL = 'painel-shell-v1';
const SHELL_URLS = ['/office', '/icons/icon-192.png', '/icons/icon-512.png', '/manifest.webmanifest'];

self.addEventListener('install', event => {
  event.waitUntil(caches.open(SHELL).then(cache => cache.addAll(SHELL_URLS)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', event => {
  event.waitUntil(caches.keys()
    .then(keys => Promise.all(keys.filter(k => k !== SHELL && k.startsWith('painel-')).map(k => caches.delete(k))))
    .then(() => self.clients.claim()));
});

self.addEventListener('fetch', event => {
  const url = new URL(event.request.url);
  if (event.request.method !== 'GET' || url.origin !== location.origin) return;

  // A página: rede primeiro, casca em cache quando offline.
  if (url.pathname === '/office' || url.pathname === '/') {
    event.respondWith(
      fetch(event.request)
        .then(res => { const copy = res.clone(); caches.open(SHELL).then(c => c.put('/office', copy)); return res; })
        .catch(() => caches.match('/office').then(hit => hit || new Response(
          '<!doctype html><meta charset="utf-8"><title>Sem conexão</title>' +
          '<body style="font:16px system-ui;padding:32px;background:#f4ecd8;color:#22382a">' +
          '<h1>Sem conexão</h1><p>O painel precisa do servidor local. Abra o túnel SSH e recarregue.</p></body>',
          {headers: {'Content-Type': 'text/html; charset=utf-8'}})))
    );
    return;
  }

  // Estado: rede primeiro, última resposta boa como reserva.
  if (url.pathname.startsWith('/office/')) {
    event.respondWith(
      fetch(event.request)
        .then(res => { const copy = res.clone(); caches.open(SHELL).then(c => c.put(event.request, copy)); return res; })
        .catch(() => caches.match(event.request))
    );
    return;
  }

  event.respondWith(caches.match(event.request).then(hit => hit || fetch(event.request)));
});
