/** Main SPA controller, shared reactive store, WebSocket sync, and live audio meter routing. */

import { apiFetch, BaiMaoSocket } from "/static/js/api.js?v=20261229a";
import { MicStreamer } from "/static/js/audio_capture.js?v=20261229a";
import { mountHomeView, updateHomeViewInPlace, flashWakeAnimation, setOrbAudioLevel } from "/static/js/views/home.js?v=20261229a";
import { renderLibraryView } from "/static/js/views/library.js?v=20261229a";
import { renderAnimalsView } from "/static/js/views/animals.js?v=20261229a";
import { renderMomentsView } from "/static/js/views/moments.js?v=20261229a";
import { renderSettingsView } from "/static/js/views/settings.js?v=20261229a";

export const store = {
  tab: "home",
  wsOnline: false,
  interactionState: "IDLE",
  playback: {
    status: "idle",
    mode: "audio",
    current_track: null,
    queue_length: 0,
    queue_index: -1,
    repeat_mode: "off",
    position_sec: 0,
    duration_sec: 0,
    volume: 0.5,
    max_volume_cap: 0.7,
    output_device: "连接中...",
  },
  settings: {},
  health: null,
  tracks: [],
  weekly: [],
  animals: [],
  animalGame: { active: false, phase: "idle", total: 0, current_index: -1, status_text: "", animals: [] },
  moments: [],
  stats: null,
  lastTranscript: "",
  lastReply: "",
  libraryFilter: "all",
  librarySearch: "",
  bilibiliCandidates: [],
  momentsStarredOnly: false,
  dockActive: false,
  handsFreeWake: false,
  pttHolding: false,
  showTextInput: false,
};

let toastTimer = null;
let heardFadeTimer = null;

export function showTopHeardTranscript(text, holdMs = 5500) {
  const wrap = document.getElementById("brand-text-wrap");
  const textEl = document.getElementById("top-heard-text");
  if (!wrap || !textEl) return;
  const clean = String(text || "").trim();
  clearTimeout(heardFadeTimer);
  if (!clean) {
    wrap.classList.remove("showing-heard");
    return;
  }
  textEl.textContent = `“${clean}”`;
  wrap.classList.add("showing-heard");
  heardFadeTimer = setTimeout(() => {
    // If still thinking/speaking, hold a bit longer, then fade back to title when idle
    if (store.interactionState === "THINKING" || store.interactionState === "SPEAKING") {
      heardFadeTimer = setTimeout(() => wrap.classList.remove("showing-heard"), 3500);
    } else {
      wrap.classList.remove("showing-heard");
    }
  }, holdMs);
}

export function showToast(msg, durationMs = 2600) {
  const el = document.getElementById("toast");
  if (!el) return;
  el.textContent = msg;
  el.classList.remove("hidden");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.add("hidden"), durationMs);
}

const STATE_MAP = {
  IDLE: { label: "待命", cls: "" },
  LISTENING: { label: "聆听中", cls: "listening" },
  THINKING: { label: "思考中", cls: "speaking" },
  SPEAKING: { label: "播报中", cls: "speaking" },
  PLAYING_MEDIA: { label: "播放中", cls: "playing" },
  RECORDING_CLIP: { label: "录制宝宝中", cls: "recording" },
};

function updateHeader() {
  const titleEl = document.getElementById("brand-title");
  const devEl = document.getElementById("output-device-label");
  const dotEl = document.getElementById("ws-dot");
  const pillEl = document.getElementById("state-pill");

  const role = store.settings.role_name || "白猫";
  if (titleEl) titleEl.textContent = `${role}语音助手`;
  if (devEl) devEl.textContent = `输出：${store.playback.output_device || "默认音箱"}`;
  if (dotEl) {
    dotEl.className = `ws-dot ${store.wsOnline ? "online" : "offline"}`;
  }
  const effectiveState =
    store.interactionState === "IDLE" && store.playback.status === "playing"
      ? "PLAYING_MEDIA"
      : store.interactionState;
  const meta = STATE_MAP[effectiveState] || STATE_MAP.IDLE;
  if (pillEl) {
    pillEl.textContent = meta.label;
    pillEl.className = `state-pill ${meta.cls}`;
  }

  if (store.dockActive) {
    const dockStatus = document.getElementById("dock-status");
    const dockTranscript = document.getElementById("dock-transcript");
    if (dockStatus) dockStatus.textContent = `${role} · ${meta.label}`;
    if (dockTranscript) {
      dockTranscript.textContent = store.lastReply || store.lastTranscript || "";
    }
  }
}

