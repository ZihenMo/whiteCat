/** Tab 1: Bottom-docked thumb-reach voice panel with giant orb and borderless vertical volume slider. */

import { apiFetch } from "/static/js/api.js?v=20261229d";
import { MicStreamer } from "/static/js/audio_capture.js?v=20261229d";

let _ctxRef = null;
let _windowReleaseBound = false;
let _volumeDragging = false;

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

export function mountHomeView(container, ctx) {
  _ctxRef = ctx;
  _volumeDragging = false;
  const { store, micStreamer, showToast } = ctx;
  const micOk = MicStreamer.isSupported();
  const pb = store.playback || {};
  const capPct = Math.round(Number(pb.max_volume_cap ?? 0.7) * 100);
  const volPct = Math.max(5, Math.min(Math.round(Number(pb.volume ?? 0.5) * 100), capPct));
  const initialRatio = (volPct - 5) / Math.max(1, capPct - 5);

  container.innerHTML = `
    <section class="card voice-hero home-voice-panel">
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
        <div class="volume-rail" aria-label="音量控制">
          <span class="volume-rail-icon" aria-hidden="true">🔊</span>
          <div
            class="volume-rail-track"
            id="vol-track"
            role="slider"
            tabindex="0"
            aria-label="音量"
            aria-orientation="vertical"
            aria-valuemin="5"
            aria-valuemax="${capPct}"
            aria-valuenow="${volPct}"
            style="--vol-ratio:${initialRatio.toFixed(4)}"
          >
            <div class="volume-rail-fill" aria-hidden="true"></div>
            <div class="volume-rail-thumb" id="vol-thumb" aria-hidden="true"></div>
          </div>
          <span class="volume-rail-value" id="vol-label">${volPct}%</span>
        </div>
      </div>

      ${
        !micOk
          ? `<div class="notice" style="width:100%;">当前为 HTTP 访问，浏览器限制网页调用麦克风。请改用 <strong>https://win-desk.local:8443</strong>。</div>`
          : ""
      }
    </section>
  `;

  async function ctrl(action, value = undefined) {
    try {
      const res = await apiFetch("/api/playback/control", { method: "POST", body: { action, value } });
      if (res && res.playback) store.playback = { ...store.playback, ...res.playback };
      return true;
    } catch (err) {
      showToast(err.message);
      return false;
    }
  }

  if (!_windowReleaseBound) {
    _windowReleaseBound = true;
    window.addEventListener("pointerup", _handleGlobalPointerRelease);
    window.addEventListener("pointercancel", _handleGlobalPointerRelease);
    window.addEventListener("blur", _handleGlobalPointerRelease);
  }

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

  const volTrack = container.querySelector("#vol-track");
  const volLabel = container.querySelector("#vol-label");
  const readCap = () => Math.round(Number(store.playback?.max_volume_cap ?? pb.max_volume_cap ?? 0.7) * 100);
  let committedValue = volPct;

  const paintVolume = (value) => {
    const cap = readCap();
    const clamped = Math.max(5, Math.min(cap, Math.round(value)));
    const ratio = (clamped - 5) / Math.max(1, cap - 5);
    store.playback.volume = clamped / 100;
    if (volTrack) {
      volTrack.style.setProperty("--vol-ratio", ratio.toFixed(4));
      volTrack.setAttribute("aria-valuemax", String(cap));
      volTrack.setAttribute("aria-valuenow", String(clamped));
      volTrack.title = `音量 ${clamped}% · 护耳上限 ${cap}%`;
    }
    if (volLabel) {
      volLabel.textContent = `${clamped}%`;
      volLabel.title = `护耳上限 ${cap}%`;
    }
    return clamped;
  };

  const valueFromClientY = (clientY) => {
    const rect = volTrack.getBoundingClientRect();
    if (!rect.height) return committedValue;
    const ratio = Math.max(0, Math.min(1, 1 - (clientY - rect.top) / rect.height));
    const cap = readCap();
    return 5 + ratio * (cap - 5);
  };

  const commitVolume = async (value) => {
    const clamped = Math.max(5, Math.min(readCap(), Math.round(value)));
    if (clamped === committedValue) return;
    const ok = await ctrl("volume", clamped / 100);
    if (ok) {
      committedValue = clamped;
    } else {
      paintVolume(committedValue);
    }
  };

  volTrack?.addEventListener("pointerdown", (e) => {
    e.preventDefault();
    _volumeDragging = true;
    volTrack.classList.add("dragging");
    try {
      volTrack.setPointerCapture(e.pointerId);
    } catch (_) {}
    paintVolume(valueFromClientY(e.clientY));
  });
  volTrack?.addEventListener("pointermove", (e) => {
    if (!_volumeDragging) return;
    e.preventDefault();
    paintVolume(valueFromClientY(e.clientY));
  });
  const endVolumeDrag = (e) => {
    if (!_volumeDragging) return;
    _volumeDragging = false;
    volTrack.classList.remove("dragging");
    try {
      if (e?.pointerId !== undefined && volTrack.hasPointerCapture?.(e.pointerId)) {
        volTrack.releasePointerCapture(e.pointerId);
      }
    } catch (_) {}
    const finalValue = Math.round(Number(store.playback?.volume ?? 0.5) * 100);
    commitVolume(finalValue);
  };
  volTrack?.addEventListener("pointerup", endVolumeDrag);
  volTrack?.addEventListener("pointercancel", endVolumeDrag);
  volTrack?.addEventListener("lostpointercapture", endVolumeDrag);
  volTrack?.addEventListener("keydown", (e) => {
    const cap = readCap();
    const current = Math.round(Number(store.playback?.volume ?? 0.5) * 100);
    let next = null;
    if (e.key === "ArrowUp" || e.key === "ArrowRight") next = Math.min(cap, current + 5);
    else if (e.key === "ArrowDown" || e.key === "ArrowLeft") next = Math.max(5, current - 5);
    else if (e.key === "Home") next = 5;
    else if (e.key === "End") next = cap;
    if (next === null) return;
    e.preventDefault();
    const painted = paintVolume(next);
    commitVolume(painted);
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

  if (_volumeDragging) return;
  const volPct = Math.round(Number(store.playback?.volume ?? 0) * 100);
  const capPct = Math.round(Number(store.playback?.max_volume_cap ?? 0.7) * 100);
  const clamped = Math.max(5, Math.min(volPct, capPct));
  const ratio = (clamped - 5) / Math.max(1, capPct - 5);
  const track = document.getElementById("vol-track");
  if (track) {
    track.style.setProperty("--vol-ratio", ratio.toFixed(4));
    track.setAttribute("aria-valuemax", String(capPct));
    track.setAttribute("aria-valuenow", String(clamped));
    track.title = `音量 ${volPct}% · 护耳上限 ${capPct}%`;
  }
  const volLabel = document.getElementById("vol-label");
  if (volLabel) {
    volLabel.textContent = `${clamped}%`;
    volLabel.title = `护耳上限 ${capPct}%`;
  }
}
