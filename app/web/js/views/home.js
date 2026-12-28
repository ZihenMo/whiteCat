/** Tab 1: Giant Circular Voice Orb (race-free PTT + hands-free wake), ripples, hidden text toggle, & Now Playing. */

import { apiFetch, categoryLabel, escapeHtml, formatSeconds } from "/static/js/api.js";
import { MicStreamer } from "/static/js/audio_capture.js";

let _ctxRef = null;
let _windowReleaseBound = false;
let _resumeHandsFreeAfterPtt = false;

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
  // Force reflow to replay animation
  void stage.offsetWidth;
  stage.classList.add("woken");
  setTimeout(() => stage.classList.remove("woken"), 1000);
}

function repeatLabel(mode) {
  if (mode === "repeat_one") return "🔂 单曲循环";
  if (mode === "list_loop") return "🔁 列表循环";
  return "➡️ 不循环";
}

async function _handleGlobalPointerRelease() {
  if (!_ctxRef) return;
  const { store, micStreamer } = _ctxRef;
  if (!store.pttHolding) return;
  store.pttHolding = false;
  updateHomeViewInPlace(store);
  await micStreamer.stop();
  if (_resumeHandsFreeAfterPtt) {
    _resumeHandsFreeAfterPtt = false;
    try {
      const ok = await micStreamer.start("stream");
      store.handsFreeWake = Boolean(ok);
    } catch (_) {
      store.handsFreeWake = false;
    }
    updateHomeViewInPlace(store);
  }
}