function syncHomeSafely() {
  // Never destroy DOM while on Home tab so pointerup on the circular PTT button is never lost
  if (store.tab === "home") {
    updateHomeViewInPlace(store);
  }
}

export const socket = new BaiMaoSocket(
  (event, data) => {
    if (event === "init") {
      store.interactionState = data.interaction_state || "IDLE";
      if (data.playback) store.playback = { ...store.playback, ...data.playback };
      if (data.settings) store.settings = { ...store.settings, ...data.settings };
      if (data.animal_game) store.animalGame = data.animal_game;
      updateHeader();
      syncHomeSafely();
    } else if (event === "animal_game_state") {
      store.animalGame = data;
      if (store.tab === "animals") renderActiveTab();
    } else if (event === "playback_state") {
      store.playback = { ...store.playback, ...data };
      updateHeader();
      syncHomeSafely();
    } else if (event === "state_changed") {
      store.interactionState = data.state || "IDLE";
      if (store.interactionState === "IDLE" && store.lastTranscript) {
        // Gently fade top-bar transcript back to brand title ~3.2s after interaction finishes
        clearTimeout(heardFadeTimer);
        heardFadeTimer = setTimeout(() => {
          document.getElementById("brand-text-wrap")?.classList.remove("showing-heard");
        }, 3200);
      }
      updateHeader();
      syncHomeSafely();
      if (store.tab === "moments") renderActiveTab();
    } else if (event === "wake_detected") {
      showToast(`✨ 已唤醒「${data.keyword || store.settings.wake_word || "白猫白猫"}」，请说话...`, 2400);
      showTopHeardTranscript(`${data.keyword || store.settings.wake_word || "白猫白猫"}（已唤醒，请说...）`, 8000);
      flashWakeAnimation();
      updateHeader();
      syncHomeSafely();
    } else if (event === "asr_transcript") {
      store.lastTranscript = data.text || "";
      showTopHeardTranscript(store.lastTranscript, 6500);
      updateHeader();
      syncHomeSafely();
    } else if (event === "baimao_reply") {
      store.lastReply = data.text || "";
      updateHeader();
      syncHomeSafely();
    } else if (event === "moment_captured") {
      showToast(`已留存宝宝原声：${data.track_title || data.transcript || "成长片段"}`);
      refreshMoments();
    } else if (event === "listen_recorded") {
      showToast(`磨耳朵 +1：《${data.title}》`);
      refreshLibrary();
      refreshMoments();
    }
  },
  (online) => {
    store.wsOnline = online;
    // Critical Safari fix: if WebSocket reconnects while Hands-Free Wake is active, re-enable stream mode!
    if (online && store.handsFreeWake && micStreamer.isActive && micStreamer.mode === "stream") {
      socket.sendJson({ type: "stream_mode_start" });
    }
    updateHeader();
  }
);

export const micStreamer = new MicStreamer(socket, (level) => {
  setOrbAudioLevel(level);
  if (store.dockActive) {
    const pulse = document.getElementById("dock-pulse");
    if (pulse) {
      pulse.style.transform = `scale(${(0.95 + level * 0.9).toFixed(2)})`;
      pulse.style.opacity = String(Math.min(1, 0.3 + level * 0.7).toFixed(2));
    }
  }
});

export async function refreshLibrary() {
  try {
    const [allRes, weeklyRes] = await Promise.all([
      apiFetch("/api/tracks"),
      apiFetch("/api/playlists/weekly"),
    ]);
    store.tracks = allRes.tracks || [];
    store.weekly = weeklyRes.tracks || [];
    if (store.tab === "library") renderActiveTab();
    else syncHomeSafely();
  } catch (err) {
    console.warn("refreshLibrary failed:", err);
  }
}

export async function refreshAnimals() {
  try {
    const res = await apiFetch("/api/sfx/animals");
    store.animals = res.animals || [];
    if (res.game) store.animalGame = res.game;
    if (store.tab === "animals") renderActiveTab();
  } catch (err) {
    console.warn("refreshAnimals failed:", err);
  }
}

