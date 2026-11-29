/* Neex coins — мини-магазин: косметика, задания и инвентарь.
   Модуль самостоятельный: цены и награды приходят с сервера. */
(() => {
  "use strict";

  const view = document.getElementById("view-shop");
  if (!view) return;

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  const esc = (value) => String(value == null ? "" : value).replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[ch]));
  const icon = (name, cls = "") => `<svg class="icon ${cls}" aria-hidden="true"><use href="#${name}"></use></svg>`;

  const els = {
    pill: document.getElementById("coinPill"),
    pillCount: document.getElementById("coinPillCount"),
    balance: document.getElementById("shopBalance"),
    body: document.getElementById("shopBody"),
    invCount: document.getElementById("shopInvCount"),
    tabs: Array.from(view.querySelectorAll("[data-shop-tab]")),
  };

  const state = {
    tab: "cosmetics",
    data: null,
    csrf: "",
    busy: false,
    loading: false,
    user: null,
    view: "",
    giftId: "",
    giftMode: "view",
    giftQty: 1,
  };

  const giftModal = document.createElement("div");
  giftModal.className = "shop-modal";
  giftModal.id = "shopGiftModal";
  giftModal.hidden = true;
  giftModal.innerHTML = `
    <div class="shop-modal-backdrop" data-shop-gift-close></div>
    <section class="shop-modal-card" role="dialog" aria-modal="true" aria-labelledby="shopGiftTitle">
      <button class="shop-modal-close" type="button" data-shop-gift-close aria-label="Закрыть">${icon("i-x")}</button>
      <div id="shopGiftBody"></div>
    </section>`;
  document.body.appendChild(giftModal);
  const giftBody = $("#shopGiftBody", giftModal);

  /* ---------------------------------------------------------------- сеть */

  async function api(path, options = {}) {
    const opts = { cache: "no-store", credentials: "same-origin", ...options };
    if (opts.json !== undefined) {
      opts.body = JSON.stringify(opts.json);
      opts.headers = { ...(opts.headers || {}), "Content-Type": "application/json" };
      delete opts.json;
      opts.method = opts.method || "POST";
    }
    if (opts.method && opts.method !== "GET" && state.csrf) {
      opts.headers = { ...(opts.headers || {}), "X-CSRF-Token": state.csrf };
    }
    let response;
    try {
      response = await fetch(path, opts);
    } catch (error) {
      let alive = false;
      try {
        const ping = await fetch("/api/ping", { cache: "no-store", credentials: "same-origin" });
        alive = ping.ok;
      } catch (unused) { /* сеть недоступна */ }
      throw new Error(alive
        ? "Neex сейчас просыпается после перерыва. Повтори через 10–20 секунд."
        : "Нет соединения с интернетом. Проверь сеть и попробуй снова.");
    }
    let data = null;
    try {
      data = await response.json();
    } catch (error) {
      data = null;
    }
    if (data && data.csrf) state.csrf = data.csrf;
    if (!response.ok) {
      const message = (data && data.error) || (response.status >= 500
        ? "Neex сейчас перезагружается. Повтори через 10–20 секунд."
        : `Ошибка ${response.status}`);
      const failure = new Error(message);
      failure.status = response.status;
      failure.code = (data && data.code) || "";
      throw failure;
    }
    return data;
  }

  function toast(message, isError = false) {
    if (window.NeexAuth && typeof window.NeexAuth.toast === "function") {
      window.NeexAuth.toast(message, isError);
      return;
    }
    const stack = document.getElementById("toastStack");
    if (!stack) return;
    const item = document.createElement("div");
    item.className = "toast" + (isError ? " is-error" : "");
    item.textContent = message;
    stack.appendChild(item);
    window.setTimeout(() => item.remove(), isError ? 6000 : 4000);
  }

  /* ------------------------------------------------------------- разметка */

  function fmt(value) {
    return Number(value || 0).toLocaleString("ru-RU");
  }

  function syncPill(coins) {
    if (els.pillCount) els.pillCount.textContent = fmt(coins);
  }

  function setBalance(coins) {
    syncPill(coins);
    if (els.balance) els.balance.textContent = fmt(coins);
  }

  function applySnapshot(data) {
    state.data = data || null;
    if (!data) {
      setBalance(0);
      renderLogin();
      return;
    }
    state.user = data.user || state.user;
    setBalance(data.coins);
    const inventory = Array.isArray(data.inventory) ? data.inventory : [];
    if (els.invCount) {
      els.invCount.textContent = String(inventory.length);
      els.invCount.hidden = inventory.length === 0;
    }
    render();
    if (data.user) {
      window.dispatchEvent(new CustomEvent("neex:coins", { detail: { user: data.user } }));
    }
  }

  function previewMarkup(item) {
    if (item.type === "theme") {
      return `<div class="shop-theme ${esc(item.cls)}"><span>${esc(item.name)}</span></div>`;
    }
    const avatar = `<span class="shop-avatar${item.type === "ring" ? ` cos-ring ${esc(item.cls)}` : ""}">N</span>`;
    if (item.type === "badge") {
      return `<div class="shop-preview">${avatar}<span class="cos-badge ${esc(item.cls)}">${esc(item.text || item.name)}</span></div>`;
    }
    return `<div class="shop-preview">${avatar}</div>`;
  }

  const TYPE_LABEL = { ring: "Кольцо", badge: "Бейдж", theme: "Тема" };

  function dropStrip(data) {
    const drop = data.drop || {};
    const items = Array.isArray(drop.items) ? drop.items : [];
    if (!items.length) return "";
    return `<div class="shop-drop">
      <div class="shop-drop-head">
        <span class="shop-drop-tag">${icon("i-fire")}Дроп недели</span>
        <span class="shop-drop-timer" data-drop-ends="${esc(drop.ends_at || "")}">до конца недели</span>
      </div>
      <div class="shop-drop-row">
        ${items.map((item) => `<span class="shop-drop-chip${item.owned ? " is-owned" : ""}">${esc(item.name)}${item.owned ? " · есть" : ""}</span>`).join("")}
      </div>
      <p class="shop-drop-note">Лимитированные предметы можно купить или подарить только на этой неделе.</p>
    </div>`;
  }

  function renderCosmetics() {
    const data = state.data;
    const items = Array.isArray(data.items) ? data.items : [];
    els.body.innerHTML = `
      ${dropStrip(data)}
      <div class="shop-grid">
        ${items.map((item) => {
          const short = !item.owned && data.coins < item.price;
          let action;
          if (!item.available) {
            action = `<button class="shop-btn is-locked" type="button" disabled>Не в дропе</button>`;
          } else if (item.equipped) {
            action = `<button class="shop-btn is-on" type="button" disabled>Надето</button>`;
          } else if (item.owned) {
            action = `<button class="shop-btn" type="button" data-shop-equip="${esc(item.id)}">Надеть</button>`;
          } else if (short) {
            action = `<button class="shop-btn is-short" type="button" disabled>Не хватает</button>`;
          } else {
            action = `<button class="shop-btn primary" type="button" data-shop-buy="${esc(item.id)}">Купить</button>`;
          }
          return `<article class="shop-card${item.owned ? " is-owned" : ""}${item.drop ? " is-drop" : ""}${item.available === false ? " is-unavailable" : ""}">
            ${item.drop ? `<span class="shop-card-drop">${icon("i-fire")}Дроп</span>` : ""}
            ${previewMarkup(item)}
            <div class="shop-card-body">
              <span class="shop-card-type">${esc(TYPE_LABEL[item.type] || item.type)}</span>
              <h3>${esc(item.name)}</h3>
              <p>${esc(item.desc)}</p>
            </div>
            <div class="shop-card-foot">
              <span class="shop-price">${icon("i-coin")}${fmt(item.price)}</span>
              ${action}
            </div>
          </article>`;
        }).join("")}
      </div>`;
    paintDropTimers();
  }

  function pluralDays(value) {
    const n = Math.abs(Number(value) || 0) % 100;
    const n1 = n % 10;
    if (n > 10 && n < 20) return "дней";
    if (n1 === 1) return "день";
    if (n1 >= 2 && n1 <= 4) return "дня";
    return "дней";
  }

  function streakMarkup(data) {
    const streak = Math.max(0, Number(data.streak) || 0);
    const daily = (Array.isArray(data.tasks) ? data.tasks : []).find((task) => task.daily);
    const reward = Number(data.daily_reward || (daily && daily.reward) || 0);
    const todayClaimed = Boolean(daily && daily.claimed);
    return `<div class="shop-streak">
      <span class="shop-streak-icon">${icon("i-fire")}</span>
      <div class="shop-streak-copy">
        <strong>${streak} ${pluralDays(streak)} подряд</strong>
        <span>${todayClaimed
          ? `Серия идёт. Завтра награда вырастет.`
          : `Забери ежедневную награду: +${fmt(reward)} Neex coins.`}</span>
      </div>
      <div class="shop-streak-dots" aria-hidden="true">
        ${[0, 1, 2, 3, 4, 5, 6].map((index) => `<i class="${index < Math.min(streak, 7) ? "is-on" : ""}"></i>`).join("")}
      </div>
    </div>`;
  }

  function renderTasks() {
    const data = state.data;
    const tasks = Array.isArray(data.tasks) ? data.tasks : [];
    els.body.innerHTML = `<div class="shop-tasks">
      ${streakMarkup(data)}
      ${tasks.map((task) => {
        let action;
        let note = "";
        if (task.claimed) {
          action = `<button class="shop-btn is-on" type="button" disabled>${task.daily ? "Завтра" : "Получено"}</button>`;
        } else if (task.ready) {
          action = `<button class="shop-btn primary" type="button" data-shop-task="${esc(task.id)}">Забрать</button>`;
        } else {
          action = `<button class="shop-btn is-locked" type="button" disabled>Не выполнено</button>`;
        }
        if (task.daily) note = `<span class="shop-task-tag">каждый день</span>`;
        return `<article class="shop-task${task.claimed ? " is-done" : ""}${!task.claimed && task.ready ? " is-ready" : ""}">
          <span class="shop-task-icon">${icon("i-gift")}</span>
          <div class="shop-task-text">
            <div class="shop-task-head"><h3>${esc(task.name)}</h3>${note}</div>
            <p>${esc(task.desc)}</p>
          </div>
          <span class="shop-task-reward">${icon("i-coin")}+${fmt(task.reward)}</span>
          ${action}
        </article>`;
      }).join("")}
    </div>`;
  }

  function giftPreviewMarkup(item) {
    if (item.type === "vinyl") {
      return `<div class="shop-preview"><span class="shop-gift-vinyl" aria-hidden="true"><i></i></span></div>`;
    }
    const avatar = `<span class="shop-avatar${item.type === "ring" ? ` cos-ring ${esc(item.cls)}` : ""}">N</span>`;
    if (item.type === "badge") {
      return `<div class="shop-preview">${avatar}<span class="cos-badge ${esc(item.cls)}">${esc(item.text || item.name)}</span></div>`;
    }
    return `<div class="shop-preview">${avatar}</div>`;
  }

  function renderGifts() {
    const data = state.data;
    const items = Array.isArray(data.gift_items) ? data.gift_items : [];
    if (!items.length) {
      els.body.innerHTML = `<div class="shop-empty">
        <span class="shop-empty-mark">${icon("i-gift")}</span>
        <h2>Подарков пока нет</h2>
        <p>Тут появятся пластинные подарки Neex — и только их.</p>
        <button class="shop-btn primary" type="button" data-shop-tab-jump="cosmetics">Открыть косметику</button>
      </div>`;
      return;
    }
    els.body.innerHTML = `<div class="shop-grid">
      ${items.map((item) => `<article class="shop-card is-gift" data-shop-gift-open="${esc(item.id)}" role="button" tabindex="0">
          ${giftPreviewMarkup(item)}
          <div class="shop-card-body">
            <span class="shop-card-type">Подарок</span>
            <h3>${esc(item.name)}</h3>
            <p>${esc(item.desc)}</p>
            <p class="shop-gift-stats">Выпущено: ${fmt(item.issued)} · Осталось: ${fmt(item.remaining)}</p>
          </div>
          <div class="shop-card-foot">
            <span class="shop-price">${icon("i-coin")}${fmt(item.price)}</span>
            <span class="shop-card-open">Открыть <b aria-hidden="true">→</b></span>
          </div>
        </article>`).join("")}
    </div>`;
  }

  function renderInventory() {
    const data = state.data;
    const items = Array.isArray(data.inventory) ? data.inventory : [];
    if (!items.length) {
      els.body.innerHTML = `<div class="shop-empty">
        <span class="shop-empty-mark">${icon("i-gift")}</span>
        <h2>Инвентарь пуст</h2>
        <p>Купи косметику — она появится здесь и сразу применится.</p>
        <button class="shop-btn primary" type="button" data-shop-tab-jump="cosmetics">Открыть косметику</button>
      </div>`;
      return;
    }
    els.body.innerHTML = `<div class="shop-grid inventory">
      ${items.map((item) => `<article class="shop-card${item.equipped ? " is-equipped" : ""}">
        ${previewMarkup(item)}
        <div class="shop-card-body">
          <span class="shop-card-type">${esc(TYPE_LABEL[item.type] || item.type)}</span>
          <h3>${esc(item.name)}</h3>
          <p>${esc(item.desc)}</p>
        </div>
        <div class="shop-card-foot">
          <span class="shop-price is-state">${item.equipped ? "Надето" : "В инвентаре"}</span>
          ${item.equipped
            ? `<button class="shop-btn" type="button" data-shop-unequip="${esc(item.id)}">Снять</button>`
            : `<button class="shop-btn primary" type="button" data-shop-equip="${esc(item.id)}">Надеть</button>`}
        </div>
      </article>`).join("")}
    </div>`;
  }

  function renderLogin() {
    els.body.innerHTML = `<div class="shop-empty">
      <span class="shop-empty-mark">${icon("i-coin")}</span>
      <h2>Войди в Neex</h2>
      <p>Neex coins, косметика и задания привязаны к аккаунту.</p>
      <button class="shop-btn primary" type="button" data-shop-login>Войти</button>
    </div>`;
  }

  function renderLoading() {
    els.body.innerHTML = `<div class="shop-loading"><span></span><p>Загружаем магазин…</p></div>`;
  }

  const REASON_LABEL = { task: "Задание", buy: "Покупка", gift: "Подарок", drop: "Дроп", bonus: "Бонус" };

  function fmtWhen(value) {
    if (!value) return "";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return "";
    return date.toLocaleString("ru-RU", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" });
  }

  function renderHistory() {
    const data = state.data;
    const history = Array.isArray(data.history) ? data.history : [];
    const gifts = Array.isArray(data.gifts) ? data.gifts : [];
    const giftsBlock = gifts.length
      ? `<div class="shop-history-gifts">
          <span class="shop-history-title">Подарки для тебя</span>
          <div class="shop-history-gift-row">
            ${gifts.map((gift) => `<span class="shop-history-gift">
              <b>${esc(gift.name)}</b>
              <small>от @${esc(gift.from_username || "neex")} · ${fmtWhen(gift.created_at)}</small>
            </span>`).join("")}
          </div>
        </div>`
      : "";
    const rows = history.length
      ? history.map((row) => `<div class="shop-history-row">
          <span class="shop-history-mark${row.amount < 0 ? " is-minus" : ""}">${row.amount < 0 ? "−" : "+"}</span>
          <div class="shop-history-copy">
            <strong>${esc(REASON_LABEL[row.reason] || row.reason || "Начисление")}${row.note ? ` · ${esc(row.note)}` : ""}</strong>
            <small>${fmtWhen(row.created_at)}</small>
          </div>
          <span class="shop-history-amount${row.amount < 0 ? " is-minus" : ""}">${row.amount < 0 ? "−" : "+"}${fmt(Math.abs(row.amount))}</span>
        </div>`).join("")
      : `<div class="shop-empty shop-empty-compact">
          <span class="shop-empty-mark">${icon("i-clock")}</span>
          <h2>История пока пуста</h2>
          <p>Забери первое задание — и здесь появятся начисления и покупки.</p>
          <button class="shop-btn primary" type="button" data-shop-tab-jump="tasks">К заданиям</button>
        </div>`;
    els.body.innerHTML = `<div class="shop-history">
      ${giftsBlock}
      <div class="shop-history-list">${rows}</div>
    </div>`;
  }

  function paintDropTimers() {
    $$("[data-drop-ends]").forEach((node) => {
      const end = new Date(node.dataset.dropEnds || "");
      if (Number.isNaN(end.getTime())) {
        node.textContent = "до конца недели";
        return;
      }
      const left = end.getTime() - Date.now();
      if (left <= 0) {
        node.textContent = "обновляется";
        return;
      }
      const days = Math.floor(left / 86_400_000);
      const hours = Math.floor((left % 86_400_000) / 3_600_000);
      const mins = Math.floor((left % 3_600_000) / 60_000);
      node.textContent = days > 0 ? `ещё ${days} д ${hours} ч` : `ещё ${hours} ч ${mins} мин`;
    });
  }

  function render() {
    if (!state.data) return;
    syncTabs();
    if (state.tab === "tasks") renderTasks();
    else if (state.tab === "inventory") renderInventory();
    else if (state.tab === "history") renderHistory();
    else if (state.tab === "gifts") renderGifts();
    else renderCosmetics();
  }

  function syncTabs() {
    if (!state.data) return;
    els.tabs.forEach((button) => {
      const name = button.dataset.shopTab;
      const active = name === state.tab;
      button.classList.toggle("is-active", active);
      button.setAttribute("aria-selected", active ? "true" : "false");
    });
  }

  /* -------------------------------------------------------------- действия */

  async function load(showLoading = false) {
    if (state.loading) return;
    state.loading = true;
    if (showLoading) renderLoading();
    try {
      const data = await api("/api/shop/state");
      applySnapshot(data);
    } catch (error) {
      if (error.status === 401) {
        state.data = null;
        setBalance(0);
        renderLogin();
      } else {
        els.body.innerHTML = `<div class="shop-empty">
          <span class="shop-empty-mark">${icon("i-x")}</span>
          <h2>Магазин не открылся</h2>
          <p>${esc(error.message)}</p>
          <button class="shop-btn" type="button" data-shop-retry>Попробовать снова</button>
        </div>`;
      }
    } finally {
      state.loading = false;
    }
  }

  async function purchase(id, button) {
    if (state.busy) return;
    state.busy = true;
    lock(button);
    try {
      const data = await api("/api/shop/buy", { json: { id } });
      applySnapshot(data);
      const item = data.item;
      toast(item ? `${item.name} — куплено и надето` : "Косметика куплена");
    } catch (error) {
      toast(error.message, true);
      if (error.status === 401) load();
    } finally {
      state.busy = false;
      unlock(button);
    }
  }

  function giftById(id) {
    const items = Array.isArray(state.data?.gift_items) ? state.data.gift_items : [];
    return items.find((entry) => entry.id === id) || null;
  }

  function giftArtMarkup(item, big = false) {
    if (item.type === "vinyl") {
      return `<span class="shop-gift-vinyl${big ? " is-big" : ""}" aria-hidden="true"><i></i></span>`;
    }
    return `<span class="shop-gift-generic${big ? " is-big" : ""}" aria-hidden="true">${esc((item.name || "N")[0])}</span>`;
  }

  function openGiftDetail(id) {
    const item = giftById(id);
    if (!item) return;
    state.giftId = item.id;
    state.giftMode = "view";
    state.giftQty = 1;
    renderGiftDetail();
    giftModal.hidden = false;
    document.body.classList.add("shop-modal-open");
    giftModal.querySelector(".shop-modal-close")?.focus({ preventScroll: true });
  }

  function closeGiftDetail() {
    giftModal.hidden = true;
    giftBody.innerHTML = "";
    state.giftId = "";
    state.giftMode = "view";
    state.giftQty = 1;
    document.body.classList.remove("shop-modal-open");
  }

  function changeGiftQty(delta) {
    const item = giftById(state.giftId);
    if (!item) return;
    const maxQty = Math.min(25, Math.max(0, Number(item.remaining) || 0));
    if (!maxQty) return;
    const username = $("#shopGiftUsername")?.value || "";
    const note = $("#shopGiftNote")?.value || "";
    state.giftQty = Math.min(maxQty, Math.max(1, state.giftQty + delta));
    renderGiftDetail();
    if ($("#shopGiftUsername")) $("#shopGiftUsername").value = username;
    if ($("#shopGiftNote")) $("#shopGiftNote").value = note;
  }

  function renderGiftDetail() {
    const data = state.data;
    const item = giftById(state.giftId);
    if (!data || !item) {
      closeGiftDetail();
      return;
    }
    const coins = Number(data.coins) || 0;
    const maxQty = Math.min(25, Math.max(0, Number(item.remaining) || 0));
    const soldOut = maxQty <= 0;
    state.giftQty = soldOut ? 0 : Math.min(maxQty, Math.max(1, state.giftQty || 1));
    const total = item.price * state.giftQty;
    const canPay = !soldOut && coins >= total;
    const giving = state.giftMode === "give";
    giftBody.innerHTML = `<div class="shop-gift-detail">
      <p class="shop-gift-detail-eyebrow">Подарок № ${item.edition || 1}</p>
      <div class="shop-gift-detail-stage">${giftArtMarkup(item, true)}</div>
      <h2 id="shopGiftTitle">${esc(item.name)}</h2>
      <p class="shop-gift-detail-desc">${esc(item.desc)}</p>
      <div class="shop-gift-detail-stats">
        <span>Выпущено: <b>${fmt(item.issued)}</b></span>
        <span>Осталось: <b>${fmt(item.remaining)}</b></span>
      </div>
      <p class="shop-gift-detail-price">${icon("i-coin")}${fmt(item.price)}${state.giftQty > 1 ? ` × ${state.giftQty}` : ""}</p>
      ${soldOut ? `<p class="shop-gift-soldout">Все ${fmt(item.limit)} подарков выпущены. Покупка закрыта.</p>` : `
      <div class="shop-gift-qty">
        <span>Количество подарков</span>
        <div class="shop-gift-qty-control">
          <button type="button" data-shop-gift-qty="-1" aria-label="Уменьшить количество"${state.giftQty <= 1 ? " disabled" : ""}>−</button>
          <strong id="shopGiftQtyValue">${state.giftQty}</strong>
          <button type="button" data-shop-gift-qty="1" aria-label="Увеличить количество"${state.giftQty >= maxQty ? " disabled" : ""}>+</button>
        </div>
        <small>Итого: <b>${fmt(total)}</b> Neex coins</small>
      </div>`}
      ${giving ? `
        <label class="shop-gift-field"><span>Юзернейм получателя</span><input id="shopGiftUsername" type="text" maxlength="32" placeholder="например, neex" autocomplete="off"></label>
        <label class="shop-gift-field"><span>Подпись</span><input id="shopGiftNote" type="text" maxlength="120" placeholder="Например: за лучший плейлист" autocomplete="off"></label>
        <button class="shop-gift-submit" type="button" data-shop-gift-send="${esc(item.id)}"${canPay ? "" : " disabled"}>Отправить подарок</button>
        <button class="shop-gift-back" type="button" data-shop-gift-back>← Назад</button>
      ` : `
        <div class="shop-gift-actions">
          <button class="shop-gift-action" type="button" data-shop-gift-self="${esc(item.id)}"${canPay ? "" : " disabled"}>Купить себе</button>
          <button class="shop-gift-action is-primary" type="button" data-shop-gift-give="${esc(item.id)}"${canPay ? "" : " disabled"}>Подарить другу</button>
        </div>
        <p class="shop-gift-balance">Баланс: <strong>${fmt(coins)}</strong> Neex coins</p>
      `}
    </div>`;
  }

  async function purchaseSelf(id, button) {
    if (state.busy) return;
    state.busy = true;
    lock(button);
    try {
      const data = await api("/api/shop/gift/self", { json: { id, qty: state.giftQty } });
      applySnapshot(data);
      const gift = data.gift || {};
      toast(`${gift.qty || 1} × ${gift.name || "Подарок"} — теперь в твоём профиле`);
      closeGiftDetail();
      window.dispatchEvent(new CustomEvent("neex:gift", { detail: { self: true } }));
    } catch (error) {
      toast(error.message, true);
      if (error.status === 401) load();
    } finally {
      state.busy = false;
      unlock(button);
    }
  }

  async function sendGiftToFriend(id, button) {
    const input = $("#shopGiftUsername");
    const username = (input?.value || "").trim().replace(/^@+/, "");
    if (!username) {
      toast("Укажи юзернейм", true);
      input?.focus();
      return;
    }
    if (state.busy) return;
    state.busy = true;
    lock(button);
    try {
      const note = ($("#shopGiftNote")?.value || "").trim();
      const data = await api("/api/shop/gift", { json: { username, id, note, qty: state.giftQty } });
      applySnapshot(data);
      const gift = data.gift || {};
      toast(`${gift.qty || 1} × подарок отправлен @${gift.to_username || username}`);
      closeGiftDetail();
      window.dispatchEvent(new CustomEvent("neex:gift", { detail: { username: gift.to_username || username } }));
    } catch (error) {
      toast(error.message, true);
      if (error.status === 401) load();
    } finally {
      state.busy = false;
      unlock(button);
    }
  }

  async function equip(id, equipOn, button) {
    if (state.busy) return;
    state.busy = true;
    lock(button);
    try {
      const data = await api("/api/shop/equip", { json: { id, equip: equipOn } });
      applySnapshot(data);
      toast(equipOn ? "Косметика надета" : "Косметика снята");
    } catch (error) {
      toast(error.message, true);
      if (error.status === 401) load();
    } finally {
      state.busy = false;
      unlock(button);
    }
  }

  async function claim(id, button) {
    if (state.busy) return;
    state.busy = true;
    lock(button);
    try {
      const data = await api("/api/shop/task", { json: { id } });
      applySnapshot(data);
      toast(`Награда получена: +${fmt(data.reward)} Neex coins`);
    } catch (error) {
      toast(error.message, true);
      if (error.status === 401) load();
    } finally {
      state.busy = false;
      unlock(button);
    }
  }

  function lock(button) {
    if (!button) return;
    button.disabled = true;
    button.dataset.label = button.textContent;
    button.textContent = "Подожди…";
  }

  function unlock(button) {
    if (!button || !button.isConnected) return;
    button.disabled = false;
    if (button.dataset.label) button.textContent = button.dataset.label;
  }

  function switchTab(name) {
    if (!["cosmetics", "gifts", "tasks", "inventory", "history"].includes(name)) return;
    state.tab = name;
    render();
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  /* --------------------------------------------------------------- события */

  els.pill.addEventListener("click", () => {
    const user = (window.NeexAuth && window.NeexAuth.getUser()) || state.user;
    if (!user) {
      if (window.NeexAuth) window.NeexAuth.open("login");
      return;
    }
    if (window.location.hash !== "#shop") window.location.hash = "#shop";
  });

  view.addEventListener("click", (event) => {
    const tabButton = event.target.closest("[data-shop-tab]");
    if (tabButton) {
      switchTab(tabButton.dataset.shopTab);
      return;
    }
    const jump = event.target.closest("[data-shop-tab-jump]");
    if (jump) {
      switchTab(jump.dataset.shopTabJump);
      return;
    }
    if (event.target.closest("[data-shop-login]")) {
      window.NeexAuth?.open("login");
      return;
    }
    const giftCard = event.target.closest("[data-shop-gift-open]");
    if (giftCard) {
      openGiftDetail(giftCard.dataset.shopGiftOpen);
      return;
    }
    if (event.target.closest("[data-shop-retry]")) {
      load(true);
      return;
    }
    const buy = event.target.closest("[data-shop-buy]");
    if (buy) {
      purchase(buy.dataset.shopBuy, buy);
      return;
    }
    const equipButton = event.target.closest("[data-shop-equip]");
    if (equipButton) {
      equip(equipButton.dataset.shopEquip, true, equipButton);
      return;
    }
    const unequipButton = event.target.closest("[data-shop-unequip]");
    if (unequipButton) {
      equip(unequipButton.dataset.shopUnequip, false, unequipButton);
      return;
    }
    const taskButton = event.target.closest("[data-shop-task]");
    if (taskButton) {
      claim(taskButton.dataset.shopTask, taskButton);
    }
  });

  view.addEventListener("keydown", (event) => {
    if (event.key !== "Enter" && event.key !== " ") return;
    const card = event.target.closest("[data-shop-gift-open]");
    if (!card) return;
    event.preventDefault();
    openGiftDetail(card.dataset.shopGiftOpen);
  });

  giftModal.addEventListener("click", (event) => {
    if (event.target.closest("[data-shop-gift-close]")) {
      closeGiftDetail();
      return;
    }
    const qty = event.target.closest("[data-shop-gift-qty]");
    if (qty && !qty.disabled) {
      changeGiftQty(Number(qty.dataset.shopGiftQty) || 0);
      return;
    }
    const self = event.target.closest("[data-shop-gift-self]");
    if (self && !self.disabled) {
      purchaseSelf(self.dataset.shopGiftSelf, self);
      return;
    }
    const give = event.target.closest("[data-shop-gift-give]");
    if (give && !give.disabled) {
      state.giftMode = "give";
      renderGiftDetail();
      $("#shopGiftUsername")?.focus({ preventScroll: true });
      return;
    }
    const back = event.target.closest("[data-shop-gift-back]");
    if (back) {
      state.giftMode = "view";
      renderGiftDetail();
      return;
    }
    const send = event.target.closest("[data-shop-gift-send]");
    if (send && !send.disabled) sendGiftToFriend(send.dataset.shopGiftSend, send);
  });

  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !giftModal.hidden) {
      event.preventDefault();
      closeGiftDetail();
    }
  }, true);

  window.addEventListener("neex:view", (event) => {
    const name = event.detail && event.detail.view;
    state.view = name || "";
    if (name !== "shop" && !giftModal.hidden) closeGiftDetail();
    if (name === "shop") {
      load(!state.data);
    }
  });

  window.addEventListener("neex:auth", (event) => {
    const user = (event.detail && event.detail.user) || null;
    state.user = user;
    syncPill(user ? user.coins : 0);
    if (!user) {
      state.data = null;
      if (state.view === "shop") renderLogin();
      return;
    }
    if (state.view !== "shop") return;
    if (!state.data || state.data.coins !== user.coins) {
      load(!state.data);
    }
  });

  window.addEventListener("neex:coins", (event) => {
    const user = event.detail && event.detail.user;
    if (user) {
      state.user = user;
      syncPill(user.coins);
    }
  });

  /* ----------------------------------------------------------------- старт */

  (async function init() {
    const user = (window.NeexAuth && window.NeexAuth.getUser()) || null;
    state.user = user;
    if (user) syncPill(user.coins);
    window.setInterval(() => {
      if (state.view === "shop" && state.tab === "cosmetics") paintDropTimers();
    }, 30000);
  })();
})();
