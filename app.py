#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Neex — личный локальный музыкальный плеер.

Запуск:  python app.py            (откроет окно приложения)
         python app.py --no-browser --port 7817

Приложение работает только на этом компьютере (127.0.0.1) и не отправляет
наружу ничего, кроме запросов на поиск и скачивание выбранных треков.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import hmac
import ipaddress
import json
import mimetypes
import os
import sqlite3
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import uuid

try:
    import yaml
except Exception:
    yaml = None

from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
VENDOR_DIR = BASE_DIR / "vendor"
if VENDOR_DIR.is_dir():
    sys.path.insert(0, str(VENDOR_DIR))

try:
    import yt_dlp
except Exception:  # pragma: no cover - зависит от окружения
    yt_dlp = None

try:
    from neex_auth import (
        AuthError,
        AuthService,
        CSRF_COOKIE,
        SESSION_COOKIE,
        VISITOR_COOKIE,
        clear_cookie,
        cookie_value,
    )
    AUTH_IMPORT_ERROR = ""
except Exception as exc:  # pragma: no cover - зависит от окружения
    class AuthError(Exception):  # type: ignore[no-redef]
        def __init__(self, message: str = "Ошибка аккаунта", status: int = 400, code: str = "auth_error"):
            super().__init__(message)
            self.message = message
            self.status = status
            self.code = code

    AuthService = None  # type: ignore[assignment]
    CSRF_COOKIE = "neex_csrf"
    SESSION_COOKIE = "neex_session"
    VISITOR_COOKIE = "neex_vid"
    cookie_value = lambda _header, _name: ""  # type: ignore[assignment]
    clear_cookie = lambda _name, secure=False: ""  # type: ignore[assignment]
    AUTH_IMPORT_ERROR = str(exc)

try:
    from mutagen import File as MutagenFile
except Exception:  # pragma: no cover
    MutagenFile = None

try:
    import imageio_ffmpeg

    FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
except Exception:  # pragma: no cover
    FFMPEG = None

APP_NAME = "Neex"
APP_VERSION = "1.4"
DEFAULT_PORT = 7817
MAX_PORT_TRIES = 12

MEDIA_DIR = BASE_DIR / "music"
COVERS_DIR = BASE_DIR / "covers"
PLAYLIST_AUDIO_DIR = BASE_DIR / "playlist-audio"
DATA_DIR = BASE_DIR / "data"
TMP_DIR = DATA_DIR / "tmp"
THUMB_DIR = DATA_DIR / "thumbs"
LYRICS_DIR = DATA_DIR / "lyrics"
BROWSER_DIR = DATA_DIR / "browser-profile"
LIBRARY_FILE = DATA_DIR / "library.json"
LOG_FILE = DATA_DIR / "neex.log"

for folder in (MEDIA_DIR, COVERS_DIR, PLAYLIST_AUDIO_DIR, DATA_DIR, TMP_DIR, THUMB_DIR, LYRICS_DIR):
    folder.mkdir(parents=True, exist_ok=True)

MAX_UPLOAD_BYTES = 500 * 1024 * 1024
MAX_DOWNLOAD_BYTES = 420 * 1024 * 1024
MAX_DURATION_SECONDS = 2 * 60 * 60
MAX_SEARCH_RESULTS = 20

AUDIO_EXTS = {
    ".mp3", ".m4a", ".aac", ".ogg", ".oga", ".opus", ".wav", ".flac",
    ".webm", ".weba", ".mp4", ".m4b",
}
DIRECT_AUDIO_EXTS = {".mp3", ".m4a", ".aac", ".ogg", ".oga", ".opus", ".wav", ".flac"}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}

MIME_OVERRIDES = {
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".m4b": "audio/mp4",
    ".aac": "audio/aac",
    ".ogg": "audio/ogg",
    ".oga": "audio/ogg",
    ".opus": "audio/ogg",
    ".wav": "audio/wav",
    ".flac": "audio/flac",
    ".webm": "audio/webm",
    ".weba": "audio/webm",
    ".mp4": "video/mp4",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".ico": "image/x-icon",
    ".svg": "image/svg+xml",
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
}

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

_LOGGER_LOCK = threading.Lock()
_LIBRARY_LOCK = threading.RLock()
_JOBS_LOCK = threading.Lock()
_JOBS: dict[str, dict] = {}
TRACKS: list[dict] = []
LAST_SEEN = 0.0
CLIENT_SEEN = False
SERVER_STARTED_AT = time.time()
DOWNLOAD_SLOTS = threading.Semaphore(2)
SHUTTING_DOWN = threading.Event()
SERVER = None  # type: ignore[assignment]
AUTH = None  # type: ignore[assignment]
_AUTH_LOCK = threading.Lock()

_YT_BLOCKED_UNTIL = 0.0
_SC_BLOCKED_UNTIL = 0.0
_SEARCH_CACHE: dict[str, tuple[float, dict]] = {}


# --------------------------------------------------------------------------
# Логи и мелкие помощники
# --------------------------------------------------------------------------

def log(message: str) -> None:
    line = time.strftime("[%d.%m.%Y %H:%M:%S] ") + str(message)
    try:
        with _LOGGER_LOCK:
            with LOG_FILE.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
    except Exception:
        pass
    try:
        if sys.stderr is not None:
            print(line, file=sys.stderr, flush=True)
    except Exception:
        pass


def uid() -> str:
    return uuid.uuid4().hex


def now() -> float:
    return time.time()


def auth_service():
    """Аккаунты создаются при первом обращении, чтобы сайт мог работать и без них."""
    global AUTH
    if AuthService is None:
        raise RuntimeError("Модуль аккаунтов недоступен: " + AUTH_IMPORT_ERROR)
    if AUTH is None:
        with _AUTH_LOCK:
            if AUTH is None:
                AUTH = AuthService(BASE_DIR, log=log)
    return AUTH


def remote_allowed() -> bool:
    raw = (os.environ.get("NEEX_ALLOW_REMOTE") or "").strip().lower()
    return raw in {"1", "true", "yes", "on"}


_RATE_BUCKETS: dict[str, list[float]] = {}
_RATE_LOCK = threading.Lock()


def rate_limit_local(key: str, limit: int, window: int) -> bool:
    """Простой in-memory лимит по реальному адресу (не по X-Forwarded-For)."""
    now = time.time()
    with _RATE_LOCK:
        bucket = _RATE_BUCKETS.setdefault(key, [])
        bucket[:] = [stamp for stamp in bucket if now - stamp < window]
        if len(bucket) >= limit:
            return False
        bucket.append(now)
        return True


def safe_int(value, default=0) -> int:
    try:
        return int(float(value))
    except Exception:
        return default


def human_size(num: int) -> str:
    try:
        num = float(num)
    except Exception:
        return "0 Б"
    for unit in ("Б", "КБ", "МБ", "ГБ"):
        if num < 1024 or unit == "ГБ":
            return f"{num:.0f} {unit}" if unit in ("Б", "КБ") else f"{num:.1f} {unit}"
        num /= 1024
    return f"{num:.1f} ГБ"


def sanitize_ext(ext: str) -> str:
    ext = (ext or "").lower()
    if ext and not ext.startswith("."):
        ext = "." + ext
    return ext if ext in AUDIO_EXTS else ""


def filename_ext(name: str) -> str:
    return sanitize_ext(Path(str(name or "")).suffix)


def parse_artist_title(name: str) -> tuple[str, str]:
    base = re.sub(r"\.[^.]+$", "", str(name or "")).strip()
    base = base.replace("_", " ").strip()
    match = re.match(r"^\s*(.{1,80}?)\s+[-вЂ“вЂ”]\s+(.+?)\s*$", base)
    if match:
        return match.group(1).strip(), match.group(2).strip()
    return "", base or "Без названия"


def clean_title(title: str) -> str:
    value = re.sub(r"\s+", " ", str(title or "")).strip()
    patterns = [
        r"\s*[\(\[](?:official\s*(?:music\s*)?(?:video|audio)|lyric[s]?|lyrics\s*video|visuali[sz]er|audio|video|m/v|mv)[\)\]]",
        r"\s*[\(\[]\s*(?:prod\.?\s*by[^\)\]]*)[\)\]]",
    ]
    for pattern in patterns:
        value = re.sub(pattern, "", value, flags=re.IGNORECASE)
    return value.strip() or str(title or "Без названия")


def is_audio_name(name: str) -> bool:
    return filename_ext(name) in AUDIO_EXTS


def domain_of(url: str) -> str:
    try:
        return (urllib.parse.urlparse(url).hostname or "").lower()
    except Exception:
        return ""


def source_from_url(url: str) -> str:
    host = domain_of(url)
    if "youtu" in host:
        return "youtube"
    if "soundcloud" in host:
        return "soundcloud"
    if "rutube" in host:
        return "rutube"
    if "archive.org" in host:
        return "archive"
    if "vk." in host or host.endswith("vk.com"):
        return "vk"
    return "internet"


def source_label(source: str) -> str:
    return {
        "youtube": "YouTube",
        "soundcloud": "SoundCloud",
        "rutube": "RuTube",
        "archive": "Архив",
        "vk": "VK",
        "files": "Файл",
        "url": "Интернет",
        "internet": "Интернет",
    }.get(source, "Интернет")


def http_json(url: str, timeout: float = 20.0, headers: dict | None = None):
    req_headers = {
        "User-Agent": UA,
        "Accept": "application/json, text/plain, */*",
    }
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers)
    with urllib.request.urlopen(req, timeout=timeout) as response:
        data = response.read()
        charset = response.headers.get_content_charset() or "utf-8"
        return json.loads(data.decode(charset, errors="replace"))


def fetch_bytes(url: str, timeout: float = 20.0, limit: int = 6 * 1024 * 1024, referer: str = "") -> tuple[bytes, str]:
    headers = {"User-Agent": UA, "Accept": "image/avif,image/webp,image/*,*/*;q=0.8"}
    if referer:
        headers["Referer"] = referer
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as response:
        content_type = (response.headers.get_content_type() or "").lower()
        data = response.read(limit + 1)
        if len(data) > limit:
            raise ValueError("Файл слишком большой")
        return data, content_type


def escape_lucene(query: str) -> str:
    return re.sub(r'[\\\"\(\)\[\]\{\}\^\~\:\?\/\!]', " ", str(query or "")).strip()


# --------------------------------------------------------------------------
# Библиотека
# --------------------------------------------------------------------------

def public_track(track: dict) -> dict:
    return {
        "id": track.get("id"),
        "title": track.get("title") or "Без названия",
        "artist": track.get("artist") or "",
        "album": track.get("album") or "",
        "duration": float(track.get("duration") or 0),
        "size": safe_int(track.get("size")),
        "source": track.get("source") or "files",
        "source_label": source_label(track.get("source") or "files"),
        "source_url": track.get("source_url") or "",
        "addedAt": track.get("addedAt") or 0,
        "hasCover": bool(track.get("cover")),
        "coverUrl": proxy_thumb_url(str(track.get("thumbnail") or "")),
        "ext": track.get("ext") or "",
    }


def prepare_persistent_dirs() -> None:
    """На удалённом сервере храним библиотеку и файлы на постоянном томе /data."""
    root = Path("/data")
    if not remote_allowed() or not root.exists():
        return
    for folder in ("music", "covers", "playlist-audio", "thumbs", "tmp", "lyrics"):
        try:
            (root / folder).mkdir(parents=True, exist_ok=True)
        except Exception as exc:
            log(f"Не удалось создать /data/{folder}: {exc}")
    for local, target in (
        (MEDIA_DIR, root / "music"),
        (COVERS_DIR, root / "covers"),
        (PLAYLIST_AUDIO_DIR, root / "playlist-audio"),
        (TMP_DIR, root / "tmp"),
        (THUMB_DIR, root / "thumbs"),
        (LYRICS_DIR, root / "lyrics"),
    ):
        try:
            if local.is_symlink():
                continue
            if local.exists():
                # Папка из образа образа: переносим содержимое на постоянный том.
                for child in list(local.iterdir()):
                    destination = target / child.name
                    if destination.exists():
                        continue
                    shutil.move(str(child), str(destination))
                shutil.rmtree(local)
            local.parent.mkdir(parents=True, exist_ok=True)
            local.symlink_to(target, target_is_directory=True)
        except Exception as exc:
            log(f"Не удалось привязать {local.name} к тому: {exc}")
    try:
        library_on_volume = root / "library.json"
        if not library_on_volume.exists():
            library_on_volume.write_text('{"version":1,"tracks":[]}', encoding="utf-8")
        if not LIBRARY_FILE.exists():
            LIBRARY_FILE.parent.mkdir(parents=True, exist_ok=True)
            LIBRARY_FILE.symlink_to(library_on_volume)
    except Exception as exc:
        log(f"Не удалось привязать library.json к тому: {exc}")


