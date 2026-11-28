/* Neex — предпросмотр найденного трека.
   Отдельный модуль: официальные встраиваемые плееры YouTube, RuTube и archive.org.
   Не трогает логику neex.js, поэтому его можно удалить без последствий. */
(() => {
  "use strict";

  const overlay = document.createElement("div");
  overlay.className = "neex-preview";
  overlay.id = "neexPreview";
  overlay.hidden = true;
  overlay.innerHTML = `
    <div class="preview-backdrop" data-preview-close></div>
    <section class="preview-panel" role="dialog" aria-modal="true" aria-labelledby="previewTitle">
      <header class="preview-head">
        <div class="preview-heading">
          <p class="preview-source" id="previewSource"></p>
          <h2 id="previewTitle">Предпросмотр</h2>
        </div>
        <button class="preview-close" type="button" data-preview-close aria-label="Закрыть предпросмотр">
          <svg class="icon" aria-hidden="true"><use href="#i-x"></use></svg>
        </button>
      </header>
      <div class="preview-frame-wrap">
        <iframe id="previewFrame" title="Плеер источника" allow="autoplay; encrypted-media; fullscreen; picture-in-picture" referrerpolicy="no-referrer" loading="lazy"></iframe>
      </div>
      <footer class="preview-foot">
        <p class="preview-note">Играет официальный плеер источника. Если он не загрузился, открой трек на сайте источника.</p>
        <div class="preview-actions">
          <a class="preview-open" id="previewOpen" href="#" target="_blank" rel="noopener noreferrer">
            <svg class="icon" aria-hidden="true"><use href="#i-arrow-up-right"></use></svg>
            <span>Открыть источник</span>
          </a>
          <button class="preview-add" type="button" id="previewAdd">
            <svg class="icon" aria-hidden="true"><use href="#i-download"></use></svg>
            <span>В плейлист</span>
          </button>
        </div>
      </footer>
    </section>`;
  document.body.appendChild(overlay);

  const frame = overlay.querySelector("#previewFrame");
  const panel = overlay.querySelector(".preview-panel");
  const titleEl = overlay.querySelector("#previewTitle");
  const sourceEl = overlay.querySelector("#previewSource");
  const openEl = overlay.querySelector("#previewOpen");
  const addEl = overlay.querySelector("#previewAdd");

  let current = null;
  let lastFocus = null;

  function open(article) {
    if (!article) return;
    const embed = article.dataset.embed || "";
    if (!embed) return;
    current = article;
    lastFocus = document.activeElement;
    const isAudio = /archive\.org|soundcloud\.com/i.test(embed);
    panel.classList.toggle("is-audio", isAudio);
    titleEl.textContent = article.dataset.title || "Предпросмотр";
    sourceEl.textContent = article.dataset.sourceLabel || "Интернет";
    openEl.href = article.dataset.sourceUrl || embed;
    frame.src = embed;
    overlay.hidden = false;
    document.body.classList.add("preview-open");
    overlay.querySelector(".preview-close").focus({ preventScroll: true });
  }

  function close() {
    if (overlay.hidden) return;
    overlay.hidden = true;
    document.body.classList.remove("preview-open");
    frame.src = "about:blank";
    current = null;
    if (lastFocus && typeof lastFocus.focus === "function") {
      lastFocus.focus({ preventScroll: true });
    }
  }

  document.addEventListener("click", (event) => {
    const trigger = event.target.closest("[data-search-preview]");
    if (trigger) {
      event.preventDefault();
      event.stopPropagation();
      open(trigger.closest(".result"));
      return;
    }
    if (current && event.target.closest("#previewAdd")) {
      event.preventDefault();
      const article = current;
      close();
      const download = article.querySelector("[data-search-download]");
      if (download) download.click();
    }
  }, true);

  overlay.addEventListener("click", (event) => {
    if (event.target.closest("[data-preview-close]")) close();
  });

  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || overlay.hidden) return;
    event.preventDefault();
    event.stopPropagation();
    close();
  }, true);

  window.NeexPreview = { open, close };
})();
