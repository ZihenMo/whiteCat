/** Tab 3: Weekly Ear-Training Stats, One-Tap Baby Recording, and Voice Moment Timeline. */

import { apiFetch, escapeHtml, formatSeconds } from "/static/js/api.js?v=20261229c";
import { MicStreamer } from "/static/js/audio_capture.js?v=20261229c";

export function renderMomentsView(container, ctx) {
  const { store, micStreamer, showToast, refreshMoments } = ctx;
  const stats = store.stats || {
    recent_effective_plays: 0,
    recent_listened_minutes: 0,
    total_moments: 0,
    top_tracks: [],
  };
  const isRecording = store.interactionState === "RECORDING_CLIP";

  container.innerHTML = `
    <section class="card">
      <div class="card-header">
        <h2 class="card-title">📊 近 7 天磨耳朵成长概览</h2>
      </div>
      <div class="stats-grid">
        <div class="stat-box">
          <div class="stat-value">${stats.recent_effective_plays}</div>
          <div class="stat-label">有效听学次数</div>
        </div>
        <div class="stat-box">
          <div class="stat-value">${stats.recent_listened_minutes}</div>
          <div class="stat-label">磨耳朵(分钟)</div>
        </div>
        <div class="stat-box">
          <div class="stat-value">${stats.total_moments}</div>
          <div class="stat-label">珍藏开口片段</div>
        </div>
      </div>
      ${
        stats.top_tracks && stats.top_tracks.length > 0
          ? `<div style="margin-top:12px;display:flex;flex-wrap:wrap;gap:6px;">
              ${stats.top_tracks
                .slice(0, 8)
                .map(
                  (t) =>
                    `<span class="badge">${escapeHtml(t.title)} · 听${t.play_count}遍 / 开口${t.utterance_count}次</span>`
                )
                .join("")}
             </div>`
          : `<div class="muted" style="margin-top:10px;">播完第一首古诗或儿歌后，这里会自动统计每首听过几遍。</div>`
      }
    </section>

    <section class="card">
      <div class="card-header">
        <h2 class="card-title">🎙️ 手动录宝宝背诗 / 唱歌</h2>
      </div>
      <div class="form-grid">
        <div class="input-row">
          <select id="rec-track-select">
            <option value="">自动识别曲目（不指定）</option>
            ${(store.tracks || [])
              .map((t) => `<option value="${t.id}">${escapeHtml(t.title)}</option>`)
              .join("")}
          </select>
          ${
            isRecording
              ? `<button class="btn danger-solid" id="btn-stop-rec" style="white-space:nowrap;">⏹️ 结束并保存</button>`
              : `<button class="btn primary" id="btn-start-rec" style="white-space:nowrap;">🔴 开始录宝宝</button>`
          }
        </div>
        <div class="muted">
          ${
            isRecording
              ? "正在录制宝宝原声... 念完后点“结束并保存”，或静默 4.5 秒自动保存。"
              : "也可以直接对白猫说“下面背一下《咏鹅》”或“录一下《小燕子》”触发录音。"
          }
        </div>
      </div>
    </section>

    <section class="card">
      <div class="card-header">
        <h2 class="card-title">✨ 宝宝原声留声机（${store.moments.length}）</h2>
        <button class="btn sm ${store.momentsStarredOnly ? "primary" : ""}" id="btn-filter-star">
          ${store.momentsStarredOnly ? "⭐ 只看珍藏" : "☆ 全部片段"}
        </button>
      </div>
      <div class="list">
        ${
          store.moments.length === 0
            ? `<div class="muted">还没有留声记录。当宝宝开口念“鹅鹅鹅”或家长点上方“开始录宝宝”时，原声会自动珍藏在这里。</div>`
            : store.moments
                .map(
                  (m) => `
              <div class="list-item" style="flex-direction:column;align-items:stretch;">
                <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:8px;">
                  <div>
                    <div class="list-item-title">
                      ${m.track_title ? `<span>《${escapeHtml(m.track_title)}》</span>` : `<span>宝宝语音片段</span>`}
                      <span class="badge ${m.moment_type === "auto_utterance" ? "weekly" : "song"}">
                        ${m.moment_type === "auto_utterance" ? "自动开口抓拍" : "家长手动录音"}
                      </span>
                    </div>
                    <div class="list-item-sub">
                      ${escapeHtml(m.recorded_at || "")}
                      ${m.duration_sec > 0 ? ` · ${formatSeconds(m.duration_sec)}` : ""}
                      ${m.transcript ? ` · 识别：“${escapeHtml(m.transcript)}”` : ""}
                    </div>
                  </div>
                  <div style="display:flex;gap:6px;">
                    <button class="btn sm" data-star="${m.id}" data-val="${m.is_starred ? "false" : "true"}">${m.is_starred ? "⭐" : "☆"}</button>
                    <button class="btn sm danger" data-del-moment="${m.id}">删</button>
                  </div>
                </div>
                ${
                  m.audio_clip_path
                    ? `<audio class="moment-audio" controls preload="none" src="/api/moments/${m.id}/audio"></audio>`
                    : `<div class="muted" style="margin-top:6px;">（纯文本记录，未附带音频文件）</div>`
                }
              </div>`
                )
                .join("")
        }
      </div>
    </section>
  `;

  const startRecBtn = container.querySelector("#btn-start-rec");
  if (startRecBtn) startRecBtn.addEventListener("click", async () => {
    const sel = container.querySelector("#rec-track-select");
    const trackId = sel.value ? Number(sel.value) : null;
    try {
      await apiFetch("/api/moments/record/start", {
        method: "POST",
        body: { track_id: trackId, announce: true },
      });
      if (MicStreamer.isSupported() && !micStreamer.isActive) {
        try {
          await micStreamer.start("stream");
        } catch (_) {}
      }
      showToast("已开始录制宝宝原声");
    } catch (err) {
      showToast(err.message);
    }
  });

  const stopRecBtn = container.querySelector("#btn-stop-rec");
  if (stopRecBtn) stopRecBtn.addEventListener("click", async () => {
    if (micStreamer.isActive && !store.dockActive) {
      await micStreamer.stop();
    }
    try {
      await apiFetch("/api/moments/record/stop", { method: "POST" });
      showToast("录音已保存！");
      await refreshMoments();
    } catch (err) {
      showToast(err.message);
    }
  });

  const filterStarBtn = container.querySelector("#btn-filter-star");
  if (filterStarBtn) filterStarBtn.addEventListener("click", async () => {
    store.momentsStarredOnly = !store.momentsStarredOnly;
    await refreshMoments();
  });

  container.querySelectorAll("[data-star]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = Number(btn.dataset.star);
      const val = btn.dataset.val === "true";
      await apiFetch(`/api/moments/${id}`, { method: "PATCH", body: { is_starred: val } });
      await refreshMoments();
    });
  });

  container.querySelectorAll("[data-del-moment]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = Number(btn.dataset.delMoment);
      if (!confirm("确定删除这条成长留声记录吗？")) return;
      await apiFetch(`/api/moments/${id}`, { method: "DELETE" });
      showToast("已删除");
      await refreshMoments();
    });
  });
}