def load_library() -> None:
    global TRACKS
    with _LIBRARY_LOCK:
        data = {"tracks": []}
        if LIBRARY_FILE.exists():
            try:
                with LIBRARY_FILE.open("r", encoding="utf-8") as fh:
                    data = json.load(fh)
            except Exception as exc:
                log(f"Не удалось прочитать library.json: {exc}")
                backup = LIBRARY_FILE.with_suffix(".broken.json")
                try:
                    shutil.copy2(LIBRARY_FILE, backup)
                except Exception:
                    pass
        raw = data.get("tracks") if isinstance(data, dict) else None
        tracks = []
        if isinstance(raw, list):
            for track in raw:
                if not isinstance(track, dict):
                    continue
                path = MEDIA_DIR / str(track.get("file") or "")
                if not track.get("file") or not path.is_file():
                    continue
                track["size"] = safe_int(track.get("size")) or path.stat().st_size
                track.setdefault("addedAt", int(path.stat().st_mtime * 1000))
                tracks.append(track)
        tracks.sort(key=lambda item: item.get("addedAt") or 0)
        TRACKS = tracks
        if len(tracks) != len(raw or []):
            log("В библиотеке найдены записи без файлов — они пропущены.")


def save_library() -> None:
    with _LIBRARY_LOCK:
        payload = {"version": 1, "tracks": TRACKS}
        # Не подменяем сам симлинк: пишем сразу на постоянный том.
        target = LIBRARY_FILE.resolve() if LIBRARY_FILE.is_symlink() else LIBRARY_FILE
        tmp = target.with_suffix(".tmp")
        with tmp.open("w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=1)
        tmp.replace(target)


def get_tracks() -> list[dict]:
    with _LIBRARY_LOCK:
        return [public_track(track) for track in TRACKS]


def find_track(track_id: str) -> dict | None:
    with _LIBRARY_LOCK:
        for track in TRACKS:
            if track.get("id") == track_id:
                return track
    return None


def add_track(track: dict) -> dict:
    with _LIBRARY_LOCK:
        TRACKS.append(track)
        TRACKS.sort(key=lambda item: item.get("addedAt") or 0)
        save_library()
    log(f"Добавлен трек: {track.get('artist') or '—'} — {track.get('title')} ({track.get('file')})")
    return public_track(track)


def remove_track(track_id: str, user_id: str = "", is_admin: bool = False) -> bool:
    with _LIBRARY_LOCK:
        for index, track in enumerate(TRACKS):
            if track.get("id") != track_id:
                continue
            owner = track.get("owner_id") or ""
            if remote_allowed() and owner and not is_admin and owner != user_id:
                raise ValueError("Удалять можно только свои треки")
            if remote_allowed() and not owner and not is_admin:
                raise ValueError("Этот трек удалить нельзя")
            TRACKS.pop(index)
            save_library()
            for file_name in (track.get("file"), track.get("cover")):
                if not file_name:
                    continue
                path = (MEDIA_DIR if file_name == track.get("file") else COVERS_DIR) / file_name
                try:
                    if path.is_file():
                        path.unlink()
                except Exception as exc:
                    log(f"Не удалось удалить файл {path}: {exc}")
            return True
    return False


def unregister_track(track_id: str, keep_file: bool = True) -> bool:
    """Убрать трек из общей библиотеки, не удаляя физические файлы.

    Используется при переносе трека в отдельное хранилище скачанных плейлистов.
    """
    with _LIBRARY_LOCK:
        for index, track in enumerate(TRACKS):
            if track.get("id") != track_id:
                continue
            TRACKS.pop(index)
            save_library()
            log(f"Трек снят с общей библиотеки: {track_id} (файлы сохранены: {keep_file})")
            return True
    return False


def find_cover(track: dict) -> Path | None:
    cover = track.get("cover")
    if not cover:
        return None
    path = COVERS_DIR / cover
    return path if path.is_file() else None


# --------------------------------------------------------------------------
# Метаданные (mutagen) и обложки
# --------------------------------------------------------------------------

def _tag_values(tags, keys) -> list[str]:
    if not tags:
        return []
    values: list[str] = []
    for key in keys:
        try:
            raw = tags.get(key)
        except Exception:
            raw = None
        if raw is None:
            continue
        if isinstance(raw, (list, tuple)):
            for item in raw:
                if item is not None:
                    values.append(str(item))
        else:
            values.append(str(raw))
    return values


def read_audio_meta(path: Path) -> dict:
    meta = {"title": "", "artist": "", "album": "", "duration": 0.0, "cover_bytes": b"", "cover_mime": ""}
    if MutagenFile is None:
        return meta
    try:
        audio = MutagenFile(str(path))
    except Exception as exc:
        log(f"mutagen не смог открыть {path.name}: {exc}")
        return meta
    if audio is None:
        return meta
    try:
        if getattr(audio, "info", None) is not None:
            meta["duration"] = float(getattr(audio.info, "length", 0) or 0)
    except Exception:
        pass

    tags = getattr(audio, "tags", None)
    title_values = _tag_values(tags, ["TIT2", "\xa9nam", "title", "TITLE", "\u00a9nam"])
    artist_values = _tag_values(tags, ["TPE1", "\xa9ART", "artist", "ARTIST", "\u00a9ART"])
    album_values = _tag_values(tags, ["TALB", "\xa9alb", "album", "ALBUM", "\u00a9alb"])
    if title_values:
        meta["title"] = title_values[0]
    if artist_values:
        meta["artist"] = artist_values[0]
    if album_values:
        meta["album"] = album_values[0]

    cover = b""
    cover_mime = ""
    try:
        if hasattr(tags, "getall"):
            apic_list = tags.getall("APIC")
            if apic_list:
                cover = bytes(apic_list[0].data or b"")
                cover_mime = str(getattr(apic_list[0], "mime", "") or "")
        if not cover and tags is not None:
            covr = tags.get("covr")
            if covr:
                first = covr[0] if isinstance(covr, (list, tuple)) else covr
                cover = bytes(first)
                fmt = getattr(first, "imageformat", None)
                cover_mime = "image/png" if fmt == 14 else "image/jpeg"
        if not cover and tags is not None:
            pictures = tags.get("metadata_block_picture")
            if pictures:
                # Ogg/FLAC обложки обрабатываются ниже через .pictures
                pass
        pictures = getattr(audio, "pictures", None)
        if not cover and pictures:
            cover = bytes(pictures[0].data or b"")
            cover_mime = str(getattr(pictures[0], "mime", "") or "")
    except Exception:
        cover = b""
        cover_mime = ""
    if not cover:
        try:
            # MP4 иногда отдаёт covr через теги без .get
            raw_tags = getattr(audio, "tags", None)
            if raw_tags and "covr" in raw_tags:
                first = raw_tags["covr"][0]
                cover = bytes(first)
                cover_mime = "image/jpeg"
        except Exception:
            pass
    meta["cover_bytes"] = cover
    meta["cover_mime"] = cover_mime
    return meta


def save_cover(track_id: str, data: bytes, mime: str = "", ext_hint: str = "") -> str:
    if not data or len(data) < 64:
        return ""
    ext = ""
    mime = (mime or "").lower()
    if "png" in mime:
        ext = ".png"
    elif "webp" in mime:
        ext = ".webp"
    elif "gif" in mime:
        ext = ".gif"
    elif "bmp" in mime:
        ext = ".bmp"
    elif "jpeg" in mime or "jpg" in mime:
        ext = ".jpg"
    # Надёжнее определять формат по сигнатуре, чем по тегам.
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        ext = ".png"
    elif data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        ext = ".webp"
    elif data[:6] in (b"GIF87a", b"GIF89a"):
        ext = ".gif"
    elif data[:2] == b"\xff\xd8":
        ext = ".jpg"
    if not ext:
        ext = ext_hint if ext_hint in IMAGE_EXTS else ".jpg"
    if ext not in IMAGE_EXTS:
        ext = ".jpg"
    name = f"{track_id}{ext}"
    try:
        (COVERS_DIR / name).write_bytes(data)
        return name
    except Exception as exc:
        log(f"Не удалось сохранить обложку: {exc}")
        return ""


def download_cover(track_id: str, url: str) -> str:
    if not url or not is_safe_fetch_url(url):
        return ""
    try:
        data, mime = fetch_bytes(url, timeout=16, limit=4 * 1024 * 1024)
        ext = ""
        if "png" in mime:
            ext = ".png"
        elif "webp" in mime:
            ext = ".webp"
        elif "jpeg" in mime or "jpg" in mime:
            ext = ".jpg"
        if not ext:
            suffix = Path(urllib.parse.urlparse(url).path).suffix.lower()
            ext = suffix if suffix in IMAGE_EXTS else ".jpg"
        return save_cover(track_id, data, mime, ext)
    except Exception as exc:
        log(f"Обложка не скачалась ({url}): {exc}")
        return ""


def find_downloaded_thumb(folder: Path) -> Path | None:
    try:
        candidates = [p for p in folder.iterdir() if p.suffix.lower() in IMAGE_EXTS]
        if candidates:
            return max(candidates, key=lambda p: p.stat().st_size)
    except Exception:
        pass
    return None


# --------------------------------------------------------------------------
# Скачивание
# --------------------------------------------------------------------------

def update_job(job_id: str, **changes) -> None:
    with _JOBS_LOCK:
        job = _JOBS.get(job_id)
        if not job:
            return
        job.update(changes)
        job["updatedAt"] = now()


def get_job(job_id: str) -> dict | None:
    with _JOBS_LOCK:
        job = _JOBS.get(job_id)
        return json.loads(json.dumps(job, ensure_ascii=False)) if job else None


def active_jobs_count() -> int:
    with _JOBS_LOCK:
        return sum(1 for job in _JOBS.values() if job.get("status") in ("queued", "resolving", "downloading", "processing"))


def create_job(payload: dict, owner_id: str = "", *, scope: str = "library",
               playlist_id: str = "", imported_id: str = "", thumbnail: str = "") -> dict:
    url = str(payload.get("url") or "").strip()
    archive_id = str(payload.get("archive_id") or "").strip()
    archive_file = str(payload.get("archive_file") or "").strip()
    hint_title = str(payload.get("title") or "").strip()[:300]
    hint_artist = str(payload.get("artist") or "").strip()[:200]

    if not url and not (archive_id and archive_file):
        raise ValueError("Не указана ссылка")
    if url:
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError("Нужна корректная ссылка http:// или https://")
        if is_private_host(parsed.hostname or ""):
            raise ValueError("Локальные адреса не поддерживаются")
    if archive_id and not re.match(r"^[A-Za-z0-9._-]{2,160}$", archive_id):
        raise ValueError("Некорректный идентификатор архива")

    job_id = uid()
    source = "archive" if archive_id else source_from_url(url)
    job = {
        "id": job_id,
        "status": "queued",
        "percent": 0,
        "indeterminate": True,
        "title": hint_title or "Подготовка…",
        "artist": hint_artist,
        "source": source,
        "source_label": source_label(source),
        "url": url,
        "archive_id": archive_id,
        "archive_file": archive_file,
        "message": "В очереди",
        "createdAt": now(),
        "updatedAt": now(),
        "track": None,
        "error": "",
        "owner_id": owner_id,
        "scope": "playlist" if scope == "playlist" else "library",
        "playlistId": str(playlist_id or ""),
        "importedId": str(imported_id or ""),
        "thumbnail": str(thumbnail or "")[:2000],
    }
    with _JOBS_LOCK:
        _JOBS[job_id] = job
        cleanup_jobs_locked()
    thread = threading.Thread(target=run_job, args=(job_id,), daemon=True, name=f"neex-job-{job_id[:6]}")
    thread.start()
    return get_job(job_id) or job


def cleanup_jobs_locked() -> None:
    cutoff = now() - 3 * 3600
    for key in [k for k, v in _JOBS.items() if (v.get("updatedAt") or 0) < cutoff]:
        _JOBS.pop(key, None)
    if len(_JOBS) > 60:
        for key in sorted(_JOBS, key=lambda k: _JOBS[k].get("createdAt") or 0)[: len(_JOBS) - 60]:
            _JOBS.pop(key, None)


def run_job(job_id: str) -> None:
    job = get_job(job_id)
    if not job:
        return
    with DOWNLOAD_SLOTS:
        try:
            if job.get("archive_id"):
                download_archive(job_id, job["archive_id"], job.get("archive_file") or "")
            else:
                download_url(job_id, job.get("url") or "")
        except Exception as exc:
            message = friendly_download_error(exc)
            log(f"Ошибка загрузки {job_id}: {exc}\n{traceback.format_exc()}")
            update_job(job_id, status="error", error=message, message=message, indeterminate=False, percent=0)


def friendly_download_error(exc: Exception) -> str:
    text = str(exc)
    lower = text.lower()
    if "too long" in lower or "too-long" in lower or "слишком длин" in lower:
        return "Видео слишком длинное (лимит — 2 часа). Попробуй другой ролик."
    if "too large" in lower or "слишком больш" in lower:
        return "Файл слишком большой (лимит — 420 МБ)."
    if "ffmpeg" in lower:
        return "Для этого источника нужен ffmpeg, но он не найден. Добавь трек как файл."
    if "sign in" in lower or "bot" in lower or "403" in lower:
        return "Источник требует вход или блокирует загрузку. Попробуй другое видео или добавь файл."
    if "unsupported url" in lower:
        return "Эта ссылка не поддерживается. Попробуй прямую ссылку на аудиофайл."
    if "timed out" in lower or "timeout" in lower:
        return "Источник не ответил вовремя. Проверь интернет и попробуй снова."
    if "no video formats" in lower or "requested format" in lower:
        return "Не удалось найти аудиодорожку у этого ролика."
    if "private" in lower or "unavailable" in lower:
        return "Трек недоступен: возможно, он удалён или закрыт."
    return "Не удалось скачать трек. Попробуй другую ссылку или добавь файл с компьютера."


def is_private_host(host: str) -> bool:
    host = (host or "").strip().lower().rstrip(".")
    if not host or host in {"localhost", "localhost.localdomain", "0.0.0.0"}:
        return True
    try:
        infos = socket.getaddrinfo(host, None)
    except Exception:
        return True  # fail closed: DNS error means we cannot allow the request
    if not infos:
        return True
    for info in infos:
        raw = (info[4][0] or "").split("%", 1)[0]
        try:
            ip = ipaddress.ip_address(raw)
        except ValueError:
            return True
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
            if not ip.ipv4_mapped.is_global:
                return True
            continue
        if not ip.is_global or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved:
            return True
    return False


def is_public_host(host: str) -> bool:
    return not is_private_host(host)


def is_safe_fetch_url(url: str) -> bool:
    parsed = urllib.parse.urlparse(str(url or ""))
    return parsed.scheme == "https" and bool(parsed.hostname) and is_public_host(parsed.hostname)


def parse_lrc(text: str) -> list[dict]:
    lines: list[dict] = []
    pattern = re.compile(r"\[(\d{1,3}):(\d{2}(?:\.\d+)?)\](.*)")
    for raw in (text or "").splitlines():
        match = pattern.match(raw.strip())
        if not match:
            continue
        stamp = int(match.group(1)) * 60 + float(match.group(2))
        content = match.group(3).strip()
        if content:
            lines.append({"time": round(stamp, 2), "text": content})
    lines.sort(key=lambda item: item["time"])
    return lines


def parse_vtt(text: str) -> list[dict]:
    lines: list[dict] = []
    pattern = re.compile(r"(\d{1,2}:\d{2}:\d{2}\.\d{3})\s*-->\s*(\d{1,2}:\d{2}:\d{2}\.\d{3})")
    group_start = None
    group_parts: list[str] = []
    for block in re.split(r"\n\s*\n", text or ""):
        match = pattern.search(block)
        if not match:
            continue
        parts = match.group(1).split(":")
        try:
            stamp = int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
        except (ValueError, IndexError):
            continue
        body = [line.strip() for line in block[match.end():].splitlines()
                if line.strip() and not line.startswith("WEBVTT")]
        content = " ".join(body)
        if not content:
            continue
        if group_parts and content == group_parts[-1]:
            continue
        if group_start is not None and stamp - group_start >= 8.0:
            lines.append({"time": round(group_start, 2), "text": " ".join(group_parts)})
            group_start, group_parts = None, []
        if group_start is None:
            group_start = stamp
        group_parts.append(content)
        if len(" ".join(group_parts)) >= 140:
            lines.append({"time": round(group_start, 2), "text": " ".join(group_parts)})
            group_start, group_parts = None, []
    if group_start is not None and group_parts:
        lines.append({"time": round(group_start, 2), "text": " ".join(group_parts)})
    return lines


def lyrics_from_info(info: dict) -> dict | None:
    """Текст из метаданных/субтитров самого источника (YouTube, SoundCloud и т.д.)."""
    if not info:
        return None
    raw = info.get("lyrics")
    if isinstance(raw, dict):
        raw = raw.get("lyrics") or raw.get("text") or ""
    raw = str(raw or "").strip()
    if raw and re.search(r"\[\d{1,3}:\d{2}", raw):
        lines = parse_lrc(raw)
        if lines:
            return {"ok": True, "lines": lines, "synced": True, "source": "source-metadata"}
    tracks = info.get("subtitles") or info.get("automatic_captions") or {}
    if not isinstance(tracks, dict) or not tracks:
        return None
    chosen = None
    for language in ("ru", "en"):
        for key, formats in tracks.items():
            if str(key).lower().startswith(language) and isinstance(formats, list):
                chosen = formats
                break
        if chosen:
            break
    if not chosen:
        chosen = next((value for value in tracks.values() if isinstance(value, list)), None)
    if not chosen:
        return None
    fmt = next((f for f in chosen if str(f.get("ext")) == "vtt"), None) or chosen[0]
    url = fmt.get("url") or ""
    if not url or not is_safe_fetch_url(url):
        return None
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Neex/1.4"})
        with urllib.request.urlopen(req, timeout=12) as response:
            vtt = response.read(512_000).decode("utf-8", "replace")
        lines = parse_vtt(vtt)
        if lines:
            return {"ok": True, "lines": lines, "synced": True, "source": "source-subtitles"}
    except Exception as exc:
        log(f"Не удалось получить субтитры источника: {exc}")
    return None


def lyrics_from_source_url(url: str) -> dict | None:
    if not yt_dlp or not url:
        return None
    try:
        with yt_dlp.YoutubeDL({"quiet": True, "skip_download": True, "noplaylist": True}) as ydl:
            info = ydl.extract_info(url, download=False)
        return lyrics_from_info(info)
    except Exception as exc:
        log(f"Не удалось получить текст из источника: {exc}")
        return None


def lyrics_cache_path(track_id: str) -> Path:
    return LYRICS_DIR / ("v4_" + re.sub(r"[^a-zA-Z0-9_-]", "", track_id)[:80] + ".json")


def save_lyrics_cache(track_id: str, result: dict) -> None:
    if not result.get("ok") or not result.get("lines"):
        return
    try:
        lyrics_cache_path(track_id).write_text(
            json.dumps(result, ensure_ascii=False), encoding="utf-8"
        )
    except Exception as exc:
        log(f"Не удалось сохранить текст песни: {exc}")


def attach_lyrics_on_download(track_id: str, info: dict, title: str, artist: str) -> None:
    """Сохраняем текст сразу при скачивании, чтобы он не зависел от поиска потом."""
    if lyrics_cache_path(track_id).exists():
        return
    raw = info.get("lyrics")
    if isinstance(raw, dict):
        raw = raw.get("lyrics") or raw.get("text") or ""
    raw = str(raw or "").strip()
    if raw and re.search(r"\[\d{1,3}:\d{2}", raw):
        lines = parse_lrc(raw)
        if lines:
            save_lyrics_cache(track_id, {
                "ok": True, "lines": lines, "synced": True,
                "source": "source", "title": title, "artist": artist,
            })
            return
    source_result = lyrics_from_info(info)
    if source_result and source_result.get("lines"):
        source_result.update({"title": title, "artist": artist})
        save_lyrics_cache(track_id, source_result)
        return
    result = lyrics_for_track(track_id)
    if result.get("ok") and result.get("lines"):
        save_lyrics_cache(track_id, result)


def clear_lyrics_cache(track_id: str) -> bool:
    """Удалить сохранённый текст одного трека. True, если файл был."""
    try:
        path = lyrics_cache_path(track_id)
        if path.is_file():
            path.unlink()
            return True
    except Exception as exc:
        log(f"Не удалось удалить кэш текста {track_id}: {exc}")
    return False


def lyrics_for_track(track_id: str, refresh: bool = False) -> dict:
    track = find_track(track_id)
    if not track and str(track_id).startswith("imp_"):
        try:
            import imported_playlists
            found = imported_playlists.find_track_anywhere(sys.modules[__name__], track_id)
            if found:
                track = {
                    "id": found.get("id") or track_id,
                    "title": found.get("title") or "",
                    "artist": found.get("artist") or "",
                    "source_url": found.get("source_url") or "",
                }
        except Exception:
            pass
    if not track:
        return {"ok": False, "lines": [], "error": "Трек не найден"}

    cache_file = lyrics_cache_path(track_id)
    if not refresh and cache_file.is_file():
        try:
            return json.loads(cache_file.read_text(encoding="utf-8"))
        except Exception:
            pass

    title = clean_title(track.get("title") or "")
    artist = (track.get("artist") or "").strip()
    if "|" in title:
        parts = [part.strip() for part in title.split("|") if part.strip()]
        if parts:
            title = clean_title(parts[0])
            if len(parts) > 1 and (not artist or len(artist) < 4):
                artist = parts[1]
    if " - " in title:
        maybe_artist, maybe_title = title.split(" - ", 1)
        if not artist:
            artist = maybe_artist.strip()
        title = clean_title(maybe_title)
    title = re.sub(r"\s*[\(\[][^)\]]*[\)\]]\s*$", "", title).strip()
    query = urllib.parse.urlencode({"track_name": title, "artist_name": artist})
    url = "https://lrclib.net/api/get?" + query
    headers = {"User-Agent": "Neex/1.4", "Accept": "application/json"}
    data = None
    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=12) as response:
            data = json.loads(response.read().decode("utf-8"))
    except Exception:
        data = None
    if not data:
        try:
            search_url = "https://lrclib.net/api/search?" + urllib.parse.urlencode({"query": title})
            req = urllib.request.Request(search_url, headers=headers)
            with urllib.request.urlopen(req, timeout=12) as response:
                results = json.loads(response.read().decode("utf-8"))
                if isinstance(results, list) and results:
                    data = results[0]
        except Exception as exc:
            log(f"Не удалось получить текст песни: {exc}")
    if not data:
        source_result = lyrics_from_source_url(str(track.get("source_url") or ""))
        if source_result and source_result.get("lines"):
            source_result.update({"title": title, "artist": artist})
            save_lyrics_cache(track_id, source_result)
            return source_result
        return {"ok": False, "lines": [], "note": "Текст песни не найден"}

    lines: list[dict] = []
    word_lines_ok = False
    if yaml is not None and data.get("lyricsfile"):
        try:
            doc = yaml.safe_load(data["lyricsfile"]) or {}
            for entry in doc.get("lines") or []:
                raw = str(entry.get("text") or "").strip()
                if not raw:
                    continue
                words = []
                for word in entry.get("words") or []:
                    text = str(word.get("text") or "")
                    if text:
                        words.append({
                            "text": text,
                            "time": round(int(word.get("start_ms") or 0) / 1000, 3),
                        })
                lines.append({
                    "time": round(int(entry.get("start_ms") or 0) / 1000, 2),
                    "text": raw,
                    "words": words,
                })
                if words:
                    word_lines_ok = True
        except Exception:
            lines = []
    if not lines:
        lines = parse_lrc(data.get("syncedLyrics") or "")
        for line in lines:
            line["words"] = []
    result = {
        "ok": True,
        "lines": lines,
        "synced": bool(lines),
        "wordSync": word_lines_ok,
        "source": "LRCLIB",
        "title": data.get("trackName") or title,
        "artist": data.get("artistName") or artist,
    }
    if not lines:
        result["note"] = "Синхронизированный текст не найден"
        if data.get("plainLyrics"):
            result["plain"] = data["plainLyrics"]
    save_lyrics_cache(track_id, result)
    return result


