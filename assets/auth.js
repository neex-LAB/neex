/* Neex — аккаунты, онлайн-присутствие и личные треки.
   Модуль живёт отдельно от neex.js и не меняет логику плеера. */
(() => {
  "use strict";

  const mount = document.getElementById("authMount");
  if (!mount) return;

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  const esc = (value) => String(value == null ? "" : value).replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[ch]));
  const icon = (name) => `<svg class="icon" aria-hidden="true"><use href="#${name}"></use></svg>`;
  const sleep = (ms) => new Promise((resolve) => window.setTimeout(resolve, ms));

  const state = {
    user: null,
    csrf: "",
    providers: {},
    online: null,
    view: "login",
    savedIds: new Set(),
    mineOnly: false,
    busy: false,
    resetToken: "",
    phoneChallenge: null,
    phoneRaw: "",
    phoneMasked: "",
    devCode: "",
    verifyUrl: "",
    resetUrl: "",
    forgotSent: "",
    notice: "",
    error: "",
    pollTimer: null,
  };

  mount.innerHTML = `
    <span class="online-chip" id="onlineChip" hidden title="Сейчас на сайте">
      <span class="online-dot" aria-hidden="true"></span>
      <span class="online-num" id="onlineNum">0</span>
      <span class="online-label">онлайн</span>
    </span>
    <button class="account-btn" id="accountBtn" type="button" aria-haspopup="dialog" aria-label="Аккаунт Neex">
      <span class="account-avatar" id="accountAvatar" aria-hidden="true">${icon("i-user")}</span>
      <span class="account-text" id="accountText">Войти</span>
      <span class="account-badge" id="accountBadge" hidden></span>
    </button>`;

  const overlay = document.createElement("div");
  overlay.className = "neex-auth";
  overlay.id = "neexAuth";
  overlay.hidden = true;
  overlay.innerHTML = `
    <div class="auth-backdrop" data-auth-close></div>
    <section class="auth-panel" role="dialog" aria-modal="true" aria-labelledby="authTitle">
      <header class="auth-head">
        <div>
          <p class="auth-eyebrow"><i></i>Аккаунт Neex</p>
          <h2 id="authTitle">Вход</h2>
        </div>
        <button class="auth-close" type="button" data-auth-close aria-label="Закрыть">${icon("i-x")}</button>
      </header>
      <div class="auth-body" id="authBody"></div>
    </section>`;
  document.body.appendChild(overlay);

  const body = $("#authBody");
  const title = $("#authTitle");
  const accountBtn = $("#accountBtn");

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
    if (data && data.providers) state.providers = data.providers;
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
    window.setTimeout(remove, isError ? 6500 : 4500);
    item.addEventListener("click", remove);
  }

  /* ------------------------------------------------------------ интерфейс */

  function setOnline(value) {
    state.online = value;
    const chip = $("#onlineChip");
    const num = $("#onlineNum");
    if (!chip || !num) return;
    if (value === null || value === undefined || Number.isNaN(Number(value))) {
      chip.hidden = true;
      return;
    }
    const safe = Math.max(0, Math.floor(Number(value) || 0));
    num.textContent = safe > 999 ? "999+" : String(safe);
    chip.title = `Сейчас на сайте: ${safe}`;
    chip.setAttribute("aria-label", `Сейчас на сайте: ${safe}`);
    chip.hidden = false;
  }

  function userInitial(user) {
    const source = String((user && (user.display_name || user.email || user.phone)) || "N").trim();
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

  function cosBadge(item, extra = "") {
    if (!item) return "";
    return `<span class="cos-badge ${esc(item.cls)} ${extra}">${esc(item.text || item.name || "")}</span>`;
  }

  function paintHeader() {
    const avatar = $("#accountAvatar");
    const text = $("#accountText");
    const badge = $("#accountBadge");
    const user = state.user;
    accountBtn.classList.toggle("is-user", Boolean(user));
    if (user) {
      const cos = cosmeticsOf(user);
      accountBtn.setAttribute("aria-label", `Аккаунт: ${user.display_name || user.email || "Neex"}`);
      if (text) text.textContent = user.display_name || "Аккаунт";
      if (avatar) {
        avatar.className = "account-avatar" + (cos.ring ? ` cos-ring ${cos.ring.cls}` : "");
        avatar.innerHTML = user.avatar_url
          ? `<img src="${esc(user.avatar_url)}" alt="" referrerpolicy="no-referrer">`
          : esc(userInitial(user));
      }
      if (badge) {
        if (cos.badge) {
          badge.className = `account-badge cos-badge ${cos.badge.cls}`;
          badge.textContent = cos.badge.text || cos.badge.name || "";
          badge.hidden = false;
        } else {
          badge.hidden = true;
          badge.textContent = "";
        }
      }
    } else {
      accountBtn.setAttribute("aria-label", "Войти в Neex");
      if (text) text.textContent = "Войти";
      if (avatar) {
        avatar.className = "account-avatar";
        avatar.innerHTML = icon("i-user");
      }
      if (badge) badge.hidden = true;
    }
    document.body.classList.toggle("auth-logged-in", Boolean(user));
    if (!user) {
      state.savedIds = new Set();
      state.mineOnly = false;
      document.body.classList.remove("auth-only-mine");
    }
    ensureMineButton();
    syncTrackRows();
    window.dispatchEvent(new CustomEvent("neex:auth", { detail: { user: user || null } }));
  }

  function tabs(active) {
    return `<div class="auth-tabs" role="tablist">
      <button class="auth-tab${active === "login" ? " is-active" : ""}" type="button" role="tab" aria-selected="${active === "login"}" data-auth-view="login">Вход</button>
      <button class="auth-tab${active === "register" ? " is-active" : ""}" type="button" role="tab" aria-selected="${active === "register"}" data-auth-view="register">Регистрация</button>
    </div>`;
  }

  function errorMarkup() {
    return state.error ? `<p class="auth-error" role="alert">${esc(state.error)}</p>` : "";
  }

  function googleMarkup() {
    if (!state.providers || !state.providers.google) return "";
    return `<div class="auth-sep">или</div>
      <a class="auth-google" href="/api/auth/google/start">Продолжить с Google</a>`;
  }

  function renderLogin() {
    title.textContent = "Вход";
    body.innerHTML = `
      ${tabs("login")}
      <form class="auth-form" data-auth-form="login" novalidate>
        <label class="auth-field"><span>Email</span>
          <input name="email" type="text" autocomplete="username" placeholder="email или юзернейм" required>
        </label>
        <label class="auth-field"><span>Пароль</span>
          <input name="password" type="password" autocomplete="current-password" placeholder="Твой пароль" required>
        </label>
        ${errorMarkup()}
        <button class="auth-submit" type="submit">Войти</button>
      </form>
      ${googleMarkup()}
      ${state.notice ? `<p class="auth-note">${esc(state.notice)}</p>` : ""}
      <div class="auth-links">
        <button type="button" data-auth-view="register">Создать аккаунт</button>
        <button type="button" data-auth-view="forgot">Забыл пароль</button>
      </div>
      ${state.providers && state.providers.phone ? `<button class="auth-alt" type="button" data-auth-view="phone" style="margin-top:10px">Войти по телефону</button>` : ""}`;
  }

  function renderRegister() {
    title.textContent = "Регистрация";
    body.innerHTML = `
      ${tabs("register")}
      <form class="auth-form" data-auth-form="register" novalidate>
        <label class="auth-field"><span>Как тебя зовут</span>
          <input name="display_name" type="text" autocomplete="nickname" maxlength="60" placeholder="Имя или псевдоним">
        </label>
        <label class="auth-field"><span>Юзернейм</span>
          <input name="username" type="text" autocomplete="username" minlength="4" maxlength="32" placeholder="neex_listener" required>
          <small data-username-status>4–32 символа: буквы, цифры и _. Только один на аккаунт.</small>
        </label>
        <label class="auth-field"><span>Email</span>
          <input name="email" type="text" autocomplete="username" placeholder="email или юзернейм" required>
        </label>
        <label class="auth-field"><span>Пароль</span>
          <input name="password" type="password" autocomplete="new-password" minlength="10" placeholder="Минимум 10 символов" required>
          <small>Не короче 10 символов. Лучше длинная фраза.</small>
        </label>
        <label class="auth-field"><span>Повтори пароль</span>
          <input name="password2" type="password" autocomplete="new-password" minlength="10" placeholder="Ещё раз" required>
        </label>
        ${errorMarkup()}
        <button class="auth-submit" type="submit">Создать аккаунт</button>
      </form>
      ${googleMarkup()}
      <div class="auth-links"><button type="button" data-auth-view="login">Уже есть аккаунт</button></div>`;
  }

  function renderForgot() {
    title.textContent = "Новый пароль";
    body.innerHTML = `
      <button class="auth-back" type="button" data-auth-view="login">${icon("i-chevron-left")}Назад ко входу</button>
      <form class="auth-form" data-auth-form="forgot" novalidate>
        <label class="auth-field"><span>Email аккаунта</span>
          <input name="email" type="text" autocomplete="username" placeholder="email или юзернейм" required>
        </label>
        ${state.forgotSent ? `<p class="auth-note">${state.resetUrl
          ? "Почта на этом сервере пока не подключена. Открой ссылку ниже, чтобы задать новый пароль — она действует один час."
          : "Если адрес есть в Neex, письмо со ссылкой уже отправлено. Ссылка действует один час."}</p>` : ""}
        ${state.resetUrl ? `<a class="auth-submit auth-verify-link" href="${esc(state.resetUrl)}">Задать новый пароль</a>` : ""}
        ${errorMarkup()}
        <button class="auth-submit" type="submit">Отправить ссылку</button>
      </form>`;
  }

  function renderReset() {
    title.textContent = "Сброс пароля";
    body.innerHTML = `
      <button class="auth-back" type="button" data-auth-view="login">${icon("i-chevron-left")}Назад ко входу</button>
      <form class="auth-form" data-auth-form="reset" novalidate>
        <label class="auth-field"><span>Новый пароль</span>
          <input name="password" type="password" autocomplete="new-password" minlength="10" placeholder="Минимум 10 символов" required>
          <small>После смены пароля все старые сеансы завершатся.</small>
        </label>
        <label class="auth-field"><span>Повтори пароль</span>
          <input name="password2" type="password" autocomplete="new-password" minlength="10" placeholder="Ещё раз" required>
        </label>
        ${errorMarkup()}
        <button class="auth-submit" type="submit">Сохранить пароль</button>
      </form>`;
  }

  function renderPhone() {
    title.textContent = "Вход по телефону";
    body.innerHTML = `
      <button class="auth-back" type="button" data-auth-view="login">${icon("i-chevron-left")}Назад ко входу</button>
      <form class="auth-form" data-auth-form="phone" novalidate>
        <label class="auth-field"><span>Номер телефона</span>
          <input name="phone" type="tel" autocomplete="tel" inputmode="tel" placeholder="+7 999 123-45-67" required>
          <small>Пришлём шестизначный код по SMS.</small>
        </label>
        ${errorMarkup()}
        <button class="auth-submit" type="submit">Получить код</button>
      </form>`;
  }

  function renderPhoneCode() {
    title.textContent = "Код из SMS";
    const left = state.phoneMasked ? `Код отправлен на ${esc(state.phoneMasked)}.` : "Код отправлен.";
    body.innerHTML = `
      <button class="auth-back" type="button" data-auth-view="phone">${icon("i-chevron-left")}Другой номер</button>
      <form class="auth-form" data-auth-form="phone-code" novalidate>
        <p class="auth-note">${left} Он действует 5 минут.</p>
        ${state.devCode ? `<p class="auth-dev-code">Код для проверки: ${esc(state.devCode)}</p>` : ""}
        <label class="auth-field"><span>Шестизначный код</span>
          <input name="code" type="text" autocomplete="one-time-code" inputmode="numeric" pattern="[0-9]{6}" maxlength="6" placeholder="000000" required>
        </label>
        ${errorMarkup()}
        <button class="auth-submit" type="submit">Войти</button>
      </form>
      <div class="auth-links"><button type="button" data-auth-resend-code>Отправить код ещё раз</button></div>`;
  }

  function renderUsername() {
    const user = state.user || {};
    title.textContent = user.username ? "Сменить юзернейм" : "Юзернейм";
    body.innerHTML = `
      <button class="auth-back" type="button" data-auth-view="account">${icon("i-chevron-left")}Назад в аккаунт</button>
      <form class="auth-form" data-auth-form="username" novalidate>
        <label class="auth-field"><span>Юзернейм</span>
          <input name="username" type="text" autocomplete="username" minlength="4" maxlength="32" value="${esc(user.username || "")}" placeholder="neex_listener" required>
          <small data-username-status>4–32 символа: буквы, цифры и _. Один уникальный юзернейм на аккаунт.</small>
        </label>
        ${errorMarkup()}
        <button class="auth-submit" type="submit">Сохранить юзернейм</button>
      </form>`;
  }

  function renderAccount() {
    const user = state.user || {};
    title.textContent = "Аккаунт";
    const contact = user.email || user.phone_masked || user.phone || "Без контакта";
    const verified = user.email ? user.email_verified : user.phone_verified;
    const cos = cosmeticsOf(user);
    const equippedList = Array.isArray(user.equipped_items) ? user.equipped_items : [];
    const badge = user.email
      ? (user.email_verified
        ? `<span class="auth-badge ok">${icon("i-check")}Почта подтверждена</span>`
        : `<span class="auth-badge warn">Почта не подтверждена <button type="button" data-auth-resend>Подтвердить</button></span>`)
      : (user.phone_verified ? `<span class="auth-badge ok">${icon("i-check")}Телефон подтверждён</span>` : "");
    body.innerHTML = `
      <div class="auth-account-head${cos.theme ? ` ${esc(cos.theme.cls)}` : ""}">
        <span class="auth-avatar-lg${cos.ring ? ` cos-ring ${esc(cos.ring.cls)}` : ""}" aria-hidden="true">${user.avatar_url ? `<img src="${esc(user.avatar_url)}" alt="" referrerpolicy="no-referrer">` : esc(userInitial(user))}</span>
        <div class="auth-account-name">
          <strong>${esc(user.display_name || "Слушатель")} ${cosBadge(cos.badge)}</strong>
          <span>${esc(contact)}</span>
        </div>
      </div>
      <div class="auth-badges">
        <span class="auth-badge auth-username-badge ${user.username ? "ok" : "warn"}">${user.username ? "@" + esc(user.username) : "Юзернейм не задан"}</span>
        ${badge || `<span class="auth-badge">Аккаунт Neex</span>`}
      </div>
      <div class="auth-stats">
        <div class="auth-stat"><span>Мои треки</span><strong id="authSavedCount">${state.savedIds.size}</strong></div>
        <div class="auth-stat"><span>Neex coins</span><strong>${esc(user.coins || 0)}</strong></div>
        <div class="auth-stat"><span>Сейчас онлайн</span><strong>${state.online === null ? "—" : esc(state.online)}</strong></div>
      </div>
      <div class="auth-cosmetics">
        <div class="auth-cosmetics-head">
          <span>Косметика</span>
          <button type="button" data-auth-shop>Магазин</button>
        </div>
        ${equippedList.length
          ? `<div class="auth-cosmetics-list">${equippedList.map((item) => `<span class="auth-cosmetics-chip ${esc(item.cls)}">${esc(item.text || item.name || "")}</span>`).join("")}</div>`
          : `<p class="auth-cosmetics-empty">Пока ничего не надето. Загляни в Neex coins.</p>`}
      </div>
      ${state.notice ? `<p class="auth-note">${esc(state.notice)}</p>` : ""}
      ${errorMarkup()}
      ${state.verifyUrl && !user.email_verified ? `<a class="auth-submit auth-verify-link" href="${esc(state.verifyUrl)}">Подтвердить почту</a>` : ""}
      <div class="auth-account-actions">
        <button class="auth-submit" type="button" data-auth-mine>Открыть мои треки</button>
        <button class="auth-alt" type="button" data-auth-view="profile">Редактировать профиль</button>
        <button class="auth-alt" type="button" data-auth-view="username">${user.username ? "Сменить юзернейм" : "Задать юзернейм"}</button>
        <button class="auth-alt danger" type="button" data-auth-logout>Выйти из аккаунта</button>
      </div>`;
    state.notice = "";
  }

  function renderProfile() {
    const user = state.user || {};
    title.textContent = "Профиль";
    const avatarSrc = state.profileAvatar !== undefined ? state.profileAvatar : (user.avatar_url || "");
    body.innerHTML = `
      <button class="auth-back" type="button" data-auth-view="account">${icon("i-chevron-left")}Назад в аккаунт</button>
      <form class="auth-form" data-auth-form="profile" novalidate>
        <div class="auth-profile-avatar">
          <span class="auth-avatar-lg" data-profile-preview aria-hidden="true">${avatarSrc ? `<img src="${esc(avatarSrc)}" alt="" referrerpolicy="no-referrer">` : esc(userInitial(user))}</span>
          <div class="auth-profile-avatar-actions">
            <label class="auth-alt auth-avatar-pick">
              <input type="file" accept="image/png,image/jpeg,image/webp" data-auth-avatar hidden>
              Загрузить фото
            </label>
            ${avatarSrc ? `<button class="auth-alt danger" type="button" data-auth-avatar-clear>Убрать</button>` : `<button class="auth-alt danger" type="button" data-auth-avatar-clear hidden>Убрать</button>`}
          </div>
          <small class="auth-profile-hint">Квадратное фото до 2 МБ. Neex сожмёт его сам.</small>
        </div>
        <label class="auth-field"><span>Имя</span>
          <input name="display_name" type="text" maxlength="60" value="${esc(user.display_name || "")}" placeholder="Как тебя звать" autocomplete="nickname">
        </label>
        <label class="auth-field"><span>Статус</span>
          <input name="status_text" type="text" maxlength="60" value="${esc(user.status_text || "")}" placeholder="Например: слушаю ночью" autocomplete="off">
          <small>Короткая строка рядом с ником в профиле.</small>
        </label>
        <label class="auth-field"><span>О себе</span>
          <textarea name="bio" rows="3" maxlength="180" placeholder="Пара слов о твоём звуке">${esc(user.bio || "")}</textarea>
        </label>
        ${errorMarkup()}
        <button class="auth-submit" type="submit">Сохранить профиль</button>
      </form>`;
  }

  function paintProfileAvatar() {
    const holder = body.querySelector("[data-profile-preview]");
    if (!holder) return;
    const user = state.user || {};
    const src = state.profileAvatar !== undefined ? state.profileAvatar : (user.avatar_url || "");
    holder.innerHTML = src ? `<img src="${esc(src)}" alt="" referrerpolicy="no-referrer">` : esc(userInitial(user));
    const clear = body.querySelector("[data-auth-avatar-clear]");
    if (clear) clear.hidden = !src;
  }

  function render() {
    state.error = "";
    const views = {
      login: renderLogin,
      register: renderRegister,
      forgot: renderForgot,
      reset: renderReset,
      phone: renderPhone,
      phoneCode: renderPhoneCode,
      account: renderAccount,
      profile: renderProfile,
      username: renderUsername,
    };
    (views[state.view] || renderLogin)();
    const first = body.querySelector("input:not([type=hidden])");
    if (first && !window.matchMedia("(pointer: coarse)").matches) {
      window.setTimeout(() => first.focus({ preventScroll: true }), 60);
    }
  }

  function openAuth(view) {
    state.view = view || (state.user ? "account" : "login");
    if (state.view === "profile") state.profileAvatar = undefined;
    state.error = "";
    render();
    overlay.hidden = false;
    document.body.classList.add("auth-open");
  }

  function closeAuth() {
    overlay.hidden = true;
    document.body.classList.remove("auth-open");
    state.error = "";
    state.forgotSent = "";
    state.resetUrl = "";
    state.notice = "";
  }

  function setBusy(form, busy, label) {
    state.busy = busy;
    const button = form.querySelector("button[type=submit]");
    if (!button) return;
    if (busy) {
      button.dataset.label = button.textContent;
      button.textContent = label || "Подожди…";
      button.disabled = true;
    } else {
      button.textContent = button.dataset.label || button.textContent;
      button.disabled = false;
    }
  }

  function showError(message) {
    state.error = message || "Что-то пошло не так";
    const holder = body.querySelector(".auth-error");
    if (holder) {
      holder.textContent = state.error;
    } else {
      const form = body.querySelector("form");
      if (form) form.insertAdjacentHTML("beforeend", `<p class="auth-error" role="alert">${esc(state.error)}</p>`);
    }
  }

  function applyAuth(data) {
    if (Object.prototype.hasOwnProperty.call(data, "user")) state.user = data.user;
    if (data.providers) state.providers = data.providers;
    paintHeader();
    if (state.user) refreshPlaylist();
  }

  /* --------------------------------------------------------- действия */

  async function loadMe() {
    try {
      const data = await api("/api/auth/me");
      state.csrf = data.csrf || state.csrf;
      state.providers = data.providers || state.providers;
      state.user = data.user || null;
      if (!state.user || state.user.email_verified) state.verifyUrl = "";
      if (typeof data.online === "number") setOnline(data.online);
      paintHeader();
      if (state.user) await refreshPlaylist();
    } catch (error) {
      setOnline(null);
      // Only a real "not logged in" answer may drop the user. Network hiccups
      // (Railway cold start) must not broadcast a fake logout to other modules.
      if (error && (error.status === 401 || error.code === "auth_required")) {
        state.user = null;
        paintHeader();
      }
    }
  }

  async function refreshPlaylist() {
    if (!state.user) {
      state.savedIds = new Set();
      syncTrackRows();
      return;
    }
    try {
      const data = await api("/api/playlist");
      state.savedIds = new Set(Array.isArray(data.track_ids) ? data.track_ids : []);
      syncTrackRows();
      const count = $("#authSavedCount");
      if (count) count.textContent = String(state.savedIds.size);
    } catch (error) {
      /* плейлист не должен ломать вход */
    }
  }

  async function toggleSave(trackId) {
    if (!state.user) {
      openAuth("login");
      return;
    }
    if (!trackId) return;
    try {
      const data = await api("/api/playlist/toggle", { json: { track_id: trackId } });
      state.savedIds = new Set(Array.isArray(data.track_ids) ? data.track_ids : []);
      syncTrackRows();
      toast(data.saved ? "Трек сохранён в мои треки" : "Трек убран из моих треков");
    } catch (error) {
      if (error.code === "auth_required") {
        state.user = null;
        paintHeader();
        openAuth("login");
      }
      toast(error.message, true);
    }
  }

  async function pingPresence() {
    try {
      const data = await api("/api/presence/ping", { method: "POST" });
      setOnline(data.online);
    } catch (error) {
      /* счётчик просто останется на последнем значении */
    }
  }

  async function logout() {
    try {
      await api("/api/auth/logout", { method: "POST" });
    } catch (error) {
      /* даже если сервер не ответил, локально выходим */
    }
    state.user = null;
    state.savedIds = new Set();
    state.mineOnly = false;
    document.body.classList.remove("auth-only-mine");
    paintHeader();
    closeAuth();
    toast("Ты вышел из аккаунта");
  }

  async function resendVerification() {
    try {
      const data = await api("/api/auth/verify-email/resend", { method: "POST" });
      if (data.already_verified) {
        state.user = { ...state.user, email_verified: true };
        paintHeader();
        openAuth("account");
        toast("Почта уже подтверждена");
      } else {
        state.verifyUrl = data.verification_url || "";
        state.notice = state.verifyUrl
          ? "Почта на этом сервере пока не подключена. Подтверди адрес кнопкой ниже — ссылка действует 24 часа."
          : "Письмо отправлено. Проверь почту.";
        openAuth("account");
        toast(state.verifyUrl ? "Ссылка для подтверждения готова" : "Письмо отправлено");
      }
    } catch (error) {
      showError(error.message);
    }
  }

  /* ------------------------------------------------------ личные треки */

  function ensureMineButton() {
    const actions = $(".toolbar-actions");
    if (!actions) return;
    let button = document.getElementById("authMineBtn");
    if (!state.user) {
      if (button) button.remove();
      return;
    }
    if (!button) {
      button = document.createElement("button");
      button.id = "authMineBtn";
      button.type = "button";
      button.className = "btn btn-ghost auth-mine-btn";
      button.innerHTML = `${icon("i-check")}<span>Мои треки</span>`;
      button.addEventListener("click", () => {
        state.mineOnly = !state.mineOnly;
        document.body.classList.toggle("auth-only-mine", state.mineOnly);
        button.classList.toggle("is-active", state.mineOnly);
        syncTrackRows();
        if (state.mineOnly && !state.savedIds.size) toast("Пока пусто. Добавь треки кнопкой «+» в строке трека.");
      });
      actions.appendChild(button);
    }
    button.classList.toggle("is-active", state.mineOnly);
  }

  function ensureMineEmpty() {
    const tracklist = document.getElementById("tracklist");
    if (!tracklist) return null;
    let note = document.getElementById("authMineEmpty");
    if (!note) {
      note = document.createElement("p");
      note.id = "authMineEmpty";
      note.className = "auth-mine-empty";
      note.hidden = true;
      note.textContent = "В «Моих треках» пока пусто. Нажми «+» рядом с любым треком.";
      const rows = document.getElementById("trackRows");
      if (rows && rows.parentNode) rows.parentNode.insertBefore(note, rows.nextSibling);
      else tracklist.appendChild(note);
    }
    return note;
  }

  function syncTrackRows() {
    const rows = $$("#trackRows .track-row");
    rows.forEach((row) => {
      const trackId = row.dataset.id || "";
      let button = row.querySelector("[data-auth-save]");
      if (!state.user) {
        if (button) button.remove();
        row.classList.remove("is-saved");
        return;
      }
      if (!button) {
        button = document.createElement("button");
        button.type = "button";
        button.className = "auth-save";
        button.dataset.authSave = trackId;
        const actions = row.querySelector(".tr-actions");
        if (actions) actions.insertBefore(button, actions.firstChild);
      }
      button.dataset.authSave = trackId;
      const saved = state.savedIds.has(trackId);
      row.classList.toggle("is-saved", saved);
      button.setAttribute("aria-pressed", saved ? "true" : "false");
      button.setAttribute("aria-label", saved ? "Убрать из моих треков" : "Сохранить в мои треки");
      button.title = saved ? "Убрать из моих треков" : "Сохранить в мои треки";
      button.innerHTML = icon(saved ? "i-check" : "i-plus");
    });
    const empty = ensureMineEmpty();
    if (empty) {
      const visibleSaved = rows.some((row) => row.classList.contains("is-saved"));
      empty.hidden = !(state.mineOnly && rows.length > 0 && !visibleSaved);
    }
    const count = $("#authSavedCount");
    if (count) count.textContent = String(state.savedIds.size);
  }

  /* ------------------------------------------------------------- формы */

  function readAvatar(file) {
    return new Promise((resolve, reject) => {
      if (!file || !/^image\//.test(file.type || "")) {
        reject(new Error("Выбери изображение"));
        return;
      }
      if (file.size > 6_000_000) {
        reject(new Error("Файл больше 6 МБ"));
        return;
      }
      const reader = new FileReader();
      reader.onerror = () => reject(new Error("Не удалось прочитать файл"));
      reader.onload = () => {
        const img = new Image();
        img.onerror = () => reject(new Error("Не удалось открыть изображение"));
        img.onload = () => {
          const size = 256;
          const canvas = document.createElement("canvas");
          canvas.width = size;
          canvas.height = size;
          const ctx = canvas.getContext("2d");
          const side = Math.min(img.width, img.height) || size;
          const sx = (img.width - side) / 2;
          const sy = (img.height - side) / 2;
          ctx.drawImage(img, sx, sy, side, side, 0, 0, size, size);
          resolve(canvas.toDataURL("image/jpeg", 0.82));
        };
        img.src = String(reader.result || "");
      };
      reader.readAsDataURL(file);
    });
  }

  async function submitForm(type, form) {
    if (state.busy) return;
    const values = Object.fromEntries(new FormData(form).entries());
    if (type === "register" || type === "reset") {
      if (String(values.password || "") !== String(values.password2 || "")) {
        showError("Пароли не совпадают");
        return;
      }
    }
    if (type === "register" || type === "username") {
      const nickname = String(values.username || "").trim().replace(/^@/, "");
      if (!nickname) {
        showError("Придумай юзернейм");
        return;
      }
      if (!/^[\p{L}\p{N}_]{4,32}$/u.test(nickname)) {
        showError("Юзернейм: 4–32 символа, буквы, цифры и _");
        return;
      }
      values.username = nickname;
    }
    if (type === "phone-code") {
      values.code = String(values.code || "").replace(/\D+/g, "");
      if (values.code.length !== 6) {
        showError("Введи шестизначный код");
        return;
      }
    }
    setBusy(form, true);
    state.error = "";
    try {
      if (type === "login") {
        const data = await api("/api/auth/login", {
          json: { email: String(values.email || "").trim().replace(/^@+/, ""), password: values.password },
        });
        applyAuth(data);
        closeAuth();
        toast(`С возвращением, ${state.user.display_name || "слушатель"}`);
      } else if (type === "register") {
        const data = await api("/api/auth/register", {
          json: {
            email: values.email,
            password: values.password,
            display_name: values.display_name,
            username: values.username,
          },
        });
        applyAuth(data);
        state.view = "account";
        state.verifyUrl = data.verification_url || "";
        state.notice = state.verifyUrl
          ? "Аккаунт создан. Почта на этом сервере пока не подключена — подтверди адрес кнопкой ниже."
          : (data.verification_configured === false
            ? "Аккаунт создан. Почта на сервере не настроена, письмо не отправлено — аккаунт полностью работает."
            : (data.verification_sent
              ? "Аккаунт создан. Мы отправили письмо для подтверждения почты."
              : "Аккаунт создан."));
        openAuth("account");
        toast("Аккаунт создан");
      } else if (type === "username") {
        const data = await api("/api/auth/username", {
          json: { username: values.username },
        });
        applyAuth(data);
        state.view = "account";
        state.notice = "Юзернейм сохранён.";
        renderAccount();
        toast("Юзернейм обновлён");
      } else if (type === "profile") {
        const payload = {
          display_name: values.display_name || "",
          bio: values.bio || "",
          status_text: values.status_text || "",
        };
        if (state.profileAvatar !== undefined) payload.avatar = state.profileAvatar;
        const data = await api("/api/auth/profile", { json: payload });
        applyAuth(data);
        state.profileAvatar = undefined;
        state.view = "account";
        state.notice = "Профиль обновлён.";
        renderAccount();
        toast("Профиль обновлён");
      } else if (type === "forgot") {
        const data = await api("/api/auth/forgot-password", { json: { email: values.email } });
        state.forgotSent = values.email || "1";
        state.resetUrl = data.reset_url || "";
        renderForgot();
      } else if (type === "reset") {
        await api("/api/auth/reset-password", {
          json: { token: state.resetToken, password: values.password },
        });
        state.resetToken = "";
        state.view = "login";
        state.notice = "Пароль обновлён. Войди с новым паролем.";
        renderLogin();
        toast("Пароль обновлён");
      } else if (type === "phone") {
        const data = await api("/api/auth/phone/start", { json: { phone: values.phone } });
        state.phoneChallenge = data.challenge_id;
        state.phoneRaw = values.phone;
        state.phoneMasked = data.phone_masked || data.phone || values.phone;
        state.devCode = data.dev_code || "";
        state.view = "phoneCode";
        renderPhoneCode();
      } else if (type === "phone-code") {
        const data = await api("/api/auth/phone/verify", {
          json: { challenge_id: state.phoneChallenge, code: values.code },
        });
        applyAuth(data);
        closeAuth();
        toast(data.created ? "Аккаунт создан" : "Ты вошёл по телефону");
      }
    } catch (error) {
      if (error.status === 403 && error.code === "csrf_failed") {
        await loadMe();
      }
      showError(error.message);
    } finally {
      setBusy(form, false);
    }
  }

  /* ------------------------------------------------------ ссылки из писем */

  function cleanQuery(keys) {
    const url = new URL(window.location.href);
    keys.forEach((key) => url.searchParams.delete(key));
    const clean = url.pathname + (url.search ? url.search : "") + url.hash;
    window.history.replaceState(null, "", clean);
  }

  async function handleEmailLinks() {
    const params = new URLSearchParams(window.location.search);
    const verifyToken = params.get("verify_email");
    const resetToken = params.get("reset_password");
    const authResult = params.get("auth");

    if (verifyToken) {
      try {
        await api(`/api/auth/verify-email?token=${encodeURIComponent(verifyToken)}`);
        toast("Почта подтверждена");
      } catch (error) {
        toast(error.message, true);
      }
      cleanQuery(["verify_email"]);
      await loadMe();
    }
    if (resetToken) {
      state.resetToken = resetToken;
      cleanQuery(["reset_password"]);
      openAuth("reset");
    }
    if (authResult) {
      const messages = {
        email_verified: ["Почта подтверждена", false],
        verify_failed: ["Ссылка устарела. Запроси новое письмо.", true],
        google_ok: ["Ты вошёл через Google", false],
        google_failed: ["Не удалось войти через Google", true],
        google_unavailable: ["Вход через Google пока не подключён", true],
      };
      const pair = messages[authResult];
      if (pair) toast(pair[0], pair[1]);
      cleanQuery(["auth"]);
      if (!verifyToken) await loadMe();
    }
  }

  /* ------------------------------------------------------------ события */

  accountBtn.addEventListener("click", () => {
    openAuth(state.user ? "account" : "login");
  });

  overlay.addEventListener("click", (event) => {
    if (event.target.closest("[data-auth-close]")) {
      closeAuth();
      return;
    }
    const viewButton = event.target.closest("[data-auth-view]");
    if (viewButton) {
      state.view = viewButton.dataset.authView || "login";
      if (state.view === "phoneCode" && !state.phoneChallenge) state.view = "phone";
      render();
      return;
    }
    if (event.target.closest("[data-auth-logout]")) {
      logout();
      return;
    }
    if (event.target.closest("[data-auth-resend]")) {
      resendVerification();
      return;
    }
    if (event.target.closest("[data-auth-mine]")) {
      state.mineOnly = true;
      document.body.classList.add("auth-only-mine");
      closeAuth();
      if (window.location.hash !== "#playlist") window.location.hash = "#playlist";
      window.setTimeout(syncTrackRows, 350);
      return;
    }
    if (event.target.closest("[data-auth-shop]")) {
      closeAuth();
      if (window.location.hash !== "#shop") window.location.hash = "#shop";
      return;
    }
    if (event.target.closest("[data-auth-avatar-clear]")) {
      state.profileAvatar = "";
      paintProfileAvatar();
      return;
    }
    if (event.target.closest("[data-auth-resend-code]")) {
      if (!state.phoneRaw) return;
      api("/api/auth/phone/start", { json: { phone: state.phoneRaw } }).then((data) => {
        state.phoneChallenge = data.challenge_id;
        state.phoneMasked = data.phone_masked || state.phoneMasked;
        state.devCode = data.dev_code || "";
        renderPhoneCode();
        toast("Новый код отправлен");
      }).catch((error) => showError(error.message));
    }
  });

  let usernameCheckTimer = 0;
  overlay.addEventListener("input", (event) => {
    const input = event.target.closest('input[name="username"]');
    if (!input) return;
    const status = input.closest(".auth-field")?.querySelector("[data-username-status]");
    if (!status) return;
    const value = input.value.trim().replace(/^@/, "");
    window.clearTimeout(usernameCheckTimer);
    if (!value) {
      status.textContent = "4–32 символа: буквы, цифры и _. Один уникальный юзернейм на аккаунт.";
      status.className = "";
      return;
    }
    if (!/^[\p{L}\p{N}_]{4,32}$/u.test(value)) {
      status.textContent = "4–32 символа: буквы, цифры и _";
      status.className = "is-bad";
      return;
    }
    status.textContent = "Проверяем...";
    status.className = "";
    usernameCheckTimer = window.setTimeout(async () => {
      try {
        const data = await api(`/api/auth/username/check?username=${encodeURIComponent(value)}`);
        if (!input.isConnected) return;
        status.textContent = data.available ? `@${data.username} свободен` : (data.reason || "Этот юзернейм уже занят");
        status.className = data.available ? "is-good" : "is-bad";
      } catch (error) {
        if (input.isConnected) {
          status.textContent = "";
          status.className = "";
        }
      }
    }, 400);
  });

  overlay.addEventListener("change", async (event) => {
    const input = event.target.closest("[data-auth-avatar]");
    if (!input) return;
    const file = input.files && input.files[0];
    if (!file) return;
    try {
      state.profileAvatar = await readAvatar(file);
      paintProfileAvatar();
      toast("Фото готово — сохрани профиль");
    } catch (error) {
      showError(error.message);
    }
  });

  overlay.addEventListener("submit", (event) => {
    const form = event.target.closest("form[data-auth-form]");
    if (!form) return;
    event.preventDefault();
    submitForm(form.dataset.authForm, form);
  });

  document.addEventListener("click", (event) => {
    const button = event.target.closest("[data-auth-save]");
    if (!button) return;
    event.preventDefault();
    event.stopPropagation();
    toggleSave(button.dataset.authSave || "");
  }, true);

  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || overlay.hidden) return;
    event.preventDefault();
    event.stopPropagation();
    closeAuth();
  }, true);

  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") pingPresence();
  });
  window.addEventListener("online", pingPresence);
  window.addEventListener("focus", pingPresence);

  window.addEventListener("neex:coins", (event) => {
    const user = event.detail && event.detail.user;
    if (!user) return;
    state.user = user;
    paintHeader();
  });

  const rowHost = document.getElementById("trackRows");
  if (rowHost && typeof MutationObserver === "function") {
    new MutationObserver(() => syncTrackRows()).observe(rowHost, { childList: true });
  }

  /* --------------------------------------------------------------- старт */

  (async function init() {
    await loadMe();
    if (state.providers && state.providers.phone === false) {
      /* телефон появится в интерфейсе, когда провайдер SMS подключён на сервере */
    }
    await pingPresence();
    await handleEmailLinks();
    paintHeader();
    state.pollTimer = window.setInterval(() => {
      if (document.visibilityState === "visible") pingPresence();
    }, 30000);
  })();

  window.NeexAuth = {
    open: openAuth,
    close: closeAuth,
    getUser: () => state.user,
    getSaved: () => Array.from(state.savedIds),
    refresh: loadMe,
    api,
    toast,
    applyUser(user) {
      state.user = user || null;
      paintHeader();
    },
  };
})();
