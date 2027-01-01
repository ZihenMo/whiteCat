/** Tab: Reminders & memos — grouped list, manual create/edit, complete, pause/enable, delete. */

import { apiFetch, escapeHtml } from "/static/js/api.js?v=20270102a";

let reminderFormOpen = false;
let editingReminderId = null;

const IMPORTANCE_LABELS = { low: "低", normal: "普通", high: "重要" };
const STATUS_LABELS = {
  pending_confirmation: "待确认",
  active: "进行中",
  completed: "已完成",
  cancelled: "已取消",
};

function localTodayKey() {
  const d = new Date();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${d.getFullYear()}-${m}-${day}`;
}

function groupReminders(items, today) {
  const groups = {
    overdue: [],
    today: [],
    upcoming: [],
    completed: [],
    cancelled: [],
  };
  items.forEach((item) => {
    const status = String(item.status || "");
    if (status === "completed") {
      groups.completed.push(item);
      return;
    }
    if (status === "cancelled") {
      groups.cancelled.push(item);
      return;
    }
    const due = String(item.due_date || "");
    if (due < today) groups.overdue.push(item);
    else if (due === today) groups.today.push(item);
    else groups.upcoming.push(item);
  });
  return groups;
}

function reminderCard(item) {
  const importance = String(item.importance || "normal");
  const status = String(item.status || "active");
  const timeText = item.due_time ? ` ${escapeHtml(item.due_time)}` : " 全天";
  const locationText = item.location
    ? `<div class="reminder-meta">📍 ${escapeHtml(item.location)}</div>`
    : "";
  const notesText = item.notes
    ? `<div class="reminder-meta">📝 ${escapeHtml(item.notes)}</div>`
    : "";
  const nextText = item.next_remind_at
    ? `<div class="reminder-meta">下次提醒：${escapeHtml(item.next_remind_at)}</div>`
    : "";
  const actions = [];
  if (status === "pending_confirmation") {
    actions.push(`<button class="btn sm primary" data-confirm-reminder="${item.id}">确认</button>`);
  }
  if (status === "active" || status === "pending_confirmation") {
    actions.push(`<button class="btn sm" data-edit-reminder="${item.id}">编辑</button>`);
    actions.push(`<button class="btn sm sage" data-complete-reminder="${item.id}">完成</button>`);
  }
  if (status === "active" || status === "pending_confirmation") {
    actions.push(`<button class="btn sm" data-pause-reminder="${item.id}">暂停</button>`);
  }
  if (status === "cancelled") {
    actions.push(`<button class="btn sm primary" data-enable-reminder="${item.id}">启用</button>`);
  }
  actions.push(`<button class="btn sm danger" data-delete-reminder="${item.id}">删除</button>`);
  return `
    <div class="list-item reminder-item" data-reminder-id="${item.id}">
      <div class="list-item-main">
        <div class="list-item-title">
          <span>${escapeHtml(item.title || "")}</span>
          <span class="badge reminder-importance-${escapeHtml(importance)}">${escapeHtml(IMPORTANCE_LABELS[importance] || importance)}</span>
          <span class="badge reminder-status-${escapeHtml(status)}">${escapeHtml(STATUS_LABELS[status] || status)}</span>
        </div>
        <div class="list-item-sub">📅 ${escapeHtml(item.due_date || "")}${timeText}</div>
        ${locationText}
        ${notesText}
        ${nextText}
      </div>
      <div class="list-item-actions reminder-actions">${actions.join("")}</div>
    </div>
  `;
}

function renderGroup(title, items) {
  if (!items || !items.length) return "";
  return `
    <div class="reminder-group">
      <div class="reminder-group-title">${escapeHtml(title)}（${items.length}）</div>
      <div class="list">${items.map(reminderCard).join("")}</div>
    </div>
  `;
}

export function renderRemindersView(container, ctx) {
  const { store, showToast, refreshReminders } = ctx;
  const items = store.reminders || [];
  const today = store.remindersToday || localTodayKey();
  const groups = groupReminders(items, today);
  const editing = editingReminderId !== null
    ? items.filter((item) => Number(item.id) === Number(editingReminderId))[0]
    : null;
  const form = {
    title: editing ? editing.title || "" : "",
    due_date: editing ? editing.due_date || today : today,
    due_time: editing ? editing.due_time || "" : "",
    location: editing ? editing.location || "" : "",
    notes: editing ? editing.notes || "" : "",
    importance: editing ? editing.importance || "normal" : "normal",
  };

  const groupsHtml = [
    renderGroup("已逾期", groups.overdue),
    renderGroup("今天", groups.today),
    renderGroup("即将到来", groups.upcoming),
    renderGroup("已完成", groups.completed),
    renderGroup("已取消", groups.cancelled),
  ].join("");
  const emptyHtml = items.length === 0
    ? `<div class="muted">还没有提醒事项。点击“新建提醒”，或直接对白猫说“15号提醒我洗车”。</div>`
    : "";

  container.innerHTML = `
    <section class="card">
      <div class="card-header">
        <h2 class="card-title">⏰ 提醒事项（${items.length}）</h2>
        <button class="btn sm primary" id="btn-toggle-reminder-form">${reminderFormOpen ? "收起" : "＋ 新建提醒"}</button>
      </div>
      <div class="muted">白猫会在每天首次和大人对话时主动播报即将到来、当天和已逾期的提醒；宝宝说话时不会触发。</div>
      ${
        reminderFormOpen
          ? `<div class="reminder-form" id="reminder-form">
              <div class="form-grid">
                <div class="setting-field reminder-field-wide">
                  <label for="rem-title">事项 *</label>
                  <input type="text" id="rem-title" value="${escapeHtml(form.title)}" placeholder="例如：洗车、交水费" />
                </div>
                <div class="input-row">
                  <div class="setting-field">
                    <label for="rem-date">日期 *</label>
                    <input type="date" id="rem-date" value="${escapeHtml(form.due_date)}" />
                  </div>
                  <div class="setting-field">
                    <label for="rem-time">时间（可选）</label>
                    <input type="time" id="rem-time" value="${escapeHtml(form.due_time)}" />
                  </div>
                </div>
                <div class="input-row">
                  <div class="setting-field">
                    <label for="rem-location">地点（可选）</label>
                    <input type="text" id="rem-location" value="${escapeHtml(form.location)}" placeholder="例如：小区门口" />
                  </div>
                  <div class="setting-field">
                    <label for="rem-importance">重要程度</label>
                    <select id="rem-importance">
                      <option value="low"${form.importance === "low" ? " selected" : ""}>低</option>
                      <option value="normal"${form.importance === "normal" ? " selected" : ""}>普通</option>
                      <option value="high"${form.importance === "high" ? " selected" : ""}>重要</option>
                    </select>
                  </div>
                </div>
                <div class="setting-field reminder-field-wide">
                  <label for="rem-notes">备注（可选）</label>
                  <input type="text" id="rem-notes" value="${escapeHtml(form.notes)}" placeholder="补充说明" />
                </div>
              </div>
              <div class="reminder-form-actions">
                <button class="btn sm primary" id="btn-save-reminder">${editing ? "保存修改" : "创建提醒"}</button>
                <button class="btn sm" id="btn-cancel-reminder-form">取消</button>
              </div>
            </div>`
          : ""
      }
    </section>

    <section class="card">
      <div class="card-header">
        <h2 class="card-title">📋 全部提醒</h2>
      </div>
      ${groupsHtml || emptyHtml}
    </section>
  `;

  const toggleBtn = container.querySelector("#btn-toggle-reminder-form");
  if (toggleBtn) {
    toggleBtn.addEventListener("click", () => {
      reminderFormOpen = !reminderFormOpen;
      if (!reminderFormOpen) editingReminderId = null;
      renderRemindersView(container, ctx);
    });
  }

  const cancelFormBtn = container.querySelector("#btn-cancel-reminder-form");
  if (cancelFormBtn) {
    cancelFormBtn.addEventListener("click", () => {
      reminderFormOpen = false;
      editingReminderId = null;
      renderRemindersView(container, ctx);
    });
  }

  const saveBtn = container.querySelector("#btn-save-reminder");
  if (saveBtn) {
    saveBtn.addEventListener("click", async () => {
      const titleEl = container.querySelector("#rem-title");
      const dateEl = container.querySelector("#rem-date");
      const timeEl = container.querySelector("#rem-time");
      const locEl = container.querySelector("#rem-location");
      const notesEl = container.querySelector("#rem-notes");
      const impEl = container.querySelector("#rem-importance");
      const payload = {
        title: titleEl ? titleEl.value.trim() : "",
        due_date: dateEl ? dateEl.value.trim() : "",
        due_time: timeEl ? timeEl.value.trim() : "",
        location: locEl ? locEl.value.trim() : "",
        notes: notesEl ? notesEl.value.trim() : "",
        importance: impEl ? impEl.value : "normal",
      };
      if (!payload.title || !payload.due_date) {
        showToast("请填写提醒事项和日期");
        return;
      }
      try {
        if (editingReminderId !== null) {
          await apiFetch(`/api/reminders/${editingReminderId}`, { method: "PATCH", body: payload });
          showToast("提醒已更新");
        } else {
          await apiFetch("/api/reminders", { method: "POST", body: payload });
          showToast("提醒已创建");
        }
        reminderFormOpen = false;
        editingReminderId = null;
        await refreshReminders();
      } catch (err) {
        showToast(err.message || "保存失败");
      }
    });
  }

  container.querySelectorAll("[data-edit-reminder]").forEach((btn) => {
    btn.addEventListener("click", () => {
      editingReminderId = Number(btn.dataset.editReminder);
      reminderFormOpen = true;
      renderRemindersView(container, ctx);
    });
  });

  container.querySelectorAll("[data-confirm-reminder]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = Number(btn.dataset.confirmReminder);
      try {
        await apiFetch(`/api/reminders/${id}`, { method: "PATCH", body: { status: "active" } });
        showToast("提醒已确认");
        await refreshReminders();
      } catch (err) {
        showToast(err.message || "确认失败");
      }
    });
  });

  container.querySelectorAll("[data-complete-reminder]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = Number(btn.dataset.completeReminder);
      try {
        await apiFetch(`/api/reminders/${id}/complete`, { method: "POST" });
        showToast("已完成，后续不再提醒");
        await refreshReminders();
      } catch (err) {
        showToast(err.message || "操作失败");
      }
    });
  });

  container.querySelectorAll("[data-pause-reminder]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = Number(btn.dataset.pauseReminder);
      try {
        await apiFetch(`/api/reminders/${id}`, { method: "PATCH", body: { status: "cancelled" } });
        showToast("已暂停该提醒");
        await refreshReminders();
      } catch (err) {
        showToast(err.message || "暂停失败");
      }
    });
  });

  container.querySelectorAll("[data-enable-reminder]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = Number(btn.dataset.enableReminder);
      try {
        await apiFetch(`/api/reminders/${id}`, { method: "PATCH", body: { status: "active" } });
        showToast("已重新启用提醒");
        await refreshReminders();
      } catch (err) {
        showToast(err.message || "启用失败");
      }
    });
  });

  container.querySelectorAll("[data-delete-reminder]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = Number(btn.dataset.deleteReminder);
      if (!confirm("确定删除这条提醒吗？")) return;
      try {
        await apiFetch(`/api/reminders/${id}`, { method: "DELETE" });
        showToast("提醒已删除");
        if (editingReminderId === id) {
          editingReminderId = null;
          reminderFormOpen = false;
        }
        await refreshReminders();
      } catch (err) {
        showToast(err.message || "删除失败");
      }
    });
  });
}