def progress_hook(job_id: str):
    def hook(data: dict) -> None:
        status = data.get("status")
        if status == "downloading":
            total = data.get("total_bytes") or data.get("total_bytes_estimate") or 0
            downloaded = data.get("downloaded_bytes") or 0
            percent = round(downloaded * 100 / total, 1) if total else 0
            speed = data.get("speed") or 0
            message = "Скачиваю…"
            if speed:
                message = f"Скачиваю… {human_size(int(speed))}/с"
            update_job(
                job_id,
                status="downloading",
                percent=percent,
                indeterminate=not bool(total),
                message=message,
                downloadedBytes=safe_int(downloaded),
                totalBytes=safe_int(total),
            )
        elif status == "finished":
            update_job(job_id, status="processing", percent=100, indeterminate=False, message="Обрабатываю аудио…")
        elif status == "error":
            update_job(job_id, status="error", message="Ошибка загрузки", indeterminate=False)
    return hook


def yt_dlp_options(job_id: str, temp_dir: Path) -> dict:
    def match_filter(info, incomplete=False):
        duration = info.get("duration") or 0
        if duration and duration > MAX_DURATION_SECONDS:
            return "too long"
        return None

    opts = {
        "outtmpl": str(temp_dir / "%(id)s.%(ext)s"),
        "noplaylist": True,
        "playlist_items": "1",
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "progress_hooks": [progress_hook(job_id)],
        "writethumbnail": True,
        "socket_timeout": 30,
        "retries": 2,
        "fragment_retries": 3,
        "concurrent_fragment_downloads": 3,
        "match_filter": match_filter,
        "restrictfilenames": True,
        "trim_file_name": 100,
        "overwrites": True,
        "ignoreerrors": False,
        "http_headers": {"User-Agent": UA},
    }
    if FFMPEG:
        opts["ffmpeg_location"] = str(Path(FFMPEG).parent)
    return opts


def choose_format(url: str) -> str:
    source = source_from_url(url)
    if source == "rutube":
        return "best[height<=480][acodec!=none][vcodec!=none]/best[acodec!=none][vcodec!=none]/best"
    if source == "youtube":
        return "bestaudio[ext=m4a]/bestaudio[ext=opus]/bestaudio/best"
    return "bestaudio/best"


