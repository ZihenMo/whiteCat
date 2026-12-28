/** Tab 1: Giant circular voice orb, vertical volume rail, and icon-only hands-free/stop controls. */

import { apiFetch } from "/static/js/api.js?v=20261229b";
import { MicStreamer } from "/static/js/audio_capture.js?v=20261229b";

let _ctxRef = null;
let _windowReleaseBound = false;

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

  const resumeHandsFree = store.resumeHandsFreeAfterPtt;
  store.resumeHandsFreeAfterPtt = false;
  const continuousEnabled = store.settings.continuous_conversation_enabled !== false;
  if (!resumeHandsFree && !continuousEnabled) return;

  store.streamStarting = true;
  try {
    const ok = await micStreamer.start("stream");
    if (resumeHandsFree) store.handsFreeWake = Boolean(ok);
    if (!ok) store.handsFreeWake = false;
  } catch (err) {
    store.handsFreeWake = false;
    showToast?.(err.message || "无法继续监听，请重新点按说话", 3600);
  } finally {
    store.streamStarting = false;
  }
  updateHomeViewInPlace(store);
}

export function mountHomeView(container, ctx) {
  _ctxRef = ctx;
  const { store, micStreamer, showToast, toggleHandsFreeWake } = ctx;
  const micOk = MicStreamer.isSupported();
  const pb = store.playback || {};
  const volPct = Math.round(Number(pb.volume ?? 0.5) * 100);
  const capPct = Math.round(Number(pb.max_volume_cap ?? 0.7) * 100);

  container.innerHTML = `
    <section class="card voice-hero">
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
          <div class="volume-rail-track">
            <input type="range" id="vol-slider" class="v-slider" min="5" max="${capPct}" value="${Math.min(volPct, capPct)}" aria-label="音量" />
          </div>
          <span class="volume-rail-value" id="vol-label">${volPct}%</span>
        </div>
      </div>

      <div class="voice-mode-bar">
        <button class="mode-icon-btn" id="btn-handsfree-toggle" type="button" aria-label="开启免提唤醒" aria-pressed="false" title="开启免提唤醒">
          <span class="mode-icon" aria-hidden="true">👂</span>
        </button>
        <button class="mode-icon-btn danger" id="btn-hero-stop" type="button" aria-label="停止打断" title="停止打断">
          <span class="mode-icon" aria-hidden="true">⏹</span>
        </button>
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
      await apiFetch("/api/playback/control", { method: "POST", body: { action, value } });
    } catch (err) {
      showToast(err.message);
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

    // Pause hands-free or continuous listening before direct PTT.
    if (store.handsFreeWake) {
      store.resumeHandsFreeAfterPtt = true;
      store.handsFreeWake = false;
      store.conversationActive = false;
      await micStreamer.stop();
    } else {
      store.resumeHandsFreeAfterPtt = false;
      if (micStreamer.isActive && micStreamer.mode === "stream") {
        store.conversationActive = false;
        await micStreamer.stop();
      }
    }

    store.pttHolding = true;
    updateHomeViewInPlace(store);
    try {
      const started = await micStreamer.start("ptt");
      if (!started) {
        store.pttHolding = false;
        store.resumeHandsFreeAfterPtt = false;
        updateHomeViewInPlace(store);
      }
    } catch (err) {
      store.pttHolding = false;
      store.resumeHandsFreeAfterPtt = false;
      updateHomeViewInPlace(store);
      showToast(err.message, 4000);
    }
  });

  container.querySelector("#btn-handsfree-toggle")?.addEventListener("click", () => toggleHandsFreeWake());
  container.querySelector("#btn-hero-stop")?.addEventListener("click", () => {
    ctrl("interrupt");
    showToast("已停止播放");
  });

  const volSlider = container.querySelector("#vol-slider");
  const volLabel = container.querySelector("#vol-label");
  volSlider?.addEventListener("input", () => {
    if (volLabel) volLabel.textContent = `${volSlider.value}%`;
  });
  volSlider?.addEventListener("change", (e) => {
    ctrl("volume", Number(e.target.value) / 100);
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
    if (orbIcon) orbIcon.textContent = "⏳";
    if (orbLabel) orbLabel.textContent = "思考中...";
    if (orbSub) orbSub.textContent = "长按可随时打断";
  } else if (isSpeaking) {
    if (orbIcon) orbIcon.textContent = "🔊";
    if (orbLabel) orbLabel.textContent = `${role}正在回答`;
    if (orbSub) orbSub.textContent = "按住可随时打断重说";
  } else if (store.handsFreeWake) {
    if (orbIcon) orbIcon.textContent = "👂";
    if (orbLabel) orbLabel.textContent = `喊“${ww}”`;
    if (orbSub) orbSub.textContent = "免提唤醒已开 · 长按也可直接说";
  } else {
    if (orbIcon) orbIcon.textContent = "🎙️";
    if (orbLabel) orbLabel.textContent = "按住说话";
    if (orbSub) orbSub.textContent = "松开立即识别执行";
  }

  const hfBtn = document.getElementById("btn-handsfree-toggle");
  if (hfBtn) {
    hfBtn.classList.toggle("active", store.handsFreeWake);
    hfBtn.setAttribute("aria-pressed", store.handsFreeWake ? "true" : "false");
    const label = store.handsFreeWake ? `免提唤醒已开启（${ww}）` : `开启免提唤醒（${ww}）`;
    hfBtn.setAttribute("aria-label", label);
    hfBtn.title = label;
  }

  const volPct = Math.round(Number(store.playback?.volume ?? 0) * 100);
  const capPct = Math.round(Number(store.playback?.max_volume_cap ?? 0.7) * 100);
  const slider = document.getElementById("vol-slider");
  if (slider) {
    slider.max = String(capPct);
    slider.value = String(Math.min(volPct, capPct));
    slider.title = `音量 ${volPct}% · 护耳上限 ${capPct}%`;
  }
  const volLabel = document.getElementById("vol-label");
  if (volLabel) {
    volLabel.textContent = `${volPct}%`;
    volLabel.title = `护耳上限 ${capPct}%`;
  }
}