export function mountHomeView(container, ctx) {
  _ctxRef = ctx;
  const { store, micStreamer, showToast, refreshLibrary, toggleHandsFreeWake } = ctx;
  const micOk = MicStreamer.isSupported();
  const role = store.settings.role_name || "白猫";
  const ww = store.settings.wake_word || "白猫白猫";

  container.innerHTML = `
    <section class="card voice-hero">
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

      <div class="voice-mode-bar">
        <button class="btn sm" id="btn-handsfree-toggle" type="button">
          👂 免提唤醒“${escapeHtml(ww)}”
        </button>
        <button class="btn sm danger" id="btn-hero-stop" type="button">
          ⏹️ 停止打断
        </button>
        <button class="btn sm" id="btn-toggle-text" type="button">
          ⌨️ 文字输入
        </button>
      </div>

      ${
        !micOk
          ? `<div class="notice" style="width:100%;">当前为 HTTP 访问，浏览器限制网页调用麦克风。请改用 <strong>https://win-desk.local:8443</strong>，或点上方「⌨️ 文字输入」。</div>`
          : ""
      }

      <div id="live-feed" class="live-feed hidden">
        <div id="feed-transcript-row" class="hidden"><span class="muted">识别：</span><span id="feed-transcript"></span></div>
        <div id="feed-reply-row" class="hidden"><span class="muted" id="feed-role">${escapeHtml(role)}：</span><strong id="feed-reply"></strong></div>
      </div>

      <div id="text-drawer" class="text-drawer ${store.showTextInput ? "" : "hidden"}">
        <div class="input-row">
          <input type="text" id="text-cmd-input" placeholder="输入问题或指令：如 2岁宝宝发脾气怎么办 / 放小燕子 / 念咏鹅" />
          <button class="btn primary" id="btn-send-cmd" type="button">发送</button>
        </div>
        <div class="chip-row">
          <button class="chip" data-cmd="开始磨耳朵">开始磨耳朵</button>
          <button class="chip" data-cmd="再听一遍">再听一遍</button>
          <button class="chip" data-cmd="鹅鹅鹅">模拟宝宝：鹅鹅鹅</button>
          <button class="chip" data-cmd="念咏鹅">朗诵咏鹅</button>
          <button class="chip" data-cmd="声音小一点">声音小一点</button>
        </div>
      </div>
    </section>

    <section class="card">
      <div class="card-header">
        <h2 class="card-title">正在播放</h2>
        <div id="np-badges" style="display:flex;gap:6px;align-items:center;"></div>
      </div>

      <div class="now-playing-title" id="np-title">当前空闲</div>
      <div class="muted" id="np-sub"></div>
      <div class="muted hidden" id="np-lyrics" style="margin-top:8px;font-size:13px;line-height:1.6;"></div>

      <div class="progress-track"><div class="progress-fill" id="np-progress"></div></div>
      <div class="progress-times">
        <span id="np-pos">0:00</span>
        <span id="np-dur">--:--</span>
      </div>

      <div class="controls-row">
        <button class="btn icon-btn" id="btn-prev" title="上一首">⏮️</button>
        <button class="btn primary icon-btn lg" id="btn-toggle-play" title="播放/暂停">▶️</button>
        <button class="btn icon-btn" id="btn-next" title="下一首">⏭️</button>
        <button class="btn icon-btn" id="btn-replay" title="再听一遍">🔁</button>
        <button class="btn danger icon-btn" id="btn-interrupt" title="彻底停止">⏹️</button>
      </div>

      <div style="display:flex;gap:8px;margin-top:12px;flex-wrap:wrap;">
        <button class="btn sage sm" id="btn-play-weekly">🎧 播本周清单</button>
        <button class="btn sm" id="btn-repeat-mode">➡️ 不循环</button>
        <button class="btn sm hidden" id="btn-switch-mode"></button>
      </div>

      <div class="volume-row">
        <span>🔈</span>
        <input type="range" id="vol-slider" min="5" max="70" value="50" />
        <span class="muted" id="vol-label" style="min-width:86px;text-align:right;">50% / 上限70%</span>
      </div>
    </section>
  `;

  async function ctrl(action, value = undefined) {
    try {
      await apiFetch("/api/playback/control", { method: "POST", body: { action, value } });
    } catch (err) {
      showToast(err.message);
    }
  }

  // Bind global release listeners ONCE so releasing finger anywhere always stops recording!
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

    // If hands-free wake streaming was active, pause it during direct PTT and restore after
    if (store.handsFreeWake) {
      _resumeHandsFreeAfterPtt = true;
      store.handsFreeWake = false;
      await micStreamer.stop();
    } else {
      _resumeHandsFreeAfterPtt = false;
    }

    store.pttHolding = true;
    updateHomeViewInPlace(store);
    try {
      const started = await micStreamer.start("ptt");
      if (!started) {
        // User already released while getUserMedia() was opening
        store.pttHolding = false;
        updateHomeViewInPlace(store);
      }
    } catch (err) {
      store.pttHolding = false;
      _resumeHandsFreeAfterPtt = false;
      updateHomeViewInPlace(store);
      showToast(err.message, 4000);
    }
  });

  container.querySelector("#btn-handsfree-toggle")?.addEventListener("click", () => toggleHandsFreeWake());
  container.querySelector("#btn-hero-stop")?.addEventListener("click", () => {
    ctrl("interrupt");
    showToast("已停止播放");
  });

  container.querySelector("#btn-toggle-text")?.addEventListener("click", () => {
    store.showTextInput = !store.showTextInput;
    const drawer = container.querySelector("#text-drawer");
    drawer?.classList.toggle("hidden", !store.showTextInput);
    if (store.showTextInput) {
      container.querySelector("#text-cmd-input")?.focus();
    }
  });

  // Playback controls
  container.querySelector("#btn-prev")?.addEventListener("click", () => ctrl("prev"));
  container.querySelector("#btn-next")?.addEventListener("click", () => ctrl("next"));
  container.querySelector("#btn-replay")?.addEventListener("click", () => ctrl("replay"));
  container.querySelector("#btn-interrupt")?.addEventListener("click", () => {
    ctrl("interrupt");
    showToast("已停止播放");
  });
  container.querySelector("#btn-toggle-play")?.addEventListener("click", () => {
    const st = store.playback.status;
    if (st === "playing") ctrl("pause");
    else if (st === "paused") ctrl("resume");
    else ctrl("play_weekly");
  });
  container.querySelector("#btn-play-weekly")?.addEventListener("click", () => ctrl("play_weekly"));
  container.querySelector("#btn-repeat-mode")?.addEventListener("click", () => {
    const curMode = store.playback.repeat_mode || "off";
    const nextMode = curMode === "off" ? "repeat_one" : curMode === "repeat_one" ? "list_loop" : "repeat_off";
    ctrl(nextMode);
    const labelMap = { repeat_one: "已切为单曲循环", list_loop: "已切为列表循环", repeat_off: "已关闭循环（播完即停）" };
    showToast(labelMap[nextMode]);
  });

  container.querySelector("#btn-switch-mode")?.addEventListener("click", async () => {
    const cur = store.playback.current_track;
    if (!cur) return;
    const targetMode = store.playback.mode === "tts_recite" ? "audio" : "tts";
    try {
      await apiFetch(`/api/tracks/${cur.id}/play`, { method: "POST", body: { prefer_mode: targetMode } });
    } catch (err) {
      showToast(err.message);
    }
  });

  container.querySelector("#vol-slider")?.addEventListener("change", (e) => {
    ctrl("volume", Number(e.target.value) / 100);
  });

  // Text command drawer
  async function sendCmd(text) {
    const clean = text.trim();
    if (!clean) return;
    try {
      const res = await apiFetch("/api/command", { method: "POST", body: { text: clean } });
      if (res.action === "search_cached_and_played") {
        showToast(`已从 B站缓存并播放：《${res.track?.title || clean}》`);
        refreshLibrary();
      }
    } catch (err) {
      showToast(err.message);
    }
  }

  const inputEl = container.querySelector("#text-cmd-input");
  container.querySelector("#btn-send-cmd")?.addEventListener("click", () => {
    sendCmd(inputEl.value);
    inputEl.value = "";
  });
  inputEl?.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      sendCmd(inputEl.value);
      inputEl.value = "";
    }
  });
  container.querySelectorAll(".chip[data-cmd]").forEach((chip) => {
    chip.addEventListener("click", () => sendCmd(chip.dataset.cmd || ""));
  });

  updateHomeViewInPlace(store);
}

/** Surgical DOM update so holding the giant circular voice orb NEVER loses pointer events. */
export function updateHomeViewInPlace(store) {
  const stage = document.getElementById("orb-stage");
  if (!stage) return;

  const pb = store.playback;
  const cur = pb.current_track;
  const role = store.settings.role_name || "白猫";
  const ww = store.settings.wake_word || "白猫白猫";

  // 1. Update circular orb state & label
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
    if (orbIcon) orbIcon.textContent = "✨";
    if (orbLabel) orbLabel.textContent = "已唤醒，请说";
    if (orbSub) orbSub.textContent = "说完停顿一下自动识别";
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
    hfBtn.classList.toggle("sage", store.handsFreeWake);
    hfBtn.textContent = store.handsFreeWake ? `👂 免提唤醒已开启（${ww}）` : `👂 开启免提唤醒“${ww}”`;
  }

  // 2. Live dialogue feed
  const feedEl = document.getElementById("live-feed");
  const tRow = document.getElementById("feed-transcript-row");
  const rRow = document.getElementById("feed-reply-row");
  if (feedEl) {
    const hasAny = Boolean(store.lastTranscript || store.lastReply);
    feedEl.classList.toggle("hidden", !hasAny);
    if (tRow) {
      tRow.classList.toggle("hidden", !store.lastTranscript);
      const tSpan = document.getElementById("feed-transcript");
      if (tSpan) tSpan.textContent = store.lastTranscript;
    }
    if (rRow) {
      rRow.classList.toggle("hidden", !store.lastReply);
      const roleSpan = document.getElementById("feed-role");
      const rSpan = document.getElementById("feed-reply");
      if (roleSpan) roleSpan.textContent = `${role}：`;
      if (rSpan) rSpan.textContent = store.lastReply;
    }
  }

  // 3. Now Playing card
  const badgesEl = document.getElementById("np-badges");
  if (badgesEl) {
    badgesEl.innerHTML = cur
      ? `<span class="badge ${cur.category}">${categoryLabel(cur.category)}</span>
         <span class="badge">${pb.mode === "tts_recite" ? "语音朗读" : "原声音频"}</span>`
      : "";
  }
  const titleEl = document.getElementById("np-title");
  if (titleEl) titleEl.textContent = cur ? cur.title : "当前空闲";

  const subEl = document.getElementById("np-sub");
  if (subEl) {
    subEl.textContent = cur
      ? `${cur.author ? `${cur.author} · ` : ""}已磨耳朵 ${cur.play_count || 0} 遍`
      : `本周主听清单共 ${store.weekly.length} 首`;
  }

  const lyricsEl = document.getElementById("np-lyrics");
  if (lyricsEl) {
    lyricsEl.classList.toggle("hidden", !(cur && cur.lyrics_text));
    if (cur && cur.lyrics_text) lyricsEl.textContent = cur.lyrics_text;
  }

  const pct = pb.duration_sec > 0 ? Math.min(100, (pb.position_sec / pb.duration_sec) * 100) : 0;
  const progEl = document.getElementById("np-progress");
  if (progEl) progEl.style.width = `${pct}%`;
  const posEl = document.getElementById("np-pos");
  if (posEl) posEl.textContent = formatSeconds(pb.position_sec);
  const durEl = document.getElementById("np-dur");
  if (durEl) durEl.textContent = pb.duration_sec > 0 ? formatSeconds(pb.duration_sec) : "--:--";

  const togglePlayBtn = document.getElementById("btn-toggle-play");
  if (togglePlayBtn) togglePlayBtn.textContent = pb.status === "playing" ? "⏸️" : "▶️";

  const repBtn = document.getElementById("btn-repeat-mode");
  if (repBtn) repBtn.textContent = repeatLabel(pb.repeat_mode || "off");

  const switchBtn = document.getElementById("btn-switch-mode");
  if (switchBtn) {
    const showSwitch = Boolean(cur && cur.category === "poem");
    switchBtn.classList.toggle("hidden", !showSwitch);
    if (showSwitch) {
      switchBtn.textContent = pb.mode === "tts_recite" ? "🎵 切音频版" : "🗣️ 切慢速朗读";
    }
  }

  const volPct = Math.round((pb.volume || 0) * 100);
  const capPct = Math.round((pb.max_volume_cap || 0.7) * 100);
  const slider = document.getElementById("vol-slider");
  if (slider) {
    slider.max = String(capPct);
    slider.value = String(Math.min(volPct, capPct));
  }
  const volLabel = document.getElementById("vol-label");
  if (volLabel) volLabel.textContent = `${volPct}% / 上限${capPct}%`;
}