def download_url(job_id: str, url: str) -> None:
    if yt_dlp is None:
        raise RuntimeError("yt-dlp не установлен")
    source = source_from_url(url)
    update_job(
        job_id,
        status="resolving",
        message="Получаю информацию о треке…",
        source=source,
        source_label=source_label(source),
        title=(get_job(job_id) or {}).get("title") or "Поиск трека…",
        indeterminate=True,
    )
    temp_dir = TMP_DIR / job_id
    if temp_dir.exists():
        shutil.rmtree(temp_dir, ignore_errors=True)
    temp_dir.mkdir(parents=True, exist_ok=True)
    info = None
    try:
        opts = yt_dlp_options(job_id, temp_dir)
        opts["format"] = choose_format(url)
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
        if info and info.get("_type") == "playlist":
            entries = [e for e in (info.get("entries") or []) if e]
            if not entries:
                raise RuntimeError("В ссылке не найден ни один трек")
            info = entries[0]
        if not info:
            raise RuntimeError("Не удалось получить данные трека")
        if info.get("duration") and info["duration"] > MAX_DURATION_SECONDS:
            raise RuntimeError("too long")
        finalize_downloaded_media(job_id, info, temp_dir)
    except Exception:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise


def finalize_downloaded_media(job_id: str, info: dict, temp_dir: Path) -> None:
    job = get_job(job_id) or {}
    update_job(job_id, status="processing", message="Сохраняю трек…", percent=100, indeterminate=False)

    media_candidates = [
        p for p in temp_dir.iterdir()
        if p.is_file() and p.suffix.lower() in AUDIO_EXTS and p.stat().st_size > 1024
    ]
    if not media_candidates:
        raise RuntimeError("Аудиофайл не найден после загрузки")
    source_file = max(media_candidates, key=lambda p: p.stat().st_size)

    if source_file.stat().st_size > MAX_DOWNLOAD_BYTES:
        raise RuntimeError("too large")

    title = clean_title(info.get("title") or job.get("title") or source_file.stem)
    artist = (
        info.get("artist")
        or info.get("creator")
        or info.get("uploader")
        or info.get("channel")
        or job.get("artist")
        or ""
    )
    artist = str(artist).strip()
    album = str(info.get("album") or "").strip()
    duration = float(info.get("duration") or 0)
    source_url = info.get("webpage_url") or info.get("original_url") or job.get("url") or ""
    source = source_from_url(source_url) or job.get("source") or "internet"

    audio_file, ext, duration = extract_audio_if_needed(source_file, info, duration, temp_dir)

    playlist_scope = (job.get("scope") or "library") == "playlist"
    imported_id = str(job.get("importedId") or "")
    if playlist_scope:
        if not re.match(r"^imp_[A-Za-z0-9_-]{1,60}$", imported_id):
            raise ValueError("Некорректный идентификатор трека плейлиста")
        track_id = imported_id
        target_dir = PLAYLIST_AUDIO_DIR
    else:
        track_id = uid()
        target_dir = MEDIA_DIR
    target_name = f"{track_id}{ext}"
    target_path = target_dir / target_name
    shutil.move(str(audio_file), str(target_path))

    cover_name = ""
    thumb = find_downloaded_thumb(temp_dir)
    if thumb:
        try:
            cover_name = save_cover(track_id, thumb.read_bytes(), "", thumb.suffix.lower())
        except Exception:
            cover_name = ""
    if not cover_name:
        thumb_url = info.get("thumbnail") or ""
        cover_name = download_cover(track_id, thumb_url)

    meta = read_audio_meta(target_path)
    if not title and meta["title"]:
        title = meta["title"]
    if not artist and meta["artist"]:
        artist = meta["artist"]
    if not album and meta["album"]:
        album = meta["album"]
    if not duration and meta["duration"]:
        duration = meta["duration"]

    track = {
        "id": track_id,
        "title": title or "Без названия",
        "artist": artist,
        "album": album,
        "duration": round(duration or 0, 2),
        "file": target_name,
        "ext": ext,
        "size": target_path.stat().st_size,
        "source": source,
        "source_url": source_url,
        "addedAt": int(now() * 1000),
        "cover": cover_name,
        "thumbnail": str(info.get("thumbnail") or ""),
        "owner_id": str(job.get("owner_id") or ""),
    }
    if playlist_scope:
        import imported_playlists
        linked = imported_playlists.link_audio(
            sys.modules[__name__],
            str(job.get("owner_id") or ""),
            str(job.get("playlistId") or ""),
            track_id,
            {
                "audioFile": target_name,
                "audioExt": ext,
                "audioSize": target_path.stat().st_size,
                "audioAddedAt": int(now() * 1000),
            },
        )
        if not linked.get("ok"):
            raise RuntimeError(linked.get("error") or "Не удалось привязать трек к плейлисту")
    else:
        add_track(track)
    attach_lyrics_on_download(track_id, info, title, artist)
    shutil.rmtree(temp_dir, ignore_errors=True)
    public = public_track(track)
    if playlist_scope:
        public.update({
            "playlistAudio": True,
            "audioUrl": "/api/playlist/imported/audio/" + urllib.parse.quote(track_id, safe=""),
        })
    update_job(
        job_id,
        status="done",
        percent=100,
        indeterminate=False,
        message="Готово — трек в скачанном плейлисте" if playlist_scope else "Готово — трек в плейлисте",
        title=public["title"],
        artist=public["artist"],
        track=public,
        error="",
    )


