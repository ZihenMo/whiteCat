/** Tab 1: Bottom-docked thumb-reach voice panel with giant orb and swipe-anywhere volume HUD. */

import { apiFetch, escapeHtml } from "/static/js/api.js?v=20261230c";
import { MicStreamer } from "/static/js/audio_capture.js?v=20261229f";

const HAS_POINTER_EVENTS = typeof window !== "undefined" && typeof window.PointerEvent !== "undefined";
const RELEASE_EVENTS = HAS_POINTER_EVENTS
  ? ["pointerup", "pointercancel"]
  : ["touchend", "touchcancel", "mouseup"];

let _ctxRef = null;
let _windowReleaseBound = false;
let _homeCleanup = null;
let _volumeGesture = null;
let _volumeHideTimer = null;

let _lrcCacheKey = "";
let _lrcParsedLines = [];

function parseLrcLines(raw) {
  if (!raw) return [];
  const lines = String(raw).split(/\r?\n/);
  const out = [];
  const timeRe = /\[(\d{1,3}):(\d{2})(?:\.(\d{1,3}))?\]/g;
  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i];
    const times = [];
    let m = null;
    timeRe.lastIndex = 0;
    while ((m = timeRe.exec(line)) !== null) {
      const mins = parseInt(m[1], 10) || 0;
      const secs = parseInt(m[2], 10) || 0;
      const frac = String(m[3] || "0");
      const ms = parseInt((frac + "000").slice(0, 3), 10) || 0;
      times.push(mins * 60 + secs + ms / 1000);
    }
    if (!times.length) continue;
    const text = line.replace(timeRe, "").trim();
    if (!text) continue;
    for (let j = 0; j < times.length; j += 1) {
      out.push({ time: times[j], text });
    }
  }
  out.sort((a, b) => a.time - b.time);
  return out;
}

function getSyncedLyricView(track, posSec) {
  if (!track || !track.lyrics_text) return null;
  const raw = String(track.lyrics_text).trim();
  if (!raw) return null;
  const key = `${track.id || ""}|${raw.length}|${raw.slice(0, 32)}`;
  if (key !== _lrcCacheKey) {
    _lrcCacheKey = key;
    _lrcParsedLines = parseLrcLines(raw);
  }
  const title = track.title || "";
  const author = track.author ? ` · ${track.author}` : "";
  if (_lrcParsedLines.length > 0) {
    const pos = Number(posSec || 0) + 0.25;
    let activeIdx = 0;
    for (let i = 0; i < _lrcParsedLines.length; i += 1) {
      if (_lrcParsedLines[i].time <= pos) activeIdx = i;
      else break;
    }
    const cur = _lrcParsedLines[activeIdx] ? _lrcParsedLines[activeIdx].text : "";
    const next = _lrcParsedLines[activeIdx + 1] ? _lrcParsedLines[activeIdx + 1].text : "";
    return { header: `${title}${author}`, current: cur, next };
  }
  // Plain text lyrics (e.g. poems without timestamps)
  return { header: `${title}${author}`, current: raw.slice(0, 72), next: "" };
}

function readNumber(value, fallback) {
  return value === null || value === undefined ? fallback : value;
}

function getEventPoint(e, phase) {
  let touch = null;
  if (phase === "end") {
    if (e.changedTouches && e.changedTouches.length) touch = e.changedTouches[0];
    else if (e.touches && e.touches.length) touch = e.touches[0];
  } else if (e.touches && e.touches.length) {
    touch = e.touches[0];
  } else if (e.changedTouches && e.changedTouches.length) {
    touch = e.changedTouches[0];
  }
  if (touch) {
    return { id: touch.identifier, x: touch.clientX, y: touch.clientY };
  }
  return { id: e.pointerId !== undefined ? e.pointerId : 0, x: e.clientX, y: e.clientY };
}

let _orbStageEl = null;
let _pendingOrbLevel = null;
let _orbLevelRaf = null;
let _lastPaintedOrbLevel = -1;

