/* 베트남 방송 회화 노래 트레이닝 — 오프라인/홈 화면 실행용 서비스 워커
   - 페이지: 네트워크 우선, 실패하면 캐시(마지막으로 연 화면)
   - 오디오: 캐시 우선(내장 원어민 MP3 78개를 한 번 들으면 저장)
   - 구글 음성·유튜브는 손대지 않고 그대로 네트워크로 보낸다. */
const CACHE = "vn-studio-v9";  // 2026-12-29: 📤 요약 카드 '이미지 공유 (카카오톡·다른 앱)' 수정(<a download> 공유 시트·APK VnAndroid.shareImage 브리지, v1.1.3) → 옛 캐시 비우기
const CORE = [
  "./",
  "./index.html",
  "./manifest.webmanifest",
  "./icons/icon-192.png",
  "./icons/icon-512.png",
  "./icons/apple-touch-icon.png"
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE)
      .then((cache) => cache.addAll(CORE).catch(() => undefined))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  let url;
  try { url = new URL(req.url); } catch (e) { return; }
  if (url.origin !== self.location.origin) return;   // 구글 음성·유튜브는 그대로 통과

  if (/\/audio\/[^/]+\.mp3$/i.test(url.pathname)) {
    event.respondWith(
      caches.match(req).then((hit) => hit || fetch(req).then((res) => {
        if (res && res.ok) {
          const copy = res.clone();
          caches.open(CACHE).then((c) => c.put(req, copy)).catch(() => undefined);
        }
        return res;
      }).catch(() => hit))
    );
    return;
  }

  event.respondWith(
    fetch(req).then((res) => {
      if (res && res.ok) {
        const copy = res.clone();
        caches.open(CACHE).then((c) => c.put(req, copy)).catch(() => undefined);
      }
      return res;
    }).catch(() => caches.match(req).then((hit) => hit || caches.match("./index.html")))
  );
});
