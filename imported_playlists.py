"""Скачанные плейлисты Neex — отдельная коллекция метаданных и аудио.

Импортированный плейлист НЕ добавляется в общую библиотеку TRACKS и не
пишется в UserTrack. Аудио хранится в отдельной папке playlist-audio на
постоянном томе /data и отдаётся через /api/playlist/imported/audio/<id>.
Трек становится обычным только после явного выбора «В общую библиотеку».
"""

from __future__ import annotations

import hashlib
import json
import pathlib
import re
import shutil
import threading
import time
import urllib.parse
from typing import Any
from types import ModuleType

import playlist_import as pi

FILE_NAME = "imported_playlists.json"
_LOCK = threading.RLock()
MAX_PLAYLISTS = 100
MAX_TRACKS = 100
ALLOWED_HOSTS = (
    "youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be",
    "soundcloud.com", "www.soundcloud.com", "on.soundcloud.com",
    "rutube.ru", "www.rutube.ru", "archive.org", "www.archive.org",
)


def _path(app: ModuleType) -> pathlib.Path | None:
    volume = pathlib.Path("/data")
    if getattr(app, "remote_allowed", lambda: False)() and volume.is_dir():
        return volume / FILE_NAME
    data_dir = getattr(app, "DATA_DIR", None)
    return pathlib.Path(data_dir) / FILE_NAME if data_dir else None


def _log(app: ModuleType, message: str) -> None:
    pi._log(app, message)


