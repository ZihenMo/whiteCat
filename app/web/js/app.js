/** Main SPA controller, shared reactive store, WebSocket sync, and live audio meter routing. */

import { apiFetch, BaiMaoSocket, escapeHtml } from "/static/js/api.js?v=20261230c";
import { renderMarkdown } from "/static/js/markdown.js?v=20261229d";
import { MicStreamer } from "/static/js/audio_capture.js?v=20261229f";
import { mountHomeView, updateHomeViewInPlace, flashWakeAnimation, setOrbAudioLevel } from "/static/js/views/home.js?v=20261230e";
import { renderLibraryView } from "/static/js/views/library.js?v=20261230d";
import { renderAnimalsView } from "/static/js/views/animals.js?v=20261229d";
import { renderMomentsView } from "/static/js/views/moments.js?v=20261229d";
import { renderRemindersView } from "/static/js/views/reminders.js?v=20270102a";
import { renderSettingsView } from "/static/js/views/settings.js?v=20261230b";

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
  reminders: [],
  remindersToday: "",
  stats: null,
  lastTranscript: "",
  lastReply: "",
  libraryFilter: "all",
  weeklyFilter: "all",
  librarySearch: "",
  bilibiliCandidates: [],
  momentsStarredOnly: false,
  dockActive: false,
  handsFreeWake: true,
  pttHolding: false,
  conversationActive: false,
  pendingListening: 0,
  streamStarting: false,
  workingMemory: {
    suspended_media: null,
    pending_action: null,
    recent_turns: [],
    queued_turns: [],
    background_tasks: {},
    notifications: [],
  },
};

let toastTimer = null;
let speechDockHideTimer = null;
let speechDockMode = "idle";
let speechRevealFrame = null;
let speechRevealNodes = [];
let speechRevealFull = [];

function cancelSpeechReveal(restore = false) {
  if (speechRevealFrame !== null) {
    cancelAnimationFrame(speechRevealFrame);
    speechRevealFrame = null;
  }
  if (restore) {
    speechRevealNodes.forEach((node, index) => {
      if (node && speechRevealFull[index] !== undefined) node.nodeValue = speechRevealFull[index];
    });
  }
  speechRevealNodes = [];
  speechRevealFull = [];
}

function revealSpeechProgressively(bodyEl) {
  cancelSpeechReveal();
  const walker = document.createTreeWalker(bodyEl, NodeFilter.SHOW_TEXT);
  const nodes = [];
  const full = [];
  let totalChars = 0;
  while (walker.nextNode()) {
    const node = walker.currentNode;
    const value = node.nodeValue || "";
    if (!value) continue;
    nodes.push(node);
    full.push(value);
    totalChars += value.length;
  }
  if (!nodes.length || totalChars < 2) return;
  speechRevealNodes = nodes;
  speechRevealFull = full;
  nodes.forEach((node) => {
    node.nodeValue = "";
  });
  const startedAt = performance.now();
  const duration = Math.min(2400, Math.max(520, totalChars * 28));
  const tick = (now) => {
    const progress = Math.min(1, (now - startedAt) / duration);
    const eased = 1 - Math.pow(1 - progress, 2);
    let budget = Math.round(totalChars * eased);
    for (let i = 0; i < nodes.length; i += 1) {
      const value = full[i];
      const take = Math.min(value.length, Math.max(0, budget));
      nodes[i].nodeValue = value.slice(0, take);
      budget -= take;
    }
    if (progress < 1) {
      speechRevealFrame = requestAnimationFrame(tick);
    } else {
      speechRevealFrame = null;
      speechRevealNodes = [];
      speechRevealFull = [];
    }
  };
  speechRevealFrame = requestAnimationFrame(tick);
}

export function showToast(msg, durationMs = 2600) {
  const el = document.getElementById("toast");
  if (!el) return;
  el.textContent = msg;
  el.classList.remove("hidden");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.add("hidden"), durationMs);
}

