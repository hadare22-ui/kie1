// F4U (אפליקציה פרטית מאחורי Cloudflare Access): קודם רשת (תמיד נתונים עדכניים); בלי רשת — העותק האחרון שנשמר, כדי שהאפליקציה תיפתח גם בטיסה.
const CACHE = 'f4u-v2';
self.addEventListener('install', (e) => { self.skipWaiting(); });
self.addEventListener('activate', (e) => {
  e.waitUntil(caches.keys().then((ks) => Promise.all(ks.filter((k) => k !== CACHE).map((k) => caches.delete(k)))).then(() => self.clients.claim()));
});
self.addEventListener('fetch', (e) => {
  const u = new URL(e.request.url);
  if (e.request.method !== 'GET' || u.origin !== self.location.origin) return; // מחירים חיים ואתרים חיצוניים — ישירות
  e.respondWith(
    fetch(e.request).then((r) => {
      // שומרים רק תשובה אמיתית מהאתר — לא דף כניסה/הפניה של Access
      if (r.ok && !r.redirected && r.type === 'basic') { const c = r.clone(); caches.open(CACHE).then((cache) => cache.put(e.request, c)); }
      return r;
    }).catch(() => caches.match(e.request, { ignoreSearch: true }))
  );
});
