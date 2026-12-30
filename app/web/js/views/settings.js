/** Tab 4: Compact status summary, grouped mobile settings with auto-save, and advanced modal. */

import { apiFetch, escapeHtml } from "/static/js/api.js?v=20261229d";

let cachedDevices = null;

function orDefault(value, fallback) {
  return value === null || value === undefined ? fallback : value;
}

const TIMEOUT_OPTIONS = [
  { value: 30, label: "30 秒" },
  { value: 60, label: "60 秒" },
  { value: 90, label: "90 秒" },
  { value: 120, label: "120 秒" },
  { value: 0, label: "持续（仅前台）" },
];

const THINKING_BUDGET_OPTIONS = [
  { value: 64, label: "简短（约 64 token）" },
  { value: 128, label: "适中（约 128 token）" },
  { value: 192, label: "较深入（约 192 token）" },
  { value: 256, label: "充分（约 256 token）" },
];

const POEM_PACE_OPTIONS = [
  { value: 1.7, label: "慢读启蒙（1.7 字/秒）" },
  { value: 1.85, label: "舒缓适中（1.85 字/秒）" },
  { value: 2.0, label: "偏快自然（2.0 字/秒）" },
];

function switchHtml(id, checked, label) {
  return `
    <label class="ui-switch" aria-label="${escapeHtml(label)}">
      <input type="checkbox" id="${id}" ${checked ? "checked" : ""} />
      <span class="ui-switch-track"><span class="ui-switch-thumb"></span></span>
    </label>
  `;
}