export function setOrbAudioLevel(level) {
  const next = Math.max(0, Math.min(1, Number(level || 0)));
  if (next > 0 && _lastPaintedOrbLevel >= 0 && Math.abs(next - _lastPaintedOrbLevel) < 0.018) {
    return;
  }
  _pendingOrbLevel = next;
  if (_orbLevelRaf !== null) return;
  _orbLevelRaf = requestAnimationFrame(() => {
    _orbLevelRaf = null;
    const val = _pendingOrbLevel;
    if (val === null) return;
    const stage = _orbStageEl && _orbStageEl.isConnected ? _orbStageEl : document.getElementById("orb-stage");
    _orbStageEl = stage;
    if (stage) {
      _lastPaintedOrbLevel = val;
      stage.style.setProperty("--mic-level", val.toFixed(3));
    }
  });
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
    if (showToast) showToast(err.message || "无法继续免提监听，请重新点按说话", 3600);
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
  if (_homeCleanup) {
    _homeCleanup();
    _homeCleanup = null;
  }
  const { store, micStreamer, showToast } = ctx;
  const micOk = MicStreamer.isSupported();
  const pb = store.playback || {};
  const capPct = Math.round(Number(readNumber(pb.max_volume_cap, 0.7)) * 100);
  const volPct = Math.max(5, Math.min(Math.round(Number(readNumber(pb.volume, 0.5)) * 100), capPct));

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

      <div id="lyrics-strip" class="lyrics-strip" hidden></div>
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
    RELEASE_EVENTS.forEach((evt) => window.addEventListener(evt, _handleGlobalPointerRelease));
    window.addEventListener("blur", _handleGlobalPointerRelease);
  }

  const listeners = [];
  const bind = (target, type, handler, options) => {
    target.addEventListener(type, handler, options);
    listeners.push([target, type, handler, options]);
  };
  _homeCleanup = () => {
    listeners.forEach(([target, type, handler, options]) => {
      try {
        target.removeEventListener(type, handler, options);
      } catch (_) {}
    });
  };

  // Volume gesture: vertical swipe on any blank home area opens the floating HUD and adjusts live.
  const hud = container.querySelector("#volume-hud");

  const readCap = () => Math.round(Number(readNumber(store.playback && store.playback.max_volume_cap, 0.7)) * 100);
  const readVolume = () => Math.round(Number(readNumber(store.playback && store.playback.volume, 0.5)) * 100);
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
            if (_volumeGesture && _volumeGesture.active) {
              store.playback = { ...store.playback, ...res.playback, volume: store.playback.volume };
            } else {
              store.playback = { ...store.playback, ...res.playback };
              updateHomeViewInPlace(store);
            }
          }
        } catch (err) {
          volumePending = null;
          store.playback.volume = lastCommitted / 100;
          if (!(_volumeGesture && _volumeGesture.active)) updateHomeViewInPlace(store);
          if (showToast) showToast(err.message || "音量调节失败", 2600);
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
      if (_volumeGesture && _volumeGesture.active) return;
      if (!hud) return;
      hud.classList.remove("visible");
      hud.setAttribute("aria-hidden", "true");
    }, 900);
  };

  const releaseCapture = (pointerId) => {
    try {
      if (pointerId !== undefined && container.hasPointerCapture && container.hasPointerCapture(pointerId)) {
        container.releasePointerCapture(pointerId);
      }
    } catch (_) {}
  };

  const startVolumeGesture = (e) => {
    if (store.tab !== "home" || store.pttHolding) return;
    if (e.type === "mousedown" && e.button !== 0) return;
    if (e.type === "touchstart" && e.touches && e.touches.length !== 1) return;
    if (_volumeGesture) return;
    const target = e.target;
    if (target instanceof Element && target.closest("button, a, input, select, textarea, label, .notice")) {
      return;
    }
    const point = getEventPoint(e, "start");
    _volumeGesture = {
      pointerId: point.id,
      startX: point.x,
      startY: point.y,
      startVolume: readVolume(),
      active: false,
      current: readVolume(),
      lastPushAt: 0,
    };
    if (e.type === "touchstart") e.preventDefault();
    if (e.pointerId !== undefined && container.setPointerCapture) {
      try {
        container.setPointerCapture(e.pointerId);
      } catch (_) {}
    }
  };

  const moveVolumeGesture = (e) => {
    const gesture = _volumeGesture;
    if (!gesture) return;
    const point = getEventPoint(e, "move");
    if (point.id !== gesture.pointerId) return;
    const dy = point.y - gesture.startY;
    const dx = point.x - gesture.startX;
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
    if (e.cancelable) e.preventDefault();
    const span = Math.max(180, window.innerHeight * 0.32);
    const cap = readCap();
    const raw = gesture.startVolume + (-dy / span) * (cap - 5);
    gesture.current = paintVolume(raw);
    const now = performance.now();
    if (now - gesture.lastPushAt >= 80) {
      gesture.lastPushAt = now;
      queueVolumeCommit(gesture.current);
    }
  };

  const finishVolumeGesture = (e) => {
    const gesture = _volumeGesture;
    if (!gesture) return;
    let pointId = 0;
    if (e) {
      const point = getEventPoint(e, "end");
      pointId = point.id;
      if (point.id !== gesture.pointerId) return;
    }
    const wasActive = gesture.active;
    const finalValue = gesture.current;
    _volumeGesture = null;
    releaseCapture(pointId);
    if (!wasActive) return;
    queueVolumeCommit(finalValue);
    scheduleHudHide();
  };

  if (HAS_POINTER_EVENTS) {
    bind(container, "pointerdown", startVolumeGesture, { passive: false });
    bind(container, "pointermove", moveVolumeGesture, { passive: false });
    bind(container, "pointerup", finishVolumeGesture);
    bind(container, "pointercancel", finishVolumeGesture);
  } else {
    bind(container, "touchstart", startVolumeGesture, { passive: false });
    bind(container, "mousedown", startVolumeGesture);
    bind(document, "touchmove", moveVolumeGesture, { passive: false });
    bind(document, "touchend", finishVolumeGesture, { passive: false });
    bind(document, "touchcancel", finishVolumeGesture, { passive: false });
    bind(document, "mousemove", moveVolumeGesture);
    bind(document, "mouseup", finishVolumeGesture);
  }

  const orbBtn = container.querySelector("#btn-voice-orb");
  const startOrbPress = async (e) => {
    if (e.type === "mousedown" && e.button !== 0) return;
    if (e.type === "touchstart" && e.touches && e.touches.length !== 1) return;
    e.preventDefault();
    if (store.pttHolding) return;
    if (e.pointerId !== undefined && orbBtn.setPointerCapture) {
      try {
        orbBtn.setPointerCapture(e.pointerId);
      } catch (_) {}
    }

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
  };

  if (orbBtn) {
    bind(orbBtn, "contextmenu", (e) => e.preventDefault());
    if (HAS_POINTER_EVENTS) {
      bind(orbBtn, "pointerdown", startOrbPress, { passive: false });
    } else {
      bind(orbBtn, "touchstart", startOrbPress, { passive: false });
      bind(orbBtn, "mousedown", startOrbPress);
    }
  }

  updateHomeViewInPlace(store);
}

