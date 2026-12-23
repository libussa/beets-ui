// Shows notifications while the page is closed. It caches nothing.
self.addEventListener('install', () => self.skipWaiting())
self.addEventListener('activate', (event) => event.waitUntil(self.clients.claim()))

async function show({ title, body, url, always }) {
  const windows = await self.clients.matchAll({ type: 'window', includeUncontrolled: true })
  const subscription = await self.registration.pushManager.getSubscription()
  // Apple ends a subscription when something arrives and is not shown.
  const must = always || subscription?.endpoint.includes('push.apple.com')
  if (!must && windows.some((window) => window.focused)) return
  await self.registration.showNotification(title, { body, icon: '/icon.png', data: url })
}
self.addEventListener('push', (event) => event.waitUntil(show(event.data.json())))

async function open(url) {
  const [window] = await self.clients.matchAll({ type: 'window' })
  if (!window) return self.clients.openWindow(url)
  await window.focus()
  await window.navigate(url)
}
self.addEventListener('notificationclick', (event) => {
  event.notification.close()
  event.waitUntil(open('/' + event.notification.data))
})
