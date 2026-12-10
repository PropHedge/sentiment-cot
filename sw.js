// Service worker della webapp: riceve le notifiche push mandate da GitHub
self.addEventListener('install', e => self.skipWaiting());
self.addEventListener('activate', e => e.waitUntil(self.clients.claim()));

self.addEventListener('push', event => {
  let d = {};
  try { d = event.data ? event.data.json() : {}; } catch (e) { d = { title: 'Sentiment & COT', body: event.data && event.data.text() }; }
  event.waitUntil(self.registration.showNotification(d.title || 'Sentiment & COT', {
    body: d.body || '',
    tag: d.tag || undefined,
    icon: 'assets/icon-192.png',
    badge: 'assets/icon-192.png',
    data: { url: 'web/dashboard.html' },
  }));
});

self.addEventListener('notificationclick', event => {
  event.notification.close();
  const url = new URL(event.notification.data && event.notification.data.url || 'web/dashboard.html', self.registration.scope).href;
  event.waitUntil(self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then(list => {
    for (const c of list) { if (c.url.startsWith(self.registration.scope) && 'focus' in c) return c.focus(); }
    return self.clients.openWindow(url);
  }));
});
