/** Tab 4: Device Lock, LM Studio (Qwen4-35B-A3b) Health, Ear-Safe Settings, and OLED Dock Mode. */

import { apiFetch, escapeHtml } from "/static/js/api.js";

let cachedDevices = null;

export async function renderSettingsView(container, ctx) {
  const { store, showToast, refreshSettings, enterDockMode } = ctx;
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
  // Filter out 8kHz HFP degraded devices and deduplicate by name (prefer WASAPI > DirectSound > MME)
  const hostRank = (api) => {
    const u = String(api || "").toUpperCase();
    if (u.includes("WASAPI")) return 3;
    if (u.includes("DIRECTSOUND")) return 2;
    if (u.includes("MME")) return 1;
    return 0;
  };
  const byName = new Map();
  for (const d of rawOutputs) {
    if (d.is_hfp_warning) continue;
    const prev = byName.get(d.name);
    if (!prev || hostRank(d.hostapi) > hostRank(prev.hostapi)) {
      byName.set(d.name, d);
    }
  }
  const outputs = Array.from(byName.values());
  const targetOut = (s.resolved_output_device || s.output_device_name || "").toLowerCase();
  let matchedOutName = "";
  if (targetOut) {
    const exact = outputs.find((d) => d.name.toLowerCase() === targetOut);
    const partial = outputs.find((d) => d.name.toLowerCase().includes(targetOut));
    matchedOutName = (exact || partial)?.name || "";
  }

  container.innerHTML = `
    <section class="card">
      <div class="card-header">
        <h2 class="card-title">🩺 本地引擎运行状态（纯 CPU 语音 · 0 显存抢占）</h2>
        <button class="btn sm" id="btn-refresh-health">刷新</button>
      </div>
      <div class="list">
        <div class="list-item">
          <div class="list-item-main">
            <div class="list-item-title">本地大模型（Strata / LM Studio，与 OpenCode 共用）</div>
            <div class="list-item-sub">
              ${escapeHtml(engines.llm?.base_url || s.llm_base_url || "")}
              · 可用模型：${(engines.llm?.available_models || []).join(", ") || "未检测到"}
            </div>
          </div>
          <div class="list-item-actions">
            <span class="badge ${engines.llm?.online ? "song" : "danger"}">${engines.llm?.online ? "在线" : "离线"}</span>
            <button class="btn sm" id="btn-test-llm">测速</button>
          </div>
        </div>
        <div class="list-item">
          <div class="list-item-main">
            <div class="list-item-title">唤醒词（KWS）& 端点检测（VAD）</div>
            <div class="list-item-sub">${escapeHtml(engines.kws?.detail || "-")} · ${escapeHtml(engines.vad?.detail || "-")}</div>
          </div>
          <span class="badge ${engines.kws?.ready ? "song" : ""}">${engines.kws?.ready ? "CPU 就绪" : "待下载模型"}</span>
        </div>
        <div class="list-item">
          <div class="list-item-main">
            <div class="list-item-title">语音识别（SenseVoice-Small）</div>
            <div class="list-item-sub">${escapeHtml(engines.asr?.detail || "-")}</div>
          </div>
          <span class="badge ${engines.asr?.ready ? "song" : ""}">${engines.asr?.ready ? "CPU 就绪" : "待下载模型"}</span>
        </div>
        <div class="list-item">
          <div class="list-item-main">
            <div class="list-item-title">语音合成（TTS）</div>
            <div class="list-item-sub">${escapeHtml(engines.tts?.name || "-")} · ${escapeHtml(engines.tts?.detail || "-")}</div>
          </div>
          <span class="badge ${engines.tts?.ready ? "song" : ""}">就绪</span>
        </div>
      </div>
    </section>

    <section class="card">
      <div class="card-header">
        <h2 class="card-title">🌙 旧手机纯黑前台常驻收音底座</h2>
      </div>
      <div class="muted" style="margin-bottom:12px;">
        将闲置手机插电放在桌面，开启后屏幕变纯黑防烧屏并保持常亮（Wake Lock），实时通过局域网把 16kHz 音频推给 PC 跑“${escapeHtml(s.wake_word || "白猫白猫")}”全天候唤醒，无需购买麦克风即可测试。
      </div>
      <button class="btn primary" id="btn-enter-dock" style="width:100%;">启动纯黑桌面收音底座模式</button>
    </section>

    <section class="card">
      <div class="card-header">
        <h2 class="card-title">🎛️ 音频物理隔离与伴侣配置</h2>
      </div>
      <form id="settings-form" class="form-grid two-col">
        <div class="field">
          <label>音频输出设备（锁死 JBL Pulse 3 立体声，避开 Hands-Free）</label>
          <select name="output_device_name">
            <option value="">系统默认输出</option>
            ${outputs
              .map((d) => {
                const selected = matchedOutName && d.name === matchedOutName;
                return `<option value="${escapeHtml(d.name)}" ${selected ? "selected" : ""}>
                  ${escapeHtml(d.name)} [${escapeHtml(d.hostapi)}]
                </option>`;
              })
              .join("")}
          </select>
        </div>

        <div class="field">
          <label>护耳硬音量上限：<span id="cap-val">${Math.round((s.max_volume_cap || 0.7) * 100)}%</span></label>
          <input type="range" name="max_volume_cap" min="20" max="100" value="${Math.round((s.max_volume_cap || 0.7) * 100)}" />
        </div>

        <div class="field">
          <label>伴侣角色名</label>
          <input type="text" name="role_name" value="${escapeHtml(s.role_name || "白猫")}" />
        </div>

        <div class="field">
          <label>语音唤醒词（支持中文自定义）</label>
          <input type="text" name="wake_word" value="${escapeHtml(s.wake_word || "白猫白猫")}" />
        </div>

        <div class="field">
          <label>宝宝昵称</label>
          <input type="text" name="child_name" value="${escapeHtml(s.child_name || "宝宝")}" />
        </div>

        <div class="field">
          <label>宝宝月龄</label>
          <input type="number" name="child_age_months" min="6" max="84" value="${Number(s.child_age_months || 24)}" />
        </div>

        <div class="field">
          <label>LM Studio API 地址</label>
          <input type="url" name="llm_base_url" value="${escapeHtml(s.llm_base_url || "http://127.0.0.1:1234/v1")}" />
        </div>

        <div class="field">
          <label>LLM 模型名（auto 自动探测已加载的 Qwen4-35B-A3b）</label>
          <input type="text" name="llm_model" value="${escapeHtml(s.llm_model || "auto")}" />
        </div>

        <div class="field">
          <label>TTS 语音引擎（均 0 显存占用）</label>
          <select name="tts_engine" id="sel-tts-engine">
            <option value="sherpa" ${s.tts_engine === "sherpa" ? "selected" : ""}>Kokoro v1.1-zh 本地神经语音（推荐 · 0ms 切换男女声 · 0 联网超时）</option>
            <option value="edge" ${s.tts_engine === "edge" ? "selected" : ""}>Edge-TTS 在线神经语音（需直连微软 WebSocket，代理拦截会自动回退）</option>
            <option value="cosyvoice" ${s.tts_engine === "cosyvoice" ? "selected" : ""}>CosyVoice2 本地服务（克隆家长声线）</option>
            <option value="system" ${s.tts_engine === "system" ? "selected" : ""}>系统自带语音（兜底）</option>
          </select>
        </div>

        <div class="field" id="field-kokoro-voice" style="${(s.tts_engine || "sherpa") === "sherpa" ? "" : "display:none;"}">
          <label>本地 Kokoro 音色（当前生效）</label>
          <div style="display:flex;gap:8px;align-items:center;">
            <select name="sherpa_tts_sid" style="flex:1;">
              <option value="52" ${Number(s.sherpa_tts_sid ?? 52) === 52 ? "selected" : ""}>暖心女声 zf_088（默认 · 清晰流畅）</option>
              <option value="48" ${Number(s.sherpa_tts_sid ?? 52) === 48 ? "selected" : ""}>温柔女声 zf_084（舒缓亲切）</option>
              <option value="3" ${Number(s.sherpa_tts_sid ?? 52) === 3 ? "selected" : ""}>清亮女声 zf_001（标准童趣）</option>
              <option value="18" ${Number(s.sherpa_tts_sid ?? 52) === 18 ? "selected" : ""}>柔和女声 zf_026（温和耐听）</option>
              <option value="58" ${Number(s.sherpa_tts_sid ?? 52) === 58 ? "selected" : ""}>阳光男声 zm_009（自然清晰）</option>
              <option value="68" ${Number(s.sherpa_tts_sid ?? 52) === 68 ? "selected" : ""}>沉稳男声 zm_022（厚实温和）</option>
            </select>
            <button type="button" class="btn sm btn-test-tts">🔊 试听</button>
          </div>
        </div>

        <div class="field" id="field-edge-voice" style="${s.tts_engine === "edge" ? "" : "display:none;"}">
          <label>Edge-TTS 在线音色（当前生效）</label>
          <div style="display:flex;gap:8px;align-items:center;">
            <select name="edge_tts_voice" style="flex:1;">
              <option value="zh-CN-XiaoxiaoNeural" ${s.edge_tts_voice === "zh-CN-XiaoxiaoNeural" ? "selected" : ""}>晓晓（温暖亲切女声 · 推荐）</option>
              <option value="zh-CN-XiaoyiNeural" ${s.edge_tts_voice === "zh-CN-XiaoyiNeural" ? "selected" : ""}>晓伊（甜美活泼女声）</option>
              <option value="zh-CN-XiaohanNeural" ${s.edge_tts_voice === "zh-CN-XiaohanNeural" ? "selected" : ""}>晓涵（温柔舒缓女声）</option>
              <option value="zh-CN-YunxiNeural" ${s.edge_tts_voice === "zh-CN-YunxiNeural" ? "selected" : ""}>云希（温和阳光男声）</option>
              <option value="zh-CN-YunyangNeural" ${s.edge_tts_voice === "zh-CN-YunyangNeural" ? "selected" : ""}>云扬（沉稳清晰男声）</option>
            </select>
            <button type="button" class="btn sm btn-test-tts">🔊 试听</button>
          </div>
        </div>

        <div class="field">
          <label>PC 本地 2.4G 无线麦关键词（未接留空）</label>
          <input type="text" name="input_device_name" value="${escapeHtml(s.input_device_name || "")}" placeholder="如：Wireless Mic / USB" />
        </div>

        <div class="field" style="grid-column:1 / -1;">
          <div class="toggle-row">
            <span>宝宝开口匹配古诗时自动保存原声 WAV</span>
            <input type="checkbox" name="auto_save_utterance_clips" ${s.auto_save_utterance_clips !== false ? "checked" : ""} />
          </div>
          <div class="toggle-row">
            <span>允许本地未命中时自动搜索并缓存 B站儿童音频</span>
            <input type="checkbox" name="enable_bilibili_search" ${s.enable_bilibili_search !== false ? "checked" : ""} />
          </div>
          <div class="toggle-row">
            <span>关闭 LLM 思考链（强烈建议开启，避免 35B-A3b 输出 &lt;think&gt; 拖慢响应）</span>
            <input type="checkbox" name="llm_disable_thinking" ${s.llm_disable_thinking !== false ? "checked" : ""} />
          </div>
          <div class="toggle-row">
            <span>启用 PC 本地独立 2.4G 无线麦常驻监听（自动屏蔽 JBL 蓝牙麦）</span>
            <input type="checkbox" name="enable_local_mic" ${s.enable_local_mic ? "checked" : ""} />
          </div>
        </div>

        <div style="grid-column:1 / -1;">
          <button type="submit" class="btn primary" style="width:100%;">保存设置并立即生效</button>
        </div>
      </form>
    </section>
  `;

  container.querySelector("#btn-refresh-health")?.addEventListener("click", async () => {
    cachedDevices = null;
    await refreshSettings();
    showToast("状态已刷新");
  });

  container.querySelector("#btn-test-llm")?.addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    btn.textContent = "测试中...";
    try {
      const res = await apiFetch("/api/settings/test-llm", { method: "POST" });
      if (res.online) {
        showToast(`连通成功（${res.latency_ms}ms）：${res.sample_reply}`, 4000);
      } else {
        showToast(res.error || "连接失败", 4000);
      }
    } catch (err) {
      showToast(err.message, 4000);
    } finally {
      btn.disabled = false;
      btn.textContent = "测速";
    }
  });

  container.querySelector("#btn-enter-dock")?.addEventListener("click", () => enterDockMode());

  const capInput = container.querySelector('input[name="max_volume_cap"]');
  const capVal = container.querySelector("#cap-val");
  capInput?.addEventListener("input", () => {
    if (capVal) capVal.textContent = `${capInput.value}%`;
  });

  const engineSel = container.querySelector("#sel-tts-engine");
  const kokoroField = container.querySelector("#field-kokoro-voice");
  const edgeField = container.querySelector("#field-edge-voice");
  engineSel?.addEventListener("change", () => {
    const eng = engineSel.value;
    if (kokoroField) kokoroField.style.display = eng === "sherpa" ? "" : "none";
    if (edgeField) edgeField.style.display = eng === "edge" ? "" : "none";
  });

  container.querySelectorAll(".btn-test-tts").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const form = container.querySelector("#settings-form");
      if (!form) return;
      btn.disabled = true;
      btn.textContent = "试听中...";
      try {
        const fd = new FormData(form);
        await apiFetch("/api/settings", {
          method: "PATCH",
          body: {
            tts_engine: fd.get("tts_engine") || "sherpa",
            sherpa_tts_sid: Number(fd.get("sherpa_tts_sid") || 52),
            edge_tts_voice: fd.get("edge_tts_voice") || "zh-CN-XiaoxiaoNeural",
          },
        });
        const res = await apiFetch("/api/settings/test-tts", { method: "POST" });
        await refreshSettings();
        if (res.used_fallback) {
          showToast(`⚠️ Edge-TTS 当前代理连接微软超时，已自动回退为本地 ${res.actual_detail}！请切换回“Kokoro 本地语音”以零延迟更换男/女声`, 5500);
        } else {
          showToast(`试听成功：${res.actual_detail || res.engine} (${res.elapsed_ms}ms)`, 3000);
        }
      } catch (err) {
        showToast(err.message || "试听失败", 3500);
      } finally {
        btn.disabled = false;
        btn.textContent = "🔊 试听";
      }
    });
  });

  container.querySelector("#settings-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.currentTarget);
    const patch = {
      output_device_name: fd.get("output_device_name") || "",
      max_volume_cap: Number(fd.get("max_volume_cap")) / 100,
      role_name: fd.get("role_name") || "白猫",
      wake_word: fd.get("wake_word") || "白猫白猫",
      child_name: fd.get("child_name") || "宝宝",
      child_age_months: Number(fd.get("child_age_months") || 24),
      llm_base_url: fd.get("llm_base_url"),
      llm_model: fd.get("llm_model") || "auto",
      tts_engine: fd.get("tts_engine") || "sherpa",
      sherpa_tts_sid: Number(fd.get("sherpa_tts_sid") || 52),
      edge_tts_voice: fd.get("edge_tts_voice") || "zh-CN-XiaoxiaoNeural",
      input_device_name: fd.get("input_device_name") || "",
      auto_save_utterance_clips: e.currentTarget.querySelector('[name="auto_save_utterance_clips"]').checked,
      enable_bilibili_search: e.currentTarget.querySelector('[name="enable_bilibili_search"]').checked,
      llm_disable_thinking: e.currentTarget.querySelector('[name="llm_disable_thinking"]').checked,
      enable_local_mic: e.currentTarget.querySelector('[name="enable_local_mic"]').checked,
    };
    try {
      await apiFetch("/api/settings", { method: "PATCH", body: patch });
      await refreshSettings();
      showToast("设置已保存并生效");
    } catch (err) {
      showToast(err.message, 4000);
    }
  });
}
