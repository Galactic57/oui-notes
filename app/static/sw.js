// Minimal service worker: caches the static app shell and hands Web Share Target data to the page.
// It never caches API responses and has no offline sync queue, so there is no state to conflict.
const VERSION = 'v1';
const SHELL_CACHE = `oui-notes-shell-${VERSION}`;
const SHARE_CACHE = 'oui-notes-share';
const SHELL = [
  '/',
  '/manifest.json',
  '/static/css/app.css',
  '/static/js/vendor/purify.min.js',
  '/static/js/app.js',
  '/static/js/api.js',
  '/static/js/admin.js',
  '/static/js/composer.js',
  '/static/js/dom.js',
  '/static/js/icons.js',
  '/static/js/importer.js',
  '/static/js/login.js',
  '/static/js/markdown.js',
  '/static/js/rules.js',
  '/static/js/search.js',
  '/static/js/settings.js',
  '/static/js/share.js',
  '/static/js/sidebar.js',
  '/static/js/store.js',
  '/static/js/timeline.js',
  '/static/icons/icon.svg',
  '/static/icons/icon-192.png',
  '/static/icons/icon-512.png',
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(SHELL_CACHE).then((cache) => cache.addAll(SHELL)).then(() => self.skipWaiting()),
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys
        .filter((key) => key.startsWith('oui-notes-shell-') && key !== SHELL_CACHE)
        .map((key) => caches.delete(key))))
      .then(() => self.clients.claim()),
  );
});

async function handleShare(request) {
  const cache = await caches.open(SHARE_CACHE);
  for (const key of await cache.keys()) await cache.delete(key);
  const form = await request.formData();
  const files = form.getAll('media').filter((item) => typeof item !== 'string' && item.size > 0);
  const text = (name) => (typeof form.get(name) === 'string' ? form.get(name) : '');
  for (let index = 0; index < files.length; index += 1) {
    await cache.put(`/share-data/file-${index}`, new Response(files[index], {
      headers: {
        'Content-Type': files[index].type || 'application/octet-stream',
        'X-Filename': encodeURIComponent(files[index].name || `shared-${index}`),
      },
    }));
  }
  await cache.put('/share-data/meta', new Response(JSON.stringify({
    title: text('title'), text: text('text'), url: text('url'), fileCount: files.length,
  }), { headers: { 'Content-Type': 'application/json' } }));
  return Response.redirect('/?share=cache', 303);
}

self.addEventListener('fetch', (event) => {
  const { request } = event;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  if (request.method === 'POST' && url.pathname === '/share') {
    event.respondWith(handleShare(request));
    return;
  }
  if (request.method !== 'GET') return;
  if (url.pathname.startsWith('/api/') || url.pathname === '/healthz') return;
  const isShell = url.pathname === '/' || url.pathname === '/share'
    || url.pathname === '/manifest.json' || url.pathname.startsWith('/static/');
  if (!isShell) return;

  // Network first so updates show up immediately; the cache only matters when offline.
  event.respondWith(
    fetch(request)
      .then((response) => {
        if (response.ok && response.type === 'basic' && url.pathname !== '/share') {
          const copy = response.clone();
          caches.open(SHELL_CACHE).then((cache) => cache.put(request, copy));
        }
        return response;
      })
      .catch(async () => {
        const cache = await caches.open(SHELL_CACHE);
        const hit = await cache.match(request, { ignoreSearch: true });
        if (hit) return hit;
        if (request.mode === 'navigate') return cache.match('/');
        return Response.error();
      }),
  );
});
