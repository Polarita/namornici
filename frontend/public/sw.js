const SHELL_CACHE = 'logbook-shell-v4';
const TILES_CACHE = 'logbook-tiles-v1';
const MAX_TILES = 250;
const SHELL_URLS = [
  '/',
  '/logbook',
  '/logbook/new',
  '/map',
  '/routes',
  '/weather',
  '/gallery',
  '/manifest.json',
  '/icon.svg',
];

async function trimTileCache() {
  try {
    const cache = await caches.open(TILES_CACHE);
    const keys = await cache.keys();
    if (keys.length > MAX_TILES) {
      const overflow = keys.length - MAX_TILES;
      for (let i = 0; i < overflow; i++) {
        await cache.delete(keys[i]);
      }
    }
  } catch {
    // Ignore quota/cache errors
  }
}

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(SHELL_CACHE).then(async (cache) => {
      for (const url of SHELL_URLS) {
        try {
          await cache.add(url);
        } catch {
          // Best effort precache
        }
      }
    }).then(() => self.skipWaiting()),
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((names) =>
      Promise.all(
        names
          .filter((name) => name !== SHELL_CACHE && name !== TILES_CACHE)
          .map((name) => caches.delete(name)),
      ),
    ).then(() => self.clients.claim()),
  );
});

function saveSharedFilesToInbox(files) {
  return new Promise((resolve) => {
    try {
      const req = indexedDB.open('namornici-logbook-media-queue', 1);
      req.onupgradeneeded = () => {
        const db = req.result;
        if (!db.objectStoreNames.contains('media_queue')) {
          db.createObjectStore('media_queue', { keyPath: 'id' });
        }
        if (!db.objectStoreNames.contains('share_inbox')) {
          db.createObjectStore('share_inbox', { keyPath: 'id' });
        }
      };
      req.onsuccess = () => {
        try {
          const db = req.result;
          const tx = db.transaction('share_inbox', 'readwrite');
          const store = tx.objectStore('share_inbox');
          for (const f of files) {
            if (!f || typeof f.arrayBuffer !== 'function') continue;
            store.put({
              id: `${Date.now()}-${Math.random().toString(36).slice(2)}`,
              name: f.name || 'shared-media.jpg',
              type: f.type || 'image/jpeg',
              blob: f,
            });
          }
          tx.oncomplete = () => {
            db.close();
            resolve();
          };
          tx.onerror = () => resolve();
        } catch {
          resolve();
        }
      };
      req.onerror = () => resolve();
    } catch {
      resolve();
    }
  });
}

self.addEventListener('fetch', (event) => {
  const req = event.request;
  const url = new URL(req.url);

  // Web Share Target (Android / Windows Gallery -> Share -> Logbook)
  if (req.method === 'POST' && url.origin === self.location.origin && url.pathname === '/share-target') {
    event.respondWith(
      (async () => {
        try {
          const formData = await req.formData();
          const files = formData.getAll('media');
          await saveSharedFilesToInbox(files);
        } catch {
          // Ignore malformed share payload
        }
        return Response.redirect('/gallery?shared=1', 303);
      })(),
    );
    return;
  }

  if (req.method !== 'GET') return;

  // Never cache API calls, SSE streams, or authenticated backend endpoints
  if (url.pathname.startsWith('/api/') || url.pathname.includes('/api/v1/')) {
    return;
  }

  // Map tiles (OSM & OpenSeaMap): Stale-While-Revalidate
  if (
    url.hostname.endsWith('tile.openstreetmap.org') ||
    url.hostname === 'tiles.openseamap.org' ||
    url.hostname === 'tiles.emodnet-bathymetry.eu'
  ) {
    event.respondWith(
      caches.open(TILES_CACHE).then(async (cache) => {
        const cached = await cache.match(req);
        const networkPromise = fetch(req)
          .then((res) => {
            if (res && res.ok) {
              cache.put(req, res.clone()).then(() => trimTileCache());
            }
            return res;
          })
          .catch(() => cached);
        return cached || networkPromise;
      }),
    );
    return;
  }

  // Only handle same-origin app assets and navigations below
  if (url.origin !== self.location.origin) return;

  // Next static bundles, versioned MapLibre workers & PWA assets: Cache-First
  if (
    url.pathname.startsWith('/_next/static/') ||
    url.pathname.startsWith('/vendor/maplibre/') ||
    url.pathname === '/icon.svg' ||
    url.pathname === '/manifest.json'
  ) {
    event.respondWith(
      caches.match(req).then((cached) => {
        if (cached) return cached;
        return fetch(req).then((res) => {
          if (res && res.ok) {
            const copy = res.clone();
            caches.open(SHELL_CACHE).then((cache) => cache.put(req, copy));
          }
          return res;
        });
      }),
    );
    return;
  }

  // HTML navigations: Network-First with cold-offline fallback to cached route or '/'
  if (req.mode === 'navigate') {
    event.respondWith(
      fetch(req)
        .then((res) => {
          if (res && res.ok) {
            const copy = res.clone();
            caches.open(SHELL_CACHE).then((cache) => cache.put(req, copy));
          }
          return res;
        })
        .catch(async () => {
          const cached = await caches.match(req);
          if (cached) return cached;
          return (await caches.match('/')) || new Response('Offline', { status: 503 });
        }),
    );
  }
});
