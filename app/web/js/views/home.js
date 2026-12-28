/** Tab 1: Bottom-docked thumb-reach voice panel with giant orb and swipe-anywhere volume HUD. */

import { apiFetch } from "/static/js/api.js?v=20261230a";
import { MicStreamer } from "/static/js/audio_capture.js?v=20261230a";

let _ctxRef = null;
let _windowReleaseBound = false;
let _volumeGesture = null;
let _volumeHideTimer = null;
let _homeGestureAbort = null;

export function setOrbAudioLevel(level) {
  const stage = document.getElementById("orb-stage");
  if (stage) {
    stage.style.setProperty("--mic-level", String(Number(level || 0).toFixed(3)));
  }
}

export function flashWakeAnimation() {
  const stage = document.getElementById("orb-stage");
  if (!stage) return;
  stage.classList.remove("woken");
  void stage.offsetWidth;
  stage.classList.add("woken");
  setTimeout(() => stage.classList.remove("woken"), 1400);
}

async function _handleGlobalPointerRelease() {
  if (!_ctxRef) return;
  const { store, micStreamer, showToast } = _ctxRef;
  if (!store.pttHolding) return;
  store.pttHolding = false;
  updateHomeViewInPlace(store);
  await micStreamer.stop();

  store.streamStarting = true;
  try {
    const ok = await micStreamer.start("stream");
    store.handsFreeWake = Boolean(ok);
  } catch (err) {
    store.handsFreeWake = false;
    showToast?.(err.message || "无法继续免提监听，请重新点按说话", 3600);
  } finally {
    store.streamStarting = false;
  }
  updateHomeViewInPlace(store);
}

function _paintVolumeHud(value, cap) {
  const hud = document.getElementById("volume-hud");
  if (!hud) return;
  const clamped = Math.max(5, Math.min(cap, Number(value)));
  const ratio = (clamped - 5) / Math.max(1, cap - 5);
  hud.style.setProperty("--vol-ratio", ratio.toFixed(4));
  hud.setAttribute("aria-valuenow", String(Math.round(clamped)));
  hud.setAttribute("aria-valuemax", String(cap));
  const label = document.getElementById("volume-hud-value");
  if (label) {
    label.textContent = `${Math.round(clamped)}%`;
    label.title = `护耳上限 ${cap}%`;
  }
}

