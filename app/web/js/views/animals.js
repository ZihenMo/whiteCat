/** Tab 3: Simple Random 2-3 Animal Sound Guessing Sequence (5s pause, no buttons) & 6-8s Soundboard. */

import { apiFetch, escapeHtml } from "/static/js/api.js?v=20261229b";

export function renderAnimalsView(container, ctx) {
  const { store, showToast, refreshAnimals } = ctx;
  const runListening = ctx.withListeningPending || ((task) => task());
  const animals = store.animals || [];
  const game = store.animalGame || {
    active: false,
    phase: "idle",
    total: 0,
    current_index: -1,
    status_text: "",
    animals: [],
  };

  container.innerHTML = `
    <section class="card">
      <div class="card-header">
        <h2 class="card-title">🎲 听声猜动物（随机 2～3 种 · 间隔 5 秒）</h2>
        ${game.active ? `<span class="badge weekly">播放中 ${Math.max(1, game.current_index + 1)} / ${game.total}</span>` : ""}
      </div>

      ${
        game.active
          ? `
            <div class="quiz-banner">
              <div style="font-size:32px;margin-bottom:4px;">${game.phase === "waiting" ? "⏳👂" : "🔊🐾"}</div>
              <div style="font-weight:700;font-size:15px;">${escapeHtml(game.status_text || "正在播放动物声音...")}</div>
            </div>

            ${
              game.animals && game.animals.length > 0
                ? `<details style="margin-top:10px;font-size:13px;color:var(--ink-muted);">
                     <summary style="cursor:pointer;">👀 家长查看本轮动物顺序</summary>
                     <div style="margin-top:6px;display:flex;gap:8px;flex-wrap:wrap;">
                       ${game.animals
                         .map((a, idx) => `<span class="badge">${idx + 1}. ${a.emoji} ${escapeHtml(a.name)}</span>`)
                         .join("")}
                     </div>
                   </details>`
                : ""
            }

            <button class="btn danger-solid" id="btn-game-stop" style="width:100%;margin-top:14px;min-height:46px;">
              ⏹️ 停止播放
            </button>
          `
          : `
            <div class="muted" style="margin-bottom:12px;">
              点击下方或直接语音说“猜动物 / 玩猜动物游戏”，音箱会柔和随机播放 2～3 种动物原声（每段 6～8 秒，中间停顿 5 秒留给宝宝和大人猜），播完温和揭晓并自动停止。
            </div>
            ${
              game.phase === "done" && game.status_text
                ? `<div class="quiz-banner" style="margin-bottom:12px;">
                     <div style="font-weight:700;font-size:14px;">${escapeHtml(game.status_text)}</div>
                   </div>`
                : ""
            }
            <button class="btn primary" id="btn-game-start" style="width:100%;min-height:54px;font-size:16px;">
              🎲 随机放 2～3 种动物声音
            </button>
          `
      }
    </section>

    <section class="card">
      <div class="card-header">
        <h2 class="card-title">🐾 真实动物原声点播（${animals.filter((a) => a.available).length} 种 · 6～8秒淡入淡出）</h2>
      </div>
      <div class="muted" style="margin-bottom:12px;">
        点击任意动物柔和播放真实原声；也可以直接语音说“学大象叫”“小狗怎么叫”。
      </div>
      <div class="animal-grid">
        ${animals
          .map(
            (a) => `
          <button class="animal-tile ${a.available ? "" : "unavailable"}" data-play-animal="${escapeHtml(a.id)}" ${a.available ? "" : "disabled"}>
            <span class="animal-emoji">${a.emoji}</span>
            <span class="animal-name">${escapeHtml(a.name)}</span>
            <span class="animal-dur">${a.available ? `${a.sound_word} · ${a.duration_sec}s` : "未下载"}</span>
          </button>`
          )
          .join("")}
      </div>
    </section>
  `;

  const gameStartBtn = container.querySelector("#btn-game-start");
  if (gameStartBtn) gameStartBtn.addEventListener("click", async () => {
    try {
      const res = await runListening(() => apiFetch("/api/game/animals/start", { method: "POST", body: { gap_sec: 5.0 } }));
      if (res.game) store.animalGame = res.game;
      await refreshAnimals();
    } catch (err) {
      showToast(err.message);
    }
  });

  const gameStopBtn = container.querySelector("#btn-game-stop");
  if (gameStopBtn) gameStopBtn.addEventListener("click", async () => {
    try {
      const res = await apiFetch("/api/game/animals/stop", { method: "POST" });
      if (res.game) store.animalGame = res.game;
      showToast("已停止动物声音播放");
      await refreshAnimals();
    } catch (err) {
      showToast(err.message);
    }
  });

  container.querySelectorAll("[data-play-animal]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = btn.dataset.playAnimal;
      try {
        await runListening(() => apiFetch(`/api/sfx/animals/${id}/play?announce=false`, { method: "POST" }));
      } catch (err) {
        showToast(err.message);
      }
    });
  });
}
