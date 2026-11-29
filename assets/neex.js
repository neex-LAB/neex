(() => {
  "use strict";

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  const audio = $("#audio");
  const ACTIVE_STATUSES = new Set(["queued", "resolving", "downloading", "processing"]);
  const AUDIO_RE = /\.(mp3|m4a|m4b|aac|ogg|oga|opus|wav|flac|webm|mp4)$/i;

  const state = {
    tracks: [],
    stats: { count: 0, duration: 0, size: 0 },
    jobs: new Map(),
    jobOrder: [],
    currentId: null,
    playing: false,
    shuffle: false,
    filter: "",
    view: "home",
    online: true,
    shutdown: false,
    booted: false,
    filesBusy: false,
    searchBusy: false,
    searchResults: [],
    archiveFiles: [],
    archiveMeta: null,
    confirmAction: null,
    pendingDelete: null,
    pollTimer: null,
    heartbeatTimer: null,
    dockHideTimer: null,
    dockVisible: false,
    volume: 0.85,
    lastVolume: 0.85,
    lyrics: null,
    lyricsActive: -1,
    lyricsOpen: false,
    lyricsFrame: 0,
    lyricsLoading: false,
    lyricsWordIndex: -1,
    lyricsReq: 0,
    lyricsAbort: null,
    lyricsPrefs: null,
    lyricsSettingsOpen: false,
    lyricsCacheBusy: false,
    importedPlaylists: [],
    importedDetail: null,
    activeImportedId: null,
    importedPendingLinks: {},
    playlistTracks: new Map(),
    playlistQueue: null,
    legacyCandidates: [],
  };

  /* ---------------------------------------------------------------- utils */

  const ESC_MAP = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
  const esc = (value) => String(value == null ? "" : value).replace(/[&<>"']/g, (ch) => ESC_MAP[ch]);
  const icon = (name, cls = "icon") => `<svg class="${cls}" aria-hidden="true"><use href="#${name}"></use></svg>`;

  function setIcon(button, name) {
    const use = button && button.querySelector("use");
    if (use) use.setAttribute("href", "#" + name);
  }

  function plural(count, one, few, many) {
    const n = Math.abs(Number(count) || 0) % 100;
    const n1 = n % 10;
    if (n > 10 && n < 20) return many;
    if (n1 > 1 && n1 < 5) return few;
    if (n1 === 1) return one;
    return many;
  }

  function formatTime(seconds) {
    const total = Math.max(0, Math.floor(Number(seconds) || 0));
    const h = Math.floor(total / 3600);
    const m = Math.floor((total % 3600) / 60);
    const s = total % 60;
    if (h > 0) return `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
    return `${m}:${String(s).padStart(2, "0")}`;
  }

  function formatLongDuration(seconds) {
    const total = Math.max(0, Math.floor(Number(seconds) || 0));
    if (total < 60) return "< 1 мин";
    const h = Math.floor(total / 3600);
    const m = Math.floor((total % 3600) / 60);
    if (h > 0) return `${h} ч ${m > 0 ? m + " мин" : ""}`.trim();
    return `${m} мин`;
  }

  function formatBytes(bytes) {
    const value = Math.max(0, Number(bytes) || 0);
    if (value < 1024) return `${value} Б`;
    const kb = value / 1024;
    if (kb < 1024) return `${Math.round(kb)} КБ`;
    const mb = kb / 1024;
    if (mb < 1024) return `${mb.toFixed(mb >= 100 ? 0 : 1).replace(".", ",")} МБ`;
    return `${(mb / 1024).toFixed(1).replace(".", ",")} ГБ`;
  }

  function hashOf(text) {
    let hash = 2166136261;
    const value = String(text || "neex");
    for (let i = 0; i < value.length; i += 1) {
      hash ^= value.charCodeAt(i);
      hash = Math.imul(hash, 16777619);
    }
    return hash >>> 0;
  }

  function csrfFromCookie() {
    const match = document.cookie.match(/(?:^|;\s*)neex_csrf=([^;]+)/);
    return match ? decodeURIComponent(match[1]) : "";
  }

  const LYRICS_PREFS_KEY = "neex.lyrics.prefs.v1";
  const LYRICS_DEFAULTS = Object.freeze({
    size: 26, leading: 1.3, alpha: 94, align: "left",
    sync: true, hideTranslation: false,
  });

  async function api(path, options = {}) {
    const opts = { cache: "no-store", credentials: "same-origin", ...options };
    if (opts.json !== undefined) {
      opts.body = JSON.stringify(opts.json);
      opts.headers = { ...(opts.headers || {}), "Content-Type": "application/json" };
      delete opts.json;
      opts.method = opts.method || "POST";
    }
    if (opts.method && opts.method !== "GET") {
      const token = csrfFromCookie();
      if (token) opts.headers = { ...(opts.headers || {}), "X-CSRF-Token": token };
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
    if (!response.ok) {
      const failure = new Error((data && data.error) || (response.status >= 500
        ? "Neex сейчас перезагружается. Повтори через 10–20 секунд."
        : `Ошибка ${response.status}`));
      failure.status = response.status;
      failure.code = (data && data.code) || "";
      failure.retryAfter = Number(data && data.retry_after) || 0;
      throw failure;
    }
    return data;
  }

  /* --------------------------------------------------------------- тосты */

  function toast(message, isError = false) {
    const stack = $("#toastStack");
    if (!stack) return;
    const item = document.createElement("div");
    item.className = "toast" + (isError ? " is-error" : "");
    item.innerHTML = `${icon(isError ? "i-x" : "i-check")}<span>${esc(message)}</span>`;
    stack.appendChild(item);
    const remove = () => {
      item.classList.add("is-leaving");
      window.setTimeout(() => item.remove(), 260);
    };
    window.setTimeout(remove, isError ? 6200 : 4200);
    item.addEventListener("click", remove);
  }

  /* ------------------------------------------------------------- обложки */

  function trackLetter(track) {
    const source = String((track && track.title) || "").trim();
    const match = source.match(/[0-9A-Za-zА-Яа-яЁё]/);
    return (match ? match[0] : "N").toUpperCase();
  }

  function coverMarkup(track, withPlay = false) {
    const hash = hashOf(track && track.id);
    const code = String((hash % 89) + 10);
    const art = `<span class="cover-mono">${esc(trackLetter(track))}</span><span class="cover-mono-code">NXX-${code}</span>`;
    const image = track && track.coverUrl
      ? `<img src="${esc(track.coverUrl)}" alt="" loading="lazy" decoding="async">`
      : track && track.hasCover
        ? `<img src="/api/cover/${encodeURIComponent(track.id)}" alt="" loading="lazy" decoding="async">`
        : "";
    const play = withPlay ? `<span class="cover-play">${icon("i-play")}</span>` : "";
    return `<div class="cover cv${hash % 4}">${art}${image}${play}</div>`;
  }

  function remoteCoverMarkup(url, label, index) {
    const letter = String(label || "N").trim().match(/[0-9A-Za-zА-Яа-яЁё]/);
    const mono = `<span class="cover-mono">${esc(letter ? letter[0].toUpperCase() : "N")}</span><span class="cover-mono-code">SRC-${String(index + 1).padStart(2, "0")}</span>`;
    const image = url ? `<img src="${esc(url)}" alt="" loading="lazy" decoding="async" referrerpolicy="no-referrer">` : "";
    return `<div class="cover cv${index % 4}" aria-hidden="true">${mono}${image}</div>`;
  }

  function wireCoverFallbacks(root) {
    $$(".cover img", root || document).forEach((image) => {
      image.addEventListener("error", () => image.remove(), { once: true });
    });
  }

  /* ---------------------------------------------------------- библиотека */

  function trackById(id) {
    return state.tracks.find((track) => track.id === id)
      || state.playlistTracks.get(id)
      || null;
  }

  function queueTracks() {
    return state.playlistQueue && state.playlistQueue.length ? state.playlistQueue : state.tracks;
  }

  function filteredTracks() {
    const query = state.filter.trim().toLowerCase();
    if (!query) return state.tracks;
    return state.tracks.filter((track) => {
      const haystack = [track.title, track.artist, track.album, track.source_label]
        .filter(Boolean)
        .join(" ")
        .toLowerCase();
      return haystack.includes(query);
    });
  }

  function waveMarkup(track) {
    let seed = hashOf(track.id + "wave");
    const bars = [];
    for (let i = 0; i < 30; i += 1) {
      seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
      const height = 20 + (seed % 76);
      bars.push(`<i style="height:${height}%"></i>`);
    }
    return `<span class="tr-wave" aria-hidden="true">${bars.join("")}</span>`;
  }

  function trackRowMarkup(track, index) {
    const albumLine = track.album ? ` · ${esc(track.album)}` : "";
    return `<div class="track-row" data-id="${esc(track.id)}" tabindex="0" aria-label="${esc(track.title)} — воспроизвести">
      <span class="tr-index"><span class="tr-num">${String(index + 1).padStart(2, "0")}</span><span class="eq" aria-hidden="true"><i></i><i></i><i></i><i></i></span></span>
      <div class="tr-main">
        <div class="tr-cover">${coverMarkup(track, true)}</div>
        <div class="tr-text">
          <span class="tr-title">${esc(track.title)}</span>
          <span class="tr-sub">${esc(track.artist || "Без исполнителя")}${albumLine}</span>
        </div>
      </div>
      ${waveMarkup(track)}
      <span class="tr-source"><span class="source-badge">${esc(track.source_label || "Файл")}</span></span>
      <span class="tr-duration">${formatTime(track.duration)}</span>
      <div class="tr-actions">
        <button class="row-delete" type="button" data-delete="${esc(track.id)}" aria-label="Удалить ${esc(track.title)}">${icon("i-trash")}</button>
      </div>
    </div>`;
  }

  function renderLibrary() {
    const count = state.tracks.length;
    const countWord = plural(count, "трек", "трека", "треков");
    $("#navCount").textContent = String(count);
    $("#ctaCount").textContent = count ? `${count} ${countWord}` : "Пока пусто";
    $("#libraryMeta").textContent = count
      ? `${count} ${countWord} · ${formatLongDuration(state.stats.duration)}`
      : "Пока пусто";
    $("#libraryStatsFoot").textContent = count
      ? `${count} ${countWord} · ${formatBytes(state.stats.size)}`
      : "0 треков";
    $("#libraryDate").textContent = `MY LIBRARY · ${new Date().getFullYear()}`;

    $("#emptyState").hidden = count > 0;
    $("#filterWrap").hidden = count < 2;
    if (count < 2 && state.filter) {
      state.filter = "";
      $("#filterInput").value = "";
    }

    const rows = filteredTracks();
    $("#tracklist").hidden = rows.length === 0;
    $("#noFilterResults").hidden = !(count > 0 && rows.length === 0 && state.filter.trim());
    $("#trackRows").innerHTML = rows.map(trackRowMarkup).join("");
    wireCoverFallbacks($("#trackRows"));
    syncCurrentRow();
  }

  function syncCurrentRow() {
    $$(".track-row, [data-imported-track]").forEach((row) => {
      const current = (row.dataset.id || row.dataset.importedTrack) === state.currentId;
      row.classList.toggle("is-current", current);
      row.classList.toggle("is-playing", current && state.playing);
    });
    updateWaveProgress();
  }

  async function loadLibrary(options = {}) {
    const data = await api("/api/state");
    state.tracks = Array.isArray(data.tracks) ? data.tracks : [];
    state.stats = data.stats || {
      count: state.tracks.length,
      duration: state.tracks.reduce((sum, track) => sum + (Number(track.duration) || 0), 0),
      size: state.tracks.reduce((sum, track) => sum + (Number(track.size) || 0), 0),
    };
    if (state.currentId && !trackById(state.currentId)) {
      resetPlayer();
    } else if (state.currentId) {
      updateNowPlaying(trackById(state.currentId));
    }
    renderLibrary();
    return data;
  }

  /* ------------------------------------------------------------ маршруты */

  function routeView() {
    const playlist = location.hash === "#playlist";
    const messages = location.hash === "#messages";
    const shop = location.hash === "#shop";
    state.view = shop ? "shop" : messages ? "messages" : playlist ? "playlist" : "home";
    $("#view-home").hidden = playlist || messages || shop;
    $("#view-library").hidden = !playlist;
    const chat = $("#view-chat");
    if (chat) chat.hidden = !messages;
    const shopView = $("#view-shop");
    if (shopView) shopView.hidden = !shop;
    document.body.classList.toggle("is-library", playlist);
    document.body.classList.toggle("is-messages", messages);
    document.body.classList.toggle("is-shop", shop);
    $$(".topnav-link").forEach((link) => {
      link.classList.toggle("active", link.dataset.nav === state.view);
    });
    document.title = shop ? "Neex coins — Neex" : messages ? "Сообщения — Neex" : playlist ? "Плейлист — Neex" : "Neex — твой звук";
    if (playlist) renderLibrary();
    window.dispatchEvent(new CustomEvent("neex:view", { detail: { view: state.view } }));
    window.scrollTo({ top: 0, behavior: "auto" });
  }

  function goToLibrary() {
    if (location.hash === "#playlist") {
      routeView();
      window.scrollTo({ top: 0, behavior: "smooth" });
    } else {
      location.hash = "#playlist";
    }
  }

  /* ------------------------------------------------------------- разметка */

  function updateWaveProgress(currentTime = audio.currentTime, duration = audio.duration) {
    const row = $(".track-row.is-current");
    if (!row) return;
    const total = Number(duration) || Number(trackById(state.currentId)?.duration) || 0;
    const bars = $$(".tr-wave i", row);
    if (!bars.length) return;
    const ratio = total > 0 ? Math.min(1, Math.max(0, currentTime / total)) : 0;
    const active = Math.round(ratio * bars.length);
    bars.forEach((bar, index) => bar.classList.toggle("on", index < active));
  }

  /* --------------------------------------------------------------- плеер */

  function paintRange(input, value, max) {
    if (!input) return;
    const percent = max > 0 ? Math.max(0, Math.min(100, (value / max) * 100)) : 0;
    input.style.setProperty("--track", `linear-gradient(to right, #050505 0 ${percent}%, #d8d8d8 ${percent}% 100%)`);
  }

  function showPlayer() {
    const player = $("#player");
    if (player.hidden) player.hidden = false;
    document.body.classList.add("has-player");
  }

  function updateNowPlaying(track) {
    if (!track) return;
    $("#npTitle").textContent = track.title || "Без названия";
    $("#npArtist").textContent = track.artist || "Без исполнителя";
    const sourceText = track.source_label === "Плейлист" && track.album
      ? `Плейлист «${track.album}»`
      : (track.source_label || "Neex");
    $("#npSource").textContent = sourceText;
    $("#npSource").classList.toggle("is-context", sourceText !== "Neex");
    $("#npCover").innerHTML = coverMarkup(track, false);
    wireCoverFallbacks($("#npCover"));
    renderLyricsCover(track);
    updateMediaSession(track);
  }

  function selectTrack(id, autoplay = true) {
    const track = trackById(id);
    if (!track) return null;
    const changed = state.currentId !== id;
    state.currentId = id;
    state.playlistQueue = track.audioUrl && state.playlistTracks.size
      ? [...state.playlistTracks.values()]
      : null;
    try {
      localStorage.setItem("neex.lastTrack", id);
    } catch (error) { /* приватный режим */ }
    showPlayer();
    if (changed && state.lyricsOpen) loadLyrics(id);
    if (changed && !track.size && track.source_url && !String(id).startsWith("imp_") && !track.audioUrl) {
      toast("Скачиваем трек для прослушивания…");
      startDownload({ url: track.source_url, title: track.title, artist: track.artist }).then((job) => {
        if (job) state.pendingPlayJob = job.id;
      });
      return track;
    }
    if (changed) {
      audio.src = track.audioUrl || `/api/audio/${encodeURIComponent(id)}`;
      audio.load();
      audio.currentTime = 0;
      paintRange($("#seek"), 0, 1000);
      $("#curTime").textContent = "0:00";
      $("#durTime").textContent = formatTime(track.duration);
      updateNowPlaying(track);
    }
    syncCurrentRow();
    if (autoplay) {
      const playing = audio.play();
      if (playing && typeof playing.catch === "function") {
        playing.catch(() => toast("Нажми Play ещё раз, чтобы включить звук.", true));
      }
    }
    return track;
  }

  function togglePlay() {
    if (!state.currentId) {
      const first = queueTracks()[0];
      if (first) selectTrack(first.id, true);
      else toast("Сначала добавь трек в плейлист");
      return;
    }
    if (audio.paused) {
      const playing = audio.play();
      if (playing && typeof playing.catch === "function") {
        playing.catch(() => toast("Не удалось воспроизвести этот файл", true));
      }
    } else {
      audio.pause();
    }
  }

  function playTrack(id) {
    if (state.currentId === id) {
      togglePlay();
      return;
    }
    selectTrack(id, true);
  }

  function nextTrack(auto = false) {
    const queue = queueTracks();
    if (!queue.length) return;
    if (queue.length === 1) {
      audio.currentTime = 0;
      audio.pause();
      return;
    }
    let next = null;
    if (state.shuffle) {
      const candidates = queue.filter((track) => track.id !== state.currentId);
      if (candidates.length) next = candidates[Math.floor(Math.random() * candidates.length)];
    } else {
      const index = queue.findIndex((track) => track.id === state.currentId);
      next = queue[(index + 1 + queue.length) % queue.length];
    }
    if (next) selectTrack(next.id, true);
    else if (auto) audio.pause();
  }

  function prevTrack() {
    const queue = queueTracks();
    if (!queue.length) return;
    if (audio.currentTime > 3.2 && state.currentId) {
      audio.currentTime = 0;
      return;
    }
    let previous = null;
    if (state.shuffle) {
      const candidates = queue.filter((track) => track.id !== state.currentId);
      if (candidates.length) previous = candidates[Math.floor(Math.random() * candidates.length)];
    } else {
      const index = queue.findIndex((track) => track.id === state.currentId);
      previous = queue[(index - 1 + queue.length) % queue.length];
    }
    if (previous) selectTrack(previous.id, true);
  }

  function resetPlayer() {
    closeLyrics();
    audio.pause();
    audio.removeAttribute("src");
    audio.load();
    if (state.audioUrl) {
      try { URL.revokeObjectURL(state.audioUrl); } catch (error) { /* ignore */ }
      state.audioUrl = "";
    }
    state.currentId = null;
    state.playing = false;
    $("#player").hidden = true;
    document.body.classList.remove("has-player");
    try {
      localStorage.removeItem("neex.lastTrack");
    } catch (error) { /* ignore */ }
    $("#npTitle").textContent = "Ничего не играет";
    $("#npArtist").textContent = "Выбери трек из плейлиста";
    $("#npCover").innerHTML = "";
    renderLyricsCover(null);
    $("#npSource").textContent = "Neex";
    $("#npSource").classList.remove("is-context");
    $("#seek").value = "0";
    paintRange($("#seek"), 0, 1000);
    $("#curTime").textContent = "0:00";
    $("#durTime").textContent = "0:00";
    setIcon($("#playBtn"), "i-play");
    $("#playBtn").setAttribute("aria-label", "Играть");
    syncCurrentRow();
    if ("mediaSession" in navigator) {
      try {
        navigator.mediaSession.metadata = null;
      } catch (error) { /* ignore */ }
    }
  }

  function setPlayingUI(playing) {
    state.playing = playing;
    setIcon($("#playBtn"), playing ? "i-pause" : "i-play");
    $("#playBtn").setAttribute("aria-label", playing ? "Пауза" : "Играть");
    syncCurrentRow();
    if ("mediaSession" in navigator) {
      try {
        navigator.mediaSession.playbackState = playing ? "playing" : "paused";
      } catch (error) { /* ignore */ }
    }
  }

  function updateMediaSession(track) {
    if (!("mediaSession" in navigator) || !track) return;
    try {
      const artwork = track.hasCover
        ? [{ src: location.origin + "/api/cover/" + encodeURIComponent(track.id), sizes: "512x512", type: "image/jpeg" }]
        : [];
      navigator.mediaSession.metadata = new MediaMetadata({
        title: track.title || "Без названия",
        artist: track.artist || "Neex",
        album: track.album || "Neex",
        artwork,
      });
    } catch (error) { /* ignore */ }
  }

  function clampNumber(value, min, max, fallback) {
    const number = Number(value);
    return Number.isFinite(number) ? Math.min(max, Math.max(min, number)) : fallback;
  }

  function readLyricsPrefs() {
    let saved = {};
    try {
      saved = JSON.parse(localStorage.getItem(LYRICS_PREFS_KEY) || "{}") || {};
    } catch (error) { saved = {}; }
    if (!saved || typeof saved !== "object") saved = {};
    return {
      size: Math.round(clampNumber(saved.size, 16, 40, LYRICS_DEFAULTS.size)),
      leading: clampNumber(saved.leading, 1.1, 2, LYRICS_DEFAULTS.leading),
      alpha: Math.round(clampNumber(saved.alpha, 30, 100, LYRICS_DEFAULTS.alpha) / 2) * 2,
      align: ["left", "center", "right"].includes(saved.align) ? saved.align : LYRICS_DEFAULTS.align,
      sync: saved.sync !== false,
      hideTranslation: saved.hideTranslation === true,
    };
  }

  function saveLyricsPrefs() {
    try {
      localStorage.setItem(LYRICS_PREFS_KEY, JSON.stringify(state.lyricsPrefs));
    } catch (error) { /* приватный режим */ }
  }

  function paintRangeLight(input, value, min, max) {
    if (!input) return;
    const percent = max > min ? Math.max(0, Math.min(100, ((value - min) / (max - min)) * 100)) : 0;
    input.style.setProperty("--track", `linear-gradient(to right, #fff 0 ${percent}%, #3a3a3a ${percent}% 100%)`);
  }

  function reanchorLyrics(mutate) {
    const box = $("#lyricsLines");
    if (!box || !state.lyricsOpen) {
      mutate();
      return;
    }
    const nodes = $$(".lyric-line", box);
    const active = nodes[state.lyricsActive] || nodes[0];
    const before = active ? active.getBoundingClientRect().top - box.getBoundingClientRect().top : 0;
    mutate();
    if (!active) return;
    const after = active.getBoundingClientRect().top - box.getBoundingClientRect().top;
    const shift = after - before;
    if (!shift) return;
    const previous = box.style.scrollBehavior;
    box.style.scrollBehavior = "auto";
    box.scrollTop += shift;
    window.requestAnimationFrame(() => { box.style.scrollBehavior = previous; });
  }

  function applyLyricsPrefs() {
    const prefs = state.lyricsPrefs;
    const panel = $("#lyricsPanel");
    if (!prefs || !panel) return;
    reanchorLyrics(() => {
      panel.style.setProperty("--lyr-size", prefs.size + "px");
      panel.style.setProperty("--lyr-leading", String(prefs.leading));
      panel.style.setProperty("--lyr-alpha", (prefs.alpha / 100).toFixed(2));
      panel.style.setProperty("--lyr-align", prefs.align);
      panel.classList.toggle("is-hide-translation", prefs.hideTranslation);
      panel.dataset.sync = prefs.sync ? "on" : "off";
    });
    const size = $("#lyrFontSize"), leading = $("#lyrLeading"), alpha = $("#lyrAlpha");
    if (size) { size.value = String(prefs.size); paintRangeLight(size, prefs.size, 16, 40); }
    if (leading) { leading.value = String(prefs.leading); paintRangeLight(leading, prefs.leading, 1.1, 2); }
    if (alpha) { alpha.value = String(prefs.alpha); paintRangeLight(alpha, prefs.alpha, 30, 100); }
    const outSize = $("#lyrFontSizeOut"), outLeading = $("#lyrLeadingOut"), outAlpha = $("#lyrAlphaOut");
    if (outSize) outSize.textContent = prefs.size + " px";
    if (outLeading) outLeading.textContent = prefs.leading.toFixed(2);
    if (outAlpha) outAlpha.textContent = prefs.alpha + "%";
    $$("[data-align]").forEach((button) => {
      button.setAttribute("aria-pressed", button.dataset.align === prefs.align ? "true" : "false");
    });
    const sync = $("#lyrSync"), translation = $("#lyrHideTranslation");
    if (sync) sync.checked = prefs.sync;
    if (translation) translation.checked = prefs.hideTranslation;
  }

  function syncScrollLock() {
    const modalOpen = $$(".modal").some((modal) => !modal.hidden);
    document.body.classList.toggle("is-modal", Boolean(state.lyricsOpen || modalOpen));
  }

  function setLyricsSettingsOpen(open) {
    const box = $("#lyricsSettings"), button = $("#lyricsSettingsBtn");
    if (!box || !button) return;
    box.hidden = !open;
    button.setAttribute("aria-expanded", open ? "true" : "false");
    state.lyricsSettingsOpen = open;
    syncScrollLock();
    if (open) {
      const focusable = box.querySelector("input, button");
      if (focusable) focusable.focus();
    }
  }

  function renderLyricsCover(track) {
    const host = $("#lyricsCover");
    if (!host) return;
    host.innerHTML = track ? coverMarkup(track, false) : "";
    wireCoverFallbacks(host);
  }

  function updateTranslationHint() {
    const hint = $("#lyrTranslationHint");
    if (!hint) return;
    const lines = state.lyrics && Array.isArray(state.lyrics.lines) ? state.lyrics.lines : [];
    const hasTranslation = lines.some((line) => line.translation || line.tr);
    hint.hidden = !lines.length || hasTranslation;
  }

  function clearLyricsHighlight() {
    $$(".lyric-line", $("#lyricsLines")).forEach((node) => node.classList.remove("is-past", "is-active"));
    $$(".lyric-word", $("#lyricsLines")).forEach((word) => word.classList.remove("is-sung", "is-current"));
    state.lyricsActive = -1;
    state.lyricsWordIndex = -1;
  }

  function startLyricsLoop() {
    if (state.lyricsFrame) cancelAnimationFrame(state.lyricsFrame);
    state.lyricsFrame = 0;
    if (!state.lyricsOpen) return;
    state.lyricsFrame = requestAnimationFrame(lyricsLoop);
  }

  function clearLyricsCache() {
    if (!state.currentId || state.lyricsCacheBusy) return;
    openConfirm({
      title: "Очистить кэш текста?",
      text: "Сохранённый текст будет удалён с сервера и загружен заново.",
      okLabel: "Очистить",
      onOk: performClearLyricsCache,
    });
  }

  async function performClearLyricsCache() {
    if (!state.currentId || state.lyricsCacheBusy) return;
    const button = $("#lyrClearCache");
    state.lyricsCacheBusy = true;
    if (button) button.disabled = true;
    const payload = { id: state.currentId };
    if (String(state.currentId).startsWith("imp_") && state.activeImportedId) {
      payload.playlistId = state.activeImportedId;
    }
    const send = () => api("/api/lyrics/cache/clear", { json: payload });
    try {
      let data;
      try {
        data = await send();
      } catch (error) {
        if (!error || error.code !== "csrf_failed") throw error;
        await api("/api/auth/me");
        data = await send();
      }
      state.lyricsReq += 1;
      state.lyrics = null;
      clearLyricsHighlight();
      toast(data && data.removed ? "Кэш текста удалён" : "Кэш текста уже пуст");
      await loadLyrics(state.currentId, { refresh: true });
    } catch (error) {
      toast(error.message || "Не удалось очистить кэш текста", true);
    } finally {
      state.lyricsCacheBusy = false;
      if (button) button.disabled = false;
    }
  }

  function wireLyricsSettings() {
    state.lyricsPrefs = readLyricsPrefs();
    applyLyricsPrefs();
    const bind = (selector, handler) => {
      const element = $(selector);
      if (element) element.addEventListener("input", handler);
    };
    bind("#lyrFontSize", (event) => {
      state.lyricsPrefs.size = Math.round(clampNumber(event.target.value, 16, 40, 26));
      applyLyricsPrefs();
      saveLyricsPrefs();
    });
    bind("#lyrLeading", (event) => {
      state.lyricsPrefs.leading = clampNumber(event.target.value, 1.1, 2, 1.3);
      applyLyricsPrefs();
      saveLyricsPrefs();
    });
    bind("#lyrAlpha", (event) => {
      state.lyricsPrefs.alpha = Math.round(clampNumber(event.target.value, 30, 100, 94) / 2) * 2;
      applyLyricsPrefs();
      saveLyricsPrefs();
    });
    $$("[data-align]").forEach((button) => button.addEventListener("click", () => {
      state.lyricsPrefs.align = button.dataset.align;
      applyLyricsPrefs();
      saveLyricsPrefs();
    }));
    const sync = $("#lyrSync");
    if (sync) sync.addEventListener("change", (event) => {
      state.lyricsPrefs.sync = event.target.checked;
      applyLyricsPrefs();
      saveLyricsPrefs();
      if (!state.lyricsPrefs.sync) clearLyricsHighlight();
      else if (state.lyricsOpen) {
        state.lyricsActive = -1;
        updateLyricsHighlight();
      }
    });
    const translation = $("#lyrHideTranslation");
    if (translation) translation.addEventListener("change", (event) => {
      state.lyricsPrefs.hideTranslation = event.target.checked;
      applyLyricsPrefs();
      saveLyricsPrefs();
    });
    $("#lyricsSettingsBtn")?.addEventListener("click", () => {
      setLyricsSettingsOpen($("#lyricsSettings").hidden);
    });
    $("#lyrSettingsClose")?.addEventListener("click", () => setLyricsSettingsOpen(false));
    $("#lyrReset")?.addEventListener("click", () => {
      state.lyricsPrefs = { ...LYRICS_DEFAULTS };
      applyLyricsPrefs();
      saveLyricsPrefs();
      if (!state.lyricsPrefs.sync) clearLyricsHighlight();
      toast("Настройки текста сброшены");
    });
    $("#lyrClearCache")?.addEventListener("click", clearLyricsCache);
    $("#lyricsPrev")?.addEventListener("click", () => prevTrack());
    $("#lyricsNext")?.addEventListener("click", () => nextTrack(false));
    $("#lyricsPlay")?.addEventListener("click", () => togglePlay());
  }

  function updateLyricsHighlight() {
    if (!state.lyricsOpen || !state.lyrics || !state.lyricsPrefs || !state.lyricsPrefs.sync) return;
    const lines = Array.isArray(state.lyrics.lines) ? state.lyrics.lines : [];
    if (!lines.length) return;
    const current = Number(audio.currentTime) || 0;
    let index = -1;
    for (let i = 0; i < lines.length; i++) {
      if (Number(lines[i].time) <= current) index = i;
      else break;
    }
    const nodes = $$(".lyric-line", $("#lyricsLines"));
    if (index !== state.lyricsActive) {
      $$(".lyric-word", $("#lyricsLines")).forEach((word) => word.classList.remove("is-sung", "is-current"));
      nodes.forEach((node, i) => {
        node.classList.toggle("is-past", i < index);
        node.classList.toggle("is-active", i === index);
      });
      state.lyricsActive = index;
      state.lyricsWordIndex = -1;
      const active = nodes[index];
      const box = $("#lyricsLines");
      if (active && box) {
        const boxTop = box.getBoundingClientRect().top;
        const target = Math.max(0, box.scrollTop + active.getBoundingClientRect().top - boxTop - box.clientHeight / 2 + active.clientHeight / 2);
        if (typeof box.scrollTo === "function") box.scrollTo({ top: target, behavior: "smooth" });
        else box.scrollTop = target;
      }
    }
    const activeNode = nodes[index];
    if (!activeNode) return;
    const words = $$(".lyric-word", activeNode);
    if (!words.length) return;
    let wordIndex = -1;
    for (let i = 0; i < words.length; i++) {
      if (Number(words[i].dataset.time) <= current) wordIndex = i;
      else break;
    }
    if (wordIndex === state.lyricsWordIndex) return;
    words.forEach((word, i) => {
      word.classList.toggle("is-sung", i <= wordIndex);
      word.classList.toggle("is-current", i === wordIndex);
    });
    state.lyricsWordIndex = wordIndex;
  }

  function lyricsLoop() {
    if (!state.lyricsOpen || document.hidden) {
      state.lyricsFrame = 0;
      return;
    }
    updateLyricsHighlight();
    state.lyricsFrame = requestAnimationFrame(lyricsLoop);
  }

  function closeLyrics() {
    state.lyricsOpen = false;
    state.lyricsReq += 1;
    if (state.lyricsAbort) {
      try { state.lyricsAbort.abort(); } catch (error) { /* ignore */ }
      state.lyricsAbort = null;
    }
    setLyricsSettingsOpen(false);
    if (state.lyricsFrame) cancelAnimationFrame(state.lyricsFrame);
    state.lyricsFrame = 0;
    $("#lyricsOverlay").hidden = true;
    $("#lyricsBtn").setAttribute("aria-pressed", "false");
    state.lyrics = null;
    state.lyricsActive = -1;
    state.lyricsWordIndex = -1;
    syncScrollLock();
  }

  async function loadLyrics(trackId, options = {}) {
    if (!trackId) return;
    const requestId = ++state.lyricsReq;
    if (state.lyricsAbort) {
      try { state.lyricsAbort.abort(); } catch (error) { /* ignore */ }
    }
    const controller = new AbortController();
    state.lyricsAbort = controller;
    const track = trackById(trackId);
    const host = $("#lyricsLines");
    $("#lyricsTitle").textContent = track ? (track.title || "Трек") : "Трек";
    $("#lyricsArtist").textContent = track ? (track.artist || "") : "";
    renderLyricsCover(track);
    host.innerHTML = '<p class="lyrics-empty is-loading">Загружаем текст…</p>';
    state.lyrics = null;
    state.lyricsActive = -1;
    state.lyricsWordIndex = -1;
    state.lyricsLoading = true;
    updateTranslationHint();
    try {
      const url = "/api/lyrics/" + encodeURIComponent(trackId) + (options.refresh ? "?refresh=1" : "");
      const data = await api(url, { signal: controller.signal });
      if (requestId !== state.lyricsReq || state.currentId !== trackId || !state.lyricsOpen) return;
      state.lyrics = data;
      const lines = Array.isArray(data.lines) ? data.lines : [];
      if (!lines.length) {
        const plain = data.plain || data.note || "Текст для этой песни не найден.";
        host.innerHTML = `<p class="lyrics-empty">${esc(plain).replace(/\n/g, "<br>")}</p>`;
        updateTranslationHint();
        return;
      }
      host.innerHTML = lines.map((line, i) => {
        const words = Array.isArray(line.words) ? line.words : [];
        const content = words.length
          ? words.map((word) => `<span class="lyric-word" data-time="${Number(word.time) || 0}">${esc(word.text)}</span>`).join("")
          : esc(line.text);
        const translated = line.translation || line.tr || "";
        const translation = translated ? `<span class="lyric-tr">${esc(translated)}</span>` : "";
        return `<p class="lyric-line" data-index="${i}">${content}${translation}</p>`;
      }).join("");
      updateTranslationHint();
      state.lyricsWordIndex = -1;
      updateLyricsHighlight();
    } catch (error) {
      if (requestId !== state.lyricsReq) return;
      const message = controller.signal.aborted
        ? "Загрузка текста прервана. Открой окно «Текст» ещё раз."
        : (error.message || "Не удалось загрузить текст");
      host.innerHTML = `<p class="lyrics-empty is-error">${esc(message)}</p>`;
    } finally {
      if (requestId === state.lyricsReq) state.lyricsLoading = false;
    }
  }

  function wirePlayer() {
    wireLyricsSettings();
    $("#playBtn").addEventListener("click", togglePlay);
    $("#prevBtn").addEventListener("click", prevTrack);
    $("#nextBtn").addEventListener("click", () => nextTrack(false));
    $("#playerClose").addEventListener("click", () => resetPlayer());
    $("#lyricsBtn").addEventListener("click", () => {
      if (state.lyricsOpen) {
        closeLyrics();
        return;
      }
      if (!state.currentId) return;
      state.lyricsOpen = true;
      $("#lyricsOverlay").hidden = false;
      $("#lyricsBtn").setAttribute("aria-pressed", "true");
      setLyricsSettingsOpen(false);
      syncScrollLock();
      loadLyrics(state.currentId);
      startLyricsLoop();
    });
    $("#lyricsClose").addEventListener("click", closeLyrics);
    $("#lyricsBackdrop").addEventListener("click", closeLyrics);
    $("#shuffleBtn").addEventListener("click", () => {
      state.shuffle = !state.shuffle;
      $("#shuffleBtn").setAttribute("aria-pressed", state.shuffle ? "true" : "false");
      toast(state.shuffle ? "Перемешивание включено" : "Перемешивание выключено");
    });

    audio.addEventListener("play", () => setPlayingUI(true));
    audio.addEventListener("pause", () => setPlayingUI(false));
    audio.addEventListener("timeupdate", () => {
      const duration = Number(audio.duration) || Number(trackById(state.currentId)?.duration) || 0;
      const current = Number(audio.currentTime) || 0;
      $("#curTime").textContent = formatTime(current);
      $("#durTime").textContent = formatTime(duration);
      const value = duration > 0 ? Math.round((current / duration) * 1000) : 0;
      $("#seek").value = String(value);
      paintRange($("#seek"), value, 1000);
      const lyricsProgress = $("#lyricsProgress");
      if (lyricsProgress) {
        lyricsProgress.style.setProperty("--p", (duration > 0 ? (current / duration) * 100 : 0) + "%");
      }
      updateWaveProgress(current, duration);
      updateLyricsHighlight();
      if ("mediaSession" in navigator && duration > 0) {
        try {
          navigator.mediaSession.setPositionState({ duration, playbackRate: audio.playbackRate || 1, position: Math.min(current, duration) });
        } catch (error) { /* ignore */ }
      }
    });
    audio.addEventListener("loadedmetadata", () => {
      const duration = Number(audio.duration) || Number(trackById(state.currentId)?.duration) || 0;
      $("#durTime").textContent = formatTime(duration);
    });
    audio.addEventListener("ended", () => nextTrack(true));
    audio.addEventListener("error", () => {
      if (!state.currentId) return;
      setPlayingUI(false);
      toast("Не удалось воспроизвести файл. Возможно, формат не поддерживается.", true);
    });

    $("#seek").addEventListener("input", () => {
      const duration = Number(audio.duration) || Number(trackById(state.currentId)?.duration) || 0;
      const target = (Number($("#seek").value) / 1000) * duration;
      if (Number.isFinite(target)) audio.currentTime = target;
      paintRange($("#seek"), Number($("#seek").value), 1000);
    });

    const volumeInput = $("#volume");
    volumeInput.addEventListener("input", () => {
      const value = Number(volumeInput.value) / 100;
      audio.muted = false;
      audio.volume = value;
      if (value > 0) state.lastVolume = value;
      paintRange(volumeInput, Number(volumeInput.value), 100);
      setVolumeIcon();
      try {
        localStorage.setItem("neex.volume", String(value));
      } catch (error) { /* ignore */ }
    });
    $("#volumeBtn").addEventListener("click", () => {
      if (audio.muted || audio.volume === 0) {
        audio.muted = false;
        const restore = state.lastVolume > 0 ? state.lastVolume : 0.85;
        audio.volume = restore;
        volumeInput.value = String(Math.round(restore * 100));
        paintRange(volumeInput, restore * 100, 100);
      } else {
        state.lastVolume = audio.volume;
        audio.muted = true;
      }
      setVolumeIcon();
    });
    audio.addEventListener("volumechange", () => {
      if (!audio.muted && audio.volume > 0) state.lastVolume = audio.volume;
      const value = audio.muted ? 0 : audio.volume;
      volumeInput.value = String(Math.round(value * 100));
      paintRange(volumeInput, value * 100, 100);
      setVolumeIcon();
    });

    setupMediaSession();
  }

  function setVolumeIcon() {
    const muted = audio.muted || audio.volume === 0;
    setIcon($("#volumeBtn"), muted ? "i-mute" : "i-volume");
    $("#volumeBtn").setAttribute("aria-label", muted ? "Включить звук" : "Выключить звук");
  }

  function setupMediaSession() {
    if (!("mediaSession" in navigator)) return;
    const handlers = {
      play: () => {
        if (!state.currentId && state.tracks.length) selectTrack(state.tracks[0].id, true);
        else if (audio.paused) togglePlay();
      },
      pause: () => audio.pause(),
      previoustrack: prevTrack,
      nexttrack: () => nextTrack(false),
      seekto: (details) => {
        if (details && Number.isFinite(details.seekTime)) audio.currentTime = details.seekTime;
      },
    };
    Object.entries(handlers).forEach(([name, handler]) => {
      try {
        navigator.mediaSession.setActionHandler(name, handler);
      } catch (error) { /* ignore */ }
    });
  }

  /* ---------------------------------------------------------- модальные */

  function syncModalBody() {
    syncScrollLock();
  }

  function openModal(id) {
    const modal = document.getElementById(id);
    if (!modal) return;
    delete modal.dataset.closing;
    modal.hidden = false;
    syncScrollLock();
    window.requestAnimationFrame(() => {
      window.requestAnimationFrame(() => modal.classList.add("is-open"));
    });
    const focusable = modal.querySelector("input:not([type=file]), button:not([disabled])");
    if (focusable && id === "downloadModal") {
      window.setTimeout(() => focusable.focus(), 180);
    }
  }

  function closeModal(id) {
    const modal = document.getElementById(id);
    if (!modal || modal.hidden) return;
    modal.classList.remove("is-open");
    modal.dataset.closing = "1";
    window.setTimeout(() => {
      if (modal.dataset.closing !== "1") return;
      modal.hidden = true;
      delete modal.dataset.closing;
      syncModalBody();
    }, 280);
  }

  function closeTopModal() {
    const open = $$(".modal").filter((modal) => !modal.hidden);
    if (!open.length) return false;
    closeModal(open[open.length - 1].id);
    return true;
  }

  function openDownloadModal() {
    openModal("downloadModal");
    window.setTimeout(() => {
      const input = $("#searchInput");
      if (input) {
        input.focus();
        input.select();
      }
    }, 200);
  }

  /* ---------------------------------------------------------------- поиск */

  function setSearchBusy(busy) {
    state.searchBusy = busy;
    const button = $("#searchBtn");
    button.disabled = busy;
    button.textContent = busy ? "Ищу…" : "Найти";
  }

  function resultMarkup(item, index) {
    const duration = Number(item.duration) > 0 ? formatTime(item.duration) : "—";
    const artist = item.artist ? `<span>${esc(item.artist)}</span><span class="dot"></span>` : "";
    const buttonLabel = item.archive ? "Файлы" : "Скачать";
    const buttonIcon = item.archive ? "i-folder" : "i-download";
    const sourceUrl = item.url || "";
    const preview = item.embed || item.url
      ? `<button class="result-icon" type="button" data-search-play data-index="${index}" aria-label="Слушать ${esc(item.title)}" title="Слушать в Neex">${icon("i-play")}</button>`
      : "";
    const openLink = sourceUrl
      ? `<a class="result-icon" href="${esc(sourceUrl)}" target="_blank" rel="noopener noreferrer" aria-label="Открыть источник" title="Открыть источник">${icon("i-arrow-up-right")}</a>`
      : "";
    return `<article class="result" style="animation-delay:${Math.min(index * 32, 240)}ms"
      data-preview-index="${index}"
      data-embed="${esc(item.embed || "")}"
      data-source-url="${esc(sourceUrl)}"
      data-title="${esc(item.title)}"
      data-artist="${esc(item.artist || "")}"
      data-source-label="${esc(item.source_label || item.source || "Интернет")}">
      <div class="result-cover">${remoteCoverMarkup(item.thumbnail, item.title, index)}</div>
      <div class="result-info">
        <div class="result-title" title="${esc(item.title)}">${esc(item.title)}</div>
        <div class="result-meta">
          ${artist}
          <span>${duration}</span>
          <span class="result-source">${esc(item.source_label || item.source || "Интернет")}</span>
        </div>
      </div>
      <div class="result-actions">
        ${preview}
        ${openLink}
        <button class="result-btn" type="button" data-search-download data-index="${index}">
          ${icon(buttonIcon)}<span>${buttonLabel}</span>
        </button>
      </div>
    </article>`;
  }

  function renderSearchResults(data) {
    const note = $("#searchNote");
    if (data && data.note) {
      note.hidden = false;
      note.textContent = data.note;
    } else {
      note.hidden = true;
      note.textContent = "";
    }
    const results = Array.isArray(data && data.results) ? data.results : [];
    state.searchResults = results;
    if (!results.length) {
      $("#searchResults").innerHTML = `<div class="search-empty"><strong>Ничего не нашлось</strong>Попробуй другое название, добавь исполнителя или вставь прямую ссылку на трек.</div>`;
      return;
    }
    $("#searchResults").innerHTML = results.map(resultMarkup).join("");
    wireCoverFallbacks($("#searchResults"));
    $$("[data-search-download]", $("#searchResults")).forEach((button) => {
      button.addEventListener("click", () => handleResultDownload(button));
    });
    $$("[data-search-play]", $("#searchResults")).forEach((button) => {
      button.addEventListener("click", () => handleResultDownload(button, true));
    });
  }

  function renderSearchError(error) {
    $("#searchResults").innerHTML = `<div class="search-empty"><strong>Поиск не сработал</strong>${esc(error.message || "Не удалось получить результаты. Проверь интернет.")}</div>`;
  }

  async function handleResultDownload(button, autoplay = false) {
    const item = state.searchResults[Number(button.dataset.index)];
    if (!item) return;
    if (item.archive) {
      openArchive(item);
      return;
    }
    button.disabled = true;
    const label = button.querySelector("span");
    if (label) label.textContent = autoplay ? "Загрузка…" : "В очереди";
    const job = await startDownload({ url: item.url, title: item.title, artist: item.artist });
    if (job) {
      if (autoplay) state.pendingPlayJob = job.id;
      button.dataset.job = job.id;
      syncDownloadButtons();
    } else {
      button.disabled = false;
      if (label) label.textContent = autoplay ? "Слушать" : "Скачать";
    }
  }

  function openImportedModal() {
    openModal("importedPlaylistsModal");
  }

  async function loadImportedPlaylists() {
    const data = await api("/api/playlist/imported");
    state.importedPlaylists = Array.isArray(data.playlists) ? data.playlists : [];
    state.legacyCandidates = Array.isArray(data.legacyCandidates) ? data.legacyCandidates : [];
    renderImportedPlaylists();
    if (data.cleanup && data.cleanup.migratedCount) {
      try {
        await loadLibrary();
        await refreshPlaylistFromServer();
        toast(data.cleanup.message || "Старые импорты перенесены в коллекцию");
      } catch (error) { /* не ломаем открытие коллекции */ }
    }
    return data;
  }

  function renderImportedPlaylists() {
    const count = $("#importedPlaylistsCount");
    if (count) count.textContent = String(state.importedPlaylists.length);
    const list = $("#importedPlaylistList");
    const migrate = $("#importedMigrate");
    if (!list) return;
    if (migrate) {
      migrate.hidden = !state.legacyCandidates.length;
      const text = $("#importedMigrateText");
      if (text) text.textContent = `Найдено старых импортированных треков: ${state.legacyCandidates.length}`;
    }
    if (!state.importedPlaylists.length) {
      list.innerHTML = '<p class="imported-empty">Скачанных плейлистов пока нет. Нажми «Скачать из интернета».</p>';
      return;
    }
    list.innerHTML = state.importedPlaylists.map((pl) => `
      <button class="imported-item${pl.id === state.activeImportedId ? " is-active" : ""}" type="button" data-imported-id="${esc(pl.id)}">
        <strong>${esc(pl.title)}</strong>
        <small>${esc(String(pl.source || "").toUpperCase())} · ${pl.trackCount} треков${pl.legacy ? " · старый" : ""}</small>
      </button>`).join("");
  }

  async function openImportedPlaylist(id) {
    const data = await api("/api/playlist/imported/" + encodeURIComponent(id));
    if (!data.playlist) return;
    state.activeImportedId = id;
    state.importedDetail = data.playlist;
    state.playlistTracks = new Map();
    for (const track of data.playlist.tracks || []) {
      if (!track.audioUrl) continue;
      state.playlistTracks.set(track.id, {
        id: track.id,
        title: track.title,
        artist: track.artist,
        album: data.playlist.title,
        duration: track.duration,
        source: "playlist",
        source_label: "Плейлист",
        size: track.audioSize || 0,
        audioUrl: track.audioUrl,
        coverUrl: track.thumbnail ? "/api/thumb?u=" + encodeURIComponent(track.thumbnail) : "",
      });
    }
    renderImportedPlaylists();
    renderImportedDetail();
  }

  function importedTrackMarkup(track, index) {
    const ready = Boolean(track.audioReady || track.audioUrl);
    const label = !track.sourceUrl && !ready
      ? `<small>Ссылка утеряна — импортируй плейлист заново</small>`
      : `<button class="btn" type="button" data-imported-play="${index}">${ready ? "Слушать" : "Скачать и слушать"}</button>`;
    const current = state.currentId === track.id;
    return `<div class="imported-track${current ? " is-current" : ""}${state.playing && current ? " is-playing" : ""}${ready ? " is-downloaded" : ""}"
        data-imported-track="${esc(track.id)}" data-state="${ready ? "ready" : "remote"}">
      ${remoteCoverMarkup(track.thumbnail, track.title, index)}
      <div class="imported-track-copy">
        <strong>${esc(track.title)}</strong>
        <small>${esc(track.artist || "Неизвестный исполнитель")} · ${formatTime(track.duration || 0)}</small>
      </div>
      <div class="imported-actions">${label}</div>
    </div>`;
  }

  function renderImportedDetail() {
    const host = $("#importedPlaylistDetail");
    if (!host) return;
    const pl = state.importedDetail;
    if (!pl) {
      host.innerHTML = '<div class="imported-empty">Выбери плейлист слева.</div>';
      return;
    }
    host.innerHTML = `<div class="imported-detail-head">
        <div><strong>${esc(pl.title)}</strong><small>${pl.trackCount} треков · скачано ${pl.downloadedCount || 0}</small></div>
        <div class="imported-actions">
          <button class="btn" type="button" data-imported-reimport>Обновить</button>
          <button class="btn" type="button" data-imported-delete>Удалить</button>
        </div>
      </div>
      <div class="imported-tracks">${(pl.tracks || []).map(importedTrackMarkup).join("")}</div>`;
    wireCoverFallbacks(host);
  }

  async function startPlaylistTrack(button, autoplay = true) {
    const pl = state.importedDetail;
    const track = pl && pl.tracks[Number(button.dataset.importedPlay)];
    if (!track) return;
    if (track.audioUrl) {
      const virtual = state.playlistTracks.get(track.id);
      if (virtual && autoplay) selectTrack(virtual.id, true);
      return;
    }
    if (!track.sourceUrl) return;
    button.disabled = true;
    try {
      const data = await api("/api/playlist/imported/play", {
        json: { playlistId: pl.id, trackId: track.id },
      });
      const job = data && data.job;
      if (!job) throw new Error("Не удалось начать загрузку трека");
      registerJob(job);
      $("#jobsDock").hidden = false;
      schedulePoll(700);
      state.pendingPlayJob = job.id;
      state.importedPendingLinks[job.id] = {
        playlistId: pl.id, trackId: track.id, scope: "playlist", autoplay,
      };
      button.dataset.job = job.id;
      syncDownloadButtons();
    } catch (error) {
      button.disabled = false;
      toast(error.message || "Не удалось скачать трек", true);
    }
  }

  async function migrateLegacyImports() {
    try {
      const data = await api("/api/playlist/imported/migrate", { method: "POST" });
      toast(data.message || "Старые импорты перенесены");
      await loadLibrary();
      await refreshPlaylistFromServer();
      await loadImportedPlaylists();
      if (data.playlist && data.playlist.id) await openImportedPlaylist(data.playlist.id);
    } catch (error) {
      toast(error.message || "Не удалось перенести импорты", true);
    }
  }

  async function deleteImportedPlaylist(id) {
    try {
      const data = await api("/api/playlist/imported/delete", { method: "POST", json: { id } });
      toast(data.ok ? "Плейлист удалён" : "Не удалось удалить плейлист", !data.ok);
      state.activeImportedId = null;
      state.importedDetail = null;
      await loadImportedPlaylists();
      renderImportedDetail();
    } catch (error) {
      toast(error.message || "Не удалось удалить плейлист", true);
    }
  }

  async function reimportImportedPlaylist(id) {
    try {
      const data = await api("/api/playlist/imported/reimport", { method: "POST", json: { id } });
      toast(data.message || "Плейлист обновлён");
      await loadImportedPlaylists();
      if (data.playlist && data.playlist.id) await openImportedPlaylist(data.playlist.id);
    } catch (error) {
      toast(error.message || "Не удалось обновить плейлист", true);
    }
  }

  async function submitPlaylistImport(event) {
    if (event) event.preventDefault();
    const input = $("#playlistImportInput");
    const hint = $("#playlistImportHint");
    const button = $("#playlistImportBtn");
    const url = String(input?.value || "").trim();
    if (!/^https?:\/\//i.test(url)) {
      if (hint) { hint.hidden = false; hint.textContent = "Вставь ссылку на публичный плейлист YouTube или SoundCloud."; }
      return;
    }
    if (button) button.disabled = true;
    if (hint) { hint.hidden = false; hint.textContent = "Импортируем плейлист…"; }
    try {
      const data = await api("/api/playlist/imported/import", { json: { url, limit: 50 } });
      if (hint) {
        hint.hidden = false;
        hint.textContent = data.message || "Плейлист сохранён";
      }
      input.value = "";
      await loadImportedPlaylists();
      toast(data.message || "Плейлист сохранён");
      if (data.playlist && data.playlist.id) {
        closeModal("downloadModal");
        openImportedModal();
        await openImportedPlaylist(data.playlist.id);
      }
    } catch (error) {
      const message = error.retryAfter
        ? `${error.message || "Слишком много импортов"} Повтори через ${error.retryAfter} сек.`
        : (error.message || "Не удалось импортировать плейлист");
      if (hint) { hint.hidden = false; hint.textContent = message; }
      toast(message, true);
    } finally {
      if (button) button.disabled = false;
    }
  }

  async function refreshPlaylistFromServer() {
    const data = await api("/api/playlist");
    state.savedIds = new Set(Array.isArray(data.track_ids) ? data.track_ids : []);
    syncTrackRows();
  }

  async function submitSearch(event) {
    if (event) event.preventDefault();
    if (state.searchBusy) return;
    const input = $("#searchInput");
    const query = input.value.trim();
    if (query.length < 2) {
      toast("Введи хотя бы 2 символа", true);
      input.focus();
      return;
    }
    $("#searchHint").textContent = "Ищу по YouTube, SoundCloud, RuTube и свободному архиву…";
    $("#searchNote").hidden = true;
    $("#searchResults").innerHTML = "";
    state.searchResults = [];

    if (/^https?:\/\//i.test(query)) {
      $("#searchHint").textContent = "Ссылка распознана — начинаю загрузку.";
      $("#searchResults").innerHTML = `<div class="search-empty"><strong>Ссылка принята</strong>Neex скачает аудиодорожку и добавит её в плейлист. Прогресс появится ниже.</div>`;
      const job = await startDownload({ url: query });
      if (job) {
        input.value = "";
      }
      return;
    }

    setSearchBusy(true);
    try {
      const data = await api("/api/search?q=" + encodeURIComponent(query));
      renderSearchResults(data);
      $("#searchHint").textContent = "▶ — послушать здесь, ↗ — открыть источник, «Скачать» — добавить в плейлист.";
    } catch (error) {
      renderSearchError(error);
      $("#searchHint").textContent = "Можно вставить прямую ссылку на аудио или видео.";
    } finally {
      setSearchBusy(false);
    }
  }

  /* --------------------------------------------------------------- архив */

  function archiveFileMarkup(file, index) {
    const meta = [
      file.track ? `№ ${esc(file.track)}` : "",
      file.duration ? formatTime(file.duration) : "",
      file.size ? formatBytes(file.size) : "",
      (file.ext || "").replace(".", "").toUpperCase(),
    ].filter(Boolean).join(" · ");
    return `<div class="archive-item">
      <span class="archive-num">${String(index + 1).padStart(2, "0")}</span>
      <div class="archive-info">
        <div class="archive-title" title="${esc(file.title || file.name)}">${esc(file.title || file.name)}</div>
        <div class="archive-meta">${meta}</div>
      </div>
      <button class="archive-btn" type="button" data-archive-index="${index}">${icon("i-download")}Скачать</button>
    </div>`;
  }

  async function openArchive(item) {
    state.archiveFiles = [];
    state.archiveMeta = item;
    $("#archiveTitle").textContent = item.title || "Архив";
    $("#archiveSub").textContent = [item.artist, "загружаю список файлов…"].filter(Boolean).join(" · ");
    $("#archiveList").innerHTML = `<div class="archive-empty">Открываю элемент архива…</div>`;
    openModal("archiveModal");
    try {
      const data = await api("/api/archive?id=" + encodeURIComponent(item.identifier));
      state.archiveMeta = { ...item, ...data };
      state.archiveFiles = Array.isArray(data.files) ? data.files : [];
      $("#archiveTitle").textContent = data.title || item.title || "Архив";
      $("#archiveSub").textContent = [
        data.artist || item.artist,
        state.archiveFiles.length + " " + plural(state.archiveFiles.length, "файл", "файла", "файлов"),
      ].filter(Boolean).join(" · ");
      if (!state.archiveFiles.length) {
        $("#archiveList").innerHTML = `<div class="archive-empty">В этом элементе архива нет отдельных аудиофайлов.<br>Попробуй другой результат поиска.</div>`;
        return;
      }
      $("#archiveList").innerHTML = state.archiveFiles.map(archiveFileMarkup).join("");
      $$("[data-archive-index]", $("#archiveList")).forEach((button) => {
        button.addEventListener("click", () => downloadArchiveFile(button));
      });
    } catch (error) {
      $("#archiveList").innerHTML = `<div class="archive-empty">${esc(error.message || "Не удалось открыть архив.")}<br>Попробуй другой результат.</div>`;
    }
  }

  async function downloadArchiveFile(button) {
    const file = state.archiveFiles[Number(button.dataset.archiveIndex)];
    const meta = state.archiveMeta;
    if (!file || !meta) return;
    button.disabled = true;
    button.innerHTML = `${icon("i-download")}В очереди`;
    const job = await startDownload({
      archive_id: meta.identifier,
      archive_file: file.name,
      title: file.title || file.name,
      artist: meta.artist || "",
    });
    if (job) {
      button.dataset.job = job.id;
      syncDownloadButtons();
    } else {
      button.disabled = false;
      button.innerHTML = `${icon("i-download")}Скачать`;
    }
  }

  /* ------------------------------------------------------------ загрузки */

  const JOB_LABELS = {
    queued: "В очереди",
    resolving: "Поиск",
    downloading: "Скачивание",
    processing: "Обработка",
    done: "Готово",
    error: "Ошибка",
  };

  function isJobActive(job) {
    return !!job && ACTIVE_STATUSES.has(job.status);
  }

  function currentJobs() {
    return state.jobOrder.map((id) => state.jobs.get(id)).filter(Boolean);
  }

  function jobMarkup(job) {
    const percent = Math.max(0, Math.min(100, Number(job.percent) || 0));
    const indeterminate = !!job.indeterminate || job.status === "queued" || job.status === "resolving";
    const classes = ["job-item"];
    if (job.status === "done") classes.push("is-done");
    if (job.status === "error") classes.push("is-error");
    const meta = [job.artist, job.message].filter(Boolean).join(" · ");
    return `<div class="${classes.join(" ")}">
      <div class="job-top">
        <span class="job-title" title="${esc(job.title || "Трек")}">${esc(job.title || "Трек")}</span>
        <span class="job-state">${esc(JOB_LABELS[job.status] || job.status || "")}</span>
      </div>
      <div class="job-meta">${esc(meta || "Подготовка…")}</div>
      <div class="job-progress ${indeterminate ? "indeterminate" : ""}"><span style="width:${percent || 3}%"></span></div>
    </div>`;
  }

  function dockJobMarkup(job) {
    const percent = Math.max(0, Math.min(100, Number(job.percent) || 0));
    const indeterminate = !!job.indeterminate || job.status === "queued" || job.status === "resolving";
    const message = JOB_LABELS[job.status] || job.status || "";
    return `<div class="dock-item">
      <div class="dock-title" title="${esc(job.title || "Трек")}">${esc(job.title || "Трек")}</div>
      <div class="dock-msg">${esc(message)}${job.message ? " · " + esc(job.message) : ""}</div>
      <div class="dock-bar ${indeterminate ? "indeterminate" : ""}"><span style="width:${percent || 3}%"></span></div>
    </div>`;
  }

  function registerJob(job) {
    if (!job || !job.id) return;
    const previous = state.jobs.get(job.id) || {};
    state.jobs.set(job.id, { ...previous, ...job });
    if (!state.jobOrder.includes(job.id)) state.jobOrder.unshift(job.id);
    if (isJobActive(job)) {
      state.dockVisible = true;
      window.clearTimeout(state.dockHideTimer);
      state.dockHideTimer = null;
    }
    renderJobs();
  }

  function renderJobs() {
    const jobs = currentJobs();
    const active = jobs.filter(isJobActive);
    $("#modalJobs").hidden = jobs.length === 0;
    $("#modalJobsCount").textContent = active.length
      ? `${active.length} в работе`
      : `${jobs.length} ${plural(jobs.length, "загрузка", "загрузки", "загрузок")}`;
    $("#jobList").innerHTML = jobs.map(jobMarkup).join("");
    $("#dockList").innerHTML = jobs.slice(0, 4).map(dockJobMarkup).join("");

    if (active.length) {
      state.dockVisible = true;
      window.clearTimeout(state.dockHideTimer);
      state.dockHideTimer = null;
      $("#jobsDock").hidden = false;
    } else if (state.dockVisible && !state.dockHideTimer) {
      state.dockHideTimer = window.setTimeout(() => {
        state.dockHideTimer = null;
        if (!currentJobs().some(isJobActive)) {
          state.dockVisible = false;
          $("#jobsDock").hidden = true;
        }
      }, 7000);
    } else if (!state.dockVisible) {
      $("#jobsDock").hidden = true;
    }
    syncDownloadButtons();
  }

  function syncDownloadButtons() {
    $$("[data-search-download], [data-archive-index], [data-imported-play]").forEach((button) => {
      const jobId = button.dataset.job;
      if (!jobId) return;
      const job = state.jobs.get(jobId);
      if (!job) return;
      const isImported = button.hasAttribute("data-imported-play");
      const isResult = button.classList.contains("result-btn");
      const label = button.querySelector("span");
      if (job.status === "done") {
        if (isImported) {
          button.disabled = false;
          button.textContent = "Слушать";
          delete button.dataset.job;
        } else {
          button.disabled = true;
          if (isResult && label) label.textContent = "Готово";
          else button.innerHTML = `${icon("i-check")}Готово`;
        }
      } else if (job.status === "error") {
        button.disabled = false;
        delete button.dataset.job;
        if (isImported) button.textContent = "Повторить";
        else if (isResult && label) label.textContent = "Повторить";
        else button.innerHTML = `${icon("i-download")}Повторить`;
      }
    });
  }

  async function startDownload(payload) {
    try {
      const data = await api("/api/download", { json: payload });
      const job = data && data.job;
      if (!job) throw new Error("Не удалось начать загрузку трека");
      registerJob(job);
      $("#jobsDock").hidden = false;
      schedulePoll(700);
      toast(`Загрузка началась: ${job.title || "трек"}`);
      return job;
    } catch (error) {
      toast(error.message || "Не удалось начать загрузку", true);
      return null;
    }
  }

  function schedulePoll(delay = 900) {
    if (state.pollTimer) return;
    state.pollTimer = window.setTimeout(pollJobs, delay);
  }

  async function pollJobs() {
    state.pollTimer = null;
    const active = currentJobs().filter((job) => !job.local && isJobActive(job));
    if (!active.length) {
      renderJobs();
      return;
    }
    const results = await Promise.allSettled(
      active.map((job) => api("/api/job/" + encodeURIComponent(job.id)))
    );
    state.jobFails = state.jobFails || {};
    results.forEach((result, index) => {
      if (result.status === "fulfilled" && result.value && result.value.job) {
        state.jobFails[active[index].id] = 0;
        ingestJob(result.value.job);
        return;
      }
      const job = active[index];
      const gone = result.reason && result.reason.status === 404;
      state.jobFails[job.id] = (state.jobFails[job.id] || 0) + 1;
      if (gone || state.jobFails[job.id] >= 5) {
        ingestJob({
          id: job.id,
          status: "error",
          error: gone ? "Задача потеряна при перезапуске сервера" : "Не удалось получить статус задачи",
        });
      }
    });
    renderJobs();
    if (currentJobs().some((job) => !job.local && isJobActive(job))) schedulePoll(1100);
  }

  function ingestJob(job) {
    if (!job || !job.id) return;
    const previous = state.jobs.get(job.id);
    const before = previous && previous.status;
    registerJob(job);
    if (job.local) return;
    if (job.status === "done" && before !== "done") {
      const scope = job.scope || "library";
      const mustPlay = state.pendingPlayJob === job.id;
      if (mustPlay) state.pendingPlayJob = "";
      (async () => {
        const trackId = job.track && job.track.id;
        if (scope === "playlist") {
          delete state.importedPendingLinks[job.id];
          toast(`«${job.title || "Трек"}» — в скачанном плейлисте`);
          try {
            await loadImportedPlaylists();
            if (state.activeImportedId) await openImportedPlaylist(state.activeImportedId);
          } catch (error) {
            toast(error.message || "Не удалось обновить плейлист", true);
          }
          if (mustPlay && trackId) {
            const virtual = state.playlistTracks.get(trackId);
            if (virtual) selectTrack(virtual.id, true);
          }
          return;
        }
        toast(`«${job.title || (job.track && job.track.title) || "Трек"}» в плейлисте`);
        if (trackId) {
          try {
            const playlist = await api("/api/playlist");
            if (!(playlist.track_ids || []).includes(trackId)) {
              await api("/api/playlist/toggle", { json: { track_id: trackId } });
            }
          } catch (error) {
            if (error && error.code === "csrf_failed") {
              try {
                await api("/api/auth/me");
                await api("/api/playlist/toggle", { json: { track_id: trackId } });
              } catch (retryError) {
                toast("Не удалось добавить трек в плейлист", true);
              }
            } else {
              toast("Не удалось добавить трек в плейлист", true);
            }
          }
        }
        await loadLibrary();
        if (!mustPlay) return;
        const track = state.tracks.find((entry) => entry.id === trackId)
          || state.tracks.find((entry) => entry.title === job.title && entry.artist === job.artist)
          || state.tracks[state.tracks.length - 1];
        if (track) selectTrack(track.id, true);
      })().catch((error) => toast(error.message, true));
    }
    if (job.status === "error" && before !== "error") {
      toast(job.error || job.message || "Не удалось скачать трек", true);
    }
  }

  /* ------------------------------------------------------- свои файлы */

  function isAudioFile(file) {
    if (!file) return false;
    if (/^audio\//i.test(file.type || "")) return true;
    if (file.type === "video/mp4") return true;
    return AUDIO_RE.test(file.name || "");
  }

  function toggleFileButtons(disabled) {
    $("#addFilesBtn").disabled = disabled;
    $("#emptyFilesBtn").disabled = disabled;
  }

  function uploadOne(file, jobId) {
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open("POST", "/api/upload?name=" + encodeURIComponent(file.name), true);
      xhr.setRequestHeader("Content-Type", file.type || "application/octet-stream");
      const csrf = csrfFromCookie();
      if (csrf) xhr.setRequestHeader("X-CSRF-Token", csrf);
      xhr.upload.onprogress = (event) => {
        if (!event.lengthComputable) return;
        const job = state.jobs.get(jobId);
        if (!job) return;
        state.jobs.set(jobId, {
          ...job,
          percent: Math.round((event.loaded / event.total) * 100),
          indeterminate: false,
          message: `Загружаю… ${formatBytes(event.loaded)} из ${formatBytes(event.total)}`,
        });
        renderJobs();
      };
      xhr.onload = () => {
        let data = null;
        try {
          data = JSON.parse(xhr.responseText);
        } catch (error) {
          data = null;
        }
        if (xhr.status >= 200 && xhr.status < 300 && data && data.track) {
          resolve(data.track);
        } else {
          reject(new Error((data && data.error) || "Не удалось добавить файл"));
        }
      };
      xhr.onerror = () => reject(new Error("Соединение прервалось. Попробуй ещё раз."));
      xhr.onabort = () => reject(new Error("Загрузка файла отменена"));
      xhr.send(file);
    });
  }

  function parseUploadName(fileName) {
    const base = String(fileName || "Без названия").replace(/\.[^.]+$/, "").replace(/_/g, " ").replace(/\s+/g, " ").trim();
    const match = base.match(/^(.{2,70}?)\s+-\s+(.{1,140})$/);
    if (match) return { artist: match[1].trim(), title: match[2].trim() };
    return { artist: "", title: base || "Без названия" };
  }

  async function uploadFiles(fileList) {
    const files = Array.from(fileList || []).filter(isAudioFile);
    if (!files.length) {
      toast("Выбери аудиофайлы: MP3, M4A, WAV, FLAC, OGG", true);
      return;
    }
    if (state.filesBusy) {
      toast("Дождись, пока добавятся текущие файлы");
      return;
    }
    state.filesBusy = true;
    toggleFileButtons(true);
    let added = 0;
    let firstError = "";
    for (const file of files) {
      const pseudoId = "local-" + Date.now().toString(36) + Math.random().toString(36).slice(2, 7);
      const job = {
        id: pseudoId,
        local: true,
        status: "processing",
        percent: 0,
        indeterminate: true,
        title: file.name,
        artist: "",
        message: "Подготавливаю файл…",
        createdAt: Date.now(),
      };
      state.jobs.set(pseudoId, job);
      state.jobOrder.unshift(pseudoId);
      renderJobs();
      try {
        const track = await uploadOne(file, pseudoId);
        const current = state.jobs.get(pseudoId) || job;
        state.jobs.set(pseudoId, {
          ...current,
          status: "done",
          percent: 100,
          indeterminate: false,
          title: track.title || file.name,
          artist: track.artist || "",
          message: "Добавлено в плейлист",
        });
        added += 1;
      } catch (error) {
        const current = state.jobs.get(pseudoId) || job;
        state.jobs.set(pseudoId, {
          ...current,
          status: "error",
          indeterminate: false,
          percent: 0,
          message: error.message || "Не удалось добавить файл",
        });
        if (!firstError) firstError = error.message || "Не удалось добавить файл";
      }
      renderJobs();
    }
    state.filesBusy = false;
    toggleFileButtons(false);
    if (added) {
      try {
        await loadLibrary();
      } catch (error) {
        toast(error.message, true);
      }
      toast(added === 1 ? "Трек добавлен в плейлист" : `Добавлено файлов: ${added}`);
    }
    if (firstError) toast(firstError, true);
  }

  /* -------------------------------------------------------- подтверждение */

  function openConfirm({ title, text, okLabel = "Удалить", onOk }) {
    state.confirmAction = onOk;
    $("#confirmTitle").textContent = title;
    $("#confirmText").textContent = text;
    $("#confirmOk").textContent = okLabel;
    $("#confirmOk").disabled = false;
    openModal("confirmModal");
  }

  function askDelete(track) {
    if (!track) return;
    state.pendingDelete = track;
    openConfirm({
      title: "Удалить трек?",
      text: `«${track.title}» и его файл будут удалены из плейлиста. Это действие нельзя отменить.`,
      okLabel: "Удалить",
      onOk: async () => {
        const data = await api("/api/delete", { json: { id: track.id } });
        if (!data || !data.ok) throw new Error("Не удалось удалить трек");
        if (state.currentId === track.id) resetPlayer();
        await loadLibrary();
        toast("Трек удалён");
        if (!state.tracks.length) toast("Плейлист пуст. Добавь новый трек.");
      },
    });
  }

  async function runConfirm() {
    const action = state.confirmAction;
    if (!action) return;
    const button = $("#confirmOk");
    const original = button.textContent;
    button.disabled = true;
    button.textContent = "Секунду…";
    try {
      await action();
      state.confirmAction = null;
      closeModal("confirmModal");
    } catch (error) {
      toast(error.message || "Не удалось выполнить действие", true);
      button.disabled = false;
      button.textContent = original;
    }
  }

  /* ---------------------------------------------------------- меню и папка */

  function setMenuOpen(open) {
    $("#appMenu").hidden = !open;
    $("#menuBtn").setAttribute("aria-expanded", open ? "true" : "false");
  }

  async function revealFolder() {
    try {
      await api("/api/reveal", { method: "POST" });
    } catch (error) {
      toast(error.message || "Не удалось открыть папку", true);
    }
  }

  async function shutdownApp() {
    state.shutdown = true;
    window.clearInterval(state.heartbeatTimer);
    try {
      await api("/api/shutdown", { method: "POST" });
    } catch (error) { /* приложение могло уже закрыться */ }
    $$(".modal").forEach((modal) => {
      modal.hidden = true;
      modal.classList.remove("is-open");
    });
    document.body.classList.remove("is-modal");
    $("#player").hidden = true;
    document.body.classList.remove("has-player");
    $("#jobsDock").hidden = true;
    $("#closedScreen").hidden = false;
  }

  function askExit() {
    openConfirm({
      title: "Выйти из Neex?",
      text: "Плеер закроется, музыка останется в твоём плейлисте. Открыть Neex снова можно ярлыком на рабочем столе.",
      okLabel: "Выйти",
      onOk: shutdownApp,
    });
  }

  /* --------------------------------------------------------- перетаскивание */

  function wireDragAndDrop() {
    let depth = 0;
    const hasFiles = (event) => {
      const types = event.dataTransfer && event.dataTransfer.types;
      return !!types && Array.from(types).includes("Files");
    };
    document.addEventListener("dragenter", (event) => {
      if (!hasFiles(event)) return;
      event.preventDefault();
      depth += 1;
      $("#dropOverlay").hidden = false;
    });
    document.addEventListener("dragover", (event) => {
      if (!hasFiles(event)) return;
      event.preventDefault();
      if (event.dataTransfer) event.dataTransfer.dropEffect = "copy";
    });
    document.addEventListener("dragleave", (event) => {
      if (!hasFiles(event)) return;
      depth = Math.max(0, depth - 1);
      if (!depth) $("#dropOverlay").hidden = true;
    });
    document.addEventListener("drop", (event) => {
      if (!hasFiles(event)) return;
      event.preventDefault();
      depth = 0;
      $("#dropOverlay").hidden = true;
      uploadFiles(event.dataTransfer.files);
    });
    document.addEventListener("dragend", () => {
      depth = 0;
      $("#dropOverlay").hidden = true;
    });
  }

  /* ----------------------------------------------------------- сеть и старт */

  function setOnline(online) {
    if (state.online === online) return;
    state.online = online;
    if (!online) toast("Связь с Neex потеряна. Проверь соединение.", true);
  }

  async function checkHeartbeat() {
    if (state.shutdown) return;
    try {
      await fetch("/api/heartbeat", { cache: "no-store" });
      setOnline(true);
    } catch (error) {
      setOnline(false);
    }
  }

  function startHeartbeat() {
    if (state.heartbeatTimer) return;
    state.heartbeatTimer = window.setInterval(checkHeartbeat, 20000);
  }

  function restoreVolume() {
    let saved = Number.NaN;
    try {
      const raw = localStorage.getItem("neex.volume");
      saved = raw == null || raw === "" ? Number.NaN : Number(raw);
    } catch (error) { /* ignore */ }
    state.volume = Number.isFinite(saved) && saved >= 0 && saved <= 1 ? saved : 0.85;
    audio.volume = state.volume;
    const input = $("#volume");
    input.value = String(Math.round(state.volume * 100));
    paintRange(input, state.volume * 100, 100);
    setVolumeIcon();
  }

  function hideBoot() {
    const boot = $("#bootScreen");
    document.body.classList.add("is-ready");
    boot.classList.add("is-hidden");
    window.setTimeout(() => {
      boot.hidden = true;
    }, 480);
  }

  function initBloodEdges() {
    const edges = $(".blood-edges");
    if (!edges) return;
    let frame = 0;
    const apply = () => {
      frame = 0;
      const doc = document.documentElement;
      const max = Math.max(1, doc.scrollHeight - window.innerHeight);
      const raw = Math.min(1, Math.max(0, window.scrollY / max));
      const eased = raw * raw * (3 - 2 * raw);
      edges.style.setProperty("--blood", eased.toFixed(4));
      edges.classList.toggle("is-flowing", eased > 0.015);
    };
    const schedule = () => {
      if (frame) return;
      frame = window.requestAnimationFrame(apply);
    };
    window.addEventListener("scroll", schedule, { passive: true });
    window.addEventListener("resize", schedule, { passive: true });
    window.addEventListener("orientationchange", schedule, { passive: true });
    if (typeof ResizeObserver === "function") {
      const observer = new ResizeObserver(schedule);
      observer.observe(document.body);
    }
    apply();
  }

  async function boot() {
    try {
      await loadLibrary();
      state.booted = true;
      hideBoot();
      if (!location.hash) history.replaceState(null, "", "#home");
      routeView();
      restoreVolume();
      startHeartbeat();
      let lastId = "";
      try {
        lastId = localStorage.getItem("neex.lastTrack") || "";
      } catch (error) { /* ignore */ }
      if (lastId && trackById(lastId)) {
        selectTrack(lastId, false);
        const track = trackById(lastId);
        const duration = Number(track.duration) || 0;
        $("#durTime").textContent = formatTime(duration);
      }
    } catch (error) {
      const bootScreen = $("#bootScreen");
      bootScreen.classList.add("is-error");
      $("#bootText").textContent = error.message || "Не удалось загрузить Neex. Проверь соединение и попробуй снова.";
      $("#bootRetry").hidden = false;
    }
  }

  function wireEvents() {
    window.addEventListener("hashchange", routeView);

    $$("[data-open-library]").forEach((button) => {
      button.addEventListener("click", (event) => {
        event.preventDefault();
        goToLibrary();
      });
    });
    $$("[data-open-download]").forEach((button) => {
      button.addEventListener("click", (event) => {
        event.preventDefault();
        openDownloadModal();
      });
    });

    $("#vinylDisc").addEventListener("click", goToLibrary);
    $("#scrollCta").addEventListener("click", () => {
      $("#openLibrary").scrollIntoView({ behavior: "smooth", block: "start" });
    });

    $("#openDownloadBtn").addEventListener("click", openDownloadModal);
    $("#emptyDownloadBtn").addEventListener("click", openDownloadModal);
    $("#addFilesBtn").addEventListener("click", () => $("#fileInput").click());
    $("#emptyFilesBtn").addEventListener("click", () => $("#fileInput").click());
    $("#fileInput").addEventListener("change", () => {
      const files = Array.from($("#fileInput").files || []);
      $("#fileInput").value = "";
      uploadFiles(files);
    });
    $("#folderLink").addEventListener("click", revealFolder);

    $("#searchForm").addEventListener("submit", submitSearch);
    $("#playlistImportForm")?.addEventListener("submit", submitPlaylistImport);
    $("#importedPlaylistsBtn")?.addEventListener("click", () => {
      openImportedModal();
      loadImportedPlaylists().catch((error) => toast(error.message, true));
    });
    $("#importedMigrateBtn")?.addEventListener("click", migrateLegacyImports);
    $("#importedPlaylistList")?.addEventListener("click", (event) => {
      const button = event.target.closest("[data-imported-id]");
      if (button) openImportedPlaylist(button.dataset.importedId).catch((error) => toast(error.message, true));
    });
    $("#importedPlaylistDetail")?.addEventListener("click", (event) => {
      if (event.target.closest("[data-imported-reimport]")) {
        if (state.activeImportedId) reimportImportedPlaylist(state.activeImportedId);
        return;
      }
      if (event.target.closest("[data-imported-delete]")) {
        if (!state.activeImportedId) return;
        openConfirm({
          title: "Удалить плейлист?",
          text: "Аудио плейлиста будет удалено. Треки общей библиотеки не затрагиваются.",
          onOk: () => deleteImportedPlaylist(state.activeImportedId),
        });
        return;
      }
      const local = event.target.closest("[data-imported-local]");
      if (local) {
        const track = state.importedDetail?.tracks[Number(local.dataset.importedLocal)];
        const virtual = track && state.playlistTracks.get(track.id);
        if (virtual) selectTrack(virtual.id, true);
        return;
      }
      const play = event.target.closest("[data-imported-play]");
      if (play) { startPlaylistTrack(play, true); return; }
      const download = event.target.closest("[data-imported-download]");
      if (download) startPlaylistTrack(download, false);
    });
    $$("[data-suggestion]").forEach((button) => {
      button.addEventListener("click", () => {
        $("#searchInput").value = button.dataset.suggestion || "";
        submitSearch();
      });
    });

    $$("[data-close-modal]").forEach((element) => {
      element.addEventListener("click", () => closeModal(element.dataset.closeModal));
    });
    $("#confirmCancel").addEventListener("click", () => {
      state.confirmAction = null;
      closeModal("confirmModal");
    });
    $("#confirmOk").addEventListener("click", runConfirm);

    $("#dockOpen").addEventListener("click", () => {
      openDownloadModal();
      window.setTimeout(() => {
        $("#modalJobs").scrollIntoView({ behavior: "smooth", block: "center" });
      }, 320);
    });

    $("#menuBtn").addEventListener("click", () => {
      setMenuOpen($("#appMenu").hidden);
    });
    document.addEventListener("click", (event) => {
      if (!event.target.closest("#appMenu") && !event.target.closest("#menuBtn")) setMenuOpen(false);
    });
    $("#menuDownload").addEventListener("click", () => {
      setMenuOpen(false);
      openDownloadModal();
    });
    $("#menuRefresh").addEventListener("click", async () => {
      setMenuOpen(false);
      try {
        await loadLibrary();
        toast("Библиотека обновлена");
      } catch (error) {
        toast(error.message, true);
      }
    });
    $("#menuFolder").addEventListener("click", () => {
      setMenuOpen(false);
      revealFolder();
    });
    $("#menuExit").addEventListener("click", () => {
      setMenuOpen(false);
      askExit();
    });

    $("#closeWindowBtn").addEventListener("click", () => {
      try {
        window.close();
      } catch (error) { /* ignore */ }
      window.setTimeout(() => {
        $("#closeWindowBtn").textContent = "Закрой окно крестиком вверху";
      }, 450);
    });

    $("#bootRetry").addEventListener("click", () => window.location.reload());

    $("#trackRows").addEventListener("click", (event) => {
      const deleteButton = event.target.closest("[data-delete]");
      if (deleteButton) {
        event.stopPropagation();
        askDelete(trackById(deleteButton.dataset.delete));
        return;
      }
      const row = event.target.closest(".track-row");
      if (row) playTrack(row.dataset.id);
    });
    $("#trackRows").addEventListener("keydown", (event) => {
      if (event.key !== "Enter" && event.key !== " ") return;
      if (event.target.closest("[data-delete]")) return;
      const row = event.target.closest(".track-row");
      if (!row) return;
      event.preventDefault();
      event.stopPropagation();
      playTrack(row.dataset.id);
    });

    let filterTimer = null;
    $("#filterInput").addEventListener("input", () => {
      window.clearTimeout(filterTimer);
      filterTimer = window.setTimeout(() => {
        state.filter = $("#filterInput").value;
        renderLibrary();
      }, 120);
    });

    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape") {
        if (closeTopModal()) return;
        if (state.lyricsSettingsOpen) {
          setLyricsSettingsOpen(false);
          return;
        }
        if (state.lyricsOpen) {
          closeLyrics();
          return;
        }
        if (!$("#appMenu").hidden) {
          setMenuOpen(false);
          return;
        }
      }
      if (event.code !== "Space" || event.repeat) return;
      if (state.lyricsOpen) return;
      const target = event.target;
      const tag = (target.tagName || "").toLowerCase();
      if (["input", "textarea", "select", "button", "a"].includes(tag)) return;
      if (target.isContentEditable || target.closest(".track-row")) return;
      if ($$(".modal").some((modal) => !modal.hidden)) return;
      event.preventDefault();
      togglePlay();
    });

    wireDragAndDrop();
  }

  wireEvents();
  wirePlayer();
  window.NeexPlayer = {
    playTrack(id) {
      return Boolean(selectTrack(id, true));
    },
    select: selectTrack,
    current: () => state.currentId,
  };

  initBloodEdges();
  boot();
})();
