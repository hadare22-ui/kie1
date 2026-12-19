// אפליקציית תיק מניות 1: קודם רשת (תמיד נתונים עדכניים); בלי רשת — העותק האחרון שנשמר, כדי שהאפליקציה תיפתח גם בטיסה.
const CACHE = 'kie1-v3'; // גרסה חדשה מוחקת את העותק השמור הישן (לוגו חדש, 02.12.2026)
self.addEventListener('install', (e) => { self.skipWaiting(); });
self.addEventListener('activate', (e) => {
  e.waitUntil(caches.keys().then((ks) => Promise.all(ks.filter((k) => k !== CACHE).map((k) => caches.delete(k)))).then(() => self.clients.claim()));
});
self.addEventListener('fetch', (e) => {
  const u = new URL(e.request.url);
  if (e.request.method !== 'GET' || u.origin !== self.location.origin) return; // מחירים חיים ואתרים חיצוניים — ישירות
  if (u.pathname.startsWith('/api/')) return; // מחירים וגרפים חיים: בלי עותק שמור (16.12: גרף של מניה אחרת / מחיר ישן כחי)
  e.respondWith(
    fetch(e.request).then((r) => {
      if (r.ok) { const c = r.clone(); caches.open(CACHE).then((cache) => cache.put(e.request, c)); }
      return r;
    }).catch(() => caches.match(e.request, { ignoreSearch: true }))
  );
});