/** Surgical DOM update so holding the giant circular voice orb NEVER loses pointer events. */
export function updateHomeViewInPlace(store) {
  const stage = document.getElementById("orb-stage");
  if (!stage) return;

  const role = store.settings.role_name || "白猫";
  const ww = store.settings.wake_word || "白猫白猫";

  const isListening = store.pttHolding || store.interactionState === "LISTENING" || store.conversationActive;
  const isPlaying = Boolean(store.playback && store.playback.status === "playing");
  const isThinking = store.interactionState === "THINKING" && !isPlaying;
  const isSpeaking = store.interactionState === "SPEAKING";

  stage.classList.toggle("listening", isListening);
  stage.classList.toggle("handsfree", store.handsFreeWake && !store.pttHolding);
  stage.classList.toggle("thinking", isThinking);
  stage.classList.toggle("speaking", isSpeaking);
  if (!isListening) {
    setOrbAudioLevel(0);
  }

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
    if (orbIcon) orbIcon.textContent = "💭";
    if (orbLabel) orbLabel.textContent = "正在思考...";
    if (orbSub) orbSub.textContent = "正在整理回答，稍等片刻";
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

  const lyricsStrip = document.getElementById("lyrics-strip");
  if (lyricsStrip) {
    const pb = store.playback || {};
    const playing = pb.status === "playing" || pb.status === "paused";
    const view = playing ? getSyncedLyricView(pb.current_track, pb.position_sec) : null;
    if (!view || !view.current) {
      lyricsStrip.hidden = true;
    } else {
      lyricsStrip.hidden = false;
      const html = `<div class="lyrics-meta">🎵 ${escapeHtml(view.header)}</div>`
        + `<div class="lyrics-current">${escapeHtml(view.current)}</div>`
        + (view.next ? `<div class="lyrics-next">${escapeHtml(view.next)}</div>` : "");
      if (lyricsStrip.dataset.lastHtml !== html) {
        lyricsStrip.dataset.lastHtml = html;
        lyricsStrip.innerHTML = html;
      }
    }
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

  if (_volumeGesture && _volumeGesture.active) return;
  const volPct = Math.round(Number(readNumber(store.playback && store.playback.volume, 0)) * 100);
  const capPct = Math.round(Number(readNumber(store.playback && store.playback.max_volume_cap, 0.7)) * 100);
  _paintVolumeHud(volPct, capPct);
}
