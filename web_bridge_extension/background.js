// MV3 Service Worker: safely proxies requests from https://chat.deepseek.com
// to local 127.0.0.1:8766 (Web Tool Bridge) and 127.0.0.1:8765 (Agent_Room).

const ALLOWED_PREFIXES = [
  'http://127.0.0.1:8766/',
  'http://127.0.0.1:8765/',
];

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (!msg || msg.type !== 'BRIDGE_FETCH') return false;
  const url = String(msg.url || '');
  if (!ALLOWED_PREFIXES.some((p) => url.startsWith(p))) {
    sendResponse({ ok: false, status: 403, error: 'Blocked non-local URL: ' + url });
    return false;
  }

  const opts = {
    method: msg.method || 'GET',
    headers: msg.headers || {},
  };
  if (msg.body !== undefined && msg.body !== null) {
    opts.body = typeof msg.body === 'string' ? msg.body : JSON.stringify(msg.body);
  }

  fetch(url, opts)
    .then(async (res) => {
      const text = await res.text();
      let data = null;
      try { data = JSON.parse(text); } catch {}
      sendResponse({ ok: res.ok, status: res.status, data, text });
    })
    .catch((err) => {
      sendResponse({ ok: false, status: 0, error: String(err && err.message ? err.message : err) });
    });

  return true; // keep channel open for async sendResponse
});