export async function refreshMoments() {
  try {
    const [mRes, sRes] = await Promise.all([
      apiFetch(`/api/moments?starred_only=${store.momentsStarredOnly ? "true" : "false"}`),
      apiFetch("/api/stats/summary?days=7"),
    ]);
    store.moments = mRes.moments || [];
    store.stats = sRes;
    if (store.tab === "moments") renderActiveTab();
  } catch (err) {
    console.warn("refreshMoments failed:", err);
  }
}

export async function refreshSettings() {
  try {
    const [hRes, sRes] = await Promise.all([
      apiFetch("/api/health"),
      apiFetch("/api/settings"),
    ]);
    store.health = hRes;
    store.settings = sRes.settings || {};
    updateHeader();
    if (store.tab === "settings") renderActiveTab();
    else syncHomeSafely();
  } catch (err) {
    console.warn("refreshSettings failed:", err);
  }
}

export async function toggleHandsFreeWake() {
  if (store.handsFreeWake) {
    store.handsFreeWake = false;
    await micStreamer.stop();
    showToast("已关闭免提唤醒监听");
    syncHomeSafely();
    return;
  }
  try {
    const started = await micStreamer.start("stream");
    if (started) {
      store.handsFreeWake = true;
      const ww = store.settings.wake_word || "白猫白猫";
      showToast(`免提唤醒已开启！喊“${ww}”即可唤醒`, 3000);
      syncHomeSafely();
    }
  } catch (err) {
    store.handsFreeWake = false;
    showToast(err.message || "无法开启免提唤醒", 4000);
    syncHomeSafely();
  }
}

export async function enterDockMode() {
  try {
    if (!store.handsFreeWake) {
      const started = await micStreamer.start("stream");
      if (!started) return;
      store.handsFreeWake = true;
    }
    store.dockActive = true;
    const overlay = document.getElementById("dock-overlay");
    const hint = document.getElementById("dock-hint");
    if (hint) {
      const ww = store.settings.wake_word || "白猫白猫";
      hint.textContent = `喊“${ww}”唤醒 · 双击屏幕退出纯黑底座模式`;
    }
    overlay?.classList.remove("hidden");
    updateHeader();
  } catch (err) {
    showToast(err.message || "无法启动常驻收音", 4000);
  }
}

export async function exitDockMode() {
  store.dockActive = false;
  store.handsFreeWake = false;
  await micStreamer.stop();
  document.getElementById("dock-overlay")?.classList.add("hidden");
  showToast("已退出纯黑底座收音模式");
  syncHomeSafely();
}

export function renderActiveTab() {
  const container = document.getElementById("view-container");
  if (!container) return;
  const ctx = {
    store,
    socket,
    micStreamer,
    showToast,
    refreshLibrary,
    refreshAnimals,
    refreshMoments,
    refreshSettings,
    renderActiveTab,
    enterDockMode,
    toggleHandsFreeWake,
  };
  if (store.tab === "home") mountHomeView(container, ctx);
  else if (store.tab === "library") renderLibraryView(container, ctx);
  else if (store.tab === "animals") renderAnimalsView(container, ctx);
  else if (store.tab === "moments") renderMomentsView(container, ctx);
  else if (store.tab === "settings") renderSettingsView(container, ctx);
}

function bindNavigation() {
  document.querySelectorAll(".nav-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const tab = btn.dataset.tab;
      if (!tab) return;
      store.tab = tab;
      document.querySelectorAll(".nav-btn").forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
      renderActiveTab();
      if (tab === "library") refreshLibrary();
      else if (tab === "animals") refreshAnimals();
      else if (tab === "moments") refreshMoments();
      else if (tab === "settings") refreshSettings();
    });
  });

  // Hard-reload button in top bar for iOS Home Screen standalone PWA mode (no Safari address bar)
  document.getElementById("btn-app-reload")?.addEventListener("click", () => {
    showToast("正在强制刷新页面与最新配置...", 1200);
    setTimeout(() => {
      window.location.replace(`/?r=${Date.now()}`);
    }, 150);
  });

  // Double-tap to exit pitch-black OLED dock mode
  let lastTap = 0;
  document.getElementById("dock-overlay")?.addEventListener("click", () => {
    const now = Date.now();
    if (now - lastTap < 400) {
      exitDockMode();
    }
    lastTap = now;
  });
}

async function boot() {
  bindNavigation();
  socket.connect();
  renderActiveTab();
  await Promise.all([refreshSettings(), refreshLibrary(), refreshAnimals(), refreshMoments()]);
}

boot();