export function hideSpeechDock() {
  clearTimeout(speechDockHideTimer);
  speechDockHideTimer = null;
  speechDockMode = "idle";
  cancelSpeechReveal(true);
  const dock = document.getElementById("speech-dock");
  if (!dock) return;
  dock.classList.remove("visible", "speaking", "reply", "heard");
}

function scheduleSpeechDockHide(ms) {
  clearTimeout(speechDockHideTimer);
  speechDockHideTimer = setTimeout(() => hideSpeechDock(), ms);
}

function setSpeechDock({
  mode,
  tag,
  text = "",
  html = "",
  status = "",
  speaking = false,
  holdMs = 0,
  progressive = false,
  heard = "",
}) {
  const dock = document.getElementById("speech-dock");
  if (!dock) return;
  clearTimeout(speechDockHideTimer);
  speechDockHideTimer = null;
  speechDockMode = mode;

  const tagEl = document.getElementById("speech-dock-tag");
  const statusEl = document.getElementById("speech-dock-status");
  const heardEl = document.getElementById("speech-dock-heard");
  const bodyEl = document.getElementById("speech-dock-body");
  if (tagEl) tagEl.textContent = tag;
  if (statusEl) statusEl.textContent = status;
  if (heardEl) {
    heardEl.textContent = heard ? `听到：“${heard}”` : "";
    heardEl.classList.toggle("hidden", !heard);
  }
  if (bodyEl) {
    cancelSpeechReveal();
    if (html) {
      bodyEl.innerHTML = html;
      if (progressive) revealSpeechProgressively(bodyEl);
    } else {
      bodyEl.textContent = text;
    }
  }
  dock.classList.add("visible");
  dock.classList.toggle("speaking", Boolean(speaking));
  dock.classList.toggle("reply", mode === "reply");
  dock.classList.toggle("heard", mode === "heard");
  if (holdMs > 0) scheduleSpeechDockHide(holdMs);
}

function setSpeechDockSpeaking(speaking) {
  const dock = document.getElementById("speech-dock");
  if (!dock) return;
  const statusEl = document.getElementById("speech-dock-status");
  dock.classList.toggle("speaking", Boolean(speaking));
  if (speechDockMode === "reply" && statusEl) {
    statusEl.textContent = speaking ? "正在说..." : "已说完";
  }
}

function showHeardDock(text, holdMs = 9000) {
  const clean = String(text || "").trim();
  if (!clean) return;
  const thinking = getEffectiveState() === "THINKING";
  setSpeechDock({
    mode: "heard",
    tag: "听到",
    text: `“${clean}”`,
    status: thinking ? "正在思考..." : "",
    holdMs: thinking ? 0 : holdMs,
  });
}

function showThinkingDock(role) {
  if (speechDockMode === "heard") {
    clearTimeout(speechDockHideTimer);
    speechDockHideTimer = null;
    const statusEl = document.getElementById("speech-dock-status");
    if (statusEl) statusEl.textContent = "正在思考...";
    return;
  }
  setSpeechDock({
    mode: "thinking",
    tag: role || "白猫",
    text: "正在思考...",
    status: "",
    speaking: false,
    holdMs: 0,
    heard: store.lastTranscript || "",
  });
}

function showReplyDock(text, role) {
  const clean = String(text || "").trim();
  if (!clean) return;
  const isSpeaking = store.interactionState === "SPEAKING";
  setSpeechDock({
    mode: "reply",
    tag: role,
    html: renderMarkdown(clean) || `<p>${escapeHtml(clean)}</p>`,
    status: isSpeaking ? "正在说..." : "已说完",
    speaking: isSpeaking,
    holdMs: isSpeaking ? 0 : 9000,
    progressive: true,
    heard: store.lastTranscript || "",
  });
}

const STATE_MAP = {
  IDLE: { label: "待唤醒", cls: "" },
  LISTENING: { label: "聆听中", cls: "listening" },
  THINKING: { label: "正在思考", cls: "processing" },
  SPEAKING: { label: "播报中", cls: "speaking" },
  PLAYING_MEDIA: { label: "播放中", cls: "playing" },
  RECORDING_CLIP: { label: "录制宝宝中", cls: "recording" },
};

