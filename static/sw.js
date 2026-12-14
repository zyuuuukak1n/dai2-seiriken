/* Service Worker for dai2-seiriken unofficial monitor PWA */

self.addEventListener("install", (event) => {
  event.waitUntil(self.skipWaiting());
});

self.addEventListener("activate", (event) => {
  event.waitUntil(self.clients.claim());
});

async function updateBadge(remaining) {
  if (typeof self.navigator === "undefined") return;
  if (remaining === null || remaining === undefined) return;
  try {
    if (typeof remaining === "number" && remaining > 0 && "setAppBadge" in self.navigator) {
      await self.navigator.setAppBadge(remaining);
    } else if ("clearAppBadge" in self.navigator) {
      await self.navigator.clearAppBadge();
    }
  } catch (_) {
    // Badge API may be unavailable or restricted depending on platform
  }
}

self.addEventListener("push", (event) => {
  let payload = {
    title: "整理券 呼び出し更新",
    body: "呼び出し状況が更新されました。",
    tag: "dai2-seiriken-update",
    silent: false,
    renotify: true,
    remaining: null,
    url: "./",
  };

  if (event.data) {
    try {
      const parsed = event.data.json();
      payload = { ...payload, ...parsed };
    } catch (_) {
      payload.body = event.data.text() || payload.body;
    }
  }

  const iconUrl = new URL("icon-192-v2.png", self.registration.scope).href;
  const options = {
    body: payload.body,
    tag: payload.tag || "dai2-seiriken-update",
    silent: Boolean(payload.silent),
    renotify: Boolean(payload.renotify),
    icon: iconUrl,
    badge: iconUrl,
    data: {
      url: payload.url || "./",
      kind: payload.kind,
      number: payload.number,
    },
  };

  event.waitUntil(
    Promise.all([
      self.registration.showNotification(payload.title, options),
      updateBadge(payload.remaining),
    ])
  );
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const relUrl = (event.notification.data && event.notification.data.url) || "./";
  const targetUrl = new URL(relUrl, self.registration.scope).href;

  event.waitUntil(
    self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((clients) => {
      for (const client of clients) {
        if (client.url.startsWith(self.registration.scope) && "focus" in client) {
          if ("navigate" in client && client.url !== targetUrl) {
            return client.navigate(targetUrl).then(() => client.focus());
          }
          return client.focus();
        }
      }
      if (self.clients.openWindow) {
        return self.clients.openWindow(targetUrl);
      }
      return undefined;
    })
  );
});