export function mountHomeView(container, ctx) {
  _ctxRef = ctx;
  _volumeGesture = null;
  clearTimeout(_volumeHideTimer);
  _homeGestureAbort?.abort();
  const { store, micStreamer, showToast } = ctx;
  const micOk = MicStreamer.isSupported();
  const pb = store.playback || {};
  const capPct = Math.round(Number(pb.max_volume_cap ?? 0.7) * 100);
  const volPct = Math.max(5, Math.min(Math.round(Number(pb.volume ?? 0.5) * 100), capPct));

  container.innerHTML = `
    <section class="voice-hero home-voice-panel" aria-label="语音控制">
      <div class="orb-layout">
        <div id="orb-stage" class="orb-stage">
          <div class="orb-ring r3"></div>
          <div class="orb-ring r2"></div>
          <div class="orb-ring r1"></div>
          <button id="btn-voice-orb" class="voice-orb" type="button" aria-label="按住说话">
            <span class="orb-icon" id="orb-icon">🎙️</span>
            <span class="orb-label" id="orb-label">按住说话</span>
            <span class="orb-sub" id="orb-sub">松开立即识别执行</span>
          </button>
        </div>
      </div>

      <div id="memory-strip" class="memory-strip" hidden></div>

      ${
        !micOk
          ? `<div class="notice" style="width:100%;">当前为 HTTP 访问，浏览器限制网页调用麦克风。请改用 <strong>https://win-desk.local:8443</strong>。</div>`
          : ""
      }
    </section>

    <div
      id="volume-hud"
      class="volume-hud"
      role="status"
      aria-label="音量"
      aria-hidden="true"
      aria-valuemin="5"
      aria-valuemax="${capPct}"
      aria-valuenow="${volPct}"
    >
      <span class="volume-hud-icon" aria-hidden="true">🔊</span>
      <div class="volume-hud-track" aria-hidden="true">
        <div class="volume-hud-fill"></div>
        <div class="volume-hud-thumb"></div>
      </div>
      <span class="volume-hud-value" id="volume-hud-value">${volPct}%</span>
    </div>
  `;

  if (!_windowReleaseBound) {
    _windowReleaseBound = true;
    window.addEventListener("pointerup", _handleGlobalPointerRelease);
    window.addEventListener("pointercancel", _handleGlobalPointerRelease);
    window.addEventListener("blur", _handleGlobalPointerRelease);
  }

  // Volume gesture: vertical swipe on any blank home area opens the floating HUD and adjusts live.
  const abort = new AbortController();
  _homeGestureAbort = abort;
  const signal = abort.signal;
  const hud = container.querySelector("#volume-hud");

  const readCap = () => Math.round(Number(store.playback?.max_volume_cap ?? 0.7) * 100);
  const readVolume = () => Math.round(Number(store.playback?.volume ?? 0.5) * 100);
  let lastCommitted = volPct;

  let volumePending = null;
  let volumeSending = false;
  async function pumpVolumeCommits() {
    if (volumeSending) return;
    volumeSending = true;
    try {
      while (volumePending !== null) {
        const next = volumePending;
        volumePending = null;
        try {
          const res = await apiFetch("/api/playback/control", {
            method: "POST",
            body: { action: "volume", value: next / 100 },
          });
          lastCommitted = next;
          if (res && res.playback) {
            if (_volumeGesture?.active) {
              store.playback = { ...store.playback, ...res.playback, volume: store.playback.volume };
            } else {
              store.playback = { ...store.playback, ...res.playback };
              updateHomeViewInPlace(store);
            }
          }
        } catch (err) {
          volumePending = null;
          store.playback.volume = lastCommitted / 100;
          if (!_volumeGesture?.active) updateHomeViewInPlace(store);
          showToast?.(err.message || "音量调节失败", 2600);
          break;
        }
      }
    } finally {
      volumeSending = false;
    }
  }
  const queueVolumeCommit = (value) => {
    volumePending = Math.max(5, Math.min(readCap(), Math.round(value)));
    pumpVolumeCommits();
  };
  const paintVolume = (rawValue) => {
    const cap = readCap();
    const value = Math.max(5, Math.min(cap, Number(rawValue)));
    store.playback.volume = value / 100;
    _paintVolumeHud(value, cap);
    return value;
  };

  const showHud = () => {
    clearTimeout(_volumeHideTimer);
    if (!hud) return;
    hud.classList.add("visible");
    hud.setAttribute("aria-hidden", "false");
  };
  const scheduleHudHide = () => {
    clearTimeout(_volumeHideTimer);
    _volumeHideTimer = setTimeout(() => {
      if (_volumeGesture?.active) return;
      hud?.classList.remove("visible");
      hud?.setAttribute("aria-hidden", "true");
    }, 900);
  };

  const releaseCapture = (pointerId) => {
    try {
      if (pointerId !== undefined && container.hasPointerCapture?.(pointerId)) {
        container.releasePointerCapture(pointerId);
      }
    } catch (_) {}
  };

  container.addEventListener(
    "pointerdown",
    (e) => {
      if (store.tab !== "home" || store.pttHolding) return;
      if (e.pointerType === "mouse" && e.button !== 0) return;
      if (_volumeGesture) return;
      const target = e.target;
      if (target instanceof Element && target.closest("button, a, input, select, textarea, label, .notice")) {
        return;
      }
      _volumeGesture = {
        pointerId: e.pointerId,
        startX: e.clientX,
        startY: e.clientY,
        startVolume: readVolume(),
        active: false,
        current: readVolume(),
        lastPushAt: 0,
      };
      try {
        container.setPointerCapture(e.pointerId);
      } catch (_) {}
    },
    { signal }
  );

  container.addEventListener(
    "pointermove",
    (e) => {
      const gesture = _volumeGesture;
      if (!gesture || e.pointerId !== gesture.pointerId) return;
      const dy = e.clientY - gesture.startY;
      const dx = e.clientX - gesture.startX;
      if (!gesture.active) {
        if (Math.abs(dy) < 12) return;
        if (Math.abs(dy) <= Math.abs(dx) * 1.15) {
          _volumeGesture = null;
          releaseCapture(gesture.pointerId);
          return;
        }
        gesture.active = true;
        gesture.lastPushAt = 0;
        showHud();
        paintVolume(gesture.startVolume);
      }
      e.preventDefault();
      const span = Math.max(180, window.innerHeight * 0.32);
      const cap = readCap();
      const raw = gesture.startVolume + (-dy / span) * (cap - 5);
      gesture.current = paintVolume(raw);
      const now = performance.now();
      if (now - gesture.lastPushAt >= 80) {
        gesture.lastPushAt = now;
        queueVolumeCommit(gesture.current);
      }
    },
    { signal, passive: false }
  );

  const finishVolumeGesture = (e) => {
    const gesture = _volumeGesture;
    if (!gesture) return;
    if (e?.pointerId !== undefined && e.pointerId !== gesture.pointerId) return;
    const wasActive = gesture.active;
    const finalValue = gesture.current;
    _volumeGesture = null;
    releaseCapture(gesture.pointerId);
    if (!wasActive) return;
    queueVolumeCommit(finalValue);
    scheduleHudHide();
  };
  container.addEventListener("pointerup", finishVolumeGesture, { signal });
  container.addEventListener("pointercancel", finishVolumeGesture, { signal });

  const orbBtn = container.querySelector("#btn-voice-orb");
  orbBtn?.addEventListener("contextmenu", (e) => e.preventDefault());
  orbBtn?.addEventListener("pointerdown", async (e) => {
    e.preventDefault();
    if (store.pttHolding) return;
    try {
      orbBtn.setPointerCapture(e.pointerId);
    } catch (_) {}

    store.pttHolding = true;
    store.conversationActive = false;
    store.handsFreeWake = false;
    updateHomeViewInPlace(store);

    // Pause hands-free stream listening before direct PTT.
    if (micStreamer.isActive || micStreamer.mode) {
      await micStreamer.stop();
    }
    if (!store.pttHolding) return;

    try {
      const started = await micStreamer.start("ptt");
      if (!started && store.pttHolding) {
        store.pttHolding = false;
        updateHomeViewInPlace(store);
      }
    } catch (err) {
      if (store.pttHolding) store.pttHolding = false;
      updateHomeViewInPlace(store);
      showToast(err.message, 4000);
    }
  });

  updateHomeViewInPlace(store);
}

/** Surgical DOM update so holding the giant circular voice orb NEVER loses pointer events. */
export function updateHomeViewInPlace(store) {
  const stage = document.getElementById("orb-stage");
  if (!stage) return;

  const role = store.settings.role_name || "白猫";
  const ww = store.settings.wake_word || "白猫白猫";

  const isListening = store.pttHolding || store.interactionState === "LISTENING";
  const isThinking = store.interactionState === "THINKING";
  const isSpeaking = store.interactionState === "SPEAKING";

  stage.classList.toggle("listening", isListening);
  stage.classList.toggle("handsfree", store.handsFreeWake && !store.pttHolding);
  stage.classList.toggle("thinking", isThinking);
  stage.classList.toggle("speaking", isSpeaking);

  const orbIcon = document.getElementById("orb-icon");
  const orbLabel = document.getElementById("orb-label");
  const orbSub = document.getElementById("orb-sub");

  if (store.pttHolding) {
    if (orbIcon) orbIcon.textContent = "🗣️";
    if (orbLabel) orbLabel.textContent = "正在听你说...";
    if (orbSub) orbSub.textContent = "松开手指立即执行";
  } else if (isListening) {
    if (orbIcon) orbIcon.textContent = "🗣️";
    if (orbLabel) orbLabel.textContent = "正在听你说...";
    if (orbSub) {
      orbSub.textContent = store.conversationActive
        ? "可直接接着说 · 说“退下吧”结束"
        : "说完停顿一下自动识别";
    }
  } else if (isThinking) {
    if (orbIcon) orbIcon.textContent = "👂";
    if (orbLabel) orbLabel.textContent = "在听...";
    if (orbSub) orbSub.textContent = "已收到，正在准备回应";
  } else if (isSpeaking) {
    if (orbIcon) orbIcon.textContent = "🔊";
    if (orbLabel) orbLabel.textContent = `${role}正在回答`;
    if (orbSub) orbSub.textContent = "按住可随时打断重说";
  } else if (store.handsFreeWake) {
    if (orbIcon) orbIcon.textContent = "🎙️";
    if (orbLabel) orbLabel.textContent = "按住说话";
    if (orbSub) orbSub.textContent = `喊“${ww}”免提 · 也可按住说话，松开发送`;
  } else {
    if (orbIcon) orbIcon.textContent = "🎙️";
    if (orbLabel) orbLabel.textContent = "按住说话";
    if (orbSub) orbSub.textContent = "按住说话，松开发送";
  }

  const strip = document.getElementById("memory-strip");
  if (strip) {
    const wm = store.workingMemory || {};
    const bits = [];
    const suspended = wm.suspended_media;
    if (suspended && suspended.current_track && suspended.current_track.title) {
      bits.push(`已暂停《${suspended.current_track.title}》· 说“继续播放刚才的音乐”`);
    }
    const pending = wm.pending_action;
    if (pending && pending.title) {
      bits.push(`找到《${pending.title}》· 说“放吧”播放`);
    }
    const queuedCount = Array.isArray(wm.queued_turns) ? wm.queued_turns.length : 0;
    if (queuedCount > 0) bits.push(`排队 ${queuedCount} 句`);
    const tasks = wm.background_tasks || {};
    const running = Object.values(tasks).filter((task) => task && task.status === "running").length;
    if (running > 0) bits.push(`后台找歌中 ${running}`);
    const notes = Array.isArray(wm.notifications) ? wm.notifications : [];
    if (notes.length && notes[notes.length - 1].text) bits.push(notes[notes.length - 1].text);
    strip.hidden = bits.length === 0;
    strip.textContent = bits.join(" · ");
  }

  if (_volumeGesture?.active) return;
  const volPct = Math.round(Number(store.playback?.volume ?? 0) * 100);
  const capPct = Math.round(Number(store.playback?.max_volume_cap ?? 0.7) * 100);
  _paintVolumeHud(volPct, capPct);
}
