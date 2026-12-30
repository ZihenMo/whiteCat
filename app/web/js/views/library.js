/** Tab 2: Weekly Ear-Training Rotation, Track Library, Bulk MP3 Upload, and Bilibili Search/Import. */

import { apiFetch, categoryLabel, escapeHtml, formatSeconds } from "/static/js/api.js?v=20261230c";

const CATEGORY_TABS = [
  ["all", "全部"],
  ["song", "儿歌"],
  ["poem", "诗词"],
  ["story", "故事"],
  ["music", "歌曲"],
];

export function renderLibraryView(container, ctx) {
  const { store, showToast, refreshLibrary, renderActiveTab } = ctx;
  const runListening = ctx.withListeningPending || ((task) => task());
  const role = store.settings.role_name || "白猫";
  const weeklyFilter = store.weeklyFilter || "all";

  const filteredWeekly = (store.weekly || []).filter((t) => {
    if (weeklyFilter !== "all" && t.category !== weeklyFilter) return false;
    return true;
  });

  const filtered = (store.tracks || []).filter((t) => {
    if (store.libraryFilter !== "all" && t.category !== store.libraryFilter) return false;
    if (store.librarySearch) {
      const q = store.librarySearch.toLowerCase();
      return (
        (t.title || "").toLowerCase().includes(q) ||
        (t.pinyin || "").toLowerCase().includes(q) ||
        (t.lyrics_text || "").toLowerCase().includes(q)
      );
    }
    return true;
  });

  container.innerHTML = `
    <section class="card">
      <div class="card-header">
        <h2 class="card-title">🌟 最近主听清单（${store.weekly.length} 首）</h2>
        <button class="btn sage sm" id="btn-lib-play-weekly">▶️ 顺序播放</button>
      </div>
      <div class="muted" style="margin-bottom:10px;">建议保持 5～8 首核心曲目反复听，支持按儿歌、诗词、故事、歌曲分类查看。</div>
      <div class="pill-tabs" style="margin-bottom:10px;">
        ${CATEGORY_TABS.map(
          ([k, label]) =>
            `<button class="pill-tab ${weeklyFilter === k ? "active" : ""}" data-weekly-filter="${k}">${label}</button>`
        ).join("")}
      </div>
      <div class="list">
        ${
          filteredWeekly.length === 0
            ? `<div class="muted">${store.weekly.length === 0 ? "清单为空，从下方曲库点“+ 清单”加入即可。" : "当前分类下暂无曲目。"}</div>`
            : filteredWeekly
                .map(
                  (t, idx) => `
                  <div class="list-item">
                    <div class="list-item-main">
                      <div class="list-item-title">
                        <span>${idx + 1}. ${escapeHtml(t.title)}</span>
                        <span class="badge ${t.category}">${categoryLabel(t.category)}</span>
                        ${t.audio_path ? `<span class="badge">有音频</span>` : `<span class="badge">${escapeHtml(role)}朗读</span>`}
                      </div>
                      <div class="list-item-sub">已听 ${t.play_count} 遍 · 宝宝开口 ${t.utterance_count} 次</div>
                    </div>
                    <div class="list-item-actions">
                      <button class="btn sm primary" data-play="${t.id}" data-mode="auto">播</button>
                      <button class="btn sm" data-edit-track="${t.id}">改名</button>
                      ${
                        weeklyFilter === "all"
                          ? `<button class="btn sm" data-move-up="${idx}" ${idx === 0 ? "disabled" : ""}>↑</button>
                             <button class="btn sm" data-move-down="${idx}" ${idx === store.weekly.length - 1 ? "disabled" : ""}>↓</button>`
                          : ""
                      }
                      <button class="btn sm danger" data-toggle-weekly="${t.id}" data-val="false">移出</button>
                    </div>
                  </div>
                `
                )
                .join("")
        }
      </div>
    </section>

    <section class="card">
      <div class="card-header">
        <h2 class="card-title">🌐 搜在线音频 / 粘贴链接入库</h2>
      </div>
      <div class="form-grid">
        <div class="input-row">
          <input type="text" id="bili-query" placeholder="搜儿歌/诗词/故事/歌曲（如：小燕子、卡农）" />
          <select id="bili-cat" style="width:92px;">
            <option value="song">儿歌</option>
            <option value="poem">诗词</option>
            <option value="story">故事</option>
            <option value="music">歌曲</option>
          </select>
          <button class="btn primary" id="btn-bili-search">搜索</button>
        </div>
        ${
          store.bilibiliCandidates.length > 0
            ? `<div class="list">
                ${store.bilibiliCandidates
                  .map(
                    (c, idx) => `
                  <div class="list-item">
                    <div class="list-item-main">
                      <div class="list-item-title">${escapeHtml(c.title)}</div>
                      <div class="list-item-sub">时长 ${formatSeconds(c.duration_sec)} ${c.uploader ? `· ${escapeHtml(c.uploader)}` : ""}</div>
                    </div>
                    <button class="btn sm sage" data-import-cand="${idx}">缓存入库</button>
                  </div>`
                  )
                  .join("")}
               </div>`
            : ""
        }
        <div class="input-row">
          <input type="url" id="import-url-input" placeholder="或直接粘贴 B站/YouTube 链接一键响度标准化入库" />
          <button class="btn" id="btn-import-url">导入</button>
        </div>
      </div>
    </section>

    <section class="card">
      <div class="card-header">
        <h2 class="card-title">📁 本地上传音频（支持多选 / 电脑拖拽）</h2>
        <button class="btn sm" id="btn-scan-local">扫描本地目录</button>
      </div>
      <div id="upload-dropzone" class="dropzone">
        <div style="font-weight:700;margin-bottom:4px;">拖拽 MP3 / M4A / WAV 到这里，或点击选择文件</div>
        <div class="muted">若上传同名古诗音频（如“咏鹅.mp3”），将自动绑定到已有古诗条目。</div>
        <div style="margin-top:10px;display:flex;gap:8px;justify-content:center;align-items:center;flex-wrap:wrap;">
          <select id="upload-cat" style="width:96px;">
            <option value="song">儿歌</option>
            <option value="poem">诗词</option>
            <option value="story">故事</option>
            <option value="music">歌曲</option>
          </select>
          <label style="font-size:13px;display:flex;align-items:center;gap:4px;">
            <input type="checkbox" id="upload-weekly" checked /> 加入最近清单
          </label>
          <input type="file" id="upload-file-input" multiple accept=".mp3,.m4a,.wav,.flac,.ogg,.opus,.aac" class="hidden" />
          <button class="btn primary sm" id="btn-pick-files">选择音频文件</button>
        </div>
      </div>
    </section>

    <section class="card">
      <div class="card-header">
        <h2 class="card-title">📚 全部曲库（${filtered.length}）</h2>
      </div>
      <div style="display:flex;flex-direction:column;gap:10px;margin-bottom:12px;">
        <div class="pill-tabs">
          ${CATEGORY_TABS.map(
            ([k, label]) =>
              `<button class="pill-tab ${store.libraryFilter === k ? "active" : ""}" data-filter="${k}">${label}</button>`
          ).join("")}
        </div>
        <input type="text" id="lib-search-input" value="${escapeHtml(store.librarySearch)}" placeholder="按歌名、拼音或诗句搜索（如：鹅鹅鹅 / yong e）" />
      </div>

      <div class="list">
        ${filtered
          .map(
            (t) => `
          <div class="list-item">
            <div class="list-item-main">
              <div class="list-item-title">
                <span>${escapeHtml(t.title)}</span>
                <span class="badge ${t.category}">${categoryLabel(t.category)}</span>
                ${t.in_weekly ? `<span class="badge weekly">主听</span>` : ""}
                ${t.source_type === "bilibili_cache" ? `<span class="badge">已缓存</span>` : ""}
              </div>
              <div class="list-item-sub">
                ${t.author ? `${escapeHtml(t.author)} · ` : ""}听过 ${t.play_count} 遍 · 开口 ${t.utterance_count} 次
                ${t.duration_sec > 0 ? ` · ${formatSeconds(t.duration_sec)}` : ""}
              </div>
            </div>
            <div class="list-item-actions">
              <button class="btn sm primary" data-play="${t.id}" data-mode="auto">播</button>
              ${t.lyrics_text ? `<button class="btn sm" data-play="${t.id}" data-mode="tts">念</button>` : ""}
              <button class="btn sm" data-edit-track="${t.id}">改名</button>
              <button class="btn sm" data-toggle-weekly="${t.id}" data-val="${t.in_weekly ? "false" : "true"}">
                ${t.in_weekly ? "移出清单" : "+ 清单"}
              </button>
              ${
                t.source_type !== "tts_only"
                  ? `<button class="btn sm danger" data-del-track="${t.id}" title="删除">删</button>`
                  : ""
              }
            </div>
          </div>`
          )
          .join("")}
      </div>
    </section>
  `;

  const playWeeklyBtn = container.querySelector("#btn-lib-play-weekly");
  if (playWeeklyBtn) {
    playWeeklyBtn.addEventListener("click", async () => {
      try {
        await runListening(() => apiFetch("/api/playback/control", { method: "POST", body: { action: "play_weekly" } }));
        showToast("开始播放本周主听清单");
      } catch (err) {
        showToast(err.message);
      }
    });
  }

  // Play single track
  container.querySelectorAll("[data-play]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = Number(btn.dataset.play);
      const mode = btn.dataset.mode || "auto";
      try {
        await runListening(() => apiFetch(`/api/tracks/${id}/play`, { method: "POST", body: { prefer_mode: mode } }));
        showToast("已开始播放");
      } catch (err) {
        showToast(err.message);
      }
    });
  });

  // Toggle weekly (最近主听清单)
  container.querySelectorAll("[data-toggle-weekly]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = Number(btn.dataset.toggleWeekly);
      const inWeekly = btn.dataset.val === "true";
      await apiFetch(`/api/playlists/weekly/${id}`, { method: "POST", body: { in_weekly: inWeekly } });
      showToast(inWeekly ? "已加入最近主听清单" : "已移出最近主听清单");
      await refreshLibrary();
    });
  });

  // Weekly category filter
  container.querySelectorAll("[data-weekly-filter]").forEach((btn) => {
    btn.addEventListener("click", () => {
      store.weeklyFilter = btn.dataset.weeklyFilter;
      renderActiveTab();
    });
  });

  // Rename & recategorize track modal
  function openEditTrackModal(track) {
    const existing = document.getElementById("track-edit-modal");
    if (existing) existing.remove();
    const overlay = document.createElement("div");
    overlay.id = "track-edit-modal";
    overlay.className = "modal-backdrop";
    overlay.innerHTML = `
      <div class="modal-card" role="dialog" aria-modal="true" aria-label="编辑曲目">
        <div class="modal-head">
          <h2 class="modal-title">修改歌名与分类</h2>
          <button class="modal-close" id="track-edit-close" type="button" aria-label="关闭">×</button>
        </div>
        <div class="modal-body">
          <div class="setting-field">
            <label for="track-edit-title">曲目名称</label>
            <input type="text" id="track-edit-title" value="${escapeHtml(track.title || "")}" />
          </div>
          <div class="setting-field">
            <label for="track-edit-author">歌手 / 作者（用于精准匹配歌词版本）</label>
            <input type="text" id="track-edit-author" value="${escapeHtml(track.author || "")}" placeholder="例如：刘德华 / 五月天 / 骆宾王" />
          </div>
          <div class="setting-field">
            <label for="track-edit-category">所属分类</label>
            <select id="track-edit-category">
              <option value="song" ${track.category === "song" ? "selected" : ""}>儿歌</option>
              <option value="poem" ${track.category === "poem" ? "selected" : ""}>诗词</option>
              <option value="story" ${track.category === "story" ? "selected" : ""}>故事</option>
              <option value="music" ${track.category === "music" ? "selected" : ""}>歌曲</option>
            </select>
          </div>
          <div class="modal-actions">
            <button class="btn" id="track-edit-lyrics" type="button">匹配歌词</button>
            <button class="btn" id="track-edit-cancel" type="button">取消</button>
            <button class="btn primary" id="track-edit-save" type="button">保存</button>
          </div>
        </div>
      </div>
    `;
    document.body.appendChild(overlay);
    const close = () => overlay.remove();
    overlay.addEventListener("click", (e) => {
      if (e.target === overlay) close();
    });
    const closeBtn = overlay.querySelector("#track-edit-close");
    if (closeBtn) closeBtn.addEventListener("click", close);
    const cancelBtn = overlay.querySelector("#track-edit-cancel");
    if (cancelBtn) cancelBtn.addEventListener("click", close);

    const titleInput = overlay.querySelector("#track-edit-title");
    const authorInput = overlay.querySelector("#track-edit-author");
    const catSelect = overlay.querySelector("#track-edit-category");
    const lyricsBtn = overlay.querySelector("#track-edit-lyrics");
    const saveBtn = overlay.querySelector("#track-edit-save");
    if (titleInput) {
      titleInput.focus();
      titleInput.select();
    }
    if (lyricsBtn) {
      lyricsBtn.addEventListener("click", async () => {
        const nextTitle = titleInput ? titleInput.value.trim() : (track.title || "");
        const nextAuthor = authorInput ? authorInput.value.trim() : (track.author || "");
        lyricsBtn.disabled = true;
        lyricsBtn.textContent = "匹配中...";
        try {
          const res = await apiFetch(`/api/tracks/${track.id}/lyrics/fetch`, {
            method: "POST",
            body: { title: nextTitle, author: nextAuthor, force: true },
          });
          if (res && res.ok) {
            const diffText = res.duration_diff_sec !== null && res.duration_diff_sec !== undefined
              ? `（时长差 ${res.duration_diff_sec}s）`
              : "";
            if (authorInput && !authorInput.value.trim() && res.matched_artist) {
              authorInput.value = res.matched_artist;
            }
            showToast(`已匹配歌词：${res.matched_title || nextTitle}${diffText}`, 3600);
            await refreshLibrary();
          } else {
            showToast((res && res.detail) || "未找到匹配歌词", 3600);
          }
        } catch (err) {
          showToast(err.message || "匹配歌词失败", 3500);
        } finally {
          lyricsBtn.disabled = false;
          lyricsBtn.textContent = "匹配歌词";
        }
      });
    }
    if (saveBtn) {
      saveBtn.addEventListener("click", async () => {
        const nextTitle = titleInput ? titleInput.value.trim() : "";
        const nextAuthor = authorInput ? authorInput.value.trim() : "";
        const nextCat = catSelect ? catSelect.value : track.category;
        if (!nextTitle) {
          showToast("歌名不能为空");
          return;
        }
        saveBtn.disabled = true;
        try {
          await apiFetch(`/api/tracks/${track.id}`, {
            method: "PATCH",
            body: { title: nextTitle, author: nextAuthor, category: nextCat },
          });
          close();
          showToast(`已更新《${nextTitle}》`);
          await refreshLibrary();
        } catch (err) {
          saveBtn.disabled = false;
          showToast(err.message || "保存失败", 3500);
        }
      });
    }
  }

  container.querySelectorAll("[data-edit-track]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const id = Number(btn.dataset.editTrack);
      const track = (store.tracks || []).find((item) => item.id === id)
        || (store.weekly || []).find((item) => item.id === id);
      if (track) openEditTrackModal(track);
    });
  });

  // Reorder weekly
  async function swapWeekly(i, j) {
    const ids = store.weekly.map((t) => t.id);
    [ids[i], ids[j]] = [ids[j], ids[i]];
    await apiFetch("/api/playlists/weekly", { method: "PUT", body: { track_ids: ids } });
    await refreshLibrary();
  }
  container.querySelectorAll("[data-move-up]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const idx = Number(btn.dataset.moveUp);
      if (idx > 0) swapWeekly(idx, idx - 1);
    });
  });
  container.querySelectorAll("[data-move-down]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const idx = Number(btn.dataset.moveDown);
      if (idx < store.weekly.length - 1) swapWeekly(idx, idx + 1);
    });
  });

  // Delete track
  container.querySelectorAll("[data-del-track]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = Number(btn.dataset.delTrack);
      if (!confirm("确定删除这首曲目及其缓存音频吗？")) return;
      await apiFetch(`/api/tracks/${id}`, { method: "DELETE" });
      showToast("已删除");
      await refreshLibrary();
    });
  });

  // Bilibili search
  const biliQueryEl = container.querySelector("#bili-query");
  const biliCatEl = container.querySelector("#bili-cat");
  const biliSearchBtn = container.querySelector("#btn-bili-search");
  if (biliSearchBtn) {
    biliSearchBtn.addEventListener("click", async () => {
      const q = biliQueryEl.value.trim();
      if (!q) return showToast("请输入搜索关键词");
      showToast("正在搜索 B站儿童音频...");
      try {
        const res = await apiFetch("/api/tracks/search-bilibili", {
          method: "POST",
          body: { query: q, category: biliCatEl.value, auto_cache_first: false },
        });
        store.bilibiliCandidates = res.candidates || [];
        if (store.bilibiliCandidates.length === 0) showToast("未找到符合儿童安全过滤的结果");
        renderActiveTab();
      } catch (err) {
        showToast(err.message, 4000);
      }
    });
  }

  container.querySelectorAll("[data-import-cand]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const cand = store.bilibiliCandidates[Number(btn.dataset.importCand)];
      if (!cand) return;
      btn.disabled = true;
      btn.textContent = "下载转码中...";
      try {
        await apiFetch("/api/tracks/import-url", {
          method: "POST",
          body: {
            url: cand.url,
            title: biliQueryEl.value.trim() || cand.title,
            category: biliCatEl.value,
            add_to_weekly: true,
          },
        });
        showToast(`已标准化缓存并加入本周清单`);
        store.bilibiliCandidates = [];
        await refreshLibrary();
      } catch (err) {
        btn.disabled = false;
        btn.textContent = "缓存入库";
        showToast(err.message, 4000);
      }
    });
  });

  // Direct URL import
  const importUrlBtn = container.querySelector("#btn-import-url");
  if (importUrlBtn) {
    importUrlBtn.addEventListener("click", async () => {
      const urlEl = container.querySelector("#import-url-input");
      const url = urlEl.value.trim();
      if (!url) return showToast("请先粘贴链接");
      showToast("正在下载并做护耳响度标准化，请稍候...");
      try {
        const res = await apiFetch("/api/tracks/import-url", {
          method: "POST",
          body: { url, category: biliCatEl.value, add_to_weekly: true },
        });
        urlEl.value = "";
        showToast(`导入成功：《${res.track.title}》`);
        await refreshLibrary();
      } catch (err) {
        showToast(err.message, 4000);
      }
    });
  }

  // Multi-file upload & drag-drop
  async function uploadFiles(fileList) {
    if (!fileList || fileList.length === 0) return;
    const form = new FormData();
    for (const f of fileList) form.append("files", f);
    form.append("category", container.querySelector("#upload-cat").value);
    form.append("add_to_weekly", container.querySelector("#upload-weekly").checked ? "true" : "false");
    showToast(`正在上传 ${fileList.length} 个音频...`);
    try {
      const res = await apiFetch("/api/tracks/upload", { method: "POST", body: form });
      showToast(`成功入库 ${res.created.length} 首音频`);
      await refreshLibrary();
    } catch (err) {
      showToast(err.message, 4000);
    }
  }

  const fileInput = container.querySelector("#upload-file-input");
  const pickFilesBtn = container.querySelector("#btn-pick-files");
  if (pickFilesBtn && fileInput) pickFilesBtn.addEventListener("click", () => fileInput.click());
  if (fileInput) fileInput.addEventListener("change", () => uploadFiles(fileInput.files));

  const dz = container.querySelector("#upload-dropzone");
  if (dz) {
    dz.addEventListener("dragover", (e) => {
      e.preventDefault();
      dz.classList.add("dragover");
    });
    dz.addEventListener("dragleave", () => dz.classList.remove("dragover"));
    dz.addEventListener("drop", (e) => {
      e.preventDefault();
      dz.classList.remove("dragover");
      uploadFiles(e.dataTransfer.files);
    });
  }

  const scanLocalBtn = container.querySelector("#btn-scan-local");
  if (scanLocalBtn) {
    scanLocalBtn.addEventListener("click", async () => {
      const res = await apiFetch("/api/tracks/scan", { method: "POST" });
      showToast(`扫描完成，新发现 ${res.added} 首音频`);
      await refreshLibrary();
    });
  }

  // Filter & search
  container.querySelectorAll("[data-filter]").forEach((btn) => {
    btn.addEventListener("click", () => {
      store.libraryFilter = btn.dataset.filter;
      renderActiveTab();
    });
  });

  const searchInput = container.querySelector("#lib-search-input");
  if (searchInput) {
    searchInput.addEventListener("input", () => {
      store.librarySearch = searchInput.value;
      renderActiveTab();
      const refocused = container.querySelector("#lib-search-input");
      if (refocused) {
        refocused.focus();
        refocused.setSelectionRange(refocused.value.length, refocused.value.length);
      }
    });
  }
}
