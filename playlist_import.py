#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Импорт плейлистов с других площадок в личный плейлист Neex.

Публичная ссылка на плейлист (YouTube, SoundCloud и всё, что понимает yt-dlp)
читается через yt-dlp в «плоском» режиме: список треков получаем без скачивания
аудио. Для каждого трека создаётся (или находится) запись в общей библиотеке
TRACKS и добавляется в плейлист пользователя через auth.playlist_toggle().

Важно: playlist_toggle — переключатель. Повторный вызов для уже сохранённого
трека УДАЛИЛ бы его, поэтому перед вызовом всегда проверяем playlist_ids().
"""

from __future__ import annotations

import hashlib
import importlib
import json
import pathlib
import re
import sys
import threading
import time
import urllib.parse
from pathlib import Path
from types import ModuleType
from typing import Any

MAX_TRACKS_PER_IMPORT = 50
DEFAULT_LIMIT = 50
RATE_LIMIT_COUNT = 10
RATE_LIMIT_WINDOW = 300          # 5 минут
IMPORT_LOCK_TIMEOUT = 1.0
EXTRACT_TIMEOUT_SECONDS = 25     # полный лимит ожидания ответа источника
YT_SOCKET_TIMEOUT = 8
CACHE_FILE_NAME = "playlist_imports.json"

_IMPORT_LOCK = threading.Lock()
_CACHE_LOCK = threading.Lock()
_IMPORT_HITS: dict[str, list[float]] = {}


class _ExtractError(Exception):
    """Ошибка чтения плейлиста (сеть, приватность, таймаут)."""


def _fail(message: str, status: int = 400, code: str = "import_failed", **extra: Any) -> dict:
    return {"ok": False, "status": status, "error": message, "code": code, **extra}


def _log(app: ModuleType, message: str) -> None:
    try:
        log = getattr(app, "log", None)
        if callable(log):
            log("[playlist_import] " + str(message))
    except Exception:
        pass


def _check_import_limit(user_id: str) -> int:
    """Возвращает секунды до разблокировки; 0 — можно импортировать."""
    now = time.time()
    key = str(user_id or "unknown")
    with _CACHE_LOCK:
        hits = [stamp for stamp in _IMPORT_HITS.get(key, []) if now - stamp < RATE_LIMIT_WINDOW]
        _IMPORT_HITS[key] = hits
        if len(hits) >= RATE_LIMIT_COUNT:
            return max(1, int(RATE_LIMIT_WINDOW - (now - hits[0])))
    return 0


def _consume_import_limit(user_id: str) -> None:
    key = str(user_id or "unknown")
    with _CACHE_LOCK:
        _IMPORT_HITS.setdefault(key, []).append(time.time())


def _resolve_app(app_module: ModuleType | None = None) -> ModuleType | None:
    """Находим уже загруженный модуль приложения (не грузим вторую копию app)."""
    if app_module is not None:
        return app_module
    for candidate in (sys.modules.get("__main__"), sys.modules.get("app")):
        if candidate is not None and hasattr(candidate, "add_track") and hasattr(candidate, "find_track"):
            return candidate  # type: ignore[return-value]
    try:
        return importlib.import_module("app")
    except Exception:
        return None


def _safe_float(value: Any) -> float:
    try:
        result = float(value)
        return result if 0 <= result < 1e7 else 0.0
    except Exception:
        return 0.0


def _is_private_host(host: str, app: ModuleType) -> bool:
    check = getattr(app, "is_private_host", None)
    if callable(check):
        try:
            return bool(check(host))
        except Exception:
            pass
    host = (host or "").lower().rstrip(".")
    if host in ("localhost", "127.0.0.1", "::1", "[::1]"):
        return True
    return host.startswith(("10.", "192.168.", "169.254.", "127.")) or host.startswith("172.")


def _norm_url(url: str) -> str:
    value = str(url or "").strip().rstrip("/")
    parsed = urllib.parse.urlparse(value)
    query = urllib.parse.parse_qs(parsed.query)
    for key in ("feature", "list", "index", "si", "start_radio", "utm_source", "utm_medium", "utm_campaign"):
        query.pop(key, None)
    clean = parsed._replace(
        query=urllib.parse.urlencode(sorted((k, v[0]) for k, v in query.items() if v)),
        fragment="",
    )
    return urllib.parse.urlunparse(clean).lower()


def _fallback_url(source: str, native_id: str) -> str:
    if source == "youtube":
        return "https://www.youtube.com/watch?v=" + urllib.parse.quote(native_id)
    if source == "rutube":
        return "https://rutube.ru/video/" + urllib.parse.quote(native_id) + "/"
    if source == "soundcloud" and native_id.startswith("http"):
        return native_id
    return ""


def _embed_for(source: str, native_id: str, page_url: str) -> str:
    if source == "youtube" and native_id:
        return "https://www.youtube.com/embed/" + urllib.parse.quote(native_id)
    if source == "rutube" and native_id:
        return "https://rutube.ru/play/embed/" + urllib.parse.quote(native_id) + "/"
    if source == "soundcloud" and page_url:
        return "https://w.soundcloud.com/player/?" + urllib.parse.urlencode({
            "url": page_url, "auto_play": "true", "hide_related": "true",
            "show_comments": "false", "show_user": "true",
        })
    return ""


def _resolve_short_url(url: str, app: ModuleType) -> str:
    """Короткие ссылки on.soundcloud.com ведут на каноничный адрес трека/сета."""
    parsed = urllib.parse.urlparse(url)
    if parsed.hostname not in ("on.soundcloud.com", "soundcloud.app"):
        return url
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 Neex/1.4"})
        with urllib.request.urlopen(req, timeout=12) as response:
            final = str(response.geturl() or "").strip()
        target = urllib.parse.urlparse(final)
        if target.scheme in ("http", "https") and target.netloc and not _is_private_host(target.hostname or "", app):
            return final
    except Exception as exc:
        _log(app, f"Не удалось раскрыть короткую ссылку: {_short_error(exc)}")
    return url


def _track_id(source: str, native_id: str) -> str:
    """Стабильный ID <= 64 символа (ограничение auth.playlist_toggle)."""
    slug = re.sub(r"[^A-Za-z0-9_-]", "", native_id)[:28] or "x"
    digest = hashlib.sha256((source + ":" + native_id).encode("utf-8")).hexdigest()[:8]
    return ("imp_" + source[:10] + "_" + slug + "_" + digest)[:64]


def _short_error(exc: BaseException) -> str:
    text = re.sub(r"\s+", " ", str(exc) or exc.__class__.__name__).strip()
    return text[:180] or exc.__class__.__name__


def _cache_path(app: ModuleType) -> Path | None:
    volume = pathlib.Path("/data")
    if getattr(app, "remote_allowed", lambda: False)() and volume.is_dir():
        return volume / CACHE_FILE_NAME
    data_dir = getattr(app, "DATA_DIR", None)
    if not data_dir:
        return None
    try:
        return Path(data_dir) / CACHE_FILE_NAME
    except Exception:
        return None


def _load_cache(app: ModuleType) -> dict[str, dict]:
    path = _cache_path(app)
    if not path or not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return {str(k): v for k, v in data.items() if isinstance(v, dict)}
    except Exception as exc:
        _log(app, f"Не удалось прочитать кэш импорта: {exc}")
    return {}


def _save_cache(app: ModuleType, cache: dict[str, dict]) -> None:
    path = _cache_path(app)
    if not path:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
    except Exception as exc:
        _log(app, f"Не удалось сохранить кэш импорта: {exc}")


def _cache_track(app: ModuleType, record: dict) -> None:
    with _CACHE_LOCK:
        cache = _load_cache(app)
        cache[str(record.get("id"))] = record
        _save_cache(app, cache)


def rehydrate(app_module: ModuleType | None = None) -> int:
    """
    Восстанавливает записи импортированных треков после перезапуска приложения.

    Обычные записи библиотеки с audio-файлом загружаются app.load_library(),
    а метаданные импорта файлов не имеют — поэтому храним их отдельно.
    Вызови эту функцию один раз после load_library() в main(), чтобы плейлист
    не терялся после рестарта.
    """
    app = _resolve_app(app_module)
    if app is None:
        return 0
    restored = 0
    with _CACHE_LOCK:
        for track_id, record in _load_cache(app).items():
            if record.get("title") == "Без названия" and not record.get("duration") and not record.get("file"):
                continue
            if app.find_track(track_id):
                continue
            if str(track_id).startswith("imp_"):
                # Метаданные импорта живут в отдельной коллекции; возвращать
                # заглушки в общую библиотеку больше нельзя.
                continue
            try:
                app.add_track(dict(record))
                restored += 1
            except Exception as exc:
                _log(app, f"Не удалось восстановить импорт {track_id}: {exc}")
    if restored:
        _log(app, f"Восстановлено импортированных треков: {restored}")
    return restored


def forget(track_id: str, app_module: ModuleType | None = None) -> None:
    """Удалить трек из кэша импорта (например, при удалении из библиотеки)."""
    app = _resolve_app(app_module)
    if app is None:
        return
    with _CACHE_LOCK:
        cache = _load_cache(app)
        if cache.pop(str(track_id), None) is not None:
            _save_cache(app, cache)


def _extract_info(ydl_module: Any, url: str, limit: int) -> dict:
    """Только метаданные: extract_flat + skip_download, без скачивания аудио."""
    opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "extract_flat": True,
        "playlistend": limit,
        "socket_timeout": YT_SOCKET_TIMEOUT,
        "retries": 0,
        "fragment_retries": 0,
        "extractor_retries": 0,
        "ignoreerrors": True,
        "noplaylist": False,
    }
    with ydl_module.YoutubeDL(opts) as ydl:
        return ydl.extract_info(url, download=False) or {}


def _extract_entries(ydl_module: Any, url: str, limit: int) -> tuple[list[dict], str]:
    """
    Ограничиваем время ожидания: yt-dlp может «зависнуть» в сети, а запрос
    пользователя не должен ждать бесконечно. Поток-воркер — daemon, поэтому
    при таймауте сервер остаётся рабочим.
    """
    box: dict[str, Any] = {}

    def worker() -> None:
        try:
            box["info"] = _extract_info(ydl_module, url, limit)
        except BaseException as exc:  # noqa: BLE001 - любая ошибка = понятный ответ
            box["error"] = exc

    thread = threading.Thread(target=worker, daemon=True, name="neex-import-extract")
    thread.start()
    thread.join(EXTRACT_TIMEOUT_SECONDS)
    if thread.is_alive():
        raise _ExtractError("Источник не ответил вовремя. Проверь соединение и попробуй ещё раз")
    if "error" in box:
        raise box["error"]  # type: ignore[misc]
    info = box.get("info") or {}
    if not isinstance(info, dict):
        raise _ExtractError("Источник вернул неожиданный ответ")
    entries = info.get("entries")
    if entries is None:
        entries = [info]          # ссылка на один трек, а не плейлист
    if not isinstance(entries, (list, tuple)):
        raise _ExtractError("Не удалось прочитать список треков")
    clean = [entry for entry in entries[:limit] if isinstance(entry, dict)]
    return clean, str(info.get("title") or "")[:300]


def _normalize_entry(entry: dict, base_url: str, app: ModuleType) -> dict | None:
    raw_url = entry.get("webpage_url") or entry.get("url") or ""
    raw_url = raw_url if isinstance(raw_url, str) else ""
    page_url = ""
    if raw_url:
        page_url = raw_url if raw_url.startswith(("http://", "https://")) else urllib.parse.urljoin(base_url, raw_url)

    native_id = str(entry.get("id") or "").strip()[:120]
    ie_key = str(entry.get("ie_key") or entry.get("extractor_key") or "").lower()
    source = app.source_from_url(page_url) if page_url else "internet"
    if source == "internet":
        if "youtube" in ie_key:
            source = "youtube"
        elif "soundcloud" in ie_key:
            source = "soundcloud"
        elif "rutube" in ie_key:
            source = "rutube"
    if not page_url and native_id:
        page_url = _fallback_url(source, native_id)
    if not page_url:
        return None
    parsed = urllib.parse.urlparse(page_url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return None
    if _is_private_host(parsed.hostname or "", app):
        return None

    if not native_id:
        match = re.search(r"(?:v=|<embed>/)([\w-]{6,})", page_url)
        native_id = (match.group(1) if match else "") or hashlib.sha256(page_url.encode("utf-8")).hexdigest()[:16]
    key = source + ":" + native_id

    title = str(app.clean_title(entry.get("title") or "") or "").strip()[:300] or "Без названия"
    artist = str(
        entry.get("uploader") or entry.get("channel") or entry.get("artist") or entry.get("creator") or ""
    ).strip()[:200]
    duration = _safe_float(entry.get("duration"))
    max_duration = _safe_float(getattr(app, "MAX_DURATION_SECONDS", 0)) or 7200
    if duration and duration > max_duration:
        return None

    thumb = ""
    thumbnails = entry.get("thumbnails")
    if isinstance(thumbnails, list) and thumbnails:
        last = thumbnails[-1]
        if isinstance(last, dict):
            thumb = str(last.get("url") or "")
    if not thumb and isinstance(entry.get("thumbnail"), str):
        thumb = entry["thumbnail"]
    if thumb and urllib.parse.urlparse(thumb).scheme not in ("http", "https"):
        thumb = ""

    return {
        "id": _track_id(source, native_id),
        "key": key,
        "title": title,
        "artist": artist,
        "album": str(entry.get("album") or "")[:200],
        "duration": round(duration, 2),
        "source": source,
        "source_url": page_url,
        "embed": _embed_for(source, native_id, page_url),
        "thumbnail": thumb,
    }


def _enrich_entry(ydl_module: Any, info: dict, app: ModuleType) -> dict:
    """Догружаем назваие/длительность для «плоских» записей SoundCloud."""
    try:
        opts = {
            "quiet": True, "no_warnings": True, "skip_download": True,
            "extract_flat": False, "noplaylist": True, "retries": 0,
            "socket_timeout": YT_SOCKET_TIMEOUT,
        }
        with ydl_module.YoutubeDL(opts) as ydl:
            fresh = ydl.extract_info(info["source_url"], download=False) or {}
        if not isinstance(fresh, dict):
            return info
        title = str(app.clean_title(fresh.get("title") or "") or "").strip()
        if title and title != "Без названия":
            info["title"] = title[:300]
        artist = str(fresh.get("uploader") or fresh.get("artist") or fresh.get("creator") or "").strip()
        if artist:
            info["artist"] = artist[:200]
        duration = _safe_float(fresh.get("duration"))
        if duration:
            info["duration"] = round(duration, 2)
        thumb = fresh.get("thumbnail")
        if isinstance(thumb, str) and thumb.startswith(("http://", "https://")):
            info["thumbnail"] = thumb
    except Exception:
        pass
    return info


def _make_track(info: dict) -> dict:
    """Запись общей библиотеки. Аудио НЕ скачивается: file пустой."""
    return {
        "id": info["id"],
        "title": info["title"],
        "artist": info["artist"],
        "album": info["album"],
        "duration": info["duration"],
        "file": "",
        "ext": "",
        "size": 0,
        "source": info["source"],
        "source_url": info["source_url"],
        "embed": info["embed"],
        "thumbnail": info["thumbnail"],
        "cover": "",
        "addedAt": int(time.time() * 1000),
        "imported": True,
    }


def _public_item(info: dict, action: str, track_id: str | None = None) -> dict:
    return {
        "id": track_id or info["id"],
        "title": info["title"],
        "artist": info["artist"],
        "duration": info["duration"],
        "source": info["source"],
        "source_url": info["source_url"],
        "embed": info["embed"],
        "thumbnail": info["thumbnail"],
        "action": action,          # added | already_saved | duplicate | exists
    }


def import_playlist(
    url: str,
    token: str,
    ip: str = "",
    *,
    limit: int = DEFAULT_LIMIT,
    app_module: ModuleType | None = None,
    auth: Any = None,
    ydl_module: Any = None,
) -> dict:
    """
    Импортирует до 50 треков публичного плейлиста в плейлист пользователя.

    Возвращает dict с полем ok и статусом HTTP в поле status — вызывающий
    endpoint просто отдаёт его клиенту. Никаких исключений наружу не бросает.
    """
    app = _resolve_app(app_module)
    if app is None:
        return _fail("Приложение не инициализировано", 500, "app_unavailable")

    if not token:
        return _fail("Войди в аккаунт, чтобы импортировать плейлист", 401, "auth_required")
    if auth is None:
        try:
            auth = app.auth_service()
        except Exception as exc:
            _log(app, f"Сервис аккаунтов недоступен: {exc}")
            return _fail("Система аккаунтов недоступна", 503, "auth_unavailable")
    try:
        user = auth.current_user(token)
    except Exception:
        user = None
    if not user:
        return _fail("Войди в аккаунт, чтобы импортировать плейлист", 401, "auth_required")

    url = str(url or "").strip()[:2000]
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return _fail("Нужна публичная ссылка http:// или https://", 400, "bad_url")
    if _is_private_host(parsed.hostname or "", app):
        return _fail("Локальные адреса не поддерживаются", 400, "private_host")

    url = _resolve_short_url(url, app)
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return _fail("Не удалось раскрыть ссылку", 400, "bad_url")
    if _is_private_host(parsed.hostname or "", app):
        return _fail("Локальные адреса не поддерживаются", 400, "private_host")

    try:
        limit_value = int(limit)
    except Exception:
        limit_value = DEFAULT_LIMIT
    if limit_value < 1:
        return _fail("Укажи количество треков от 1 до 50", 400, "bad_limit")
    limit_value = min(limit_value, MAX_TRACKS_PER_IMPORT)

    retry_after = _check_import_limit(str(user.get("id") or ""))
    if retry_after:
        return _fail(
            f"Слишком много импортов. Повтори через {retry_after} сек.",
            429, "rate_limited", retry_after=retry_after,
        )

    if not _IMPORT_LOCK.acquire(timeout=IMPORT_LOCK_TIMEOUT):
        return _fail("Другой импорт уже выполняется. Попробуй чуть позже.", 429, "busy")

    try:
        # Метаданные импорта живут отдельно от библиотеки с файлами.
        rehydrate(app)

        ydl = ydl_module if ydl_module is not None else getattr(app, "yt_dlp", None)
        if ydl is None:
            return _fail("yt-dlp не установлен — импорт недоступен", 503, "ytdlp_unavailable")

        try:
            entries, playlist_title = _extract_entries(ydl, url, limit_value)
        except _ExtractError as exc:
            return _fail(str(exc), 504, "timeout")
        except Exception as exc:
            _log(app, f"Ошибка чтения плейлиста {url}: {_short_error(exc)}")
            message = _short_error(exc)
            if "privacy" in message.lower() or "private" in message.lower() or "login" in message.lower():
                return _fail("Плейлист приватный или требует входа", 403, "private_playlist")
            return _fail("Не удалось прочитать плейлист: " + message, 502, "extract_failed")

        if not entries:
            return _fail("В плейлисте нет доступных треков", 404, "empty_playlist")

        try:
            saved_ids = set(auth.playlist_ids(token) or [])
        except Exception as exc:
            _log(app, f"Не удалось получить плейлист пользователя: {exc}")
            saved_ids = set()

        # Записи, которые уже есть в библиотеке (например, скачанные ранее).
        existing_by_url: dict[str, str] = {}
        try:
            for public in app.get_tracks():
                source_url = public.get("source_url")
                if source_url:
                    existing_by_url.setdefault(_norm_url(source_url), str(public.get("id") or ""))
        except Exception as exc:
            _log(app, f"Не удалось прочитать библиотеку: {exc}")

        added: list[dict] = []
        skipped: list[dict] = []
        seen: set[str] = set()
        enriched = 0

        for entry in entries[:limit_value]:
            info = _normalize_entry(entry, url, app)
            if not info:
                skipped.append({"title": str(entry.get("title") or "")[:200], "reason": "unsupported"})
                continue
            if info["key"] in seen:
                skipped.append(_public_item(info, "duplicate"))
                continue
            seen.add(info["key"])
            if (info["title"] == "Без названия" or not info["duration"]) and enriched < 10:
                info = _enrich_entry(ydl, info, app)
                enriched += 1
            if info["title"] == "Без названия" and not info["duration"] and not info["artist"]:
                skipped.append({"title": "", "reason": "no_metadata"})
                continue

            known_id = existing_by_url.get(_norm_url(info["source_url"])) or ""
            track = app.find_track(info["id"]) or (app.find_track(known_id) if known_id else None)
            track_id = str(track.get("id") or info["id"]) if track else info["id"]
            cached_record = None

            # Повторный toggle УДАЛИЛ бы трек — добавляем только новых.
            if track_id in saved_ids:
                if track is None:
                    cached_record = _make_track(info)
                    try:
                        app.add_track(cached_record)
                        _cache_track(app, cached_record)
                    except Exception as exc:
                        _log(app, f"Не удалось восстановить сохранённый трек: {_short_error(exc)}")
                skipped.append(_public_item(info, "already_saved", track_id))
                continue

            if track is None:
                cached_record = _make_track(info)
                try:
                    app.add_track(cached_record)
                except Exception as exc:
                    _log(app, f"Не удалось добавить трек в библиотеку: {exc}")
                    skipped.append(_public_item(info, "library_error"))
                    continue
                track = cached_record
            track_id = str(track.get("id") or info["id"])

            try:
                result = auth.playlist_toggle(token, track_id, ip or "") or {}
                if not result.get("saved"):
                    # Гонка: трек оказался сохранённым между чтением и записью.
                    result = auth.playlist_toggle(token, track_id, ip or "") or {}
                saved_ids.add(track_id)
            except Exception as exc:
                _log(app, f"Не удалось сохранить трек в плейлист: {_short_error(exc)}")
                skipped.append(_public_item(info, "playlist_error"))
                continue

            if cached_record is not None:
                _cache_track(app, cached_record)
            added.append(_public_item(info, "added", track_id))

        if not added and skipped and all(item.get("reason") in ("unsupported", "no_metadata") for item in skipped):
            return _fail("Не удалось прочитать треки по этой ссылке. Открой трек/плейлист в браузере и скопируй полную ссылку (не короткую).", 422, "unsupported_source")

        if not added:
            message = "Новых треков нет: все уже в плейлисте или недоступны"
        else:
            _consume_import_limit(str(user.get("id") or ""))
            message = f"Импортировано треков: {len(added)}"
            if skipped:
                message += f", пропущено: {len(skipped)}"

        return {
            "ok": True,
            "status": 200,
            "url": url,
            "playlist_title": playlist_title,
            "limit": limit_value,
            "added": added,
            "skipped": skipped,
            "addedCount": len(added),
            "skippedCount": len(skipped),
            "message": message,
        }
    finally:
        _IMPORT_LOCK.release()


__all__ = [
    "MAX_TRACKS_PER_IMPORT",
    "import_playlist",
    "rehydrate",
    "forget",
]
