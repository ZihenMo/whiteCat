/** REST & WebSocket API client for BaiMao Companion. */

export async function apiFetch(path, options = {}) {
  const opts = { ...options };
  if (opts.body && !(opts.body instanceof FormData) && typeof opts.body === "object") {
    opts.headers = { "Content-Type": "application/json", ...(opts.headers || {}) };
    opts.body = JSON.stringify(opts.body);
  }
  const resp = await fetch(path, opts);
  const contentType = resp.headers.get("content-type") || "";
  const data = contentType.includes("application/json") ? await resp.json() : await resp.text();
  if (!resp.ok) {
    const detail = (data && data.detail) || (typeof data === "string" ? data : `HTTP ${resp.status}`);
    throw new Error(detail);
  }
  return data;
}

export class BaiMaoSocket {
  constructor(onEvent, onConnectionChange) {
    this.onEvent = onEvent;
    this.onConnectionChange = onConnectionChange;
    this.ws = null;
    this._reconnectTimer = null;
  }

  connect() {
    if (this._reconnectTimer) {
      clearTimeout(this._reconnectTimer);
      this._reconnectTimer = null;
    }
    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const url = `${proto}//${window.location.host}/ws/client`;
    const ws = new WebSocket(url);
    ws.binaryType = "arraybuffer";
    this.ws = ws;

    ws.onopen = () => {
      this.onConnectionChange(true);
    };

    ws.onmessage = (evt) => {
      if (typeof evt.data !== "string") return;
      try {
        const msg = JSON.parse(evt.data);
        this.onEvent(msg.event, msg.data || {});
      } catch (err) {
        console.warn("WS parse error:", err);
      }
    };

    ws.onclose = () => {
      this.onConnectionChange(false);
      this._reconnectTimer = setTimeout(() => this.connect(), 2000);
    };

    ws.onerror = () => {
      try { ws.close(); } catch (_) {}
    };
  }

  sendJson(payload) {
    if (this.ws && this.ws.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify(payload));
      return true;
    }
    return false;
  }

  sendBinary(buffer) {
    if (this.ws && this.ws.readyState === WebSocket.OPEN) {
      this.ws.send(buffer);
      return true;
    }
    return false;
  }
}

export function formatSeconds(sec) {
  const s = Math.max(0, Math.floor(Number(sec) || 0));
  const m = Math.floor(s / 60);
  const r = s % 60;
  return `${m}:${r.toString().padStart(2, "0")}`;
}

export function categoryLabel(cat) {
  if (cat === "poem") return "诗词";
  if (cat === "story") return "故事";
  if (cat === "music") return "歌曲";
  return "儿歌";
}

export function escapeHtml(str) {
  return String(str == null ? "" : str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}