def extract_audio_if_needed(source: Path, info: dict, duration: float, temp_dir: Path) -> tuple[Path, str, float]:
    ext = sanitize_ext(source.suffix) or ".mp4"
    vcodec = str(info.get("vcodec") or "")
    acodec = str(info.get("acodec") or "")
    if source.suffix.lower() in DIRECT_AUDIO_EXTS and (not vcodec or vcodec == "none"):
        return source, ext, duration
    if not FFMPEG:
        # Без ffmpeg оставляем исходный файл — браузер сможет воспроизвести звук.
        return source, ext, duration

    is_aac = "aac" in acodec.lower() or "mp4a" in acodec.lower()
    is_mp3 = "mp3" in acodec.lower()
    if is_mp3:
        target_ext = ".mp3"
        codec_args = ["-c:a", "copy"]
    elif is_aac:
        target_ext = ".m4a"
        codec_args = ["-c:a", "copy", "-movflags", "+faststart"]
    else:
        target_ext = ".m4a"
        codec_args = ["-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart"]
    output = temp_dir / ("audio" + target_ext)
    cmd = [FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-i", str(source), "-vn", "-sn", "-dn"] + codec_args + [str(output)]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=600, **subprocess_kwargs())
        if result.returncode == 0 and output.is_file() and output.stat().st_size > 1024:
            try:
                source.unlink()
            except Exception:
                pass
            return output, target_ext, duration
        log(f"ffmpeg не смог извлечь звук: {result.stderr[-600:]}")
    except Exception as exc:
        log(f"ffmpeg ошибка: {exc}")
    # Если копирование не удалось, пробуем перекодировать в AAC.
    if target_ext != ".m4a" or codec_args[1] != "copy":
        try:
            output = temp_dir / "audio.m4a"
            cmd = [FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-i", str(source), "-vn", "-sn", "-dn", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(output)]
            result = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=600, **subprocess_kwargs())
            if result.returncode == 0 and output.is_file() and output.stat().st_size > 1024:
                try:
                    source.unlink()
                except Exception:
                    pass
                return output, ".m4a", duration
        except Exception as exc:
            log(f"ffmpeg перекодирование не удалось: {exc}")
    return source, ext, duration


def subprocess_kwargs() -> dict:
    if os.name == "nt":
        return {"creationflags": 0x08000000}  # CREATE_NO_WINDOW
    return {}


def download_archive(job_id: str, identifier: str, file_name: str) -> None:
    job = get_job(job_id) or {}
    update_job(job_id, status="resolving", message="Открываю архив…", indeterminate=True)
    meta = http_json(f"https://archive.org/metadata/{urllib.parse.quote(identifier)}", timeout=25)
    if not isinstance(meta, dict):
        raise RuntimeError("Некорректный ответ архива")
    files = meta.get("files") or []
    chosen = None
    for item in files:
        if str(item.get("name") or "") == file_name:
            chosen = item
            break
    if not chosen:
        raise RuntimeError("Файл не найден в архиве")
    server = meta.get("server") or "archive.org"
    directory = meta.get("dir") or f"/{identifier}"
    url = f"https://archive.org/download/{urllib.parse.quote(identifier)}/{urllib.parse.quote(file_name, safe='')}"
    title = chosen.get("title") or Path(file_name).stem
    artist = meta.get("metadata", {}).get("creator") or ""
    if isinstance(artist, list):
        artist = ", ".join(str(x) for x in artist)
    duration = parse_archive_length(chosen.get("length"))
    ext = sanitize_ext(Path(file_name).suffix) or ".mp3"
    temp_dir = TMP_DIR / job_id
    temp_dir.mkdir(parents=True, exist_ok=True)
    target = temp_dir / ("archive" + ext)

    update_job(
        job_id,
        status="downloading",
        title=str(title),
        artist=str(artist),
        source="archive",
        source_label="Архив",
        message="Скачиваю…",
        indeterminate=True,
    )
    request = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(request, timeout=40) as response, target.open("wb") as fh:
        total = safe_int(response.headers.get("Content-Length"))
        downloaded = 0
        while True:
            chunk = response.read(256 * 1024)
            if not chunk:
                break
            fh.write(chunk)
            downloaded += len(chunk)
            if downloaded > MAX_DOWNLOAD_BYTES:
                raise RuntimeError("too large")
            percent = round(downloaded * 100 / total, 1) if total else 0
            update_job(
                job_id,
                percent=percent,
                indeterminate=not bool(total),
                downloadedBytes=downloaded,
                totalBytes=total,
                message=f"Скачиваю… {human_size(downloaded)}" + (f" из {human_size(total)}" if total else ""),
            )
    update_job(job_id, status="processing", message="Сохраняю трек…", indeterminate=False, percent=100)
    track_id = uid()
    final_name = f"{track_id}{ext}"
    final_path = MEDIA_DIR / final_name
    shutil.move(str(target), str(final_path))
    cover_name = download_cover(track_id, f"https://archive.org/services/img/{urllib.parse.quote(identifier)}")
    meta_tags = read_audio_meta(final_path)
    if meta_tags["title"]:
        title = meta_tags["title"]
    if meta_tags["artist"]:
        artist = meta_tags["artist"]
    if meta_tags["duration"]:
        duration = meta_tags["duration"]
    track = {
        "id": track_id,
        "title": str(title) or Path(file_name).stem,
        "artist": str(artist),
        "album": str(meta.get("metadata", {}).get("title") or ""),
        "duration": round(duration or 0, 2),
        "file": final_name,
        "ext": ext,
        "size": final_path.stat().st_size,
        "source": "archive",
        "source_url": f"https://archive.org/details/{identifier}",
        "addedAt": int(now() * 1000),
        "cover": cover_name,
        "owner_id": str(job.get("owner_id") or ""),
    }
    add_track(track)
    shutil.rmtree(temp_dir, ignore_errors=True)
    public = public_track(track)
    update_job(job_id, status="done", percent=100, indeterminate=False, message="Готово — трек в плейлисте", title=public["title"], artist=public["artist"], track=public)


def parse_archive_length(value) -> float:
    if value is None:
        return 0.0
    text = str(value).strip()
    if not text:
        return 0.0
    try:
        return float(text)
    except Exception:
        pass
    parts = text.split(":")
    try:
        parts = [float(p) for p in parts]
    except Exception:
        return 0.0
    total = 0.0
    for part in parts:
        total = total * 60 + part
    return total


# --------------------------------------------------------------------------
# Поиск
# --------------------------------------------------------------------------

def search_rutube(query: str) -> list[dict]:
    url = "https://rutube.ru/api/search/video/?" + urllib.parse.urlencode({"query": query, "limit": 10})
    data = http_json(url, timeout=14)
    results = []
    for item in data.get("results") or []:
        video_url = item.get("video_url") or ""
        if not video_url or urllib.parse.urlparse(video_url).scheme not in ("http", "https"):
            continue
        duration = safe_int(item.get("duration"))
        if duration and duration > MAX_DURATION_SECONDS:
            continue
        author = item.get("author")
        if isinstance(author, dict):
            artist = author.get("name") or ""
        else:
            artist = str(author or "")
        title = clean_title(item.get("title") or "Без названия")
        thumb = item.get("thumbnail_url") or ""
        if urllib.parse.urlparse(thumb).scheme not in ("http", "https"):
            thumb = ""
        rutube_id = str(item.get("id") or "")
        if not rutube_id:
            match = re.search(r"/video/([0-9a-zA-Z]+)", video_url)
            rutube_id = match.group(1) if match else ""
        results.append({
            "source": "rutube",
            "source_label": "RuTube",
            "title": title,
            "artist": artist,
            "duration": duration,
            "url": video_url,
            "thumbnail": proxy_thumb_url(thumb),
            "raw_thumbnail": thumb,
            "video_id": rutube_id,
            "embed": f"https://rutube.ru/play/embed/{rutube_id}/" if rutube_id else "",
        })
    return results


def search_soundcloud(query: str) -> list[dict]:
    """Поиск в SoundCloud через yt-dlp. Плеер — официальный iframe SoundCloud."""
    if yt_dlp is None:
        return []
    opts = {
        "quiet": True,
        "no_warnings": True,
        "extract_flat": "in_playlist",
        "skip_download": True,
        "socket_timeout": 6,
        "retries": 0,
        "extractor_retries": 0,
        "playlistend": 8,
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(f"scsearch8:{query}", download=False)
    entries = (info or {}).get("entries") or []
    results = []
    for entry in entries:
        if not entry:
            continue
        webpage = entry.get("webpage_url") or entry.get("url") or ""
        if not webpage.startswith("http"):
            continue
        title = clean_title(entry.get("title") or "Без названия")
        artist = entry.get("uploader") or entry.get("channel") or ""
        duration = safe_int(entry.get("duration"))
        if duration and duration > MAX_DURATION_SECONDS:
            continue
        thumb = ""
        thumbs = entry.get("thumbnails") or []
        if thumbs:
            thumb = thumbs[-1].get("url") or ""
        embed = "https://w.soundcloud.com/player/?" + urllib.parse.urlencode({
            "url": webpage,
            "auto_play": "true",
            "hide_related": "true",
            "show_comments": "false",
            "show_user": "true",
        })
        results.append({
            "source": "soundcloud",
            "source_label": "SoundCloud",
            "title": title,
            "artist": artist,
            "duration": duration,
            "url": webpage,
            "thumbnail": proxy_thumb_url(thumb),
            "raw_thumbnail": thumb,
            "embed": embed,
        })
    return results


def search_archive(query: str) -> list[dict]:
    safe_query = escape_lucene(query)
    if not safe_query:
        return []
    params = [
        ("q", f'mediatype:(audio) AND (title:("{safe_query}") OR creator:("{safe_query}"))'),
        ("fl[]", "identifier"),
        ("fl[]", "title"),
        ("fl[]", "creator"),
        ("fl[]", "year"),
        ("fl[]", "downloads"),
        ("rows", "6"),
        ("page", "1"),
        ("output", "json"),
        ("sort[]", "downloads desc"),
    ]
    url = "https://archive.org/advancedsearch.php?" + urllib.parse.urlencode(params)
    data = http_json(url, timeout=18)
    docs = (data.get("response") or {}).get("docs") or []
    results = []
    for item in docs:
        identifier = str(item.get("identifier") or "")
        if not identifier:
            continue
        creator = item.get("creator") or ""
        if isinstance(creator, list):
            creator = ", ".join(str(x) for x in creator)
        title = str(item.get("title") or identifier)
        thumb = f"https://archive.org/services/img/{urllib.parse.quote(identifier)}"
        results.append({
            "source": "archive",
            "source_label": "Архив",
            "title": title,
            "artist": str(creator),
            "duration": 0,
            "url": f"https://archive.org/details/{identifier}",
            "identifier": identifier,
            "thumbnail": proxy_thumb_url(thumb),
            "raw_thumbnail": thumb,
            "archive": True,
            "year": item.get("year"),
            "downloads": item.get("downloads"),
            "embed": f"https://archive.org/embed/{urllib.parse.quote(identifier)}",
        })
    return results


def search_youtube(query: str) -> list[dict]:
    if yt_dlp is None:
        return []
    opts = {
        "quiet": True,
        "no_warnings": True,
        "extract_flat": "in_playlist",
        "skip_download": True,
        "socket_timeout": 6,
        "retries": 0,
        "extractor_retries": 0,
        "playlistend": 10,
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(f"ytsearch10:{query}", download=False)
    entries = (info or {}).get("entries") or []
    results = []
    for entry in entries:
        if not entry:
            continue
        video_id = entry.get("id") or ""
        title = clean_title(entry.get("title") or "Без названия")
        artist = entry.get("uploader") or entry.get("channel") or ""
        duration = safe_int(entry.get("duration"))
        webpage = entry.get("webpage_url") or entry.get("url") or (f"https://www.youtube.com/watch?v={video_id}" if video_id else "")
        if webpage and not webpage.startswith("http"):
            webpage = "https://www.youtube.com/watch?v=" + video_id
        if not webpage:
            continue
        thumb = ""
        thumbs = entry.get("thumbnails") or []
        if thumbs:
            thumb = thumbs[-1].get("url") or ""
        if not thumb and video_id:
            thumb = f"https://i.ytimg.com/vi/{video_id}/mqdefault.jpg"
        results.append({
            "source": "youtube",
            "source_label": "YouTube",
            "title": title,
            "artist": artist,
            "duration": duration,
            "url": webpage,
            "thumbnail": proxy_thumb_url(thumb),
            "raw_thumbnail": thumb,
            "video_id": video_id,
            "embed": f"https://www.youtube.com/embed/{video_id}" if video_id else "",
        })
    return results


def proxy_thumb_url(remote: str) -> str:
    if not remote:
        return ""
    return "/api/thumb?u=" + urllib.parse.quote(remote, safe="")


def search_music(query: str) -> dict:
    global _YT_BLOCKED_UNTIL, _SC_BLOCKED_UNTIL
    query = str(query or "").strip()
    if len(query) < 2:
        raise ValueError("Введи хотя бы 2 символа")
    if len(query) > 160:
        raise ValueError("Слишком длинный запрос")
    if re.match(r"^https?://", query, flags=re.IGNORECASE):
        return {
            "results": [],
            "note": "Ссылка распознана. Нажми «Скачать», чтобы добавить трек.",
            "url": query,
            "mode": "url",
            "query": query,
            "at": now(),
        }

    cache_key = query.lower()
    cached = _SEARCH_CACHE.get(cache_key)
    if cached and now() - cached[0] < 300:
        return cached[1]

    results: list[dict] = []
    notes: list[str] = []
    executor = concurrent.futures.ThreadPoolExecutor(max_workers=4)
    futures = {
        "rutube": executor.submit(search_rutube, query),
        "archive": executor.submit(search_archive, query),
    }
    if now() >= _SC_BLOCKED_UNTIL:
        futures["soundcloud"] = executor.submit(search_soundcloud, query)
    use_youtube = now() >= _YT_BLOCKED_UNTIL
    if use_youtube:
        futures["youtube"] = executor.submit(search_youtube, query)

    sources: dict[str, list[dict]] = {}
    for key, future in futures.items():
        timeout = 8 if key in {"youtube", "soundcloud"} else 8
        try:
            sources[key] = future.result(timeout=timeout)
        except Exception as exc:
            log(f"Поиск {key} не сработал: {exc}")
            notes.append(key)
            if key == "youtube":
                _YT_BLOCKED_UNTIL = now() + 900
            elif key == "soundcloud":
                _SC_BLOCKED_UNTIL = now() + 900
    executor.shutdown(wait=False, cancel_futures=True)

    # Чередуем источники, чтобы выдача не была забита одним сайтом.
    order = ["youtube", "soundcloud", "rutube", "archive"]
    max_len = max([len(sources.get(k) or []) for k in order] + [0])
    for index in range(max_len):
        for key in order:
            items = sources.get(key) or []
            if index < len(items):
                results.append(items[index])
    results = results[:MAX_SEARCH_RESULTS]

    note = ""
    if "youtube" in notes:
        note = "YouTube сейчас недоступен в этой сети. Показаны SoundCloud, RuTube и бесплатный архив."
    payload = {"results": results, "note": note, "query": query, "at": now()}
    if len(_SEARCH_CACHE) > 80:
        for key in sorted(_SEARCH_CACHE, key=lambda k: _SEARCH_CACHE[k][0])[:20]:
            _SEARCH_CACHE.pop(key, None)
    _SEARCH_CACHE[cache_key] = (now(), payload)
    return payload


def archive_files(identifier: str) -> dict:
    identifier = str(identifier or "").strip()
    if not re.match(r"^[A-Za-z0-9._-]{2,160}$", identifier):
        raise ValueError("Некорректный идентификатор")
    meta = http_json(f"https://archive.org/metadata/{urllib.parse.quote(identifier)}", timeout=25)
    if not isinstance(meta, dict):
        raise ValueError("Некорректный ответ архива")
    metadata = meta.get("metadata") or {}
    title = metadata.get("title") or identifier
    creator = metadata.get("creator") or ""
    if isinstance(creator, list):
        creator = ", ".join(str(x) for x in creator)
    files_raw = meta.get("files") or []
    all_files = []
    for item in files_raw:
        name = str(item.get("name") or "")
        ext = sanitize_ext(Path(name).suffix)
        if ext not in DIRECT_AUDIO_EXTS and ext != ".mp4":
            continue
        size = safe_int(item.get("size"))
        if size and size > MAX_DOWNLOAD_BYTES:
            continue
        fmt = str(item.get("format") or "")
        all_files.append({
            "name": name,
            "title": str(item.get("title") or Path(name).stem),
            "duration": parse_archive_length(item.get("length")),
            "size": size,
            "format": fmt,
            "track": str(item.get("track") or ""),
            "ext": ext,
        })
    if not all_files:
        raise ValueError("В этом элементе архива нет отдельных аудиофайлов")

    def rank(item: dict) -> int:
        fmt = item["format"].lower()
        ext = item["ext"]
        if ext == ".mp3" and "_64kb" not in item["name"].lower():
            return 0
        if ext == ".mp3":
            return 1
        if ext in (".m4a", ".aac"):
            return 2
        if ext in (".ogg", ".oga", ".opus"):
            return 3
        if ext == ".flac":
            return 4
        if ext == ".wav":
            return 5
        return 6

    # Если есть mp3, не показываем дубли в lossless — так проще выбрать.
    best_rank = min(rank(x) for x in all_files)
    if best_rank <= 1:
        all_files = [x for x in all_files if rank(x) <= 1]
    all_files.sort(key=lambda x: (x.get("track") or "", x["name"].lower()))
    return {
        "identifier": identifier,
        "title": title,
        "artist": creator,
        "thumbnail": proxy_thumb_url(f"https://archive.org/services/img/{urllib.parse.quote(identifier)}"),
        "files": all_files[:80],
    }


# --------------------------------------------------------------------------
# Локальные файлы
# --------------------------------------------------------------------------

def import_uploaded_file(name: str, title_hint: str, artist_hint: str, data_path: Path,
                         mime: str, owner_id: str = "") -> dict:
    ext = filename_ext(name)
    if not ext:
        raise ValueError("Формат файла не поддерживается")
    track_id = uid()
    dest_name = f"{track_id}{ext}"
    dest = MEDIA_DIR / dest_name
    shutil.move(str(data_path), str(dest))
    meta = read_audio_meta(dest)
    artist = (artist_hint or meta["artist"] or "").strip()
    title = (title_hint or meta["title"] or "").strip()
    if not title:
        parsed_artist, parsed_title = parse_artist_title(name)
        title = parsed_title
        if not artist:
            artist = parsed_artist
    cover_name = ""
    if meta["cover_bytes"]:
        cover_name = save_cover(track_id, meta["cover_bytes"], meta["cover_mime"])
    track = {
        "id": track_id,
        "title": title or "Без названия",
        "artist": artist,
        "album": meta["album"],
        "duration": round(meta["duration"] or 0, 2),
        "file": dest_name,
        "ext": ext,
        "size": dest.stat().st_size,
        "source": "files",
        "source_url": "",
        "addedAt": int(now() * 1000),
        "cover": cover_name,
        "owner_id": owner_id,
    }
    add_track(track)
    return public_track(track)


# --------------------------------------------------------------------------
# HTTP-сервер
# --------------------------------------------------------------------------

class NeexHandler(BaseHTTPRequestHandler):
    server_version = "Neex/1.4"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args) -> None:
        # Не засоряем консоль, но пишем в лог.
        log("HTTP " + (fmt % args))

    def log_request(self, code="-", size="-") -> None:
        # Tokens and codes may appear in query strings; log path only.
        path = urllib.parse.urlparse(getattr(self, "path", "") or "").path
        self.log_message('"%s %s" %s %s', getattr(self, "command", ""), path, code, size)

    def end_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "SAMEORIGIN")
        super().end_headers()

    def do_OPTIONS(self) -> None:
        self.send_response(HTTPStatus.NO_CONTENT)
        self.send_header("Allow", "GET, HEAD, POST, OPTIONS")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_HEAD(self) -> None:
        self.handle_request(head_only=True)

    def do_GET(self) -> None:
        self.handle_request()

    def do_POST(self) -> None:
        self.handle_request()

    def handle_request(self, head_only: bool = False) -> None:
        global LAST_SEEN, CLIENT_SEEN
        parsed = urllib.parse.urlparse(self.path)
        path = urllib.parse.unquote(parsed.path)
        query = urllib.parse.parse_qs(parsed.query)

        client_addr = self.client_address[0] if self.client_address else ""
        if client_addr not in ("127.0.0.1", "::1") and not remote_allowed():
            self.send_json({"error": "Доступ только с этого компьютера"}, status=403)
            return
        if self.command in ("POST",) and not self.origin_allowed():
            self.send_json({"error": "Запрос с другого сайта отклонён"}, status=403)
            return
        if path.startswith("/api/"):
            CLIENT_SEEN = True
            LAST_SEEN = now()

        try:
            if (path.startswith("/api/auth/") or path.startswith("/api/presence")
                    or path.startswith("/api/playlist") or path.startswith("/api/chat")
                    or path.startswith("/api/shop")):
                self.handle_auth_api(path, query)
                return
            if path in ("/", "/index.html"):
                self.serve_static(BASE_DIR / "index.html", head_only)
                return
            if path.startswith("/assets/"):
                asset_path = (BASE_DIR / path.lstrip("/")).resolve()
                if not asset_path.is_relative_to((BASE_DIR / "assets").resolve()):
                    self.send_error(403)
                    return
                self.serve_static(asset_path, head_only)
                return
            if path == "/favicon.ico":
                icon = BASE_DIR / "assets" / "neex.ico"
                if icon.exists():
                    self.serve_static(icon, head_only)
                else:
                    self.send_error(404)
                return
            if path == "/api/ping":
                self.send_json({"app": "neex", "version": APP_VERSION, "pid": os.getpid()})
                return
            if path == "/api/heartbeat":
                self.send_json({"ok": True, "activeJobs": active_jobs_count()})
                return
            if path == "/api/state":
                tracks = self.visible_tracks()
                self.send_json({
                    "app": "neex",
                    "version": APP_VERSION,
                    "tracks": tracks,
                    "stats": stats_for(tracks),
                    "downloads": active_jobs_count(),
                    "ytdlp": bool(yt_dlp),
                    "ffmpeg": bool(FFMPEG),
                })
                return
            if path == "/api/tracks":
                tracks = self.visible_tracks()
                self.send_json({"tracks": tracks, "stats": stats_for(tracks)})
                return
            if path == "/api/lyrics/cache/clear" and self.command == "POST":
                clear_user = self.require_user()
                if not rate_limit_local("lyrics-clear:" + client_addr, 10, 60):
                    self.send_json({"error": "Слишком много запросов очистки текста"}, status=429)
                    return
                payload = self.read_json_body()
                track_id = re.sub(r"[^A-Za-z0-9_-]", "", str(payload.get("id") or ""))[:80]
                if not track_id:
                    self.send_json({"error": "Не указан трек"}, status=400)
                    return
                uid = str(clear_user.get("id") or "")
                is_admin = clear_user.get("role") == "admin"
                allowed = is_admin
                if not allowed and any(str(t.get("id")) == track_id for t in self.visible_tracks()):
                    allowed = True
                if not allowed and track_id.startswith("imp_"):
                    playlist_id = str(payload.get("playlistId") or "")
                    if playlist_id:
                        import imported_playlists
                        detail = imported_playlists.get_playlist(sys.modules[__name__], uid, playlist_id)
                        if detail.get("ok") and any(
                            str(t.get("id")) == track_id
                            for t in (detail["playlist"].get("tracks") or [])
                        ):
                            allowed = True
                if remote_allowed() and not allowed:
                    raise ValueError("Этот трек очищать нельзя")
                removed = clear_lyrics_cache(track_id)
                self.send_json({"ok": True, "removed": removed, "id": track_id})
                return
            if path.startswith("/api/lyrics/"):
                if not rate_limit_local("lyrics:" + client_addr, 25, 60):
                    self.send_json({"ok": False, "lines": [], "note": "Слишком много запросов текста"}, status=429)
                    return
                refresh = (query.get("refresh") or [""])[0] in ("1", "true")
                self.send_json(lyrics_for_track(path.rsplit("/", 1)[-1], refresh=refresh))
                return
            if path == "/api/audio/" or path.startswith("/api/audio/"):
                track_id = path.rsplit("/", 1)[-1]
                self.serve_audio(track_id, head_only)
                return
            if path.startswith("/api/cover/"):
                track_id = path.rsplit("/", 1)[-1]
                self.serve_cover(track_id, head_only)
                return
            if path == "/api/thumb":
                if not rate_limit_local("thumb:" + client_addr, 30, 60):
                    self.send_json({"error": "Слишком много запросов к обложкам"}, status=429)
                    return
                remote = (query.get("u") or [""])[0]
                self.serve_thumb(remote, head_only)
                return
            if path.startswith("/api/job/"):
                job_id = path.rsplit("/", 1)[-1]
                job = get_job(job_id)
                if not job:
                    self.send_json({"error": "Задача не найдена"}, status=404)
                else:
                    self.send_json({"job": job})
                return
            if path == "/api/search":
                if not rate_limit_local("search:" + client_addr, 20, 60):
                    self.send_json({"error": "Слишком много запросов поиска"}, status=429)
                    return
                q = (query.get("q") or [""])[0]
                self.send_json(search_music(q))
                return
            if path == "/api/archive":
                identifier = (query.get("id") or [""])[0]
                self.send_json(archive_files(identifier))
                return
            if path == "/api/download" and self.command == "POST":
                download_user = self.require_user()
                if not rate_limit_local("dl:" + (self.client_address[0] if self.client_address else ""), 12, 60):
                    self.send_json({"error": "Слишком много загрузок. Подожди минуту."}, status=429)
                    return
                payload = self.read_json_body()
                job = create_job(payload, str(download_user.get("id") or ""))
                self.send_json({"job": job}, status=202)
                return
            if path == "/api/upload" and self.command == "POST":
                upload_user = self.require_user()
                if not rate_limit_local("up:" + (self.client_address[0] if self.client_address else ""), 12, 60):
                    self.send_json({"error": "Слишком много загрузок. Подожди минуту."}, status=429)
                    return
                name = (query.get("name") or [""])[0]
                title = (query.get("title") or [""])[0]
                artist = (query.get("artist") or [""])[0]
                self.handle_upload(name, title, artist, upload_user.get("id", ""))
                return
            if path == "/api/delete" and self.command == "POST":
                delete_user = self.require_user()
                payload = self.read_json_body()
                track_id = str(payload.get("id") or "")
                if not track_id:
                    self.send_json({"error": "Не указан трек"}, status=400)
                    return
                ok = remove_track(
                    track_id,
                    delete_user.get("id", ""),
                    delete_user.get("role") == "admin",
                )
                self.send_json({"ok": ok})
                return
            if path == "/api/reveal" and self.command == "POST":
                if remote_allowed():
                    self.send_error(404)
                    return
                try:
                    if os.name == "nt":
                        os.startfile(str(MEDIA_DIR))  # type: ignore[attr-defined]
                    else:
                        subprocess.Popen(["xdg-open", str(MEDIA_DIR)])
                    self.send_json({"ok": True})
                except Exception as exc:
                    self.send_json({"error": "Не удалось открыть папку"}, status=500)
                return
            if path == "/api/shutdown" and self.command == "POST":
                if remote_allowed():
                    self.send_error(404)
                    return
                self.send_json({"ok": True})
                threading.Timer(0.4, shutdown_server).start()
                return
            self.send_error(404)
        except AuthError as exc:
            self.send_json({"error": exc.message, "code": exc.code}, status=exc.status)
        except ValueError as exc:
            self.send_json({"error": str(exc)}, status=400)
        except BrokenPipeError:
            pass
        except ConnectionAbortedError:
            pass
        except Exception as exc:
            log(f"Внутренняя ошибка на {path}: {exc}\n{traceback.format_exc()}")
            try:
                self.send_json({"error": "Внутренняя ошибка сервера"}, status=500)
            except Exception:
                pass

    def origin_allowed(self) -> bool:
        origin = self.headers.get("Origin")
        if not origin:
            return True
        try:
            if AuthService is not None:
                return auth_service().origin_allowed(origin, self.headers.get("Host") or "")
        except Exception as exc:
            log(f"Проверка Origin через модуль аккаунтов не удалась: {exc}")
        expected = f"http://127.0.0.1:{self.server.server_address[1]}"
        expected2 = f"http://localhost:{self.server.server_address[1]}"
        return origin.rstrip("/") in (expected, expected2)

    # ------------------------------------------------------ аккаунты и онлайн

    def cookie(self, name: str) -> str:
        return cookie_value(self.headers.get("Cookie") or "", name)

    def client_ip(self) -> str:
        forwarded = self.headers.get("X-Forwarded-For") or ""
        if AUTH is not None and getattr(AUTH, "trust_proxy", False) and forwarded:
            return forwarded.split(",")[0].strip()[:64]
        return self.client_address[0] if self.client_address else ""

    def require_csrf(self) -> None:
        token = self.cookie(SESSION_COOKIE)
        if not token:
            return
        if not AuthService.csrf_valid(
            self.cookie(CSRF_COOKIE),
            self.headers.get("X-CSRF-Token") or "",
            True,
        ):
            raise AuthError("Обнови страницу и попробуй снова", 403, "csrf_failed")

    def require_user(self) -> dict:
        self.require_csrf()
        user = auth_service().current_user(self.cookie(SESSION_COOKIE))
        if not user:
            raise AuthError("Войди в аккаунт", 401, "auth_required")
        return user

    def visible_tracks(self) -> list[dict]:
        """Плейлист пользователя: только треки, которые он сам сохранил."""
        if not remote_allowed():
            return get_tracks()
        token = self.cookie(SESSION_COOKIE)
        if not token or AUTH is None:
            return []
        user = auth_service().current_user(token)
        if not user:
            return []
        saved = set(auth_service().playlist_ids(token))
        return [track for track in get_tracks() if track.get("id") in saved]

    def auth_providers(self) -> dict:
        auth = auth_service()
        providers = dict(auth.providers())
        ua = (self.headers.get("User-Agent") or "").lower()
        # Google запрещает OAuth внутри WebView, поэтому в APK кнопку не показываем.
        if "neexandroid" in ua:
            providers["google"] = False
        return providers

    def auth_success(self, result: dict, *, extra: dict | None = None, status: int = 200) -> None:
        auth = auth_service()
        cookie = self.cookie(CSRF_COOKIE)
        csrf = cookie if cookie and len(cookie) >= 24 else auth.csrf_token("")
        payload = {"ok": True, **(extra or {}), **result}
        payload.setdefault("user", None)
        payload["csrf"] = csrf
        payload["providers"] = self.auth_providers()
        cookies = [auth.csrf_cookie(csrf)]
        token = result.get("token")
        if token:
            cookies.insert(0, auth.session_cookie(token))
            payload.pop("token", None)
        self.send_json(payload, status=status, cookies=cookies)

    def send_redirect(self, location: str, cookies: list[str] | None = None) -> None:
        self.send_response(HTTPStatus.SEE_OTHER)
        self.send_header("Location", location)
        self.send_header("Cache-Control", "no-store")
        if cookies:
            for item in cookies:
                self.send_header("Set-Cookie", item)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def handle_auth_api(self, path: str, query: dict) -> None:
        auth = auth_service()
        method = self.command
        head_only = method == "HEAD"
        ip = self.client_ip()
        ua = self.headers.get("User-Agent") or ""

        if path == "/api/auth/me" and method == "GET":
            token = self.cookie(SESSION_COOKIE)
            user, csrf, new_csrf = auth.me(token, self.cookie(CSRF_COOKIE))
            cookies = []
            if user and token:
                # Каждый заход продлевает вход ещё на SESSION_DAYS дней.
                cookies.append(auth.session_cookie(token))
            if new_csrf:
                cookies.append(auth.csrf_cookie(csrf))
            self.send_json(
                {
                    "ok": True,
                    "user": user,
                    "csrf": csrf,
                    "providers": self.auth_providers(),
                    "online": auth.presence_payload()["online"],
                },
                cookies=cookies,
            )
            return

        if path == "/api/auth/register" and method == "POST":
            payload = self.read_json_body()
            result = auth.register(
                str(payload.get("email") or ""),
                str(payload.get("password") or ""),
                str(payload.get("display_name") or ""),
                ip,
                ua,
                str(payload.get("username") or ""),
            )
            self.auth_success(result, status=201)
            return

        if path == "/api/auth/login" and method == "POST":
            payload = self.read_json_body()
            result = auth.login(
                str(payload.get("email") or ""),
                str(payload.get("password") or ""),
                ip,
                ua,
            )
            self.auth_success(result)
            return

        if path == "/api/auth/username" and method == "POST":
            self.require_csrf()
            user = auth.current_user(self.cookie(SESSION_COOKIE))
            if not user:
                raise AuthError("Войди в аккаунт", 401, "auth_required")
            payload = self.read_json_body()
            result = auth.set_username(user["id"], str(payload.get("username") or ""), ip, ua)
            self.send_json({"ok": True, **result})
            return

        if path == "/api/auth/username/check" and method == "GET":
            raw = (query.get("username") or [""])[0]
            self.send_json({"ok": True, **auth.username_status(raw)})
            return

        if path == "/api/auth/profile" and method == "POST":
            self.require_csrf()
            user = auth.current_user(self.cookie(SESSION_COOKIE))
            if not user:
                raise AuthError("Войди в аккаунт", 401, "auth_required")
            payload = self.read_json_body()
            result = auth.update_profile(
                user["id"],
                str(payload.get("display_name") or ""),
                str(payload.get("bio") or ""),
                str(payload.get("status_text") or ""),
                payload.get("avatar"),
                ip,
                ua,
            )
            self.send_json({"ok": True, **result})
            return

        if path == "/api/auth/logout" and method == "POST":
            self.require_csrf()
            auth.revoke_session(self.cookie(SESSION_COOKIE))
            self.send_json(
                {"ok": True, "user": None},
                cookies=[
                    clear_cookie(SESSION_COOKIE, secure=auth.secure_cookies),
                    clear_cookie(CSRF_COOKIE, secure=auth.secure_cookies),
                ],
            )
            return

        if path == "/api/auth/verify-email" and method == "GET":
            raw_token = (query.get("token") or [""])[0]
            wants_json = "application/json" in (self.headers.get("Accept") or "")
            try:
                result = auth.verify_email(raw_token, ip, ua)
                if wants_json:
                    self.send_json({"ok": True, **result})
                else:
                    self.send_redirect("/?auth=email_verified")
            except AuthError as exc:
                if wants_json:
                    self.send_json({"error": exc.message, "code": exc.code}, status=exc.status)
                else:
                    self.send_redirect("/?auth=verify_failed")
            return

        if path == "/api/auth/verify-email" and method == "POST":
            payload = self.read_json_body()
            result = auth.verify_email(str(payload.get("token") or ""), ip, ua)
            self.send_json({"ok": True, **result})
            return

        if path == "/api/auth/verify-email/resend" and method == "POST":
            self.require_csrf()
            user = auth.current_user(self.cookie(SESSION_COOKIE))
            if not user:
                raise AuthError("Войди в аккаунт", 401, "auth_required")
            result = auth.resend_verification(user["id"], ip, ua)
            self.send_json(result)
            return

        if path == "/api/auth/forgot-password" and method == "POST":
            payload = self.read_json_body()
            self.send_json(auth.forgot_password(str(payload.get("email") or ""), ip, ua))
            return

        if path == "/api/auth/reset-password" and method == "POST":
            payload = self.read_json_body()
            self.send_json(
                auth.reset_password(
                    str(payload.get("token") or ""),
                    str(payload.get("password") or ""),
                    ip,
                    ua,
                )
            )
            return

        if path == "/api/auth/phone/start" and method == "POST":
            payload = self.read_json_body()
            self.send_json(auth.phone_start(str(payload.get("phone") or ""), ip))
            return

        if path == "/api/auth/phone/verify" and method == "POST":
            payload = self.read_json_body()
            result = auth.phone_verify(
                str(payload.get("challenge_id") or ""),
                str(payload.get("code") or ""),
                ip,
                ua,
            )
            self.auth_success(result)
            return

        if path == "/api/auth/google/start" and method == "GET":
            try:
                self.send_redirect(auth.google_start())
            except AuthError:
                self.send_redirect("/?auth=google_unavailable")
            return

        if path == "/api/auth/google/callback" and method == "GET":
            code = (query.get("code") or [""])[0]
            state = (query.get("state") or [""])[0]
            try:
                result = auth.google_callback(code, state, ip, ua)
            except AuthError:
                self.send_redirect("/?auth=google_failed")
                return
            csrf = auth.csrf_token("")
            self.send_redirect(
                "/?auth=google_ok",
                cookies=[auth.session_cookie(result["token"]), auth.csrf_cookie(csrf)],
            )
            return

        if path == "/api/presence" and method == "GET":
            self.send_json(auth.presence_payload())
            return

        if path == "/api/presence/ping" and method in ("POST", "GET"):
            if not rate_limit_local("presence:" + self.client_ip(), 30, 60):
                self.send_json({"ok": True, "limited": True})
                return
            payload, signed, new_cookie = auth.presence_ping(
                self.cookie(SESSION_COOKIE),
                self.cookie(VISITOR_COOKIE),
                ip,
            )
            cookies = [auth.visitor_cookie(signed)] if new_cookie else None
            self.send_json(payload, cookies=cookies)
            return

        if path == "/api/playlist" and method == "GET":
            user = auth.current_user(self.cookie(SESSION_COOKIE))
            available = {track["id"] for track in get_tracks()}
            saved = auth.playlist_ids(self.cookie(SESSION_COOKIE)) if user else []
            self.send_json(
                {
                    "ok": True,
                    "authenticated": bool(user),
                    "track_ids": [track_id for track_id in saved if track_id in available],
                }
            )
            return

        if path == "/api/playlist/toggle" and method == "POST":
            self.require_csrf()
            payload = self.read_json_body()
            track_id = str(payload.get("track_id") or "")
            if track_id and not find_track(track_id):
                raise AuthError("Трек не найден", 404, "track_not_found")
            self.send_json(
                auth.playlist_toggle(self.cookie(SESSION_COOKIE), track_id, ip)
            )
            return

        if path == "/api/playlist/import" and method == "POST":
            self.require_csrf()
            import imported_playlists
            payload = self.read_json_body()
            result = imported_playlists.import_playlist(
                str(payload.get("url") or ""),
                self.cookie(SESSION_COOKIE),
                ip,
                limit=payload.get("limit", 50),
                app_module=sys.modules[__name__],
            )
            extra_headers = {}
            if result.get("retry_after"):
                extra_headers["Retry-After"] = str(result["retry_after"])
            self.send_json(result, status=result.get("status", 200), headers=extra_headers)
            return

        if path.startswith("/api/playlist/imported"):
            import imported_playlists

            def imported_user_id() -> str:
                current = auth.current_user(self.cookie(SESSION_COOKIE))
                if not current:
                    raise AuthError("Войди в аккаунт, чтобы работать с плейлистами", 401, "auth_required")
                return str(current["id"])

            def send_import_result(result: dict) -> None:
                headers = {}
                if result.get("retry_after"):
                    headers["Retry-After"] = str(result["retry_after"])
                self.send_json(result, status=result.get("status", 200), headers=headers)

            if path == "/api/playlist/imported" and method == "GET":
                uid = imported_user_id()
                result = imported_playlists.list_playlists(sys.modules[__name__], uid)
                result["legacyCandidates"] = imported_playlists.collect_legacy_candidates(
                    sys.modules[__name__], auth, self.cookie(SESSION_COOKIE), uid
                )
                try:
                    result["cleanup"] = imported_playlists.cleanup(
                        sys.modules[__name__], auth, self.cookie(SESSION_COOKIE), ip, uid
                    )
                    if result["cleanup"].get("migratedCount"):
                        result = imported_playlists.list_playlists(sys.modules[__name__], uid)
                        result["legacyCandidates"] = imported_playlists.collect_legacy_candidates(
                            sys.modules[__name__], auth, self.cookie(SESSION_COOKIE), uid
                        )
                        result["cleanup"] = {"ok": True, "migratedCount": 0}
                except Exception as exc:
                    log(f"Не удалось очистить старые импорты: {str(exc)[:200]}")
                self.send_json(result)
                return
            if path.startswith("/api/playlist/imported/audio/") and method in ("GET", "HEAD"):
                uid = imported_user_id()
                found = imported_playlists.audio_path(
                    sys.modules[__name__], uid, path.rsplit("/", 1)[-1]
                )
                if not found:
                    self.send_error(404)
                    return
                audio_path, audio_ext = found
                self.stream_file(audio_path, audio_ext, head_only)
                return
            if path.startswith("/api/playlist/imported/") and method == "GET":
                uid = imported_user_id()
                send_import_result(imported_playlists.get_playlist(
                    sys.modules[__name__], uid, path.rsplit("/", 1)[-1]
                ))
                return
            if path == "/api/playlist/imported/import" and method == "POST":
                self.require_csrf()
                payload = self.read_json_body()
                send_import_result(imported_playlists.import_playlist(
                    str(payload.get("url") or ""),
                    self.cookie(SESSION_COOKIE), ip,
                    limit=payload.get("limit", 50),
                    app_module=sys.modules[__name__],
                ))
                return
            if path == "/api/playlist/imported/reimport" and method == "POST":
                self.require_csrf()
                payload = self.read_json_body()
                send_import_result(imported_playlists.reimport_playlist(
                    sys.modules[__name__], auth, self.cookie(SESSION_COOKIE), ip,
                    str(payload.get("id") or ""),
                    str(payload.get("url") or ""),
                    limit=payload.get("limit", 50),
                ))
                return
            if path == "/api/playlist/imported/delete" and method == "POST":
                self.require_csrf()
                payload = self.read_json_body()
                send_import_result(imported_playlists.delete_playlist(
                    sys.modules[__name__], imported_user_id(), str(payload.get("id") or "")
                ))
                return
            if path == "/api/playlist/imported/link" and method == "POST":
                self.require_csrf()
                payload = self.read_json_body()
                send_import_result(imported_playlists.link_downloaded_track(
                    sys.modules[__name__], imported_user_id(),
                    str(payload.get("playlistId") or ""),
                    str(payload.get("trackId") or ""),
                    str(payload.get("downloadedTrackId") or ""),
                ))
                return
            if path == "/api/playlist/imported/play" and method == "POST":
                self.require_csrf()
                current = auth.current_user(self.cookie(SESSION_COOKIE))
                if not current:
                    raise AuthError("Войди в аккаунт, чтобы слушать плейлист", 401, "auth_required")
                payload = self.read_json_body()
                uid_value = str(current["id"])
                resolved = imported_playlists.resolve_play_track(
                    sys.modules[__name__], uid_value,
                    str(payload.get("playlistId") or ""),
                    str(payload.get("trackId") or ""),
                )
                if not resolved.get("ok"):
                    send_import_result(resolved)
                    return
                track = resolved["track"]
                job = create_job(
                    {
                        "url": track.get("source_url") or "",
                        "title": track.get("title") or "",
                        "artist": track.get("artist") or "",
                    },
                    uid_value,
                    scope="playlist",
                    playlist_id=str(payload.get("playlistId") or ""),
                    imported_id=str(payload.get("trackId") or ""),
                    thumbnail=str(track.get("thumbnail") or ""),
                )
                self.send_json({"job": job}, status=202)
                return
            if path == "/api/playlist/imported/cleanup" and method == "POST":
                self.require_csrf()
                send_import_result(imported_playlists.cleanup(
                    sys.modules[__name__], auth, self.cookie(SESSION_COOKIE), ip, imported_user_id()
                ))
                return
            if path == "/api/playlist/imported/migrate" and method == "POST":
                self.require_csrf()
                send_import_result(imported_playlists.migrate_legacy(
                    sys.modules[__name__], auth, self.cookie(SESSION_COOKIE), ip, imported_user_id()
                ))
                return

        if path == "/api/chat/list" and method == "GET":
            self.send_json(auth.chat_list(self.cookie(SESSION_COOKIE)))
            return

        if path == "/api/chat/search" and method == "GET":
            self.send_json(auth.chat_search(
                self.cookie(SESSION_COOKIE),
                (query.get("q") or [""])[0],
            ))
            return

        if path == "/api/chat/thread" and method == "GET":
            self.send_json(auth.chat_thread(
                self.cookie(SESSION_COOKIE),
                (query.get("username") or [""])[0],
            ))
            return

        if path == "/api/chat/send" and method == "POST":
            self.require_csrf()
            payload = self.read_json_body()
            kind = "track" if str(payload.get("kind") or "") == "track" else "text"
            track_id = str(payload.get("track_id") or "")
            if kind == "track" and (not track_id or not find_track(track_id)):
                raise AuthError("Трек не найден", 404, "track_not_found")
            self.send_json(auth.chat_send(
                self.cookie(SESSION_COOKIE),
                str(payload.get("username") or ""),
                str(payload.get("body") or ""),
                ip,
                kind,
                track_id,
                str(payload.get("reply_to") or ""),
            ))
            return

        if path == "/api/chat/typing" and method == "POST":
            self.require_csrf()
            payload = self.read_json_body()
            self.send_json(auth.chat_typing(
                self.cookie(SESSION_COOKIE),
                str(payload.get("username") or ""),
            ))
            return

        if path == "/api/chat/react" and method == "POST":
            self.require_csrf()
            payload = self.read_json_body()
            self.send_json(auth.chat_react(
                self.cookie(SESSION_COOKIE),
                str(payload.get("username") or ""),
                str(payload.get("message_id") or ""),
                str(payload.get("emoji") or ""),
            ))
            return

        if path == "/api/chat/edit" and method == "POST":
            self.require_csrf()
            payload = self.read_json_body()
            self.send_json(auth.chat_edit(
                self.cookie(SESSION_COOKIE),
                str(payload.get("username") or ""),
                str(payload.get("message_id") or ""),
                str(payload.get("body") or ""),
            ))
            return

        if path == "/api/chat/delete" and method == "POST":
            self.require_csrf()
            payload = self.read_json_body()
            self.send_json(auth.chat_delete(
                self.cookie(SESSION_COOKIE),
                str(payload.get("username") or ""),
                str(payload.get("message_id") or ""),
                str(payload.get("mode") or "both"),
            ))
            return

        if path == "/api/chat/clear" and method == "POST":
            self.require_csrf()
            payload = self.read_json_body()
            self.send_json(auth.chat_clear(
                self.cookie(SESSION_COOKIE),
                str(payload.get("username") or ""),
            ))
            return

        if path == "/api/chat/gifts" and method == "GET":
            self.send_json(auth.chat_gifts(
                self.cookie(SESSION_COOKIE),
                (query.get("username") or [""])[0],
            ))
            return

        if path == "/api/shop/state" and method == "GET":
            data = auth.shop_state(self.cookie(SESSION_COOKIE))
            csrf_cookie = self.cookie(CSRF_COOKIE)
            csrf = auth.csrf_token(csrf_cookie)
            data["csrf"] = csrf
            cookies = [auth.csrf_cookie(csrf)] if csrf != csrf_cookie else None
            self.send_json(data, cookies=cookies)
            return

        if path == "/api/shop/buy" and method == "POST":
            self.require_csrf()
            payload = self.read_json_body()
            self.send_json(auth.shop_buy(
                self.cookie(SESSION_COOKIE),
                str(payload.get("id") or ""),
                ip,
            ))
            return

        if path == "/api/shop/equip" and method == "POST":
            self.require_csrf()
            payload = self.read_json_body()
            self.send_json(auth.shop_equip(
                self.cookie(SESSION_COOKIE),
                str(payload.get("id") or ""),
                bool(payload.get("equip", True)),
                ip,
            ))
            return

        if path == "/api/shop/gift" and method == "POST":
            self.require_csrf()
            payload = self.read_json_body()
            self.send_json(auth.shop_gift(
                self.cookie(SESSION_COOKIE),
                str(payload.get("username") or ""),
                str(payload.get("id") or ""),
                str(payload.get("note") or ""),
                ip,
                payload.get("qty", 1),
            ))
            return

        if path == "/api/shop/gift/self" and method == "POST":
            self.require_csrf()
            payload = self.read_json_body()
            self.send_json(auth.shop_gift_self(
                self.cookie(SESSION_COOKIE),
                str(payload.get("id") or ""),
                ip,
                payload.get("qty", 1),
            ))
            return

        if path == "/api/shop/task" and method == "POST":
            self.require_csrf()
            payload = self.read_json_body()
            self.send_json(auth.shop_task_claim(
                self.cookie(SESSION_COOKIE),
                str(payload.get("id") or ""),
                ip,
            ))
            return

        if (path.startswith("/api/auth/") or path.startswith("/api/presence")
                or path.startswith("/api/playlist") or path.startswith("/api/chat")
                or path.startswith("/api/shop")):
            self.send_json({"error": "Неизвестный запрос"}, status=404)
            return
        self.send_error(404)

    def read_json_body(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except Exception:
            length = 0
        if length <= 0 or length > 2 * 1024 * 1024:
            raise ValueError("Некорректный запрос")
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            raise ValueError("Некорректный JSON")
        if not isinstance(data, dict):
            raise ValueError("Некорректный JSON")
        return data

    def handle_upload(self, raw_name: str, title: str, artist: str, owner_id: str = "") -> None:
        name = os.path.basename(raw_name.replace("\\", "/"))[:240]
        if not name or not filename_ext(name):
            raise ValueError("Выбери аудиофайл")
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except Exception:
            length = 0
        if length <= 0:
            raise ValueError("Пустой файл")
        if length > MAX_UPLOAD_BYTES:
            self.send_json({"error": "Файл больше 500 МБ"}, status=413)
            return
        temp_path = TMP_DIR / ("upload-" + uid() + filename_ext(name))
        received = 0
        try:
            with temp_path.open("wb") as fh:
                while received < length:
                    chunk = self.rfile.read(min(1024 * 1024, length - received))
                    if not chunk:
                        break
                    fh.write(chunk)
                    received += len(chunk)
            if received <= 0:
                raise ValueError("Пустой файл")
            if received != length:
                raise ValueError("Файл загружен не полностью. Повтори попытку.")
            track = import_uploaded_file(name, title, artist, temp_path, self.headers.get("Content-Type") or "", owner_id)
        except Exception:
            try:
                temp_path.unlink()
            except Exception:
                pass
            raise
        self.send_json({"track": track}, status=201)

    def serve_static(self, path: Path, head_only: bool = False) -> None:
        try:
            resolved = path.resolve()
            if not resolved.is_relative_to(BASE_DIR.resolve()):
                self.send_error(403)
                return
            if not resolved.is_file():
                self.send_error(404)
                return
            data = resolved.read_bytes()
        except Exception:
            self.send_error(404)
            return
        ext = resolved.suffix.lower()
        content_type = MIME_OVERRIDES.get(ext) or mimetypes.guess_type(str(resolved))[0] or "application/octet-stream"
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store" if ext in (".html", ".js", ".css") else "public, max-age=3600")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if not head_only:
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionAbortedError):
                pass

    def serve_audio(self, track_id: str, head_only: bool = False) -> None:
        track = find_track(track_id)
        if not track:
            self.send_error(404)
            return
        path = MEDIA_DIR / str(track.get("file") or "")
        if not path.is_file():
            self.send_error(404)
            return
        self.stream_file(path, track.get("ext") or path.suffix, head_only)

    def serve_cover(self, track_id: str, head_only: bool = False) -> None:
        track = find_track(track_id)
        if not track:
            self.send_error(404)
            return
        path = find_cover(track)
        if not path:
            self.send_error(404)
            return
        try:
            data = path.read_bytes()
        except Exception:
            self.send_error(404)
            return
        ext = path.suffix.lower()
        content_type = MIME_OVERRIDES.get(ext) or mimetypes.guess_type(str(path))[0] or "image/jpeg"
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "public, max-age=86400")
        self.end_headers()
        if not head_only:
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionAbortedError):
                pass

    def serve_thumb(self, remote: str, head_only: bool = False) -> None:
        if not remote:
            self.send_error(404)
            return
        parsed = urllib.parse.urlparse(remote)
        host = (parsed.hostname or "").lower().rstrip(".")
        domains = ("ytimg.com", "ggpht.com", "sndcdn.com", "rtbcdn.ru",
                   "archive.org", "googleusercontent.com")
        allowed = any(host == domain or host.endswith("." + domain) for domain in domains)
        if parsed.scheme != "https" or not allowed or not is_public_host(host):
            self.send_error(403)
            return
        digest = hashlib.sha1(remote.encode("utf-8")).hexdigest()
        cache_path = THUMB_DIR / (digest + ".img")
        content_type = "image/jpeg"
        if cache_path.is_file():
            data = cache_path.read_bytes()
            try:
                content_type = (cache_path.with_suffix(".type").read_text()).strip() or content_type
            except Exception:
                pass
        else:
            try:
                data, content_type = fetch_bytes(remote, timeout=12, limit=4 * 1024 * 1024)
            except Exception:
                self.send_error(404)
                return
            if content_type not in {"image/jpeg", "image/png", "image/webp", "image/gif"}:
                self.send_error(415)
                return
            try:
                cache_path.write_bytes(data)
                cache_path.with_suffix(".type").write_text(content_type)
            except Exception:
                pass
        if content_type not in {"image/jpeg", "image/png", "image/webp", "image/gif"}:
            self.send_error(415)
            return
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Disposition", "attachment")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "public, max-age=86400")
        self.end_headers()
        if not head_only:
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionAbortedError):
                pass

    def stream_file(self, path: Path, ext: str, head_only: bool = False) -> None:
        try:
            size = path.stat().st_size
        except Exception:
            self.send_error(404)
            return
        content_type = MIME_OVERRIDES.get(sanitize_ext(ext)) or MIME_OVERRIDES.get(path.suffix.lower()) or mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        start = 0
        end = size - 1
        status = 200
        range_header = self.headers.get("Range")
        if range_header:
            match = re.match(r"bytes=(\d*)-(\d*)", range_header.strip())
            if match:
                start_s, end_s = match.group(1), match.group(2)
                if start_s:
                    start = int(start_s)
                    if end_s:
                        end = min(int(end_s), size - 1)
                elif end_s:
                    suffix = int(end_s)
                    start = max(0, size - suffix)
                    end = size - 1
                if start >= size or start > end:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                status = 206
        length = max(0, end - start + 1)
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        if head_only:
            return
        try:
            with path.open("rb") as fh:
                fh.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = fh.read(min(256 * 1024, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
        except (BrokenPipeError, ConnectionAbortedError):
            pass

    def send_json(
        self,
        payload: dict,
        status: int = 200,
        cookies: list[str] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            for key, value in (headers or {}).items():
                self.send_header(key, value)
            for item in cookies or []:
                if item:
                    self.send_header("Set-Cookie", item)
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionAbortedError):
            pass


def stats_for(tracks: list[dict]) -> dict:
    total = sum(float(t.get("duration") or 0) for t in tracks)
    size = sum(safe_int(t.get("size")) for t in tracks)
    return {"count": len(tracks), "duration": total, "size": size}


class NeexServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False


# --------------------------------------------------------------------------
# Запуск
# --------------------------------------------------------------------------

def ping_existing(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ping", timeout=1.2) as response:
            data = json.loads(response.read().decode("utf-8"))
            return data.get("app") == "neex"
    except Exception:
        return False


def find_browser() -> list[str] | None:
    candidates = [
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Microsoft/Edge/Application/msedge.exe",
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Microsoft/Edge/Application/msedge.exe",
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Google/Chrome/Application/chrome.exe",
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Google/Chrome/Application/chrome.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/Opera/opera.exe",
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "BraveSoftware/Brave-Browser/Application/brave.exe",
    ]
    for path in candidates:
        if path.is_file():
            return [str(path)]
    return None


def open_app_window(port: int) -> None:
    url = f"http://127.0.0.1:{port}/"
    browser = find_browser()
    try:
        if browser:
            profile_dir = BROWSER_DIR
            profile_dir.mkdir(parents=True, exist_ok=True)
            args = browser + [
                f"--app={url}",
                "--window-size=1440,940",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-features=msEdgeSidebarV2,msEdgeVerticalTabs",
                f"--user-data-dir={profile_dir}",
            ]
            subprocess.Popen(args, close_fds=True, **subprocess_kwargs())
            return
    except Exception as exc:
        log(f"Не удалось открыть Edge/Chrome: {exc}")
    try:
        import webbrowser

        webbrowser.open(url)
    except Exception as exc:
        log(f"Не удалось открыть браузер: {exc}")


def shutdown_server() -> None:
    if SHUTTING_DOWN.is_set():
        return
    SHUTTING_DOWN.set()
    log("Завершение работы сервера")
    try:
        if SERVER is not None:
            threading.Thread(target=SERVER.shutdown, daemon=True).start()
    except Exception:
        pass


def heartbeat_watchdog() -> None:
    while not SHUTTING_DOWN.is_set():
        time.sleep(8)
        try:
            if CLIENT_SEEN and (now() - LAST_SEEN) > 170 and active_jobs_count() == 0:
                log("Окно приложения закрыто — завершаю работу.")
                shutdown_server()
                return
        except Exception:
            pass


def show_fatal(message: str) -> None:
    log(message)
    try:
        if os.name == "nt" and sys.stdout is None:
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, message, "Neex", 0x10)
    except Exception:
        pass


def main() -> int:
    global SERVER
    parser = argparse.ArgumentParser(description="Neex — локальный музыкальный плеер")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    prepare_persistent_dirs()
    load_library()
    try:
        import playlist_import
        playlist_import.rehydrate()
    except Exception as exc:
        log(f"Не удалось восстановить импортированные треки: {exc}")
    log(f"Запуск Neex {APP_VERSION}; треков: {len(TRACKS)}; yt-dlp: {bool(yt_dlp)}; ffmpeg: {bool(FFMPEG)}")
    try:
        auth_service()
    except Exception as exc:
        log(f"ВНИМАНИЕ: аккаунты недоступны: {exc}")

    serve_remote = remote_allowed()
    default_port = safe_int(os.environ.get("PORT"), DEFAULT_PORT)
    if "PORT" in os.environ:
        args.port = default_port
    host = (os.environ.get("NEEX_HOST") or ("0.0.0.0" if serve_remote else "127.0.0.1")).strip()
    if serve_remote:
        args.no_browser = True

    if yt_dlp is None:
        log("ВНИМАНИЕ: yt-dlp не найден. Скачивание из интернета недоступно.")
    if FFMPEG is None:
        log("ВНИМАНИЕ: ffmpeg не найден. Аудио может сохраняться в исходном контейнере.")

    # Если Neex уже запущен — просто открываем его окно.
    if not serve_remote and ping_existing(args.port):
        log("Neex уже запущен, открываю окно.")
        if not args.no_browser:
            open_app_window(args.port)
        return 0

    server = None
    port = None
    candidates = [args.port] if serve_remote else range(args.port, min(args.port + MAX_PORT_TRIES, 65535))
    for candidate in candidates:
        try:
            server = NeexServer((host, candidate), NeexHandler)
            port = candidate
            break
        except OSError:
            if not serve_remote and ping_existing(candidate):
                if not args.no_browser:
                    open_app_window(candidate)
                return 0
            continue
    if server is None or port is None:
        show_fatal("Не удалось найти свободный порт для Neex.")
        return 1

    SERVER = server
    log(f"Сервер слушает http://{host}:{port}/" + (" (сетевой режим)" if serve_remote else ""))
    if not args.no_browser:
        threading.Timer(0.5, open_app_window, args=(port,)).start()
    if not serve_remote:
        threading.Thread(target=heartbeat_watchdog, daemon=True, name="neex-watchdog").start()
    try:
        server.serve_forever(poll_interval=0.4)
    except KeyboardInterrupt:
        pass
    finally:
        try:
            server.server_close()
        except Exception:
            pass
        log("Neex остановлен")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception:
        show_fatal("Не удалось запустить Neex:\n\n" + traceback.format_exc())
        raise SystemExit(1)
