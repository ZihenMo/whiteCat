/** Tab 3: Interactive Guess-the-Animal Game & Authentic 3-5s Animal Soundboard. */

import { apiFetch, escapeHtml } from "/static/js/api.js";

export function renderAnimalsView(container, ctx) {
  const { store, showToast, refreshAnimals } = ctx;
  const animals = store.animals || [];
  const game = store.animalGame || {
    active: false,
    awaiting_answer: false,
    round_num: 0,
    score: 0,
    choices: [],
    hint: "",
    last_feedback: "",
    last_revealed: null,
  };

  container.innerHTML = `
    <section class="card">
      <div class="card-header">
        <h2 class="card-title">🎮 猜猜我是谁 · 听声辨动物</h2>
        ${game.active ? `<span class="badge weekly">⭐ 已猜对 ${game.score} 个 · 第 ${game.round_num} 题</span>` : ""}
      </div>

      ${
        !game.active
          ? `
            <div class="muted" style="margin-bottom:14px;">
              点下面开始，或直接语音说“玩猜动物游戏 / 猜猜我是谁”。音箱会播放一段 3～5 秒真实动物原声，宝宝可以说动物名或拟声词（如“汪汪”“喵喵”“嘎嘎”），也可以直接点卡片作答！
            </div>
            <button class="btn primary" id="btn-game-start" style="width:100%;min-height:52px;font-size:16px;">
              🐾 开始猜动物声音
            </button>
          `
          : game.awaiting_answer
          ? `
            <div class="quiz-banner">
              <div style="font-size:32px;margin-bottom:4px;">👂❓</div>
              <div style="font-weight:700;font-size:16px;">${escapeHtml(game.last_feedback || "仔细听，这是谁在叫呀？")}</div>
              ${game.hint ? `<div class="muted" style="margin-top:6px;">💡 小提示：${escapeHtml(game.hint)}</div>` : ""}
            </div>

            <div class="quiz-choices">
              ${(game.choices || [])
                .map(
                  (c) => `
                <button class="quiz-choice-btn" data-guess-id="${escapeHtml(c.id)}">
                  <span style="font-size:28px;">${c.emoji}</span>
                  <span>${escapeHtml(c.name)}</span>
                </button>`
                )
                .join("")}
            </div>

            <div style="display:flex;gap:8px;margin-top:12px;flex-wrap:wrap;justify-content:center;">
              <button class="btn sm" id="btn-game-replay">🔊 再听一遍</button>
              <button class="btn sm" id="btn-game-reveal">💡 揭晓答案</button>
              <button class="btn sm danger" id="btn-game-stop">⏹️ 结束游戏</button>
            </div>
          `
          : `
            <div class="quiz-banner">
              <div style="font-size:46px;margin-bottom:4px;">${game.last_revealed ? game.last_revealed.emoji : "🎉"}</div>
              <div style="font-weight:800;font-size:17px;">${escapeHtml(game.last_feedback || "真棒！")}</div>
              ${
                game.last_revealed && game.last_revealed.fun_fact
                  ? `<div class="muted" style="margin-top:6px;">${escapeHtml(game.last_revealed.fun_fact)}</div>`
                  : ""
              }
            </div>

            <div style="display:flex;gap:10px;margin-top:14px;">
              <button class="btn primary" id="btn-game-next" style="flex:1;min-height:48px;">➡️ 再来一个</button>
              <button class="btn danger" id="btn-game-stop">结束游戏</button>
            </div>
          `
      }
    </section>

    <section class="card">
      <div class="card-header">
        <h2 class="card-title">🐾 真实动物原声点播板（${animals.filter((a) => a.available).length} 种）</h2>
      </div>
      <div class="muted" style="margin-bottom:12px;">
        点击任意动物立即通过音箱播放 3～5 秒高清真实叫声；也可以直接语音说“学大象叫”“小狗怎么叫”。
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

  async function callAndRefresh(path, body = undefined) {
    try {
      const res = await apiFetch(path, { method: "POST", body });
      if (res.game) store.animalGame = res.game;
      await refreshAnimals();
    } catch (err) {
      showToast(err.message);
    }
  }

  container.querySelector("#btn-game-start")?.addEventListener("click", () => callAndRefresh("/api/game/animals/start"));
  container.querySelector("#btn-game-next")?.addEventListener("click", () => callAndRefresh("/api/game/animals/start"));
  container.querySelector("#btn-game-replay")?.addEventListener("click", () => callAndRefresh("/api/game/animals/replay"));
  container.querySelector("#btn-game-reveal")?.addEventListener("click", () => callAndRefresh("/api/game/animals/reveal"));
  container.querySelector("#btn-game-stop")?.addEventListener("click", () => callAndRefresh("/api/game/animals/stop"));

  container.querySelectorAll("[data-guess-id]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const id = btn.dataset.guessId;
      callAndRefresh("/api/game/animals/guess", { animal_id: id });
    });
  });

  container.querySelectorAll("[data-play-animal]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = btn.dataset.playAnimal;
      try {
        await apiFetch(`/api/sfx/animals/${id}/play?announce=false`, { method: "POST" });
      } catch (err) {
        showToast(err.message);
      }
    });
  });
}