export async function renderSettingsView(container, ctx) {
  const { store, showToast, refreshSettings, enterDockMode, applySettings } = ctx;
  const s = store.settings || {};
  const h = store.health;
  const engines = (h && h.engines) || {};

  if (!cachedDevices) {
    try {
      cachedDevices = await apiFetch("/api/audio/devices");
    } catch (_) {
      cachedDevices = { outputs: [], inputs: [] };
    }
  }

  const rawOutputs = (cachedDevices && cachedDevices.outputs) || [];
  const hostRank = (api) => {
    const u = String(api || "").toUpperCase();
    if (u.includes("WASAPI")) return 3;
    if (u.includes("DIRECTSOUND")) return 2;
    if (u.includes("MME")) return 1;
    return 0;
  };
  const nonHfpOutputs = rawOutputs.filter((d) => d && !d.is_hfp_warning);
  // On Windows, PortAudio exposes MME (31-char truncated), DirectSound, WASAPI, and WDM-KS (stale BT pins).
  // Windows Sound Settings itself only lists WASAPI endpoints, so prefer WASAPI exclusively when available.
  const wasapiOutputs = nonHfpOutputs.filter((d) => String(d.hostapi || "").toUpperCase().includes("WASAPI"));
  const candidateOutputs = wasapiOutputs.length > 0 ? wasapiOutputs : nonHfpOutputs;
  const byName = new Map();
  for (const d of candidateOutputs) {
    const name = String(d.name || "").trim();
    if (!name) continue;
    if (name.includes("声音映射器") || name === "主声音驱动程序") continue;
    const prev = byName.get(name);
    if (!prev || hostRank(d.hostapi) > hostRank(prev.hostapi)) {
      byName.set(name, d);
    }
  }
  const outputs = Array.from(byName.values());
  const showHostApiTag = wasapiOutputs.length === 0;
  const targetOut = (s.resolved_output_device || s.output_device_name || "").toLowerCase();
  let matchedOutName = "";
  if (targetOut) {
    const exact = outputs.find((d) => d.name.toLowerCase() === targetOut);
    const partial = outputs.find((d) => d.name.toLowerCase().includes(targetOut));
    const matched = exact || partial;
    matchedOutName = matched ? matched.name : "";
  }

  const timeoutValue = Number(orDefault(s.continuous_conversation_timeout_sec, 60));
  const timeoutOptions = TIMEOUT_OPTIONS.some((o) => o.value === timeoutValue)
    ? TIMEOUT_OPTIONS
    : [...TIMEOUT_OPTIONS, { value: timeoutValue, label: `${timeoutValue} 秒` }].sort((a, b) => a.value - b.value);
  const continuousEnabled = s.continuous_conversation_enabled !== false;
  const deepThinkingEnabled = s.llm_disable_thinking === false;
  const thinkingBudgetValue = Number(orDefault(s.llm_thinking_budget_tokens, 128));
  const thinkingBudgetOptions = THINKING_BUDGET_OPTIONS.some((o) => o.value === thinkingBudgetValue)
    ? THINKING_BUDGET_OPTIONS
    : [...THINKING_BUDGET_OPTIONS, { value: thinkingBudgetValue, label: `约 ${thinkingBudgetValue} token` }].sort((a, b) => a.value - b.value);
  const poemPaceValue = Number(orDefault(s.poem_target_chars_per_sec, 1.85));
  const poemPaceOptions = POEM_PACE_OPTIONS.some((o) => Math.abs(o.value - poemPaceValue) < 0.005)
    ? POEM_PACE_OPTIONS
    : [...POEM_PACE_OPTIONS, { value: poemPaceValue, label: `${poemPaceValue} 字/秒` }].sort((a, b) => a.value - b.value);
  const ttsEngine = s.tts_engine || "qwen3";
  const llmModel = (engines.llm && engines.llm.available_models) || [];
  const resolvedModel = s.llm_model && s.llm_model !== "auto"
    ? s.llm_model
    : llmModel[0] || "自动探测";
  const llmOnline = Boolean(engines.llm && engines.llm.online);
  const llmReachable = Boolean(engines.llm && engines.llm.server_reachable);
  const llmDotClass = llmOnline ? "online" : llmReachable ? "warn" : "offline";
  const llmStatusText = llmOnline ? "就绪" : llmReachable ? "模型未加载" : "未连接";

  const closeExistingModal = () => {
    const existing = document.getElementById("settings-advanced-modal");
    if (existing) existing.remove();
  };
  closeExistingModal();

  async function patchSettings(patch, { onSuccess, onError } = {}) {
    try {
      const res = await apiFetch("/api/settings", { method: "PATCH", body: patch });
      if (res && res.settings) applySettings(res.settings);
      showToast("已自动保存", 1300);
      if (onSuccess) onSuccess(res.settings || patch);
      return true;
    } catch (err) {
      showToast(err.message || "保存失败", 3600);
      if (onError) onError();
      return false;
    }
  }

  function bindAutoText(el, key, { parse = (v) => v, delay = 480 } = {}) {
    if (!el) return;
    let timer = null;
    let savedRaw = el.value;
    const commit = async () => {
      if (timer) {
        clearTimeout(timer);
        timer = null;
      }
      if (el.value === savedRaw) return;
      const raw = el.value;
      const ok = await patchSettings({ [key]: parse(raw) }, {
        onError: () => {
          el.value = savedRaw;
        },
      });
      if (ok) savedRaw = raw;
    };
    el.addEventListener("input", () => {
      if (timer) clearTimeout(timer);
      timer = setTimeout(commit, delay);
    });
    el.addEventListener("change", commit);
    el.addEventListener("blur", commit);
  }

  function bindAutoSelect(el, key) {
    if (!el) return;
    el.addEventListener("change", async () => {
      const prev = el.dataset.savedValue || "";
      const next = el.value;
      el.dataset.savedValue = next;
      await patchSettings({ [key]: next }, {
        onError: () => {
          el.value = prev;
          el.dataset.savedValue = prev;
        },
      });
    });
  }

  function bindAutoSwitch(el, key, { onChange } = {}) {
    if (!el) return;
    el.addEventListener("change", async () => {
      const next = el.checked;
      el.disabled = true;
      const ok = await patchSettings({ [key]: next }, {
        onError: () => {
          el.checked = !next;
        },
      });
      el.disabled = false;
      if (ok && onChange) onChange(next);
    });
  }

  container.innerHTML = `
    <section class="card settings-status-card">
      <div class="card-header">
        <h2 class="card-title">本地引擎状态</h2>
        <div class="card-actions">
          <button class="btn sm" id="btn-refresh-health" type="button">刷新</button>
          <button class="btn sm primary" id="btn-open-advanced" type="button">编辑</button>
        </div>
      </div>
      <div class="status-summary">
        <div class="status-line" title="${escapeHtml((engines.llm && engines.llm.detail) || "")}">
          <span class="status-dot ${llmDotClass}"></span>
          <span class="status-label">大模型</span>
          <span class="status-value">${llmStatusText} · ${escapeHtml(resolvedModel)}</span>
        </div>
        <div class="status-line">
          <span class="status-dot ${engines.kws && engines.kws.ready ? "online" : "offline"}"></span>
          <span class="status-label">唤醒与端点</span>
          <span class="status-value">${engines.kws && engines.kws.ready ? "KWS 就绪" : "KWS 待就绪"} · ${engines.vad && engines.vad.ready ? "VAD 就绪" : "VAD 待就绪"}</span>
        </div>
        <div class="status-line">
          <span class="status-dot ${engines.asr && engines.asr.ready ? "online" : "offline"}"></span>
          <span class="status-label">语音识别</span>
          <span class="status-value">${engines.asr && engines.asr.ready ? "就绪" : "待就绪"} · SenseVoice</span>
        </div>
        <div class="status-line">
          <span class="status-dot ${engines.tts && engines.tts.ready ? "online" : "offline"}"></span>
          <span class="status-label">语音合成</span>
          <span class="status-value">${escapeHtml((engines.tts && engines.tts.name) || s.tts_engine || "TTS")} · ${engines.tts && engines.tts.ready ? "就绪" : "待就绪"}</span>
        </div>
      </div>
    </section>

    <section class="card settings-group">
      <div class="card-header">
        <h2 class="card-title">连续对话</h2>
      </div>
      <div class="setting-row">
        <div class="setting-row-main">
          <div class="setting-row-title">开启连续对话</div>
          <div class="setting-row-desc">唤醒或点按说完后继续聆听；说“退下吧”会关闭本模式并回到待唤醒</div>
        </div>
        ${switchHtml("set-continuous-enabled", continuousEnabled, "开启连续对话")}
      </div>
      <div class="setting-row" id="row-continuous-timeout">
        <div class="setting-row-main">
          <div class="setting-row-title">静默等待</div>
          <div class="setting-row-desc">回答结束后等待多久退回待唤醒</div>
        </div>
        <select class="settings-select" id="set-continuous-timeout" data-saved-value="${timeoutValue}">
          ${timeoutOptions.map((o) => `<option value="${o.value}" ${o.value === timeoutValue ? "selected" : ""}>${escapeHtml(o.label)}</option>`).join("")}
        </select>
      </div>
    </section>

    <section class="card settings-group">
      <div class="card-header">
        <h2 class="card-title">回答方式</h2>
      </div>
      <div class="setting-row">
        <div class="setting-row-main">
          <div class="setting-row-title">深度思考</div>
          <div class="setting-row-desc">开启后模型先推理再回答，时间推算和复杂问题更准；思考内容不会念出来，关闭响应更快</div>
        </div>
        ${switchHtml("set-deep-thinking", deepThinkingEnabled, "深度思考")}
      </div>
      <div class="setting-row" id="row-thinking-budget">
        <div class="setting-row-main">
          <div class="setting-row-title">思考长度上限</div>
          <div class="setting-row-desc">限制单次深度思考长度，超出后立即给出口语回答，避免久等无回应</div>
        </div>
        <select class="settings-select" id="set-thinking-budget" data-saved-value="${thinkingBudgetValue}">
          ${thinkingBudgetOptions.map((o) => `<option value="${o.value}" ${o.value === thinkingBudgetValue ? "selected" : ""}>${escapeHtml(o.label)}</option>`).join("")}
        </select>
      </div>
    </section>

    <section class="card settings-group">
      <div class="card-header">
        <h2 class="card-title">唤醒与称呼</h2>
      </div>
      <div class="setting-field">
        <label for="set-role-name">伴侣角色名</label>
        <input type="text" id="set-role-name" value="${escapeHtml(s.role_name || "白猫")}" />
      </div>
      <div class="setting-field">
        <label for="set-wake-word">语音唤醒词</label>
        <input type="text" id="set-wake-word" value="${escapeHtml(s.wake_word || "白猫白猫")}" />
      </div>
      <div class="setting-row-inline">
        <div class="setting-field">
          <label for="set-child-name">宝宝昵称</label>
          <input type="text" id="set-child-name" value="${escapeHtml(s.child_name || "宝宝")}" />
        </div>
        <div class="setting-field narrow">
          <label for="set-child-age">月龄</label>
          <input type="number" id="set-child-age" min="6" max="96" value="${Number(s.child_age_months || 24)}" />
        </div>
      </div>
    </section>

    <section class="card settings-group">
      <div class="card-header">
        <h2 class="card-title">声音与护耳</h2>
      </div>
      <div class="setting-field">
        <label for="set-output-device">音频输出设备</label>
        <select id="set-output-device" data-saved-value="${escapeHtml(s.output_device_name || "")}">
          <option value="">系统默认输出</option>
          ${outputs
            .map((d) => {
              const selected = matchedOutName && d.name === matchedOutName;
              const suffix = showHostApiTag && d.hostapi ? ` [${d.hostapi}]` : "";
              return `<option value="${escapeHtml(d.name)}" ${selected ? "selected" : ""}>
                ${escapeHtml(d.name + suffix)}
              </option>`;
            })
            .join("")}
        </select>
      </div>
      <div class="setting-row setting-row-slider">
        <div class="setting-row-main">
          <div class="setting-row-title">护耳硬音量上限 <span id="cap-val">${Math.round((s.max_volume_cap || 0.7) * 100)}%</span></div>
          <div class="setting-row-desc">任何播控都无法超过此安全阈值</div>
        </div>
        <input type="range" id="set-volume-cap" min="20" max="100" value="${Math.round((s.max_volume_cap || 0.7) * 100)}" />
      </div>
      <div class="setting-row">
        <div class="setting-row-main">
          <div class="setting-row-title">古诗朗诵语速</div>
          <div class="setting-row-desc">仅对古诗正文生效，自然对话保持原声不减速</div>
        </div>
        <select class="settings-select" id="set-poem-pace" data-saved-value="${poemPaceValue}">
          ${poemPaceOptions.map((o) => `<option value="${o.value}" ${Math.abs(o.value - poemPaceValue) < 0.005 ? "selected" : ""}>${escapeHtml(o.label)}</option>`).join("")}
        </select>
      </div>
      <div class="setting-row">
        <div class="setting-row-main">
          <div class="setting-row-title">PC 本地无线麦常驻监听</div>
          <div class="setting-row-desc">启用本地独立 2.4G 无线麦</div>
        </div>
        ${switchHtml("set-local-mic", Boolean(s.enable_local_mic), "启用本地无线麦")}
      </div>
      <div class="setting-field" id="row-local-mic-name">
        <label for="set-input-device">本地无线麦关键词（未接留空）</label>
        <input type="text" id="set-input-device" value="${escapeHtml(s.input_device_name || "")}" placeholder="例如：Wireless Mic / USB" />
      </div>
    </section>

    <section class="card settings-group">
      <div class="card-header">
        <h2 class="card-title">内容与记录</h2>
      </div>
      <div class="setting-row">
        <div class="setting-row-main">
          <div class="setting-row-title">自动保存宝宝原声</div>
          <div class="setting-row-desc">宝宝开口匹配古诗时自动保存 WAV</div>
        </div>
        ${switchHtml("set-auto-clips", s.auto_save_utterance_clips !== false, "自动保存宝宝原声")}
      </div>
      <div class="setting-row">
        <div class="setting-row-main">
          <div class="setting-row-title">联网补齐曲库</div>
          <div class="setting-row-desc">本地未命中时自动搜索并缓存 B 站儿童音频</div>
        </div>
        ${switchHtml("set-bilibili-search", s.enable_bilibili_search !== false, "联网补齐曲库")}
      </div>
    </section>

    <section class="card settings-group">
      <div class="card-header">
        <h2 class="card-title">旧手机纯黑常驻底座</h2>
      </div>
      <div class="setting-row-desc" style="margin-bottom:12px;">
        将闲置手机插电放在桌面，开启后屏幕保持常亮并实时把 16kHz 音频推给 PC 跑“${escapeHtml(s.wake_word || "白猫白猫")}”全天候唤醒。
      </div>
      <button class="btn primary" id="btn-enter-dock" type="button" style="width:100%;">启动纯黑桌面收音底座模式</button>
    </section>
  `;

  const refreshHealthBtn = container.querySelector("#btn-refresh-health");
  if (refreshHealthBtn) {
    refreshHealthBtn.addEventListener("click", async () => {
      cachedDevices = null;
      await refreshSettings();
      showToast("状态已刷新");
    });
  }

  const enterDockBtn = container.querySelector("#btn-enter-dock");
  if (enterDockBtn) enterDockBtn.addEventListener("click", () => enterDockMode());

  const timeoutRow = container.querySelector("#row-continuous-timeout");
  const timeoutSelect = container.querySelector("#set-continuous-timeout");
  const applyContinuousEnabledUi = (enabled) => {
    if (timeoutSelect) timeoutSelect.disabled = !enabled;
    if (timeoutRow) timeoutRow.classList.toggle("is-disabled", !enabled);
  };
  applyContinuousEnabledUi(continuousEnabled);

  bindAutoSwitch(container.querySelector("#set-continuous-enabled"), "continuous_conversation_enabled", {
    onChange: applyContinuousEnabledUi,
  });

  const thinkingSwitch = container.querySelector("#set-deep-thinking");
  const thinkingBudgetRow = container.querySelector("#row-thinking-budget");
  const thinkingBudgetSelect = container.querySelector("#set-thinking-budget");
  const applyDeepThinkingUi = (enabled) => {
    if (thinkingBudgetSelect) thinkingBudgetSelect.disabled = !enabled;
    if (thinkingBudgetRow) thinkingBudgetRow.classList.toggle("is-disabled", !enabled);
  };
  applyDeepThinkingUi(deepThinkingEnabled);

  if (thinkingSwitch) {
    thinkingSwitch.addEventListener("change", async () => {
      const nextEnabled = thinkingSwitch.checked;
      thinkingSwitch.disabled = true;
      const ok = await patchSettings(
        { llm_disable_thinking: !nextEnabled },
        {
          onError: () => {
            thinkingSwitch.checked = !nextEnabled;
          },
        },
      );
      thinkingSwitch.disabled = false;
      if (ok) applyDeepThinkingUi(nextEnabled);
    });
  }

  if (thinkingBudgetSelect) {
    thinkingBudgetSelect.addEventListener("change", async () => {
      const prev = thinkingBudgetSelect.dataset.savedValue || "128";
      const next = thinkingBudgetSelect.value;
      thinkingBudgetSelect.dataset.savedValue = next;
      await patchSettings({ llm_thinking_budget_tokens: Number(next) }, {
        onError: () => {
          thinkingBudgetSelect.value = prev;
          thinkingBudgetSelect.dataset.savedValue = prev;
        },
      });
    });
  }

  if (timeoutSelect) {
    timeoutSelect.addEventListener("change", async () => {
      const prev = timeoutSelect.dataset.savedValue || "60";
      const next = timeoutSelect.value;
      timeoutSelect.dataset.savedValue = next;
      await patchSettings({ continuous_conversation_timeout_sec: Number(next) }, {
        onError: () => {
          timeoutSelect.value = prev;
          timeoutSelect.dataset.savedValue = prev;
        },
      });
    });
  }

  bindAutoText(container.querySelector("#set-role-name"), "role_name");
  bindAutoText(container.querySelector("#set-wake-word"), "wake_word");
  bindAutoText(container.querySelector("#set-child-name"), "child_name");
  bindAutoText(container.querySelector("#set-child-age"), "child_age_months", {
    parse: (v) => Number(v),
  });
  bindAutoText(container.querySelector("#set-input-device"), "input_device_name");
  bindAutoSelect(container.querySelector("#set-output-device"), "output_device_name");

  const poemPaceSelect = container.querySelector("#set-poem-pace");
  if (poemPaceSelect) {
    poemPaceSelect.addEventListener("change", async () => {
      const prev = poemPaceSelect.dataset.savedValue || "1.85";
      const next = poemPaceSelect.value;
      poemPaceSelect.dataset.savedValue = next;
      await patchSettings({ poem_target_chars_per_sec: Number(next) }, {
        onError: () => {
          poemPaceSelect.value = prev;
          poemPaceSelect.dataset.savedValue = prev;
        },
      });
    });
  }

  bindAutoSwitch(container.querySelector("#set-local-mic"), "enable_local_mic");
  bindAutoSwitch(container.querySelector("#set-auto-clips"), "auto_save_utterance_clips");
  bindAutoSwitch(container.querySelector("#set-bilibili-search"), "enable_bilibili_search");

  const capInput = container.querySelector("#set-volume-cap");
  const capVal = container.querySelector("#cap-val");
  let capSaved = Number((capInput && capInput.value) || 70);
  if (capInput) {
    capInput.addEventListener("input", () => {
      if (capVal) capVal.textContent = `${capInput.value}%`;
    });
    capInput.addEventListener("change", async () => {
      const prev = capSaved;
      const next = Number(capInput.value);
      capSaved = next;
      await patchSettings({ max_volume_cap: next / 100 }, {
        onError: () => {
          capSaved = prev;
          capInput.value = String(prev);
          if (capVal) capVal.textContent = `${prev}%`;
        },
      });
    });
  }

  function openAdvancedModal() {
    closeExistingModal();
    const cur = store.settings || {};
    const curTtsEngine = cur.tts_engine || "qwen3";
    const overlay = document.createElement("div");
    overlay.id = "settings-advanced-modal";
    overlay.className = "modal-backdrop";
    overlay.innerHTML = `
      <div class="modal-card" role="dialog" aria-modal="true" aria-label="高级设置">
        <div class="modal-head">
          <h2 class="modal-title">高级设置</h2>
          <button class="modal-close" id="adv-close" type="button" aria-label="关闭">×</button>
        </div>
        <div class="modal-body">
          <div class="setting-field">
            <label for="adv-llm-url">LM Studio API 地址</label>
            <input type="url" id="adv-llm-url" value="${escapeHtml(cur.llm_base_url || "http://127.0.0.1:1234/v1")}" />
          </div>
          <div class="setting-field">
            <label for="adv-llm-model">LLM 模型名</label>
            <input type="text" id="adv-llm-model" value="${escapeHtml(cur.llm_model || "auto")}" />
            <div class="field-hint">填 auto 可自动探测已加载模型</div>
          </div>
          <div class="setting-field">
            <label for="adv-tts-engine">TTS 语音引擎</label>
            <select id="adv-tts-engine" data-saved-value="${escapeHtml(curTtsEngine)}">
              <option value="qwen3" ${curTtsEngine === "qwen3" ? "selected" : ""}>Qwen3-TTS-0.6B 本机进程内（Windows GPU）</option>
              <option value="qwen3_api" ${curTtsEngine === "qwen3_api" ? "selected" : ""}>Qwen3-TTS 局域网/本地 API（Mac 推荐）</option>
              <option value="cosyvoice" ${curTtsEngine === "cosyvoice" ? "selected" : ""}>CosyVoice2 本地服务（克隆家长声线）</option>
              <option value="system" ${curTtsEngine === "system" ? "selected" : ""}>系统自带语音（兜底）</option>
            </select>
          </div>
          <div class="setting-field" id="adv-qwen3-api-field" style="${curTtsEngine === "qwen3_api" ? "" : "display:none;"}">
            <label for="adv-qwen3-api-url">Qwen3-TTS API 地址</label>
            <input type="url" id="adv-qwen3-api-url" value="${escapeHtml(cur.qwen3_tts_api_url || "http://127.0.0.1:50080")}" placeholder="例如：http://192.168.1.10:50080" />
            <div class="field-hint">在 GPU 机器运行 python -m app.ai.tts.server --host 0.0.0.0 --port 50080</div>
          </div>
          <div class="setting-field" id="adv-qwen3-voice-field" style="${curTtsEngine === "qwen3" || curTtsEngine === "qwen3_api" ? "" : "display:none;"}">
            <label for="adv-qwen3-voice">Qwen3-TTS 音色</label>
            <div class="input-row">
              <select id="adv-qwen3-voice" data-saved-value="${escapeHtml(cur.qwen3_tts_voice || "serena")}">
                <option value="serena" ${(cur.qwen3_tts_voice || "serena").toLowerCase() === "serena" ? "selected" : ""}>Serena（温柔舒缓女声）</option>
                <option value="vivian" ${(cur.qwen3_tts_voice || "").toLowerCase() === "vivian" ? "selected" : ""}>Vivian（清亮灵动女声）</option>
                <option value="sohee" ${(cur.qwen3_tts_voice || "").toLowerCase() === "sohee" ? "selected" : ""}>Sohee（柔和温婉女声）</option>
                <option value="uncle_fu" ${(cur.qwen3_tts_voice || "").toLowerCase() === "uncle_fu" ? "selected" : ""}>Uncle Fu（醇厚沉稳男声）</option>
                <option value="dylan" ${(cur.qwen3_tts_voice || "").toLowerCase() === "dylan" ? "selected" : ""}>Dylan（自然阳光男声）</option>
                <option value="eric" ${(cur.qwen3_tts_voice || "").toLowerCase() === "eric" ? "selected" : ""}>Eric（亲切活泼男声）</option>
              </select>
              <button class="btn sm" id="adv-test-tts" type="button">试听</button>
            </div>
          </div>
          <div class="modal-actions">
            <button class="btn" id="adv-test-llm" type="button">测试连接</button>
            <button class="btn primary" id="adv-done" type="button">完成</button>
          </div>
        </div>
      </div>
    `;
    document.body.appendChild(overlay);

    const remove = () => overlay.remove();
    overlay.addEventListener("click", (e) => {
      if (e.target === overlay) remove();
    });
    const advCloseBtn = overlay.querySelector("#adv-close");
    if (advCloseBtn) advCloseBtn.addEventListener("click", remove);
    const advDoneBtn = overlay.querySelector("#adv-done");
    if (advDoneBtn) advDoneBtn.addEventListener("click", remove);

    bindAutoText(overlay.querySelector("#adv-llm-url"), "llm_base_url");
    bindAutoText(overlay.querySelector("#adv-llm-model"), "llm_model");

    const engineEl = overlay.querySelector("#adv-tts-engine");
    const apiUrlEl = overlay.querySelector("#adv-qwen3-api-url");
    const apiField = overlay.querySelector("#adv-qwen3-api-field");
    const voiceEl = overlay.querySelector("#adv-qwen3-voice");
    const voiceField = overlay.querySelector("#adv-qwen3-voice-field");
    bindAutoSelect(engineEl, "tts_engine");
    bindAutoText(apiUrlEl, "qwen3_tts_api_url");
    if (engineEl) {
      engineEl.addEventListener("change", () => {
        if (apiField) apiField.style.display = engineEl.value === "qwen3_api" ? "" : "none";
        if (voiceField) {
          voiceField.style.display =
            engineEl.value === "qwen3" || engineEl.value === "qwen3_api" ? "" : "none";
        }
      });
    }
    bindAutoSelect(voiceEl, "qwen3_tts_voice");

    const testLlmBtn = overlay.querySelector("#adv-test-llm");
    if (testLlmBtn) {
      testLlmBtn.addEventListener("click", async (e) => {
        const btn = e.currentTarget;
        btn.disabled = true;
        const prev = btn.textContent;
        btn.textContent = "测试中...";
        try {
          const res = await apiFetch("/api/settings/test-llm", { method: "POST" });
          if (res.online) showToast(`连通成功（${res.latency_ms}ms）：${res.sample_reply}`, 4000);
          else showToast(res.error || "连接失败", 4000);
        } catch (err) {
          showToast(err.message, 4000);
        } finally {
          btn.disabled = false;
          btn.textContent = prev;
        }
      });
    }

    const testTtsBtn = overlay.querySelector("#adv-test-tts");
    if (testTtsBtn) {
      testTtsBtn.addEventListener("click", async (e) => {
        const btn = e.currentTarget;
        btn.disabled = true;
        btn.textContent = "试听中...";
        try {
          await patchSettings({
            tts_engine: (engineEl && engineEl.value) || "qwen3",
            qwen3_tts_voice: (voiceEl && voiceEl.value) || "serena",
          });
          const res = await apiFetch("/api/settings/test-tts", { method: "POST" });
          showToast(`试听成功：${res.actual_detail || res.engine} (${res.elapsed_ms}ms)`, 3000);
        } catch (err) {
          showToast(err.message || "试听失败", 3500);
        } finally {
          btn.disabled = false;
          btn.textContent = "试听";
        }
      });
    }
  }

  const openAdvancedBtn = container.querySelector("#btn-open-advanced");
  if (openAdvancedBtn) openAdvancedBtn.addEventListener("click", openAdvancedModal);
}