const STOPPABLE_STATES = new Set(["SPEAKING", "PLAYING_MEDIA", "THINKING"]);

function getEffectiveState() {
  if (
    store.playback.status === "playing" &&
    store.interactionState !== "LISTENING" &&
    store.interactionState !== "SPEAKING" &&
    store.interactionState !== "RECORDING_CLIP"
  ) {
    return "PLAYING_MEDIA";
  }
  if (store.pendingListening > 0 && store.interactionState === "IDLE" && store.playback.status !== "playing") {
    return "THINKING";
  }
  return store.interactionState;
}

async function withListeningPending(task) {
  store.pendingListening += 1;
  updateHeader();
  syncHomeSafely();
  try {
    return await task();
  } finally {
    store.pendingListening = Math.max(0, store.pendingListening - 1);
    updateHeader();
    syncHomeSafely();
  }
}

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
  const effectiveState = getEffectiveState();
  const meta = STATE_MAP[effectiveState] || STATE_MAP.IDLE;
  const stoppable = STOPPABLE_STATES.has(effectiveState);
  if (pillEl) {
    pillEl.textContent = meta.label;
    pillEl.className = `state-pill ${meta.cls}${stoppable ? " stoppable" : ""}`.trim();
    pillEl.title = stoppable ? "点击停止" : meta.label;
    pillEl.setAttribute("aria-label", stoppable ? `${meta.label}，点击停止` : meta.label);
    pillEl.setAttribute("aria-disabled", stoppable ? "false" : "true");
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

async function startConversationFollowupStream() {
  if (store.streamStarting || store.handsFreeWake || store.pttHolding) return;
  if (!store.conversationActive) return;
  if (micStreamer.isActive && micStreamer.mode === "stream") return;
  store.streamStarting = true;
  try {
    const started = await micStreamer.start("stream");
    store.handsFreeWake = Boolean(started);
  } catch (err) {
    console.warn("startConversationFollowupStream failed:", err);
    store.conversationActive = false;
    store.handsFreeWake = false;
    showToast(err.message || "无法继续监听，请重新点按说话", 3800);
  } finally {
    store.streamStarting = false;
  }
}

export const socket = new BaiMaoSocket(
  (event, data) => {
    if (event === "init") {
      store.interactionState = data.interaction_state || "IDLE";
      if (data.playback) store.playback = { ...store.playback, ...data.playback };
      if (data.settings) store.settings = { ...store.settings, ...data.settings };
      if (data.animal_game) store.animalGame = data.animal_game;
      if (data.working_memory) store.workingMemory = data.working_memory;
      store.conversationActive = Boolean(data.conversation_active);
      if (store.conversationActive && !store.handsFreeWake && !store.pttHolding) {
        startConversationFollowupStream();
      }
      updateHeader();
      syncHomeSafely();
    } else if (event === "animal_game_state") {
      store.animalGame = data;
      if (store.tab === "animals") renderActiveTab();
    } else if (event === "playback_state") {
      store.playback = { ...store.playback, ...data };
      updateHeader();
      syncHomeSafely();
    } else if (event === "working_memory") {
      store.workingMemory = data;
      syncHomeSafely();
    } else if (event === "task_queued") {
      const pending = Number(data.pending || 1);
      showToast(`听到了，前面说完再回答你（排队 ${pending}）`, 2200);
    } else if (event === "media_suspended") {
      const title = data.current_track && data.current_track.title ? `《${data.current_track.title}》` : "音乐";
      store.workingMemory = { ...store.workingMemory, suspended_media: data };
      syncHomeSafely();
      showToast(`${title}已暂停，可说“继续播放刚才的音乐”`, 3200);
    } else if (event === "task_notification") {
      showToast(data.text || "后台任务完成", 4200);
    } else if (event === "background_task") {
      if (data && data.id) {
        const tasks = { ...(store.workingMemory.background_tasks || {}) };
        tasks[data.id] = data;
        store.workingMemory = { ...store.workingMemory, background_tasks: tasks };
        syncHomeSafely();
      }
    } else if (event === "state_changed") {
      store.interactionState = data.state || "IDLE";
      if (store.interactionState === "SPEAKING") {
        if (speechDockMode === "reply") setSpeechDockSpeaking(true);
      } else if (store.interactionState === "THINKING") {
        setSpeechDockSpeaking(false);
        showThinkingDock(store.settings.role_name || "白猫");
      } else if (store.interactionState === "IDLE") {
        if (speechDockMode === "reply") {
          setSpeechDockSpeaking(false);
          scheduleSpeechDockHide(9000);
        } else if (speechDockMode === "thinking") {
          hideSpeechDock();
        } else if (speechDockMode === "heard") {
          const statusEl = document.getElementById("speech-dock-status");
          if (statusEl) statusEl.textContent = "";
          scheduleSpeechDockHide(4000);
        }
      } else {
        setSpeechDockSpeaking(false);
      }
      updateHeader();
      syncHomeSafely();
      if (store.tab === "moments") renderActiveTab();
    } else if (event === "settings_updated") {
      store.settings = { ...store.settings, ...(data.settings || {}) };
      if (store.tab === "settings") renderActiveTab();
      updateHeader();
      syncHomeSafely();
    } else if (event === "conversation_state") {
      store.conversationActive = Boolean(data.active);
      if (store.conversationActive) {
        if (!store.handsFreeWake && !store.pttHolding) {
          startConversationFollowupStream();
        }
      } else {
        const reason = String(data.reason || "");
        const ww = store.settings.wake_word || "白猫白猫";
        if (reason === "timeout") showToast("对话已休眠，可再次唤醒", 2600);
        else if (reason === "dismissed") {
          store.settings = { ...store.settings, continuous_conversation_enabled: false };
          showToast(`已关闭连续对话，等待唤醒“${ww}”`, 3000);
          refreshSettings();
        }
        if (
          !store.handsFreeWake &&
          micStreamer.isActive &&
          micStreamer.mode === "stream" &&
          !store.pttHolding
        ) {
          micStreamer.stop();
        }
      }
      updateHeader();
      syncHomeSafely();
    } else if (event === "wake_detected") {
      const ww = data.keyword || store.settings.wake_word || "白猫白猫";
      showToast(`✨ 已唤醒「${ww}」，请说话...`, 2400);
      setSpeechDock({
        mode: "heard",
        tag: "已唤醒",
        text: `请说“${ww}”，我在听...`,
        holdMs: 6000,
      });
      flashWakeAnimation();
      updateHeader();
      syncHomeSafely();
    } else if (event === "asr_transcript") {
      store.lastTranscript = data.text || "";
      const heard = store.lastTranscript;
      showHeardDock(heard, 9000);
      if (store.dockActive) {
        const dockTranscript = document.getElementById("dock-transcript");
        if (dockTranscript) dockTranscript.textContent = heard;
      }
      updateHeader();
      syncHomeSafely();
    } else if (event === "baimao_reply") {
      store.lastReply = data.text || "";
      showReplyDock(store.lastReply, store.settings.role_name || "白猫");
      updateHeader();
      syncHomeSafely();
    } else if (event === "system_error") {
      const msg = (data && data.message) || "系统处理遇到异常，请检查服务状态";
      showToast(msg, 6000);
      setSpeechDock({
        mode: "heard",
        tag: "异常提示",
        text: msg,
        status: "",
        holdMs: 9000,
      });
      updateHeader();
      syncHomeSafely();
    } else if (event === "moment_captured") {
      showToast(`已留存宝宝原声：${data.track_title || data.transcript || "成长片段"}`);
      refreshMoments();
    } else if (event === "listen_recorded") {
      showToast(`磨耳朵 +1：《${data.title}》`);
      refreshLibrary();
      refreshMoments();
    } else if (event === "reminders_delivered") {
      refreshReminders();
      if (store.tab !== "reminders") {
        showToast(data.text || "有提醒事项需要处理", 5200);
      }
    }
  },
  (online) => {
    store.wsOnline = online;
    if (!online && store.conversationActive) {
      store.conversationActive = false;
      if (micStreamer.isActive && micStreamer.mode === "stream" && !store.handsFreeWake) {
        micStreamer.stop();
      }
    }
    // Default hands-free mode: automatically open stream listening and restore after reconnect.
    if (online && store.handsFreeWake) {
      if (micStreamer.isActive && micStreamer.mode === "stream") {
        socket.sendJson({ type: "stream_mode_start" });
      } else if (!store.pttHolding && !store.dockActive) {
        startDefaultHandsFree();
      }
    }
    updateHeader();
  }
);

export const micStreamer = new MicStreamer(socket, (level) => {
  // Only animate orb sound ripples after wake / during active listening or PTT — never on idle ambient noise.
  const shouldAnimateOrb = Boolean(
    store.pttHolding || store.interactionState === "LISTENING" || store.conversationActive
  );
  setOrbAudioLevel(shouldAnimateOrb ? level : 0);
  if (store.dockActive) {
    const pulse = document.getElementById("dock-pulse");
    if (pulse) {
      const dockLevel = shouldAnimateOrb ? level : 0;
      pulse.style.transform = `scale(${(0.95 + dockLevel * 0.9).toFixed(2)})`;
      pulse.style.opacity = String(Math.min(1, 0.3 + dockLevel * 0.7).toFixed(2));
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

export async function refreshReminders() {
  try {
    const res = await apiFetch("/api/reminders");
    store.reminders = res.reminders || [];
    store.remindersToday = res.today || "";
    if (store.tab === "reminders") renderActiveTab();
  } catch (err) {
    console.warn("refreshReminders failed:", err);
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

export function applyLocalSettings(updated) {
  store.settings = { ...store.settings, ...(updated || {}) };
  updateHeader();
  syncHomeSafely();
}

async function startDefaultHandsFree() {
  if (!store.handsFreeWake || store.dockActive || store.pttHolding || store.streamStarting) return;
  if (micStreamer.isActive && micStreamer.mode === "stream") return;
  if (!MicStreamer.isSupported()) {
    store.handsFreeWake = false;
    updateHeader();
    syncHomeSafely();
    return;
  }
  store.streamStarting = true;
  try {
    const started = await micStreamer.start("stream");
    store.handsFreeWake = Boolean(started);
  } catch (err) {
    console.warn("startDefaultHandsFree failed:", err);
    store.handsFreeWake = false;
    showToast("请按住首页按钮说话以授权麦克风，松开会自动进入免提模式", 4200);
  } finally {
    store.streamStarting = false;
    updateHeader();
    syncHomeSafely();
  }
}

export async function enterDockMode() {
  try {
    if (!store.handsFreeWake) {
      if (micStreamer.isActive && micStreamer.mode === "stream") {
        store.handsFreeWake = true;
      } else {
        const started = await micStreamer.start("stream");
        if (!started) return;
        store.handsFreeWake = true;
      }
    }
    store.dockActive = true;
    const overlay = document.getElementById("dock-overlay");
    const hint = document.getElementById("dock-hint");
    if (hint) {
      const ww = store.settings.wake_word || "白猫白猫";
      hint.textContent = `喊“${ww}”唤醒 · 双击屏幕退出纯黑底座模式`;
    }
    if (overlay) overlay.classList.remove("hidden");
    updateHeader();
  } catch (err) {
    showToast(err.message || "无法启动常驻收音", 4000);
  }
}

export async function exitDockMode() {
  store.dockActive = false;
  const dockOverlay = document.getElementById("dock-overlay");
  if (dockOverlay) dockOverlay.classList.add("hidden");
  showToast("已退出纯黑底座收音模式");
  if (!micStreamer.isActive && store.handsFreeWake) {
    await startDefaultHandsFree();
  }
  updateHeader();
  syncHomeSafely();
}

export function renderActiveTab() {
  const container = document.getElementById("view-container");
  if (!container) return;
  container.classList.toggle("view-home", store.tab === "home");
  const ctx = {
    store,
    socket,
    micStreamer,
    showToast,
    refreshLibrary,
    refreshAnimals,
    refreshMoments,
    refreshReminders,
    refreshSettings,
    applySettings: applyLocalSettings,
    renderActiveTab,
    enterDockMode,
    withListeningPending,
  };
  if (store.tab === "home") mountHomeView(container, ctx);
  else if (store.tab === "library") renderLibraryView(container, ctx);
  else if (store.tab === "animals") renderAnimalsView(container, ctx);
  else if (store.tab === "moments") renderMomentsView(container, ctx);
  else if (store.tab === "reminders") renderRemindersView(container, ctx);
  else if (store.tab === "settings") renderSettingsView(container, ctx);
}

function bindNavigation() {
  document.querySelectorAll(".nav-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const tab = btn.dataset.tab;
      if (!tab) return;
      const advModal = document.getElementById("settings-advanced-modal");
      if (advModal) advModal.remove();
      store.tab = tab;
      document.querySelectorAll(".nav-btn").forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
      renderActiveTab();
      if (tab === "library") refreshLibrary();
      else if (tab === "animals") refreshAnimals();
      else if (tab === "moments") refreshMoments();
      else if (tab === "reminders") refreshReminders();
      else if (tab === "settings") refreshSettings();
    });
  });

  // Hard-reload button in top bar for iOS Home Screen standalone PWA mode (no Safari address bar)
  const reloadBtn = document.getElementById("btn-app-reload");
  if (reloadBtn) {
    reloadBtn.addEventListener("click", () => {
      showToast("正在强制刷新页面与最新配置...", 1200);
      setTimeout(() => {
        window.location.replace(`/?r=${Date.now()}`);
      }, 150);
    });
  }

  const dockCloseBtn = document.getElementById("speech-dock-close");
  if (dockCloseBtn) dockCloseBtn.addEventListener("click", () => hideSpeechDock());

  const statePill = document.getElementById("state-pill");
  if (statePill) {
    statePill.addEventListener("click", async () => {
      const eff = getEffectiveState();
      if (!STOPPABLE_STATES.has(eff) && store.playback.status !== "playing") return;
      try {
        const res = await apiFetch("/api/playback/control", { method: "POST", body: { action: "interrupt" } });
        if (res && res.interaction_state) store.interactionState = res.interaction_state;
        if (res && res.playback) store.playback = { ...store.playback, ...res.playback };
        updateHeader();
        syncHomeSafely();
        showToast("已停止", 1600);
      } catch (err) {
        showToast(err.message || "停止失败", 3000);
      }
    });
  }

  // Foreground-only continuous conversation: stop mic stream when page goes hidden.
  let resumeStreamOnVisible = false;
  document.addEventListener("visibilitychange", async () => {
    if (document.hidden) {
      if (micStreamer.isActive && micStreamer.mode === "stream") {
        resumeStreamOnVisible = store.handsFreeWake;
        store.conversationActive = false;
        await micStreamer.stop();
      }
      return;
    }
    if (resumeStreamOnVisible && store.handsFreeWake) {
      resumeStreamOnVisible = false;
      try {
        await micStreamer.start("stream");
      } catch (err) {
        showToast(err.message || "无法恢复免提监听", 3600);
      }
    }
  });

  // Double-tap to exit pitch-black OLED dock mode
  let lastTap = 0;
  const dockOverlayEl = document.getElementById("dock-overlay");
  if (dockOverlayEl) {
    dockOverlayEl.addEventListener("click", () => {
      const now = Date.now();
      if (now - lastTap < 400) {
        exitDockMode();
      }
      lastTap = now;
    });
  }
}

async function boot() {
  bindNavigation();
  socket.connect();
  renderActiveTab();
  await Promise.all([refreshSettings(), refreshLibrary(), refreshAnimals(), refreshMoments(), refreshReminders()]);
}

boot();
