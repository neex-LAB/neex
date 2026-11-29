/* Neex — сообщения: поиск людей, переписки, реакции, подарки и профиль.
   Модуль самостоятельный: не меняет плеер и не зависит от neex.js. */
(() => {
  "use strict";

  const view = document.getElementById("view-chat");
  if (!view) return;

  const $ = (sel, root = document) => root.querySelector(sel);
  const esc = (value) => String(value == null ? "" : value).replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[ch]));
  const icon = (name) => `<svg class="icon" aria-hidden="true"><use href="#${name}"></use></svg>`;
  const clip = (value, size) => {
    const text = String(value == null ? "" : value).replace(/\s+/g, " ").trim();
    return text.length > size ? `${text.slice(0, size - 1)}…` : text;
  };
  const EMOJIS = ["❤️", "🔥", "😂", "👻", "🖤"];

  const els = {
    shell: $("#chatShell"),
    me: $("#chatMe"),
    meAvatar: $("#chatMeAvatar"),
    search: $("#chatSearch"),
    searchClear: $("#chatSearchClear"),
    results: $("#chatResults"),
    list: $("#chatList"),
    main: $("#chatMain"),
    badge: $("#chatNavCount"),
  };

  const peerModal = document.createElement("div");
  peerModal.className = "chat-modal";
  peerModal.id = "chatPeerModal";
  peerModal.hidden = true;
  peerModal.innerHTML = `
    <div class="chat-modal-backdrop" data-chat-modal-close></div>
    <section class="chat-modal-card" role="dialog" aria-modal="true" aria-labelledby="chatPeerTitle">
      <button class="chat-modal-close" type="button" data-chat-modal-close aria-label="Закрыть">${icon("i-x")}</button>
      <div id="chatPeerBody"></div>
    </section>`;
  document.body.appendChild(peerModal);

  const trackModal = document.createElement("div");
  trackModal.className = "chat-modal chat-sheet";
  trackModal.id = "chatTrackModal";
  trackModal.hidden = true;
  trackModal.innerHTML = `
    <div class="chat-modal-backdrop" data-chat-sheet-close></div>
    <section class="chat-sheet-card" role="dialog" aria-modal="true" aria-labelledby="chatTrackTitle">
      <header class="chat-sheet-head">
        <div><p class="chat-sheet-eyebrow">Neex</p><h2 id="chatTrackTitle">Отправить трек</h2></div>
        <button class="chat-modal-close" type="button" data-chat-sheet-close aria-label="Закрыть">${icon("i-x")}</button>
      </header>
      <label class="chat-sheet-search">${icon("i-search")}<input id="chatTrackSearch" type="search" placeholder="Найти трек" autocomplete="off"></label>
      <div class="chat-sheet-body" id="chatTrackBody"></div>
    </section>`;
  document.body.appendChild(trackModal);

  const giftModal = document.createElement("div");
  giftModal.className = "chat-modal chat-sheet";
  giftModal.id = "chatGiftModal";
  giftModal.hidden = true;
  giftModal.innerHTML = `
    <div class="chat-modal-backdrop" data-chat-sheet-close></div>
    <section class="chat-sheet-card" role="dialog" aria-modal="true" aria-labelledby="chatGiftTitle">
      <header class="chat-sheet-head">
        <div><p class="chat-sheet-eyebrow">Neex coins</p><h2 id="chatGiftTitle">Подарок</h2></div>
        <button class="chat-modal-close" type="button" data-chat-sheet-close aria-label="Закрыть">${icon("i-x")}</button>
      </header>
      <div class="chat-sheet-body" id="chatGiftBody"></div>
    </section>`;
  document.body.appendChild(giftModal);

  const giftInfoModal = document.createElement("div");
  giftInfoModal.className = "chat-modal";
  giftInfoModal.id = "chatGiftInfoModal";
  giftInfoModal.hidden = true;
  giftInfoModal.innerHTML = `
    <div class="chat-modal-backdrop" data-gift-info-close></div>
    <section class="chat-modal-card chat-gift-info-card" role="dialog" aria-modal="true" aria-labelledby="chatGiftInfoTitle">
      <button class="chat-modal-close" type="button" data-gift-info-close aria-label="Закрыть">${icon("i-x")}</button>
      <div id="chatGiftInfoBody"></div>
    </section>`;
  document.body.appendChild(giftInfoModal);

  const peerBody = $("#chatPeerBody", peerModal);
  const trackBody = $("#chatTrackBody", trackModal);
  const giftBody = $("#chatGiftBody", giftModal);
  const giftInfoBody = $("#chatGiftInfoBody", giftInfoModal);

  const state = {
    user: null,
    csrf: "",
    chats: [],
    peer: null,
    messages: [],
    searchResults: [],
    view: "",
    profile: false,
    sending: false,
    searchTimer: 0,
    listTimer: 0,
    threadTimer: 0,
    replyTo: null,
    editing: null,
    typingAt: 0,
    sig: "",
    tracks: null,
    trackQuery: "",
    gifts: [],
    peerGifts: [],
    shop: null,
    giftDetailId: "",
    giftCustom: false,
    giftTarget: "",
    giftQty: 1,
    giftSending: false,
    giftInfo: {},
    confirmDelete: "",
    confirmDeleteTimer: 0,
    notify: false,
    lastUnread: -1,
    audio: null,
  };

  try {
    state.notify = window.localStorage.getItem("neex.chatNotify") === "1";
  } catch (error) {
    state.notify = false;
  }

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
    const stack = document.getElementById("toastStack");
    if (!stack) return;
    const item = document.createElement("div");
    item.className = "toast" + (isError ? " is-error" : "");
    item.innerHTML = `${icon(isError ? "i-x" : "i-check")}<span>${esc(message)}</span>`;
    stack.appendChild(item);
    const remove = () => {
      item.classList.add("is-leaving");
      window.setTimeout(() => item.remove(), 260);
    };
    window.setTimeout(remove, isError ? 6500 : 4200);
    item.addEventListener("click", remove);
  }

  /* ------------------------------------------------------------- разметка */

  function initial(user) {
    const source = String((user && (user.display_name || user.username)) || "N").trim();
    return source ? source[0].toUpperCase() : "N";
  }

  function cosmeticsOf(user) {
    const map = {};
    const list = Array.isArray(user && user.equipped_items) ? user.equipped_items : [];
    for (const item of list) {
      if (item && item.type) map[item.type] = item;
    }
    return map;
  }

  function avatarMarkup(user, extra = "") {
    const cos = cosmeticsOf(user);
    const classes = ["chat-avatar", extra, cos.ring ? `cos-ring ${cos.ring.cls}` : ""].filter(Boolean).join(" ");
    if (user && user.avatar_url) {
      return `<span class="${classes}"><img src="${esc(user.avatar_url)}" alt="" referrerpolicy="no-referrer"></span>`;
    }
    return `<span class="${classes}">${esc(initial(user))}</span>`;
  }

  function nameMarkup(user) {
    const cos = cosmeticsOf(user);
    const name = esc((user && (user.display_name || user.username)) || "Слушатель");
    if (!cos.badge) return name;
    return `${name} <span class="cos-badge ${esc(cos.badge.cls)}">${esc(cos.badge.text || cos.badge.name || "")}</span>`;
  }

  function fmtNum(value) {
    return Number(value || 0).toLocaleString("ru-RU");
  }

  function fmtTime(value) {
    if (!value) return "";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return "";
    if (date.toDateString() === new Date().toDateString()) {
      return date.toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" });
    }
    return date.toLocaleDateString("ru-RU", { day: "2-digit", month: "2-digit" });
  }

  function fmtDate(value) {
    if (!value) return "";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return "";
    return date.toLocaleDateString("ru-RU", { day: "2-digit", month: "long" });
  }

  function fmtDuration(seconds) {
    const total = Math.max(0, Math.round(Number(seconds) || 0));
    const mins = Math.floor(total / 60);
    const secs = String(total % 60).padStart(2, "0");
    return `${mins}:${secs}`;
  }

  function presenceLabel(peer) {
    if (!peer) return "";
    if (peer.online) return "в сети";
    if (!peer.last_seen) return "не в сети";
    const diff = (Date.now() - new Date(peer.last_seen).getTime()) / 1000;
    if (diff < 3600) return "был(а) недавно";
    if (diff < 86400) return "был(а) сегодня";
    return "не в сети";
  }

  function typingMarkup() {
    return `печатает<span class="chat-dots"><i></i><i></i><i></i></span>`;
  }

  function presenceMarkup(peer, typing) {
    const text = typing ? typingMarkup() : esc(presenceLabel(peer));
    return `<span class="chat-presence-dot${peer && peer.online ? " is-online" : ""}"></span><span data-chat-presence>${text}</span>`;
  }

  function trackById(id) {
    return (state.tracks || []).find((track) => track.id === id) || null;
  }

  async function ensureTracks() {
    if (state.tracks) return state.tracks;
    try {
      const response = await fetch("/api/state", { cache: "no-store" });
      const data = await response.json();
      state.tracks = Array.isArray(data.tracks) ? data.tracks : [];
    } catch (error) {
      state.tracks = [];
    }
    return state.tracks;
  }

  function trackCard(trackId) {
    const track = trackById(trackId);
    const title = (track && track.title) || "Трек";
    const artist = (track && track.artist) || "Neex";
    const cover = track
      ? `<img src="/api/cover/${encodeURIComponent(track.id)}" alt="" loading="lazy" decoding="async">`
      : `<span class="chat-track-letter">${esc(title[0] || "N")}</span>`;
    return `<button class="chat-track" type="button" data-chat-play="${esc(trackId)}" aria-label="Включить ${esc(title)}">
      <span class="chat-track-cover">${cover}<i class="chat-track-play">${icon("i-play")}</i></span>
      <span class="chat-track-copy"><small>Трек</small><strong>${esc(title)}</strong><span>${esc(artist)}</span></span>
      <span class="chat-track-dur">${track ? fmtDuration(track.duration) : ""}</span>
    </button>`;
  }

  function giftCard(gift) {
    const data = gift || {};
    const qty = Number(data.qty) || 1;
    const editions = Array.isArray(data.editions) && data.editions.length ? data.editions : [];
    const label = editions.length > 1
      ? `Подарки № ${editions[0]}–${editions[editions.length - 1]} · ${qty} шт.`
      : `Подарок № ${editions[0] || data.edition || 1}${qty > 1 ? ` · ${qty} шт.` : ""}`;
    return `<div class="chat-gift-message">
      <span class="chat-gift-message-art" aria-hidden="true"><i></i></span>
      <span class="chat-gift-message-copy">
        <small>${esc(label)}</small>
        <strong>${esc(data.name || "Пластинка «Neex»")}</strong>
        ${data.note ? `<span>«${esc(data.note)}»</span>` : ""}
      </span>
    </div>`;
  }

  function reactionsMarkup(message) {
    const list = Array.isArray(message.reactions) ? message.reactions : [];
    if (!list.length) return "";
    return `<div class="chat-reactions">${list.map((reaction) => `
      <button class="chat-reaction${reaction.mine ? " is-mine" : ""}" type="button" data-chat-react="${esc(reaction.emoji)}" data-msg="${esc(message.id)}" aria-label="Реакция ${esc(reaction.emoji)}">
        <span>${esc(reaction.emoji)}</span><b>${reaction.count}</b>
      </button>`).join("")}</div>`;
  }

  function messageMarkup(message) {
    const reply = message.reply_to;
    const replyBlock = reply ? `<button class="chat-reply-quote" type="button" data-chat-jump="${esc(reply.id)}">
      <span>${reply.mine ? "Ты" : esc((state.peer && (state.peer.display_name || state.peer.username)) || "Собеседник")}</span>
      <small>${reply.deleted ? "Сообщение удалено" : reply.kind === "track" ? "Трек" : reply.kind === "gift" ? "Подарок" : esc(clip(reply.body, 110))}</small>
    </button>` : "";
    let content;
    if (message.deleted) {
      content = `<p class="chat-deleted">Сообщение удалено</p>`;
    } else if (message.kind === "track") {
      content = trackCard(message.track_id) + (message.body ? `<p class="chat-text">${esc(message.body)}</p>` : "");
    } else if (message.kind === "gift") {
      content = giftCard(message.gift);
    } else {
      content = `<p class="chat-text">${esc(message.body)}</p>`;
    }
    const edited = message.edited_at && !message.deleted ? `<span class="chat-msg-edited">изм.</span>` : "";
    const read = message.mine && !message.deleted
      ? `<span class="chat-msg-read${message.read ? " is-read" : ""}" title="${message.read ? "Прочитано собеседником" : "Отправлено"}">${message.read ? "✓✓" : "✓"}${message.read ? "<em>прочитано</em>" : ""}</span>`
      : "";
    const actions = message.deleted ? "" : `<div class="chat-actions">
      <span class="chat-react-palette">${EMOJIS.map((emoji) => `<button class="chat-react-pick" type="button" data-chat-react="${emoji}" data-msg="${esc(message.id)}" aria-label="Реакция ${emoji}">${emoji}</button>`).join("")}</span>
      <button class="chat-act" type="button" data-chat-reply="${esc(message.id)}" aria-label="Ответить" title="Ответить">${icon("i-reply")}</button>
      ${message.mine && message.kind !== "track" && message.kind !== "gift" ? `<button class="chat-act chat-act-label" type="button" data-chat-edit="${esc(message.id)}" aria-label="Изменить" title="Изменить">${icon("i-pencil")}<span>Изменить</span></button>` : ""}
      ${message.mine ? `<button class="chat-act chat-act-label" type="button" data-chat-delete-mine="${esc(message.id)}" aria-label="Удалить у меня" title="Удалить только у меня">${icon("i-trash")}<span>У меня</span></button>` : ""}
      ${message.mine ? `<button class="chat-act chat-act-label is-danger" type="button" data-chat-delete="${esc(message.id)}" aria-label="Удалить у всех" title="Удалить у тебя и собеседника">${icon("i-trash")}<span>У всех</span></button>` : ""}
    </div>`;
    return `<div class="chat-msg${message.mine ? " is-mine" : ""}${message.deleted ? " is-deleted" : ""}" data-msg-id="${esc(message.id)}">
      <div class="chat-bubble">
        ${replyBlock}
        ${content}
        <div class="chat-msg-foot"><span class="chat-msg-time">${fmtTime(message.created_at)}</span>${edited}${read}</div>
        ${reactionsMarkup(message)}
      </div>
      ${actions}
    </div>`;
  }

  function giftsMarkup(gifts, mode) {
    const list = Array.isArray(gifts) ? gifts : [];
    if (!list.length) {
      return `<p class="chat-gifts-empty">${mode === "peer" ? "Пока без подарков. Ты можешь стать первым." : "Подарки появятся здесь. Их можно дарить из профиля собеседника."}</p>`;
    }
    return `<div class="chat-gifts-grid">${list.map((gift) => {
      state.giftInfo[gift.id] = gift;
      const self = gift.self || (state.user && gift.from_username === state.user.username);
      const from = mode === "peer"
        ? `от @${esc(gift.from_username || "neex")}`
        : self
          ? "подарок себе"
          : `от @${esc(gift.from_username || "neex")}`;
      const art = gift.type === "vinyl"
        ? `<span class="chat-profile-gift-art" aria-hidden="true"><i></i></span>`
        : `<span class="chat-profile-gift-art" aria-hidden="true"><b>${esc((gift.name || "N")[0])}</b></span>`;
      return `<button class="chat-profile-gift" type="button" data-chat-gift-info="${esc(gift.id)}" aria-label="Открыть подарок ${esc(gift.name)}">
        ${art}
        <div class="chat-profile-gift-copy">
          <b>${esc(gift.name)}</b>
          <small>${from} · № ${gift.edition || 1} · ${fmtDate(gift.created_at)}</small>
          ${gift.note ? `<p>«${esc(gift.note)}»</p>` : ""}
        </div>
      </button>`;
    }).join("")}</div>`;
  }

  function updateBadge(value) {
    const total = Math.max(0, Number(value) || 0);
    if (!els.badge) return;
    els.badge.textContent = total > 99 ? "99+" : String(total);
    els.badge.hidden = total === 0;
  }

  function applyMe() {
    if (!els.meAvatar) return;
    if (state.user) {
      const cos = cosmeticsOf(state.user);
      els.meAvatar.className = "chat-me-avatar" + (cos.ring ? ` cos-ring ${cos.ring.cls}` : "");
      els.meAvatar.innerHTML = state.user.avatar_url
        ? `<img src="${esc(state.user.avatar_url)}" alt="" referrerpolicy="no-referrer">`
        : esc(initial(state.user));
      els.me.setAttribute("aria-label", `Мой профиль: ${state.user.display_name || state.user.username || "Neex"}`);
    } else {
      els.meAvatar.className = "chat-me-avatar";
      els.meAvatar.innerHTML = icon("i-user");
      els.me.setAttribute("aria-label", "Войти в Neex");
    }
  }

  function renderEmpty() {
    if (!state.user) {
      els.main.innerHTML = `<div class="chat-empty">
        <span class="chat-empty-mark">${icon("i-user")}</span>
        <h2>Войди в Neex</h2>
        <p>Сообщения доступны после входа в аккаунт.</p>
        <button class="chat-cta" type="button" data-chat-login>Войти</button>
      </div>`;
      return;
    }
    els.main.innerHTML = `<div class="chat-empty">
      <span class="chat-empty-mark">${icon("i-search")}</span>
      <h2>Найди человека</h2>
      <p>Введи юзернейм в поиске слева — и начни переписку.</p>
    </div>`;
  }

  function renderProfile() {
    const user = state.user;
    if (!user) {
      renderEmpty();
      return;
    }
    const cos = cosmeticsOf(user);
    const equippedList = Array.isArray(user.equipped_items) ? user.equipped_items : [];
    els.main.innerHTML = `<div class="chat-profile">
      <div class="chat-profile-top">
        <button class="chat-thread-back" type="button" data-chat-back aria-label="Назад">${icon("i-chevron-left")}</button>
        <span class="chat-profile-label">Мой профиль</span>
        <button class="chat-profile-edit" type="button" data-chat-edit-profile>Редактировать</button>
      </div>
      <div class="chat-profile-card${cos.theme ? ` ${esc(cos.theme.cls)}` : ""}">
        <div class="chat-profile-avatar">${avatarMarkup(user, "is-big")}</div>
        <h2>${nameMarkup(user)}</h2>
        <p class="chat-profile-nick">${user.username ? "@" + esc(user.username) : "Юзернейм не задан"}</p>
        ${user.status_text ? `<p class="chat-profile-status">${esc(user.status_text)}</p>` : ""}
        ${user.bio ? `<p class="chat-profile-bio">${esc(user.bio)}</p>` : ""}
        <dl class="chat-profile-meta">
          <div><dt>Почта</dt><dd>${esc(user.email || "—")}</dd></div>
          <div><dt>Neex coins</dt><dd>${esc(user.coins || 0)}</dd></div>
          <div><dt>В Neex с</dt><dd>${user.created_at ? new Date(user.created_at).toLocaleDateString("ru-RU") : "—"}</dd></div>
        </dl>
        <div class="chat-profile-cosmetics">
          <span class="chat-profile-cosmetics-title">Косметика</span>
          ${equippedList.length
            ? `<div class="chat-profile-chips">${equippedList.map((item) => `<span class="chat-profile-chip ${esc(item.cls)}">${esc(item.text || item.name || "")}</span>`).join("")}</div>`
            : `<p>Пока ничего не надето. Открой Neex coins в правом верхнем углу.</p>`}
        </div>
        <div class="chat-profile-gifts">
          <span class="chat-profile-gifts-title">Подарки</span>
          <div id="chatProfileGifts">${giftsMarkup(state.gifts, "own")}</div>
        </div>
        <div class="chat-profile-actions">
          <button class="chat-profile-shop" type="button" data-chat-shop>${icon("i-coin")}В магазин</button>
        </div>
      </div>
    </div>`;
    loadMyGifts();
  }

  function loadMyGifts() {
    api("/api/chat/gifts").then((data) => {
      state.gifts = Array.isArray(data.gifts) ? data.gifts : [];
      const host = $("#chatProfileGifts");
      if (host) host.innerHTML = giftsMarkup(state.gifts, "own");
    }).catch(() => {});
  }

  /* ------------------------------------------------------------ переписка */

  function threadMarkup(peer) {
    return `<div class="chat-thread">
      <header class="chat-thread-head">
        <button class="chat-thread-back" type="button" data-chat-back aria-label="Назад">${icon("i-chevron-left")}</button>
        <button class="chat-thread-avatar" type="button" data-chat-peer-profile aria-label="Профиль ${esc(peer.display_name || peer.username || "собеседника")}">
          ${avatarMarkup(peer, "is-small")}
        </button>
        <div class="chat-thread-id">
          <strong>${nameMarkup(peer)}</strong>
          <span class="chat-thread-sub">@${esc(peer.username || "")} · ${presenceMarkup(peer, false)}</span>
        </div>
        <div class="chat-thread-actions">
          <button class="chat-icon-btn${state.notify ? " is-on" : ""}" type="button" data-chat-notify aria-pressed="${state.notify ? "true" : "false"}" aria-label="Уведомления" title="Уведомления">
            ${icon(state.notify ? "i-bell" : "i-bell-off")}
          </button>
          <button class="chat-icon-btn" type="button" data-chat-menu aria-expanded="false" aria-label="Действия" title="Действия">${icon("i-menu")}</button>
          <div class="chat-menu" id="chatMenu" hidden>
            <button type="button" data-chat-menu-profile>Профиль</button>
            <button type="button" data-chat-clear>Очистить историю</button>
          </div>
        </div>
      </header>
      <div class="chat-messages" id="chatMessages"><p class="chat-thread-empty">Загружаем…</p></div>
      <form class="chat-compose" id="chatCompose">
        <div class="chat-reply-bar" id="chatReplyBar" hidden></div>
        <div class="chat-compose-row">
          <div class="chat-compose-actions">
            <button class="chat-compose-btn" type="button" data-chat-track aria-label="Отправить трек" title="Отправить трек">${icon("i-music")}</button>
            <button class="chat-compose-btn" type="button" data-chat-gift aria-label="Подарить" title="Подарить">${icon("i-gift")}</button>
          </div>
          <textarea id="chatInput" rows="1" maxlength="4000" placeholder="Написать сообщение…" aria-label="Сообщение"></textarea>
          <button class="chat-send" type="submit" aria-label="Отправить">${icon("i-arrow")}</button>
        </div>
      </form>
    </div>`;
  }

  function wireThread() {
    const input = $("#chatInput");
    const form = $("#chatCompose");
    if (input) {
      input.addEventListener("input", () => {
        input.style.height = "auto";
        input.style.height = `${Math.min(input.scrollHeight, 140)}px`;
        pingTyping();
      });
      input.addEventListener("keydown", (event) => {
        if (event.key === "Enter" && !event.shiftKey && !event.isComposing && event.keyCode !== 229) {
          event.preventDefault();
          form?.requestSubmit();
        }
        if (event.key === "Escape" && (state.replyTo || state.editing)) {
          event.preventDefault();
          cancelComposer();
        }
      });
      if (window.matchMedia("(pointer: fine)").matches) {
        input.focus({ preventScroll: true });
      }
    }
    if (form) form.addEventListener("submit", onSend);
    renderComposerState();
  }

  function updatePresence(peer, typing) {
    const node = $("[data-chat-presence]");
    if (!node) return;
    node.innerHTML = typing ? typingMarkup() : esc(presenceLabel(peer));
    const dot = $(".chat-presence-dot");
    if (dot) dot.classList.toggle("is-online", Boolean(peer && peer.online));
  }

  function renderComposerState() {
    const bar = $("#chatReplyBar");
    const input = $("#chatInput");
    if (!bar) return;
    const target = state.editing || state.replyTo;
    if (!target) {
      bar.hidden = true;
      bar.innerHTML = "";
      return;
    }
    const label = state.editing ? "Редактирование" : "Ответ";
    const author = target.mine
      ? "Ты"
      : (state.peer && (state.peer.display_name || state.peer.username)) || "Собеседник";
    const text = target.deleted
      ? "Сообщение удалено"
      : target.kind === "track"
        ? "Трек"
        : target.kind === "gift"
          ? "Подарок"
          : clip(target.body, 120);
    bar.hidden = false;
    bar.innerHTML = `<span class="chat-reply-mark">${state.editing ? icon("i-pencil") : icon("i-reply")}</span>
      <span class="chat-reply-copy"><small>${label} · ${esc(author)}</small><span>${esc(text)}</span></span>
      <button type="button" class="chat-reply-cancel" data-chat-cancel aria-label="Отменить">${icon("i-x")}</button>`;
    if (state.editing && input) {
      input.value = state.editing.body || "";
      input.style.height = "auto";
      input.style.height = `${Math.min(input.scrollHeight, 140)}px`;
      input.focus({ preventScroll: true });
    }
  }

  function cancelComposer() {
    const wasEditing = Boolean(state.editing);
    state.editing = null;
    state.replyTo = null;
    const input = $("#chatInput");
    if (wasEditing && input) {
      input.value = "";
      input.style.height = "auto";
    }
    renderComposerState();
    input?.focus({ preventScroll: true });
  }

  function startReply(message) {
    if (!message || message.deleted) return;
    state.editing = null;
    state.replyTo = message;
    renderComposerState();
    $("#chatInput")?.focus({ preventScroll: true });
  }

  function startEdit(message) {
    if (!message || message.deleted) return;
    if (message.kind === "track") {
      toast("Трек нельзя изменить — только удалить", true);
      return;
    }
    if (message.kind === "gift") {
      toast("Подарок нельзя изменить — только удалить", true);
      return;
    }
    state.replyTo = null;
    state.editing = message;
    renderComposerState();
  }

  function applyMessages(messages, scroll = true) {
    state.messages = Array.isArray(messages) ? messages : [];
    const box = $("#chatMessages");
    if (!box) return;
    const signature = JSON.stringify(state.messages.map((message) => [
      message.id, message.body, message.edited_at, message.deleted, message.read,
      message.reactions, message.reply_to && [message.reply_to.id, message.reply_to.body],
    ]));
    if (signature === state.sig && !scroll) return;
    state.sig = signature;
    const nearBottom = scroll || (box.scrollHeight - box.scrollTop - box.clientHeight < 120);
    const previous = box.scrollTop;
    box.innerHTML = state.messages.length
      ? state.messages.map(messageMarkup).join("")
      : `<p class="chat-thread-empty">Сообщений пока нет. Напиши первым.</p>`;
    box.insertAdjacentHTML("beforeend", `<div class="chat-watermark" id="chatWatermark" aria-hidden="true">NEEX</div>`);
    const mark = box.querySelector("#chatWatermark");
    if (mark) {
      const fadeT = Math.min(1, Math.max(0, (state.messages.length - 1) / 12));
      mark.style.opacity = String(0.055 * (1 - fadeT));
    }
    if (nearBottom) box.scrollTop = box.scrollHeight;
    else box.scrollTop = previous;
  }

  function upsertMessage(message) {
    const index = state.messages.findIndex((item) => item.id === message.id);
    if (index >= 0) state.messages[index] = message;
    else state.messages.push(message);
    state.sig = "";
    applyMessages(state.messages, true);
  }

  function messageById(id) {
    return state.messages.find((item) => item.id === id) || null;
  }

  function scrollToMessage(id) {
    const node = document.querySelector(`[data-msg-id="${id}"]`);
    if (!node) return;
    node.scrollIntoView({ behavior: "smooth", block: "center" });
    node.classList.add("is-highlight");
    window.setTimeout(() => node.classList.remove("is-highlight"), 1200);
  }

  function renderList() {
    if (!els.list) return;
    if (!state.user) {
      els.list.innerHTML = `<p class="chat-list-empty">Войди, чтобы видеть переписки.</p>`;
      updateBadge(0);
      return;
    }
    if (!state.chats.length) {
      els.list.innerHTML = `<p class="chat-list-empty">Пока пусто. Найди человека по юзернейму.</p>`;
      updateBadge(0);
      return;
    }
    els.list.innerHTML = state.chats.map((item) => {
      const peer = item.peer;
      const last = item.last;
      const preview = last ? `${last.mine ? "Ты: " : ""}${item.preview || (last.kind === "track" ? "Трек" : last.body)}` : "Нет сообщений";
      const active = state.peer && state.peer.id === peer.id && !state.profile;
      return `<button class="chat-item${active ? " is-active" : ""}" type="button" data-chat-open="${esc(peer.username)}">
        ${avatarMarkup(peer, "is-small")}
        <span class="chat-item-text">
          <span class="chat-item-top"><strong>${nameMarkup(peer)}</strong><time>${fmtTime(item.updated_at)}</time></span>
          <span class="chat-item-bottom"><small>${esc(preview)}</small>${item.unread ? `<i class="chat-unread">${item.unread > 99 ? "99+" : item.unread}</i>` : ""}</span>
        </span>
      </button>`;
    }).join("");
    updateBadge(state.chats.reduce((sum, item) => sum + (item.unread || 0), 0));
  }

  function renderResults(users) {
    state.searchResults = Array.isArray(users) ? users : [];
    if (!state.searchResults.length) {
      els.results.innerHTML = `<p class="chat-results-empty">Никого не нашли. Пользователь должен зарегистрироваться на этом сайте — аккаунты из локальной версии здесь не видны.</p>`;
      els.results.hidden = false;
      return;
    }
    els.results.innerHTML = state.searchResults.map((user) => `
      <button class="chat-result" type="button" data-chat-user="${esc(user.username)}">
        ${avatarMarkup(user, "is-small")}
        <span class="chat-result-text">
          <strong>${nameMarkup(user)}</strong>
          <small>@${esc(user.username)} · ${esc(presenceLabel(user))}</small>
        </span>
      </button>`).join("");
    els.results.hidden = false;
  }

  /* -------------------------------------------------------------- действия */

  async function loadMe() {
    const data = await api("/api/auth/me");
    state.user = data.user || null;
    if (data.csrf) state.csrf = data.csrf;
    return state.user;
  }

  function syncTitle(unread) {
    const total = Math.max(0, Number(unread) || 0);
    if (total > 0) document.title = `(${total}) Сообщения — Neex`;
    else if (state.view === "messages") document.title = "Сообщения — Neex";
  }

  function notifyUnread(total, chats) {
    if (state.lastUnread < 0) {
      state.lastUnread = total;
      syncTitle(total);
      return;
    }
    const fresh = total > state.lastUnread;
    state.lastUnread = total;
    syncTitle(total);
    if (!fresh || !state.notify) return;
    if (state.view === "messages" && state.peer && document.visibilityState === "visible") return;
    playPing();
    const chat = (chats || []).find((item) => item.unread > 0);
    if (!chat || !("Notification" in window) || Notification.permission !== "granted") return;
    if (document.visibilityState === "visible") return;
    try {
      const note = new Notification(chat.peer.display_name || chat.peer.username || "Neex", {
        body: clip(chat.preview || chat.last?.body || "Новое сообщение", 120),
        icon: "/assets/neex.png",
        tag: "neex-chat",
      });
      note.onclick = () => {
        window.focus();
        if (chat.peer.username) openThread(chat.peer);
        note.close();
      };
    } catch (error) { /* уведомления могут быть запрещены */ }
  }

  async function refreshList(silent = false) {
    if (!state.user) {
      renderList();
      return;
    }
    try {
      const data = await api("/api/chat/list");
      state.chats = Array.isArray(data.chats) ? data.chats : [];
      renderList();
      updateBadge(data.unread || 0);
      notifyUnread(Number(data.unread) || 0, state.chats);
    } catch (error) {
      if (error.status === 401) {
        state.user = null;
        state.peer = null;
        state.chats = [];
        applyMe();
        if (state.view === "messages") goList();
        else renderList();
      } else if (!silent) {
        toast(error.message, true);
      }
    }
  }

  async function openThread(peer) {
    if (!peer || !peer.username) return;
    state.peer = peer;
    state.profile = false;
    state.replyTo = null;
    state.editing = null;
    state.sig = "";
    window.clearInterval(state.threadTimer);
    els.shell.classList.add("has-thread");
    els.main.innerHTML = threadMarkup(peer);
    wireThread();
    const box = $("#chatMessages");
    if (box) box.innerHTML = `<p class="chat-thread-empty">Загружаем…</p>`;
    try {
      const data = await api(`/api/chat/thread?username=${encodeURIComponent(peer.username)}`);
      state.peer = data.peer || peer;
      state.peerGifts = Array.isArray(data.gifts) ? data.gifts : [];
      const head = $(".chat-thread-id");
      if (head) {
        head.innerHTML = `<strong>${nameMarkup(state.peer)}</strong>
          <span class="chat-thread-sub">@${esc(state.peer.username || "")} · ${presenceMarkup(state.peer, data.peer_typing)}</span>`;
      }
      await ensureTracks();
      applyMessages(data.messages || [], true);
      resetThreadTimer();
      refreshList(true);
      renderList();
    } catch (error) {
      if (error.status === 401) {
        state.user = null;
        applyMe();
        goList();
        toast("Войди в аккаунт", true);
      } else {
        els.main.innerHTML = `<div class="chat-empty">
          <span class="chat-empty-mark">${icon("i-x")}</span>
          <h2>Не получилось</h2>
          <p>${esc(error.message)}</p>
        </div>`;
      }
    }
  }

  async function pollThread() {
    if (!state.peer || !state.peer.username || state.profile || state.view !== "messages") return;
    const box = $("#chatMessages");
    if (!box) return;
    try {
      const data = await api(`/api/chat/thread?username=${encodeURIComponent(state.peer.username)}`);
      state.peer = data.peer || state.peer;
      state.peerGifts = Array.isArray(data.gifts) ? data.gifts : state.peerGifts;
      updatePresence(state.peer, data.peer_typing);
      applyMessages(data.messages || [], false);
      refreshList(true);
    } catch (error) {
      if (error.status === 401) {
        state.user = null;
        goList();
      }
    }
  }

  function resetThreadTimer() {
    window.clearInterval(state.threadTimer);
    if (!state.peer || !state.peer.username) return;
    state.threadTimer = window.setInterval(() => {
      if (document.visibilityState === "visible" && state.view === "messages") pollThread();
    }, 4000);
  }

  function goList() {
    state.peer = null;
    state.profile = false;
    state.replyTo = null;
    state.editing = null;
    closeGiftInfo();
    window.clearInterval(state.threadTimer);
    els.shell.classList.remove("has-thread");
    renderEmpty();
    renderList();
  }

  function clearSearch() {
    window.clearTimeout(state.searchTimer);
    els.search.value = "";
    els.searchClear.hidden = true;
    els.results.hidden = true;
    els.results.innerHTML = "";
    state.searchResults = [];
  }

  async function runSearch(query) {
    try {
      const data = await api(`/api/chat/search?q=${encodeURIComponent(query)}`);
      if (els.search.value.trim() !== query) return;
      renderResults(data.users || []);
    } catch (error) {
      if (error.status === 401) {
        els.results.innerHTML = `<p class="chat-results-empty">Войди, чтобы искать людей</p>`;
      } else {
        els.results.innerHTML = `<p class="chat-results-empty">${esc(error.message)}</p>`;
      }
      els.results.hidden = false;
    }
  }

  function pingTyping() {
    if (!state.peer || state.profile) return;
    const now = Date.now();
    if (now - state.typingAt < 2500) return;
    state.typingAt = now;
    api("/api/chat/typing", { json: { username: state.peer.username } }).catch(() => {});
  }

  async function onSend(event) {
    event.preventDefault();
    const input = $("#chatInput");
    if (!input || !state.peer || state.sending) return;
    const body = input.value.trim();
    if (state.editing) {
      if (!body) return;
      state.sending = true;
      const button = $(".chat-send");
      if (button) button.disabled = true;
      try {
        const data = await api("/api/chat/edit", {
          json: { username: state.peer.username, message_id: state.editing.id, body },
        });
        upsertMessage(data.message);
        state.editing = null;
        input.value = "";
        input.style.height = "auto";
        renderComposerState();
        toast("Сообщение изменено");
      } catch (error) {
        if (error.status === 401) { state.user = null; goList(); }
        toast(error.message, true);
      } finally {
        state.sending = false;
        if (button) button.disabled = false;
        input.focus({ preventScroll: true });
      }
      return;
    }
    if (!body) return;
    state.sending = true;
    const button = $(".chat-send");
    if (button) button.disabled = true;
    const replyTo = state.replyTo ? state.replyTo.id : "";
    try {
      const data = await api("/api/chat/send", {
        json: { username: state.peer.username, body, reply_to: replyTo },
      });
      input.value = "";
      input.style.height = "auto";
      state.replyTo = null;
      renderComposerState();
      if (data.peer) state.peer = data.peer;
      upsertMessage(data.message);
      refreshList(true);
    } catch (error) {
      if (error.status === 401) { state.user = null; goList(); }
      toast(error.message, true);
    } finally {
      state.sending = false;
      if (button) button.disabled = false;
      input.focus({ preventScroll: true });
    }
  }

  async function sendTrack(trackId) {
    if (!state.peer || state.sending) return;
    state.sending = true;
    const replyTo = state.replyTo ? state.replyTo.id : "";
    try {
      const data = await api("/api/chat/send", {
        json: { username: state.peer.username, kind: "track", track_id: trackId, reply_to: replyTo },
      });
      state.replyTo = null;
      renderComposerState();
      if (data.peer) state.peer = data.peer;
      upsertMessage(data.message);
      closeSheets();
      toast("Трек отправлен");
      refreshList(true);
    } catch (error) {
      toast(error.message, true);
    } finally {
      state.sending = false;
    }
  }

  async function react(messageId, emoji) {
    if (!state.peer) return;
    try {
      const data = await api("/api/chat/react", {
        json: { username: state.peer.username, message_id: messageId, emoji },
      });
      upsertMessage(data.message);
    } catch (error) {
      toast(error.message, true);
    }
  }

  async function deleteMessage(messageId, mode = "both") {
    if (!state.peer) return;
    try {
      const data = await api("/api/chat/delete", {
        json: { username: state.peer.username, message_id: messageId, mode },
      });
      if (mode === "me") {
        state.messages = state.messages.filter((item) => item.id !== messageId);
        state.sig = "";
        applyMessages(state.messages, false);
        toast("Сообщение скрыто только у тебя");
      } else {
        upsertMessage(data.message);
        toast("Сообщение удалено у вас двоих");
      }
      refreshList(true);
    } catch (error) {
      toast(error.message, true);
    }
  }

  async function clearHistory(button) {
    if (!state.peer) return;
    if (state.confirmDelete !== "history") {
      state.confirmDelete = "history";
      window.clearTimeout(state.confirmDeleteTimer);
      if (button) {
        button.dataset.label = button.textContent;
        button.textContent = "Нажми ещё раз";
        button.classList.add("is-armed");
      }
      state.confirmDeleteTimer = window.setTimeout(() => {
        state.confirmDelete = "";
        if (button && button.isConnected) {
          button.textContent = button.dataset.label || "Очистить историю";
          button.classList.remove("is-armed");
        }
      }, 2600);
      return;
    }
    state.confirmDelete = "";
    try {
      await api("/api/chat/clear", { json: { username: state.peer.username } });
      state.messages = [];
      state.sig = "";
      applyMessages([], true);
      closeMenu();
      toast("История очищена");
      refreshList(true);
    } catch (error) {
      toast(error.message, true);
    }
  }

  function closeMenu() {
    const menu = $("#chatMenu");
    if (menu) menu.hidden = true;
    $("[data-chat-menu]")?.setAttribute("aria-expanded", "false");
  }

  /* -------------------------------------------------------------- профиль */

  function openPeerProfile() {
    if (!state.peer) return;
    const peer = state.peer;
    const cos = cosmeticsOf(peer);
    const equippedList = Array.isArray(peer.equipped_items) ? peer.equipped_items : [];
    const card = peerModal.querySelector(".chat-modal-card");
    if (card) card.className = "chat-modal-card" + (cos.theme ? ` ${esc(cos.theme.cls)}` : "");
    const months = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря"];
    const joined = peer.created_at ? new Date(peer.created_at) : null;
    const since = joined && !Number.isNaN(joined.getTime())
      ? `${months[joined.getMonth()]} ${joined.getFullYear()}`
      : "—";
    peerBody.innerHTML = `<div class="chat-peer">
      <div class="chat-peer-aura" aria-hidden="true"></div>
      <div class="chat-peer-avatar${cos.theme ? ` ${esc(cos.theme.cls)}` : ""}">${avatarMarkup(peer, "is-big")}</div>
      <p class="chat-peer-eyebrow">Профиль Neex</p>
      <h2 id="chatPeerTitle">${nameMarkup(peer)}</h2>
      <p class="chat-peer-nick">@${esc(peer.username || "")}</p>
      ${peer.status_text ? `<p class="chat-peer-status">${esc(peer.status_text)}</p>` : ""}
      ${peer.bio ? `<p class="chat-peer-bio">${esc(peer.bio)}</p>` : ""}
      <div class="chat-peer-meta">
        <div><span>В Neex с</span><strong>${esc(since)}</strong></div>
        <div><span>Предметы</span><strong>${equippedList.length ? `${equippedList.length} шт.` : "—"}</strong></div>
      </div>
      <div class="chat-peer-cosmetics">
        <span class="chat-peer-cosmetics-label">Косметика</span>
        ${equippedList.length
          ? `<div class="chat-peer-chips">${equippedList.map((item) => `<span class="chat-peer-chip ${esc(item.cls)}">${esc(item.text || item.name || "")}</span>`).join("")}</div>`
          : `<p>Пока без косметики. Коллекция пополняется в Neex coins.</p>`}
      </div>
      <div class="chat-peer-gifts">
        <span class="chat-peer-cosmetics-label">Подарки</span>
        ${giftsMarkup(state.peerGifts, "peer")}
      </div>
      <div class="chat-peer-actions">
        <button class="chat-peer-write" type="button" data-chat-modal-close>Написать сообщение</button>
        <button class="chat-peer-gift" type="button" data-chat-gift>${icon("i-gift")}Подарить</button>
      </div>
    </div>`;
    peerModal.hidden = false;
    document.body.classList.add("chat-modal-open");
    peerModal.querySelector(".chat-modal-close")?.focus({ preventScroll: true });
  }

  function closePeerProfile() {
    peerModal.hidden = true;
    peerBody.innerHTML = "";
    const card = peerModal.querySelector(".chat-modal-card");
    if (card) card.className = "chat-modal-card";
    document.body.classList.remove("chat-modal-open");
  }

  function openGiftInfo(id) {
    const gift = state.giftInfo[id];
    if (!gift) return;
    const self = gift.self === true;
    const limit = Number(gift.limit) || 0;
    const art = gift.type === "vinyl"
      ? `<span class="chat-profile-gift-art is-large" aria-hidden="true"><i></i></span>`
      : `<span class="chat-profile-gift-art is-large" aria-hidden="true"><b>${esc((gift.name || "N")[0])}</b></span>`;
    giftInfoBody.innerHTML = `<div class="chat-gift-info">
      <p class="chat-gift-info-eyebrow">Подарок Neex</p>
      <div class="chat-gift-info-stage">${art}</div>
      <h2 id="chatGiftInfoTitle">${esc(gift.name)}</h2>
      <p class="chat-gift-info-edition">Подарок № ${gift.edition || 1}</p>
      <div class="chat-gift-info-stats">
        <span>Выпущено <b>${gift.issued == null ? "—" : gift.issued}</b></span>
        <span>Лимит <b>${limit || "—"}</b></span>
        <span>Осталось <b>${gift.remaining == null ? "—" : gift.remaining}</b></span>
      </div>
      <div class="chat-gift-info-meta">
        <div><span>Отправитель</span><strong>${self ? "ты себе" : "@" + esc(gift.from_username || "neex")}</strong></div>
        <div><span>Дата</span><strong>${fmtDate(gift.created_at)}</strong></div>
      </div>
      ${gift.note ? `<p class="chat-gift-info-note">«${esc(gift.note)}»</p>` : ""}
      <button class="chat-gift-info-close" type="button" data-gift-info-close>Закрыть</button>
    </div>`;
    giftInfoModal.hidden = false;
    document.body.classList.add("chat-modal-open");
    giftInfoModal.querySelector(".chat-modal-close")?.focus({ preventScroll: true });
  }

  function closeGiftInfo() {
    giftInfoModal.hidden = true;
    giftInfoBody.innerHTML = "";
    if (peerModal.hidden && giftModal.hidden && trackModal.hidden) {
      document.body.classList.remove("chat-modal-open");
    }
  }

  async function openGiftPicker() {
    if (!state.peer || !state.peer.username) {
      toast("Сначала открой переписку", true);
      return false;
    }
    return openGiftPickerFor(state.peer.username);
  }

  async function openGiftPickerFor(username) {
    state.giftCustom = false;
    state.giftTarget = "";
    state.giftQty = 1;
    state.giftSending = false;
    const name = String(username || "").trim().replace(/^@+/, "");
    if (!name) {
      toast("Укажи юзернейм", true);
      return false;
    }
    if (!state.user) {
      window.NeexAuth?.open("login");
      return false;
    }
    const peer = state.chats.find((c) => c.peer.username === name) || { username: name, display_name: name };
    state.peer = peer;
    try {
      const data = await api("/api/shop/state");
      state.shop = data;
      renderGiftPicker();
      giftModal.hidden = false;
      document.body.classList.add("chat-modal-open");
    } catch (error) {
      toast(error.message, true);
    }
  }

  async function openGiftPickerCustom(giftId) {
    if (!state.user) {
      window.NeexAuth?.open("login");
      return false;
    }
    state.giftCustom = true;
    state.giftTarget = "";
    state.giftQty = 1;
    state.giftSending = false;
    state.giftDetailId = giftId || (Array.isArray(state.shop?.gift_items) ? state.shop.gift_items[0]?.id : "vinyl_neex");
    try {
      const data = await api("/api/shop/state");
      state.shop = data;
      renderGiftDetail();
      giftModal.hidden = false;
      document.body.classList.add("chat-modal-open");
    } catch (error) {
      toast(error.message, true);
    }
  }

  function renderGiftPicker() {
    const data = state.shop;
    if (!data) return;
    const items = Array.isArray(data.gift_items) ? data.gift_items : [];
    const coins = Number(data.coins) || 0;
    const peerName = state.peer ? (state.peer.display_name || state.peer.username) : "получателю";
    const lead = state.giftCustom
      ? `<p class="chat-gift-lead">Подарок придёт <strong>${esc(state.giftTarget || "пользователю")}</strong>. Он сразу появится в профиле и инвентаре.</p>`
      : `<p class="chat-gift-lead">Подарок для <strong>${esc(peerName)}</strong>. Он сразу появится в профиле и инвентаре.</p>`;
    const targetInput = state.giftCustom
      ? `<label class="chat-gift-note"><span>Получатель</span><input id="chatGiftTarget" type="text" maxlength="32" placeholder="Юзернейм" autocomplete="off" value="${esc(state.giftTarget)}"></label>`
      : "";
    giftBody.innerHTML = `<div class="chat-gift">
      ${targetInput}
      ${lead}
      <label class="chat-gift-note"><span>Подпись</span><input id="chatGiftNote" type="text" maxlength="120" placeholder="Например: за лучший плейлист" autocomplete="off"></label>
      <div class="chat-gift-grid">
        ${items.map((item) => {
          const short = coins < item.price;
          const swatch = item.type === "vinyl"
            ? `<span class="chat-gift-swatch ${esc(item.cls)} is-vinyl" aria-hidden="true"></span>`
            : `<span class="chat-gift-swatch ${esc(item.cls)}">${item.type === "theme" ? esc(item.name) : item.type === "badge" ? esc(item.text || "N") : "N"}</span>`;
          return `<button class="chat-gift-card${short ? " is-short" : ""}" type="button" data-chat-gift-open="${esc(item.id)}">
            ${swatch}
            <span class="chat-gift-name">${esc(item.name)}</span>
            <span class="chat-gift-price">${icon("i-coin")}${item.price}</span>
          </button>`;
        }).join("")}
      </div>
      <p class="chat-gift-balance">Баланс: <strong>${coins}</strong> Neex coins</p>
    </div>`;
  }

  function changeGiftQty(delta) {
    const items = Array.isArray(state.shop?.gift_items) ? state.shop.gift_items : [];
    const item = items.find((entry) => entry.id === state.giftDetailId);
    if (!item) return;
    const maxQty = Math.min(25, Math.max(0, Number(item.remaining) || 0));
    if (!maxQty) return;
    const target = $("#chatGiftTarget")?.value || "";
    const note = $("#chatGiftNote")?.value || "";
    state.giftQty = Math.min(maxQty, Math.max(1, state.giftQty + delta));
    renderGiftDetail();
    if ($("#chatGiftTarget")) $("#chatGiftTarget").value = target;
    if ($("#chatGiftNote")) $("#chatGiftNote").value = note;
  }

  function renderGiftDetail() {
    const data = state.shop;
    const item = (Array.isArray(data?.gift_items) ? data.gift_items : []).find((entry) => entry.id === state.giftDetailId) || null;
    if (!item) {
      renderGiftPicker();
      return;
    }
    const coins = Number(data?.coins) || 0;
    const maxQty = Math.min(25, Math.max(0, Number(item.remaining) || 0));
    const soldOut = maxQty <= 0;
    state.giftQty = soldOut ? 0 : Math.min(maxQty, Math.max(1, state.giftQty || 1));
    const total = item.price * state.giftQty;
    const canPay = !soldOut && coins >= total;
    giftBody.innerHTML = `<div class="chat-gift">
      ${state.giftCustom ? `<label class="chat-gift-note"><span>Получатель</span><input id="chatGiftTarget" type="text" maxlength="32" placeholder="Юзернейм" autocomplete="off" value="${esc(state.giftTarget)}"></label>` : ""}
      <div class="chat-gift">
        <div class="chat-gift-detail">
          <span class="chat-gift-swatch is-vinyl chat-gift-detail-swatch" aria-hidden="true"></span>
          <div class="chat-gift-detail-copy">
            <p class="chat-gift-eyebrow">Подарок № ${item.edition}</p>
            <h3 class="chat-gift-detail-name">${esc(item.name)}</h3>
            <p class="chat-gift-detail-meta">Выпущено: ${fmtNum(item.issued)} · Осталось: ${fmtNum(item.remaining)}</p>
            <p class="chat-gift-detail-price">${icon("i-coin")}${item.price}${state.giftQty > 1 ? ` × ${state.giftQty}` : ""}</p>
          </div>
        </div>
      </div>
      ${soldOut ? `<p class="chat-gift-soldout">Все ${fmtNum(item.limit)} подарков выпущены — отправка закрыта.</p>` : `
      <div class="chat-gift-qty">
        <span>Количество подарков</span>
        <div class="chat-gift-qty-control">
          <button type="button" data-chat-gift-qty="-1" aria-label="Уменьшить количество"${state.giftQty <= 1 ? " disabled" : ""}>−</button>
          <strong id="chatGiftQtyValue">${state.giftQty}</strong>
          <button type="button" data-chat-gift-qty="1" aria-label="Увеличить количество"${state.giftQty >= maxQty ? " disabled" : ""}>+</button>
        </div>
        <small>Итого: <b>${fmtNum(total)}</b> Neex coins</small>
      </div>`}
      <label class="chat-gift-note"><span>Подпись</span><input id="chatGiftNote" type="text" maxlength="120" placeholder="Например: за лучший плейлист" autocomplete="off"></label>
      <button class="chat-gift-send-btn" type="button" data-chat-gift-send="${esc(item.id)}"${canPay ? "" : " disabled"}>Отправить подарок</button>
      <p class="chat-gift-balance">Баланс: <strong>${coins}</strong> Neex coins</p>
    </div>`;
  }

  async function sendGift(cosmeticId) {
    if (state.giftSending) return;
    const custom = state.giftCustom;
    const target = (custom ? state.giftTarget : (state.peer && state.peer.username) || "")
      .trim()
      .replace(/^@+/, "");
    if (!target) {
      toast("Укажи юзернейм", true);
      $("#chatGiftTarget")?.focus();
      return;
    }
    const qty = Math.max(1, Number(state.giftQty) || 1);
    const noteInput = $("#chatGiftNote");
    const note = noteInput ? noteInput.value : "";
    const button = $("#chatGiftModal [data-chat-gift-send]");
    state.giftSending = true;
    if (button) button.disabled = true;
    try {
      const data = await api("/api/shop/gift", {
        json: { username: target, id: cosmeticId, note, qty },
      });
      state.shop = data;
      state.user = data.user || state.user;
      window.NeexAuth?.applyUser(state.user);
      window.dispatchEvent(new CustomEvent("neex:coins", { detail: { user: state.user } }));
      const gift = data.gift || {};
      toast(`${gift.qty || qty} × ${gift.name || "подарок"} — отправлено @${gift.to_username || target}`);
      closeSheets();
      if (custom) {
        window.dispatchEvent(new CustomEvent("neex:gift", { detail: { username: target } }));
        return;
      }
      try {
        const gifts = await api(`/api/chat/gifts?username=${encodeURIComponent(target)}`);
        state.peerGifts = Array.isArray(gifts.gifts) ? gifts.gifts : state.peerGifts;
      } catch (error) {
        /* подарок уже отправлен — список обновится позже */
      }
      if (!peerModal.hidden) {
        openPeerProfile();
        return;
      }
      if (state.peer && state.view === "messages") {
        state.sig = "";
        await pollThread();
        const box = $("#chatMessages");
        if (box) box.scrollTop = box.scrollHeight;
      }
    } catch (error) {
      toast(error.message, true);
      if (button) button.disabled = false;
    } finally {
      state.giftSending = false;
    }
  }

  async function openTrackPicker() {
    state.trackQuery = "";
    trackModal.hidden = false;
    document.body.classList.add("chat-modal-open");
    trackBody.innerHTML = `<div class="chat-sheet-loading"><span></span><p>Загружаем треки…</p></div>`;
    await ensureTracks();
    renderTrackPicker();
    $("#chatTrackSearch")?.focus({ preventScroll: true });
  }

  function renderTrackPicker() {
    const query = state.trackQuery.trim().toLowerCase();
    const tracks = (state.tracks || []).filter((track) => {
      if (!query) return true;
      return [track.title, track.artist, track.album, track.source_label]
        .filter(Boolean).join(" ").toLowerCase().includes(query);
    });
    if (!tracks.length) {
      trackBody.innerHTML = `<p class="chat-sheet-empty">${state.tracks && state.tracks.length ? "Ничего не нашли" : "В библиотеке пока нет треков"}</p>`;
      return;
    }
    trackBody.innerHTML = `<div class="chat-track-list">${tracks.map((track) => `
      <button class="chat-track-row" type="button" data-chat-send-track="${esc(track.id)}">
        <span class="chat-track-row-cover">${track.coverUrl ? `<img src="${esc(track.coverUrl)}" alt="" loading="lazy">` : `<img src="/api/cover/${encodeURIComponent(track.id)}" alt="" loading="lazy">`}</span>
        <span class="chat-track-row-copy"><strong>${esc(track.title || "Без названия")}</strong><small>${esc(track.artist || "Без исполнителя")}</small></span>
        <span class="chat-track-row-dur">${fmtDuration(track.duration)}</span>
        <span class="chat-track-row-add">${icon("i-plus")}</span>
      </button>`).join("")}</div>`;
  }

  function closeSheets() {
    trackModal.hidden = true;
    giftModal.hidden = true;
    state.giftCustom = false;
    state.giftTarget = "";
    state.giftQty = 1;
    if (peerModal.hidden && giftInfoModal.hidden) document.body.classList.remove("chat-modal-open");
  }

  /* ---------------------------------------------------------- уведомления */

  function ensureAudio() {
    if (!state.audio) {
      const Ctx = window.AudioContext || window.webkitAudioContext;
      if (Ctx) state.audio = new Ctx();
    }
    if (state.audio && state.audio.state === "suspended") state.audio.resume().catch(() => {});
    return state.audio;
  }

  function playPing() {
    const ctx = ensureAudio();
    if (!ctx) return;
    const start = ctx.currentTime + 0.02;
    [620, 840].forEach((frequency, index) => {
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      const at = start + index * 0.11;
      osc.type = "sine";
      osc.frequency.value = frequency;
      gain.gain.setValueAtTime(0, at);
      gain.gain.linearRampToValueAtTime(0.045, at + 0.012);
      gain.gain.exponentialRampToValueAtTime(0.0008, at + 0.19);
      osc.connect(gain).connect(ctx.destination);
      osc.start(at);
      osc.stop(at + 0.2);
    });
  }

  function toggleNotify() {
    state.notify = !state.notify;
    try {
      window.localStorage.setItem("neex.chatNotify", state.notify ? "1" : "0");
    } catch (error) { /* приватный режим */ }
    if (state.notify) {
      ensureAudio();
      if ("Notification" in window && Notification.permission === "default") {
        Notification.requestPermission().catch(() => {});
      }
      toast("Уведомления включены");
    } else {
      toast("Уведомления выключены");
    }
    const button = $("[data-chat-notify]");
    if (button) {
      button.classList.toggle("is-on", state.notify);
      button.setAttribute("aria-pressed", state.notify ? "true" : "false");
      button.innerHTML = icon(state.notify ? "i-bell" : "i-bell-off");
    }
  }

  /* ------------------------------------------------------------ навигация */

  function enterView() {
    state.view = "messages";
    state.profile = false;
    state.peer = null;
    closePeerProfile();
    closeGiftInfo();
    closeSheets();
    window.clearInterval(state.threadTimer);
    els.shell.classList.remove("has-thread");
    els.main.hidden = false;
    applyMe();
    renderEmpty();
    refreshList(true);
    ensureTracks();
  }

  function leaveView() {
    state.view = "";
    closePeerProfile();
    closeGiftInfo();
    closeSheets();
    window.clearInterval(state.threadTimer);
    els.shell.classList.remove("has-thread");
    els.results.hidden = true;
    if (state.lastUnread <= 0) document.title = "Neex — твой звук";
  }

  /* --------------------------------------------------------------- события */

  if (els.search) {
    els.search.addEventListener("input", () => {
      const query = els.search.value.trim();
      els.searchClear.hidden = !query;
      window.clearTimeout(state.searchTimer);
      if (query.length < 2) {
        els.results.hidden = true;
        els.results.innerHTML = "";
        state.searchResults = [];
        return;
      }
      els.results.innerHTML = `<p class="chat-results-empty">Ищем…</p>`;
      els.results.hidden = false;
      state.searchTimer = window.setTimeout(() => runSearch(query), 220);
    });
    els.search.addEventListener("keydown", (event) => {
      if (event.key === "Escape") clearSearch();
    });
  }

  els.searchClear?.addEventListener("click", () => {
    clearSearch();
    els.search.focus();
  });

  els.results?.addEventListener("click", (event) => {
    const button = event.target.closest("[data-chat-user]");
    if (!button) return;
    const peer = state.searchResults.find((item) => item.username === button.dataset.chatUser);
    if (!peer) return;
    clearSearch();
    openThread(peer);
  });

  els.list?.addEventListener("click", (event) => {
    const button = event.target.closest("[data-chat-open]");
    if (!button) return;
    const item = state.chats.find((chat) => chat.peer.username === button.dataset.chatOpen);
    if (item) openThread(item.peer);
  });

  els.main?.addEventListener("click", (event) => {
    const giftInfo = event.target.closest("[data-chat-gift-info]");
    if (giftInfo) {
      openGiftInfo(giftInfo.dataset.chatGiftInfo);
      return;
    }
    if (event.target.closest("[data-chat-peer-profile]")) {
      openPeerProfile();
      return;
    }
    if (event.target.closest("[data-chat-back]")) {
      goList();
      return;
    }
    if (event.target.closest("[data-chat-login]")) {
      window.NeexAuth?.open("login");
      return;
    }
    if (event.target.closest("[data-chat-cancel]")) {
      cancelComposer();
      return;
    }
    if (event.target.closest("[data-chat-notify]")) {
      toggleNotify();
      return;
    }
    if (event.target.closest("[data-chat-menu]")) {
      const menu = $("#chatMenu");
      if (menu) {
        menu.hidden = !menu.hidden;
        $("[data-chat-menu]")?.setAttribute("aria-expanded", menu.hidden ? "false" : "true");
      }
      return;
    }
    if (event.target.closest("[data-chat-menu-profile]")) {
      closeMenu();
      openPeerProfile();
      return;
    }
    if (event.target.closest("[data-chat-clear]")) {
      clearHistory(event.target.closest("[data-chat-clear]"));
      return;
    }
    if (event.target.closest("[data-chat-track]")) {
      openTrackPicker();
      return;
    }
    if (event.target.closest("[data-chat-edit-profile]")) {
      window.NeexAuth?.open("profile");
      return;
    }
    if (event.target.closest("[data-chat-shop]")) {
      window.location.hash = "#shop";
      return;
    }
    if (event.target.closest("[data-chat-gift]")) {
      openGiftPicker();
      return;
    }
    const play = event.target.closest("[data-chat-play]");
    if (play) {
      const id = play.dataset.chatPlay;
      if (window.NeexPlayer && typeof window.NeexPlayer.playTrack === "function") {
        if (!window.NeexPlayer.playTrack(id)) toast("Трек не найден в библиотеке", true);
      } else {
        toast("Плеер ещё загружается", true);
      }
      return;
    }
    const jump = event.target.closest("[data-chat-jump]");
    if (jump) {
      scrollToMessage(jump.dataset.chatJump);
      return;
    }
    const reaction = event.target.closest("[data-chat-react]");
    if (reaction) {
      event.preventDefault();
      event.stopPropagation();
      react(reaction.dataset.msg, reaction.dataset.chatReact);
      return;
    }
    const reply = event.target.closest("[data-chat-reply]");
    if (reply) {
      const message = messageById(reply.dataset.chatReply);
      if (message) startReply(message);
      return;
    }
    const edit = event.target.closest("[data-chat-edit]");
    if (edit) {
      const message = messageById(edit.dataset.chatEdit);
      if (message) startEdit(message);
      return;
    }
    const removeMine = event.target.closest("[data-chat-delete-mine]");
    const remove = event.target.closest("[data-chat-delete]");
    const target = removeMine || remove;
    if (target) {
      const id = removeMine ? removeMine.dataset.chatDeleteMine : remove.dataset.chatDelete;
      const key = (removeMine ? "me:" : "both:") + id;
      if (state.confirmDelete !== key) {
        state.confirmDelete = key;
        window.clearTimeout(state.confirmDeleteTimer);
        target.classList.add("is-armed");
        toast(removeMine ? "Нажми ещё раз — скроем у тебя" : "Нажми ещё раз — удалим у вас двоих");
        state.confirmDeleteTimer = window.setTimeout(() => {
          state.confirmDelete = "";
          target.classList.remove("is-armed");
        }, 2600);
        return;
      }
      state.confirmDelete = "";
      deleteMessage(id, removeMine ? "me" : "both");
      return;
    }
    if (event.pointerType === "touch" || window.matchMedia("(pointer: coarse)").matches) {
      const bubble = event.target.closest(".chat-bubble");
      if (bubble && !event.target.closest("button")) {
        const row = bubble.closest(".chat-msg");
        document.querySelectorAll(".chat-msg.is-open").forEach((item) => {
          if (item !== row) item.classList.remove("is-open");
        });
        row?.classList.toggle("is-open");
      }
    }
  });

  peerModal.addEventListener("click", (event) => {
    const giftInfo = event.target.closest("[data-chat-gift-info]");
    if (giftInfo) {
      openGiftInfo(giftInfo.dataset.chatGiftInfo);
      return;
    }
    if (event.target.closest("[data-chat-gift]")) {
      openGiftPicker();
      return;
    }
    const closer = event.target.closest("[data-chat-modal-close]");
    if (!closer) return;
    closePeerProfile();
    if (closer.classList.contains("chat-peer-write")) {
      window.setTimeout(() => {
        $("#chatInput")?.focus({ preventScroll: true });
      }, 70);
    }
  });

  trackModal.addEventListener("click", (event) => {
    if (event.target.closest("[data-chat-sheet-close]")) {
      closeSheets();
      return;
    }
    const row = event.target.closest("[data-chat-send-track]");
    if (row) sendTrack(row.dataset.chatSendTrack);
  });

  giftModal.addEventListener("click", (event) => {
    if (event.target.closest("[data-chat-sheet-close]")) {
      closeSheets();
      return;
    }
    const qty = event.target.closest("[data-chat-gift-qty]");
    if (qty && !qty.disabled) {
      changeGiftQty(Number(qty.dataset.chatGiftQty) || 0);
      return;
    }
    const open = event.target.closest("[data-chat-gift-open]");
    if (open) {
      const items = Array.isArray(state.shop?.gift_items) ? state.shop.gift_items : [];
      const entry = items.find((item) => item.id === open.dataset.chatGiftOpen);
      if (entry) {
        state.giftDetailId = entry.id;
        renderGiftDetail();
      }
      return;
    }
    const item = event.target.closest("[data-chat-gift-send]");
    if (item && !item.disabled) sendGift(item.dataset.chatGiftSend);
  });

  giftModal.addEventListener("input", (event) => {
    const input = event.target.closest("#chatGiftTarget");
    if (input) state.giftTarget = input.value;
  });

  giftInfoModal.addEventListener("click", (event) => {
    if (event.target.closest("[data-gift-info-close]")) closeGiftInfo();
  });

  $("#chatTrackSearch")?.addEventListener("input", (event) => {
    state.trackQuery = event.target.value;
    renderTrackPicker();
  });

  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") return;
    if (!giftInfoModal.hidden) {
      event.preventDefault();
      event.stopPropagation();
      closeGiftInfo();
      return;
    }
    if (!trackModal.hidden || !giftModal.hidden) {
      event.preventDefault();
      event.stopPropagation();
      closeSheets();
      return;
    }
    if (!peerModal.hidden) {
      event.preventDefault();
      event.stopPropagation();
      closePeerProfile();
      return;
    }
    if (!$("#chatMenu")?.hidden) {
      closeMenu();
    }
  }, true);

  document.addEventListener("click", (event) => {
    if (!event.target.closest(".chat-thread-actions")) closeMenu();
  });

  document.addEventListener("pointerdown", () => ensureAudio(), { once: true });

  els.me?.addEventListener("click", () => {
    if (!state.user) {
      window.NeexAuth?.open("login");
      return;
    }
    state.profile = true;
    state.peer = null;
    window.clearInterval(state.threadTimer);
    els.shell.classList.add("has-thread");
    renderProfile();
    renderList();
  });

  window.addEventListener("neex:view", (event) => {
    const name = event.detail && event.detail.view;
    if (name === "messages") enterView();
    else leaveView();
  });

  window.addEventListener("neex:auth", (event) => {
    state.user = (event.detail && event.detail.user) || null;
    applyMe();
    renderList();
    if (state.profile && state.user) renderProfile();
    if (state.view !== "messages") {
      refreshList(true);
      return;
    }
    if (!state.user) {
      state.peer = null;
      state.chats = [];
      goList();
      return;
    }
    refreshList(true);
    if (!state.peer && !state.profile) renderEmpty();
  });

  window.addEventListener("online", () => refreshList(true));

  window.NeexChat = {
    openGiftPickerFor: (username) => openGiftPickerFor(username),
    openGiftPickerCustom: (giftId) => openGiftPickerCustom(giftId),
    pickGiftUsername: () => (Array.isArray(state.chats) ? state.chats : []).map((c) => c.peer.username).filter(Boolean)[0] || "",
  };

  /* ----------------------------------------------------------------- старт */

  (async function init() {
    try {
      await loadMe();
    } catch (error) {
      if (error && (error.status === 401 || error.code === "auth_required")) {
        state.user = null;
      }
    }
    applyMe();
    renderList();
    await refreshList(true);
    ensureTracks();
    window.clearInterval(state.listTimer);
    state.listTimer = window.setInterval(() => {
      if (document.visibilityState === "visible") refreshList(true);
    }, 15000);
  })();
})();