def _load(app: ModuleType) -> dict:
    path = _path(app)
    if not path or not path.exists():
        return {"version": 1, "playlists": [], "legacyMigrated": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("bad format")
        playlists = [p for p in (data.get("playlists") or []) if isinstance(p, dict)][:MAX_PLAYLISTS]
        data["playlists"] = playlists
        data.setdefault("legacyMigrated", {})
        return data
    except Exception as exc:
        _log(app, f"Не удалось прочитать коллекцию плейлистов: {exc}")
        return {"version": 1, "playlists": [], "legacyMigrated": {}}


def _save(app: ModuleType, data: dict) -> None:
    path = _path(app)
    if not path:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
    except Exception as exc:
        _log(app, f"Не удалось сохранить коллекцию плейлистов: {exc}")


def _host_allowed(url: str) -> bool:
    try:
        host = (urllib.parse.urlparse(url).hostname or "").lower().rstrip(".")
    except Exception:
        return False
    return any(host == allowed or host.endswith("." + allowed) for allowed in ALLOWED_HOSTS)


def source_key(url: str) -> str:
    parsed = urllib.parse.urlparse(str(url or "").strip())
    query = urllib.parse.parse_qs(parsed.query)
    keep = {}
    for key, values in query.items():
        if key.lower() in ("list", "index") and "youtube" in (parsed.hostname or ""):
            keep[key] = values[0]
    canonical = parsed._replace(
        scheme=parsed.scheme.lower(),
        netloc=(parsed.hostname or "").lower(),
        query=urllib.parse.urlencode(sorted(keep.items())),
        path=parsed.path.rstrip("/") or "/",
        fragment="",
    )
    return hashlib.sha256(urllib.parse.urlunparse(canonical).encode("utf-8")).hexdigest()[:24]


def _public(record: dict, with_tracks: bool = True) -> dict:
    result = {
        "id": record["id"],
        "title": record.get("title") or "Плейлист",
        "sourceUrl": record.get("source_url") or "",
        "source": record.get("source") or "",
        "addedAt": record.get("addedAt") or 0,
        "updatedAt": record.get("updatedAt") or 0,
        "importCount": record.get("importCount") or 1,
        "legacy": bool(record.get("legacy")),
        "trackCount": len(record.get("tracks") or []),
        "downloadedCount": sum(
            1 for t in (record.get("tracks") or [])
            if t.get("audioFile") or t.get("downloadedTrackId")
        ),
    }
    if with_tracks:
        result["tracks"] = [
            {
                "id": t.get("id") or "",
                "title": t.get("title") or "Без названия",
                "artist": t.get("artist") or "",
                "duration": t.get("duration") or 0,
                "sourceUrl": t.get("source_url") or "",
                "embed": t.get("embed") or "",
                "thumbnail": t.get("thumbnail") or "",
                "downloadedTrackId": t.get("downloadedTrackId") or "",
                "downloadedAt": t.get("downloadedAt") or 0,
                "audioReady": bool(t.get("audioFile") or t.get("downloadedTrackId")),
                "audioUrl": (
                    "/api/playlist/imported/audio/" + urllib.parse.quote(str(t.get("id") or ""), safe="")
                    if (t.get("audioFile") or t.get("downloadedTrackId")) else ""
                ),
                "audioSize": int(t.get("audioSize") or 0),
            }
            for t in (record.get("tracks") or [])[:MAX_TRACKS]
        ]
    return result


def _find(rec: dict, user_id: str, playlist_id: str) -> dict | None:
    for item in rec.get("playlists") or []:
        if str(item.get("id")) == str(playlist_id) and str(item.get("owner_id") or "") == str(user_id):
            return item
    return None


def list_playlists(app: ModuleType, user_id: str) -> dict:
    with _LOCK:
        data = _load(app)
        items = [
            p for p in (data.get("playlists") or [])
            if str(p.get("owner_id") or "") == str(user_id)
        ]
        items.sort(key=lambda p: p.get("addedAt") or 0, reverse=True)
        return {
            "ok": True,
            "playlists": [_public(p, with_tracks=False) for p in items[:MAX_PLAYLISTS]],
        }


def get_playlist(app: ModuleType, user_id: str, playlist_id: str) -> dict:
    with _LOCK:
        data = _load(app)
        record = _find(data, user_id, playlist_id)
        if not record:
            return {"ok": False, "status": 404, "error": "Плейлист не найден", "code": "playlist_not_found"}
        if _heal_tracks(app, record):
            _save(app, data)
        return {"ok": True, "playlist": _public(record)}


def _audio_dir(app: ModuleType) -> pathlib.Path:
    configured = getattr(app, "PLAYLIST_AUDIO_DIR", None)
    if configured:
        return pathlib.Path(configured)
    data_dir = getattr(app, "DATA_DIR", None)
    return pathlib.Path(data_dir).parent / "playlist-audio" if data_dir else pathlib.Path("playlist-audio")


def _safe_audio_name(name: str) -> bool:
    return bool(re.match(r"^[A-Za-z0-9_-]{1,80}\.[a-z0-9]{2,5}$", str(name or "")))


def _heal_tracks(app: ModuleType, record: dict) -> bool:
    """Привести признак «скачано» в соответствие с реально существующим файлом."""
    changed = False
    base = _audio_dir(app)
    for track in record.get("tracks") or []:
        name = str(track.get("audioFile") or "")
        exists = bool(name and _safe_audio_name(name) and (base / name).is_file())
        if not exists and track.get("audioFile"):
            track["audioFile"] = ""
            track["audioSize"] = 0
            changed = True
        legacy_id = str(track.get("downloadedTrackId") or "")
        if not exists and legacy_id and not legacy_id.startswith("imp_"):
            real = app.find_track(legacy_id)
            file_name = str((real or {}).get("file") or "")
            if not real or not file_name or not (pathlib.Path(getattr(app, "MEDIA_DIR", ".")) / file_name).is_file():
                track["downloadedTrackId"] = ""
                track["downloadedAt"] = 0
                changed = True
    return changed


def find_track(app: ModuleType, user_id: str, playlist_id: str, imported_id: str) -> dict | None:
    with _LOCK:
        record = _find(_load(app), user_id, playlist_id)
        if not record:
            return None
        for track in record.get("tracks") or []:
            if str(track.get("id")) == str(imported_id):
                return track
    return None


def find_track_anywhere(app: ModuleType, imported_id: str) -> dict | None:
    with _LOCK:
        for playlist in _load(app).get("playlists") or []:
            for track in playlist.get("tracks") or []:
                if str(track.get("id")) == str(imported_id):
                    return track
    return None


def resolve_play_track(app: ModuleType, user_id: str, playlist_id: str, imported_id: str) -> dict:
    if not re.match(r"^imp_[A-Za-z0-9_-]{1,60}$", str(imported_id)):
        return pi._fail("Некорректный трек плейлиста", 400, "bad_track")
    track = find_track(app, user_id, playlist_id, imported_id)
    if not track:
        return pi._fail("Трек в плейлисте не найден", 404, "playlist_track_not_found")
    source_url = str(track.get("source_url") or "")
    if not source_url:
        return pi._fail("У трека нет ссылки на источник — импортируй плейлист заново", 422, "no_source")
    return {
        "ok": True,
        "track": {
            "id": track.get("id"),
            "title": track.get("title") or "",
            "artist": track.get("artist") or "",
            "source_url": source_url,
            "thumbnail": track.get("thumbnail") or "",
        },
    }


def link_audio(app: ModuleType, user_id: str, playlist_id: str, imported_id: str, meta: dict) -> dict:
    with _LOCK:
        data = _load(app)
        record = _find(data, user_id, playlist_id)
        if not record:
            return pi._fail("Плейлист не найден", 404, "playlist_not_found")
        for track in record.get("tracks") or []:
            if str(track.get("id")) != str(imported_id):
                continue
            track["audioFile"] = str(meta.get("audioFile") or "")
            track["audioExt"] = str(meta.get("audioExt") or "")
            track["audioSize"] = int(meta.get("audioSize") or 0)
            track["audioAddedAt"] = int(meta.get("audioAddedAt") or 0)
            track["downloadedTrackId"] = ""
            track["downloadedAt"] = int(time.time() * 1000)
            record["updatedAt"] = int(time.time() * 1000)
            _save(app, data)
            return {"ok": True, "playlist": _public(record)}
        return pi._fail("Трек в плейлисте не найден", 404, "playlist_track_not_found")


def audio_path(app: ModuleType, user_id: str, imported_id: str) -> tuple[pathlib.Path, str] | None:
    if not re.match(r"^imp_[A-Za-z0-9_-]{1,60}$", str(imported_id)):
        return None
    with _LOCK:
        found = None
        for playlist in _load(app).get("playlists") or []:
            if str(playlist.get("owner_id") or "") != str(user_id):
                continue
            for track in playlist.get("tracks") or []:
                if str(track.get("id")) == str(imported_id):
                    found = track
                    break
            if found:
                break
        if not found:
            return None
        name = str(found.get("audioFile") or "")
        if name and _safe_audio_name(name):
            base = _audio_dir(app).resolve()
            path = (base / name).resolve()
            if path.is_relative_to(base) and path.is_file():
                return path, (found.get("audioExt") or path.suffix).lower()
        legacy_id = str(found.get("downloadedTrackId") or "")
        if legacy_id and not legacy_id.startswith("imp_"):
            real = app.find_track(legacy_id)
            file_name = str((real or {}).get("file") or "")
            if file_name and "/" not in file_name and "\\" not in file_name and ".." not in file_name:
                path = (pathlib.Path(getattr(app, "MEDIA_DIR", ".")) / file_name).resolve()
                if path.is_file():
                    return path, (real.get("ext") or path.suffix).lower()
    return None


def cleanup(app: ModuleType, auth: Any, token: str, ip: str, user_id: str,
            *, only_if_pending: bool = True) -> dict:
    """Перенести уже утекшие треки обратно в отдельное хранилище."""
    with _LOCK:
        data = _load(app)
        if only_if_pending and data.get("cleanupDone", {}).get(user_id):
            return {"ok": True, "migratedCount": 0, "message": "Очистка уже выполнена"}
        base = _audio_dir(app)
        base.mkdir(parents=True, exist_ok=True)
        media_dir = pathlib.Path(getattr(app, "MEDIA_DIR", "."))
        removed = 0
        unregistered = 0
        moved = 0
        for playlist in data.get("playlists") or []:
            if str(playlist.get("owner_id") or "") != str(user_id):
                continue
            for track in playlist.get("tracks") or []:
                imp_id = str(track.get("id") or "")
                if not imp_id.startswith("imp_"):
                    continue
                real_id = str(track.get("downloadedTrackId") or "")
                real = None
                if real_id and not real_id.startswith("imp_"):
                    real = app.find_track(real_id)
                    if not real or str(real.get("owner_id") or "") != str(user_id):
                        real = None
                    elif pi._norm_url(real.get("source_url") or "") != pi._norm_url(track.get("source_url") or ""):
                        real = None
                elif real_id == imp_id:
                    real = app.find_track(imp_id)
                if real:
                    source_name = str(real.get("file") or "")
                    ext = str(track.get("audioExt") or real.get("ext") or pathlib.Path(source_name).suffix or ".mp4")
                    target = base / f"{imp_id}{ext}"
                    source = media_dir / source_name
                    if source_name and source.is_file() and _safe_audio_name(target.name):
                        try:
                            if not target.is_file():
                                shutil.move(str(source), str(target))
                            else:
                                source.unlink(missing_ok=True)
                            moved += 1
                        except Exception as exc:
                            _log(app, f"Не удалось перенести аудио {imp_id}: {pi._short_error(exc)}")
                        else:
                            track["audioFile"] = target.name
                            track["audioExt"] = ext
                            track["audioSize"] = target.stat().st_size if target.is_file() else 0
                            track["audioAddedAt"] = int(time.time() * 1000)
                    app.unregister_track(real_id, keep_file=True)
                    unregistered += 1
                    try:
                        auth.playlist_remove(token, real_id, ip)
                        removed += 1
                    except Exception as exc:
                        _log(app, f"Не удалось убрать трек из плейлиста: {pi._short_error(exc)}")
                    pi.forget(real_id, app)
                    track["downloadedTrackId"] = ""
                    track["downloadedAt"] = int(time.time() * 1000)
                elif app.find_track(imp_id):
                    app.unregister_track(imp_id, keep_file=True)
                    unregistered += 1
                try:
                    auth.playlist_remove(token, imp_id, ip)
                    removed += 1
                except Exception as exc:
                    _log(app, f"Не удалось убрать трек из плейлиста: {pi._short_error(exc)}")
                pi.forget(imp_id, app)
            playlist["updatedAt"] = int(time.time() * 1000)
        data.setdefault("cleanupDone", {})[user_id] = True
        _save(app, data)
    return {
        "ok": True,
        "migratedCount": moved + unregistered,
        "userTracksRemoved": removed,
        "tracksUnregistered": unregistered,
        "filesMoved": moved,
        "message": f"Перенесено в коллекцию: {moved + unregistered}",
    }


def _authenticate(app: ModuleType, auth: Any, token: str) -> dict:
    user = auth.current_user(token) if auth else None
    if not user:
        raise PermissionError("Войди в аккаунт, чтобы работать с плейлистами")
    return user


def import_playlist(url: str, token: str, ip: str = "", *, limit: int = 50,
                    app_module: ModuleType | None = None, auth: Any = None) -> dict:
    app = app_module or pi._resolve_app()
    if app is None:
        return pi._fail("Приложение не инициализировано", 500, "app_unavailable")
    if auth is None:
        auth = app.auth_service()
    try:
        user = _authenticate(app, auth, token)
    except PermissionError as exc:
        return pi._fail(str(exc), 401, "auth_required")
    user_id = str(user.get("id") or "")

    url = str(url or "").strip()[:2000]
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return pi._fail("Нужна публичная ссылка http:// или https://", 400, "bad_url")
    if pi._is_private_host(parsed.hostname or "", app):
        return pi._fail("Локальные адреса не поддерживаются", 400, "private_host")
    url = pi._resolve_short_url(url, app)
    if not _host_allowed(url):
        return pi._fail("Поддерживаются публичные ссылки YouTube, SoundCloud, RuTube и Archive.org", 400, "unsupported_source")
    try:
        limit_value = int(limit)
    except Exception:
        limit_value = 50
    if limit_value < 1:
        return pi._fail("Укажи количество треков от 1 до 50", 400, "bad_limit")
    limit_value = min(limit_value, 50)

    retry_after = pi._check_import_limit(user_id)
    if retry_after:
        return pi._fail(
            f"Слишком много импортов. Повтори через {retry_after} сек.",
            429, "rate_limited", retry_after=retry_after,
        )
    if not pi._IMPORT_LOCK.acquire(timeout=1.0):
        return pi._fail("Другой импорт уже выполняется", 429, "busy")

    try:
        ydl = getattr(app, "yt_dlp", None)
        if ydl is None:
            return pi._fail("yt-dlp недоступен", 503, "ytdlp_unavailable")
        try:
            entries, title = pi._extract_entries(ydl, url, limit_value)
        except pi._ExtractError as exc:
            return pi._fail(str(exc), 504, "timeout")
        except Exception as exc:
            return pi._fail("Не удалось прочитать плейлист: " + pi._short_error(exc), 502, "extract_failed")
        if not entries:
            return pi._fail("В плейлисте нет доступных треков", 404, "empty_playlist")

        prepared: list[dict] = []
        seen: set[str] = set()
        enriched = 0
        for entry in entries[:limit_value]:
            info = pi._normalize_entry(entry, url, app)
            if not info or info["key"] in seen:
                continue
            seen.add(info["key"])
            if (info["title"] == "Без названия" or not info["duration"]) and enriched < 10:
                info = pi._enrich_entry(ydl, info, app)
                enriched += 1
            if info["title"] == "Без названия" and not info["duration"] and not info["artist"]:
                continue
            prepared.append(info)
        if not prepared:
            return pi._fail("Не удалось распознать треки по этой ссылке", 422, "unsupported_source")

        key = source_key(url)
        added = 0
        with _LOCK:
            data = _load(app)
            record = next(
                (p for p in data["playlists"] if str(p.get("owner_id") or "") == user_id and p.get("source_key") == key),
                None,
            )
            now = int(time.time() * 1000)
            if record is None:
                owned_count = sum(
                    1 for p in data["playlists"]
                    if str(p.get("owner_id") or "") == user_id
                )
                if owned_count >= MAX_PLAYLISTS:
                    return pi._fail("Слишком много сохранённых плейлистов", 400, "playlist_quota")
                record = {
                    "id": "pl_" + hashlib.sha256((user_id + key + str(now)).encode()).hexdigest()[:16],
                    "owner_id": user_id,
                    "title": str(title or "Плейлист")[:300],
                    "source_url": url,
                    "source_key": key,
                    "source": prepared[0].get("source") or "",
                    "addedAt": now,
                    "updatedAt": now,
                    "importCount": 1,
                    "legacy": False,
                    "tracks": [],
                }
                data["playlists"].append(record)
            else:
                record["updatedAt"] = now
                record["importCount"] = int(record.get("importCount") or 1) + 1
                if title:
                    record["title"] = str(title)[:300]

            existing_keys = {t.get("key") for t in (record.get("tracks") or [])}
            for info in prepared:
                if info["key"] in existing_keys:
                    continue
                if len(record.get("tracks") or []) >= MAX_TRACKS:
                    break
                record.setdefault("tracks", []).append({
                    "id": info["id"],
                    "key": info["key"],
                    "title": info["title"],
                    "artist": info["artist"],
                    "duration": info["duration"],
                    "source": info["source"],
                    "source_url": info["source_url"],
                    "embed": info["embed"],
                    "thumbnail": info["thumbnail"],
                    "downloadedTrackId": "",
                    "downloadedAt": 0,
                })
                existing_keys.add(info["key"])
                added += 1
            _save(app, data)
            result = _public(record)

        if added:
            pi._consume_import_limit(user_id)
        return {
            "ok": True,
            "status": 200,
            "playlist": result,
            "addedCount": added,
            "skippedCount": len(prepared) - added,
            "message": f"Плейлист «{result['title']}» сохранён. Добавлено треков: {added}" if added
                       else f"Плейлист «{result['title']}» уже сохранён",
        }
    finally:
        pi._IMPORT_LOCK.release()


def delete_playlist(app: ModuleType, user_id: str, playlist_id: str) -> dict:
    with _LOCK:
        data = _load(app)
        record = _find(data, user_id, playlist_id)
        if not record:
            return pi._fail("Плейлист не найден", 404, "playlist_not_found")
        base = _audio_dir(app).resolve()
        removed_files = 0
        for track in record.get("tracks") or []:
            name = str(track.get("audioFile") or "")
            if not _safe_audio_name(name):
                continue
            path = (base / name).resolve()
            if not path.is_relative_to(base):
                continue
            try:
                if path.is_file():
                    path.unlink()
                    removed_files += 1
            except Exception as exc:
                _log(app, f"Не удалось удалить аудио плейлиста: {pi._short_error(exc)}")
        data["playlists"] = [p for p in data["playlists"] if p is not record]
        _save(app, data)
    return {"ok": True, "deleted": True, "removedFiles": removed_files}


def reimport_playlist(app: ModuleType, auth: Any, token: str, ip: str,
                      playlist_id: str, url: str = "", limit: int = 50) -> dict:
    user = _authenticate(app, auth, token)
    user_id = str(user.get("id") or "")
    with _LOCK:
        record = _find(_load(app), user_id, playlist_id)
    if not record:
        return pi._fail("Плейлист не найден", 404, "playlist_not_found")
    return import_playlist(url or record.get("source_url") or "", token, ip,
                           limit=limit, app_module=app, auth=auth)


def link_downloaded_track(app: ModuleType, user_id: str, playlist_id: str,
                          imported_id: str, real_id: str) -> dict:
    real_track = app.find_track(real_id)
    if not real_track:
        return pi._fail("Скачанный трек не найден", 404, "track_not_found")
    if str(real_track.get("owner_id") or "") != str(user_id):
        return pi._fail("Этот трек принадлежит другому пользователю", 403, "not_owner")
    with _LOCK:
        data = _load(app)
        record = _find(data, user_id, playlist_id)
        if not record:
            return pi._fail("Плейлист не найден", 404, "playlist_not_found")
        for track in record.get("tracks") or []:
            if str(track.get("id")) == str(imported_id):
                track["downloadedTrackId"] = real_id
                track["downloadedAt"] = int(time.time() * 1000)
                break
        else:
            return pi._fail("Трек в плейлисте не найден", 404, "playlist_track_not_found")
        record["updatedAt"] = int(time.time() * 1000)
        _save(app, data)
        result = _public(record)
    return {"ok": True, "playlist": result}


def collect_legacy_candidates(app: ModuleType, auth: Any, token: str, user_id: str) -> list[dict]:
    saved = set(auth.playlist_ids(token) or [])
    old_cache = set(pi._load_cache(app))
    with _LOCK:
        already = {
            t.get("id")
            for p in _load(app)["playlists"]
            if str(p.get("owner_id") or "") == str(user_id)
            for t in (p.get("tracks") or [])
        }
    result = []
    for track_id in sorted(saved - already):
        track = app.find_track(track_id)
        looks_imported = (
            str(track_id).startswith("imp_")
            or track_id in old_cache
            or bool(track and track.get("imported"))
        )
        lost = track is None
        if not looks_imported and not lost:
            continue
        result.append({
            "id": track_id,
            "title": (track or {}).get("title") or "Импортированный трек",
            "artist": (track or {}).get("artist") or "",
            "sourceUrl": (track or {}).get("source_url") or "",
            "lost": lost,
        })
    return result[:MAX_TRACKS]


def migrate_legacy(app: ModuleType, auth: Any, token: str, ip: str, user_id: str) -> dict:
    candidates = collect_legacy_candidates(app, auth, token, user_id)
    if not candidates:
        return {"ok": True, "migratedCount": 0, "message": "Старых импортов нет"}

    with _LOCK:
        data = _load(app)
        already_ids = {
            t.get("id")
            for p in data["playlists"]
            if str(p.get("owner_id") or "") == user_id and p.get("legacy")
            for t in (p.get("tracks") or [])
        }
        candidates = [c for c in candidates if c["id"] not in already_ids]
        if not candidates:
            return {"ok": True, "migratedCount": 0, "message": "Старые импорты уже перенесены"}
        now = int(time.time() * 1000)
        record = {
            "id": "pl_legacy_" + hashlib.sha256(user_id.encode()).hexdigest()[:12],
            "owner_id": user_id,
            "title": "Скачанные плейлисты (старые)",
            "source_url": "",
            "source_key": "legacy:" + hashlib.sha256(
                "|".join(c["id"] for c in candidates).encode()
            ).hexdigest()[:16],
            "source": "legacy",
            "addedAt": now,
            "updatedAt": now,
            "importCount": 1,
            "legacy": True,
            "tracks": [{
                "id": c["id"],
                "key": "legacy:" + c["id"],
                "title": c["title"],
                "artist": c["artist"],
                "duration": 0,
                "source": "legacy",
                "source_url": c["sourceUrl"],
                "embed": "",
                "thumbnail": "",
                "downloadedTrackId": c["id"] if not c["lost"] and (app.find_track(c["id"]) or {}).get("file") else "",
                "downloadedAt": 0,
            } for c in candidates],
        }
        data["playlists"].append(record)
        data.setdefault("legacyMigrated", {})[user_id] = True
        _save(app, data)
        result = _public(record)

    for candidate in candidates:
        try:
            auth.playlist_remove(token, candidate["id"], ip)
        except Exception as exc:
            _log(app, f"Не удалось убрать старый импорт из плейлиста: {pi._short_error(exc)}")
        track = app.find_track(candidate["id"])
        if track and not track.get("file"):
            try:
                app.remove_track(candidate["id"], is_admin=True)
                pi.forget(candidate["id"], app)
            except Exception as exc:
                _log(app, f"Не удалось удалить заглушку: {pi._short_error(exc)}")

    return {"ok": True, "migratedCount": len(candidates), "playlist": result,
            "message": f"Перенесено треков: {len(candidates)}"}


__all__ = [
    "list_playlists", "get_playlist", "import_playlist", "reimport_playlist",
    "delete_playlist", "link_downloaded_track", "collect_legacy_candidates",
    "migrate_legacy", "source_key", "find_track", "find_track_anywhere",
    "resolve_play_track", "link_audio", "audio_path", "cleanup",
]
