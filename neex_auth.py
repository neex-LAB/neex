#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Аккаунты, сессии и онлайн-присутствие Neex.

Модуль намеренно не зависит от HTTP-сервера: app.py передаёт сюда данные
запроса, а модуль возвращает JSON-совместимые словари и cookie-строки.
Так локальное приложение и будущий хостинг используют одну и ту же логику.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import os
import re
import secrets
import smtplib
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path
from typing import Any, Iterator

from email_validator import EmailNotValidError, validate_email
from phonenumbers import (
    NumberParseException,
    format_number,
    is_valid_number,
    parse as parse_phone,
    PhoneNumberFormat,
)
from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    create_engine,
    delete,
    event,
    func,
    inspect,
    or_,
    select,
    text,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker, Session as OrmSession
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

try:
    from argon2.exceptions import VerificationError
except Exception:  # pragma: no cover - разные версии argon2-cffi
    VerificationError = Exception  # type: ignore[assignment]


APP_NAME = "Neex"
SESSION_COOKIE = "neex_session"
CSRF_COOKIE = "neex_csrf"
VISITOR_COOKIE = "neex_vid"
SESSION_DAYS = 180
SESSION_RENEW_DAYS = 30
PHONE_CODE_TTL = 300
PHONE_MAX_ATTEMPTS = 5
ONLINE_WINDOW = 70
DEFAULT_SMS_TEXT = "Neex: код {code}. Никому не сообщай. Действует 5 минут."
USERNAME_MIN = 4
USERNAME_MAX = 32
USERNAME_RE = re.compile(r"^\w+$", re.UNICODE)

# ------------------------------------------------------------------ магазин
# Каталог хранится на сервере: цены и награды нельзя подменить из браузера.
SHOP_COSMETICS: list[dict[str, Any]] = [
    {"id": "ring_blood", "type": "ring", "name": "Багровое кольцо", "desc": "Глубокий красный контур вокруг аватара.", "price": 120, "cls": "cos-ring-blood"},
    {"id": "ring_ice", "type": "ring", "name": "Иней", "desc": "Холодное голубое свечение.", "price": 90, "cls": "cos-ring-ice"},
    {"id": "ring_gold", "type": "ring", "name": "Золото", "desc": "Тёплый золотой обод.", "price": 200, "cls": "cos-ring-gold"},
    {"id": "ring_neon", "type": "ring", "name": "Неон", "desc": "Фиолетовый пульс вокруг аватара.", "price": 160, "cls": "cos-ring-neon"},
    {"id": "badge_ghost", "type": "badge", "name": "Призрак", "desc": "Метка GHOST рядом с ником.", "price": 80, "cls": "cos-badge-ghost", "text": "GHOST"},
    {"id": "badge_noir", "type": "badge", "name": "Нуар", "desc": "Строгий чёрно-белый бейдж NOIR.", "price": 140, "cls": "cos-badge-noir", "text": "NOIR"},
    {"id": "badge_star", "type": "badge", "name": "Звезда", "desc": "Золотая метка STAR.", "price": 220, "cls": "cos-badge-star", "text": "STAR"},
    {"id": "theme_ash", "type": "theme", "name": "Пепел", "desc": "Серый градиент в профиле.", "price": 150, "cls": "cos-theme-ash"},
    {"id": "theme_rose", "type": "theme", "name": "Роза", "desc": "Багровый градиент в профиле.", "price": 180, "cls": "cos-theme-rose"},
    # Лимитированные дропы: доступны только в свою неделю.
    {"id": "ring_ember", "type": "ring", "name": "Тлеющий", "desc": "Раскалённый контур для тех, кто не остывает.", "price": 240, "cls": "cos-ring-ember", "limited": "drop"},
    {"id": "badge_eclipse", "type": "badge", "name": "Затмение", "desc": "Тёмная метка с белым ободом.", "price": 260, "cls": "cos-badge-eclipse", "text": "ECL", "limited": "drop"},
    {"id": "ring_void", "type": "ring", "name": "Пустота", "desc": "Глубокий фиолетовый разлом вокруг аватара.", "price": 300, "cls": "cos-ring-void", "limited": "drop"},
    {"id": "badge_crown", "type": "badge", "name": "Корона", "desc": "Золотая метка для избранных.", "price": 320, "cls": "cos-badge-crown", "text": "CROWN", "limited": "drop"},
]
SHOP_TASKS: list[dict[str, Any]] = [
    {"id": "welcome", "name": "Первый шаг", "desc": "Приветственный бонус за вход в магазин.", "reward": 100},
    {"id": "daily", "name": "Ежедневный вход", "desc": "Заходи в Neex каждый день.", "reward": 10, "daily": True},
    {"id": "username", "name": "Свой юзернейм", "desc": "Задай юзернейм в профиле.", "reward": 40},
    {"id": "email", "name": "Почта подтверждена", "desc": "Подтверди адрес почты.", "reward": 50},
    {"id": "playlist", "name": "Первая коллекция", "desc": "Добавь трек в свой плейлист.", "reward": 40},
    {"id": "message", "name": "Не молчи", "desc": "Отправь первое сообщение в Neex.", "reward": 60},
]
COSMETIC_BY_ID = {item["id"]: item for item in SHOP_COSMETICS}
SHOP_TYPES = {"ring": "Кольцо", "badge": "Бейдж", "theme": "Тема"}
SHOP_SLOTS = ("ring", "badge", "theme")
# Дропы меняются раз в неделю: две пары, которые чередуются.
SHOP_DROPS = [
    ["ring_ember", "badge_eclipse"],
    ["ring_void", "badge_crown"],
]
# Подарки — отдельный каталог: дарить можно только то, что здесь есть.
SHOP_GIFTS: list[dict[str, Any]] = [
    {
        "id": "vinyl_neex",
        "type": "vinyl",
        "name": "Пластинка «Neex»",
        "desc": "Оригинальная пресс-форма Neex. Чёрный фон, тишина внутри.",
        "price": 1000,
        "cls": "cos-vinyl",
        "limit": 100000,
    },
]
GIFT_BY_ID = {item["id"]: item for item in SHOP_GIFTS}
CHAT_REACTIONS = ("❤️", "🔥", "😂", "👻", "🖤")


def cosmetics_public(equipped: dict | None) -> list[dict]:
    """Превращает {слот: id} в готовый для интерфейса список."""
    items: list[dict] = []
    if not isinstance(equipped, dict):
        return items
    for slot in SHOP_SLOTS:
        item = COSMETIC_BY_ID.get(equipped.get(slot) or "")
        if item and item["type"] == slot:
            items.append({key: item[key] for key in ("id", "type", "name", "cls", "text") if key in item})
    return items


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def iso(value: datetime | None) -> str | None:
    if not value:
        return None
    return value.replace(tzinfo=timezone.utc).isoformat().replace("+00:00", "Z")


def _load_env(path: Path) -> None:
    if not path.is_file():
        return
    try:
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = value
    except Exception:
        pass


def _bool_env(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _random_token(size: int = 32) -> str:
    return secrets.token_urlsafe(size)


def _cookie_header(
    name: str,
    value: str,
    max_age: int,
    *,
    http_only: bool = True,
    secure: bool = False,
    same_site: str = "Lax",
) -> str:
    parts = [
        f"{name}={urllib.parse.quote(value, safe='')}",
        "Path=/",
        f"Max-Age={max(0, int(max_age))}",
        f"SameSite={same_site}",
    ]
    if http_only:
        parts.append("HttpOnly")
    if secure:
        parts.append("Secure")
    if max_age <= 0:
        parts.append("Expires=Thu, 01 Jan 1970 00:00:00 GMT")
    return "; ".join(parts)


def clear_cookie(name: str, secure: bool = False) -> str:
    return _cookie_header(name, "", 0, secure=secure)


def cookie_value(cookie_header: str, name: str) -> str:
    if not cookie_header:
        return ""
    for chunk in cookie_header.split(";"):
        if "=" not in chunk:
            continue
        key, value = chunk.split("=", 1)
        if key.strip() == name:
            try:
                return urllib.parse.unquote(value.strip())
            except Exception:
                return value.strip()
    return ""


class AuthError(Exception):
    def __init__(self, message: str, status: int = 400, code: str = "auth_error"):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: uuid.uuid4().hex)
    email: Mapped[str | None] = mapped_column(String(320), unique=True, index=True)
    email_verified_at: Mapped[datetime | None] = mapped_column(DateTime)
    phone: Mapped[str | None] = mapped_column(String(24), unique=True, index=True)
    phone_verified_at: Mapped[datetime | None] = mapped_column(DateTime)
    password_hash: Mapped[str | None] = mapped_column(Text)
    username: Mapped[str | None] = mapped_column(String(32))
    display_name: Mapped[str] = mapped_column(String(80), default="Слушатель")
    avatar_url: Mapped[str | None] = mapped_column(Text)
    bio: Mapped[str | None] = mapped_column(String(200))
    status_text: Mapped[str | None] = mapped_column(String(80))
    role: Mapped[str] = mapped_column(String(20), default="user")
    status: Mapped[str] = mapped_column(String(20), default="active")
    coins: Mapped[int] = mapped_column(Integer, default=0)
    equipped: Mapped[dict | None] = mapped_column("equipped_cosmetics", JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime)


# Юзернейм уникален без учёта регистра: Neex и neex — один и тот же ник.
Index("ux_users_username_lower", func.lower(User.username), unique=True)


class Identity(Base):
    __tablename__ = "identities"
    __table_args__ = (UniqueConstraint("provider", "provider_user_id", name="uq_identity_provider_user"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: uuid.uuid4().hex)
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True)
    provider: Mapped[str] = mapped_column(String(30))
    provider_user_id: Mapped[str] = mapped_column(String(255))
    provider_email: Mapped[str | None] = mapped_column(String(320))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class LoginSession(Base):
    __tablename__ = "sessions"
    __table_args__ = (Index("ix_sessions_user_expires", "user_id", "expires_at"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: uuid.uuid4().hex)
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    user_agent: Mapped[str | None] = mapped_column(String(500))
    ip_hash: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime)


class EmailToken(Base):
    __tablename__ = "email_tokens"
    __table_args__ = (Index("ix_email_tokens_lookup", "token_hash", "kind"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: uuid.uuid4().hex)
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(30))
    token_hash: Mapped[str] = mapped_column(String(64), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    used_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class PhoneCode(Base):
    __tablename__ = "phone_codes"
    __table_args__ = (Index("ix_phone_codes_phone_expires", "phone", "expires_at"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: uuid.uuid4().hex)
    phone: Mapped[str] = mapped_column(String(24), index=True)
    code_hash: Mapped[str] = mapped_column(String(64))
    purpose: Mapped[str] = mapped_column(String(20), default="login")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime)
    ip_hash: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class OAuthState(Base):
    __tablename__ = "oauth_states"

    state_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    code_verifier: Mapped[str] = mapped_column(String(255))
    redirect_uri: Mapped[str] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    used_at: Mapped[datetime | None] = mapped_column(DateTime)


class Presence(Base):
    __tablename__ = "presence"
    __table_args__ = (Index("ix_presence_last_seen", "last_seen_at"),)

    visitor_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    user_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("users.id", ondelete="SET NULL"), index=True)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class UserTrack(Base):
    __tablename__ = "user_tracks"
    __table_args__ = (Index("ix_user_tracks_user_position", "user_id", "position"),)

    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    track_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    added_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ChatThread(Base):
    __tablename__ = "chat_threads"
    __table_args__ = (
        UniqueConstraint("user_low_id", "user_high_id", name="uq_chat_thread_pair"),
        Index("ix_chat_threads_updated", "updated_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: uuid.uuid4().hex)
    user_low_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True)
    user_high_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ChatMessage(Base):
    __tablename__ = "chat_messages"
    __table_args__ = (Index("ix_chat_messages_thread_created", "thread_id", "created_at"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: uuid.uuid4().hex)
    thread_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("chat_threads.id", ondelete="CASCADE"), index=True
    )
    sender_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    body: Mapped[str] = mapped_column(Text, default="")
    kind: Mapped[str] = mapped_column(String(12), default="text")
    track_id: Mapped[str | None] = mapped_column(String(64))
    reply_to_id: Mapped[str | None] = mapped_column(String(36))
    reactions: Mapped[dict | None] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    edited_at: Mapped[datetime | None] = mapped_column(DateTime)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime)
    read_at: Mapped[datetime | None] = mapped_column(DateTime)
    hidden_for: Mapped[list | None] = mapped_column(JSON, default=list)


class UserCosmetic(Base):
    __tablename__ = "user_cosmetics"
    __table_args__ = (UniqueConstraint("user_id", "cosmetic_id", name="uq_user_cosmetic"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: uuid.uuid4().hex)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    cosmetic_id: Mapped[str] = mapped_column(String(40), index=True)
    equipped: Mapped[bool] = mapped_column(Boolean, default=False)
    acquired_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class TaskClaim(Base):
    __tablename__ = "task_claims"
    __table_args__ = (UniqueConstraint("user_id", "task_id", "period", name="uq_task_claim"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: uuid.uuid4().hex)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    task_id: Mapped[str] = mapped_column(String(40), index=True)
    period: Mapped[str] = mapped_column(String(16), default="")
    reward: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Gift(Base):
    __tablename__ = "gifts"
    __table_args__ = (Index("ix_gifts_to_created", "to_user_id", "created_at"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: uuid.uuid4().hex)
    from_user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    to_user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    cosmetic_id: Mapped[str] = mapped_column(String(40))
    note: Mapped[str | None] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class CoinEvent(Base):
    __tablename__ = "coin_events"
    __table_args__ = (Index("ix_coin_events_user_created", "user_id", "created_at"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: uuid.uuid4().hex)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    amount: Mapped[int] = mapped_column(Integer, default=0)
    reason: Mapped[str] = mapped_column(String(40), default="")
    note: Mapped[str | None] = mapped_column(String(160))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class AuditLog(Base):
    __tablename__ = "audit_log"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: uuid.uuid4().hex)
    user_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("users.id", ondelete="SET NULL"), index=True)
    event: Mapped[str] = mapped_column(String(80), index=True)
    ip_hash: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(String(500))
    meta: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class AuthService:
    def __init__(self, base_dir: Path, log=print):
        _load_env(base_dir / ".env")
        self.base_dir = base_dir
        self.log = log
        self.env = (os.environ.get("NEEX_ENV") or "dev").strip().lower()
        self.base_url = (os.environ.get("NEEX_BASE_URL") or "http://127.0.0.1:7817").rstrip("/")
        self.allow_remote = _bool_env("NEEX_ALLOW_REMOTE", False)
        self.trust_proxy = _bool_env("NEEX_TRUST_PROXY", self.env == "prod")
        self.secure_cookies = _bool_env("NEEX_COOKIE_SECURE", self.base_url.startswith("https://"))
        self.desktop_mode = _bool_env("NEEX_DESKTOP", True)
        # Эфемерные отметки «печатает…»: живут только в памяти процесса.
        self._typing: dict[str, dict[str, float]] = {}
        self._typing_lock = threading.Lock()
        self._shop_lock = threading.RLock()

        self.secret = self._read_secret(base_dir)
        db_url = (os.environ.get("NEEX_DB_URL") or "").strip()
        if not db_url:
            db_url = f"sqlite:///{(base_dir / 'data' / 'neex.db').as_posix()}"
        elif db_url.startswith("postgres://"):
            db_url = "postgresql+psycopg://" + db_url[len("postgres://"):]
        elif db_url.startswith("postgresql://"):
            db_url = "postgresql+psycopg://" + db_url[len("postgresql://"):]
        if db_url.startswith("postgresql+psycopg://") and "sslmode=" not in db_url:
            db_url += ("&" if "?" in db_url else "?") + "sslmode=require"
        engine_kw: dict[str, Any] = {"pool_pre_ping": True, "future": True}
        if db_url.startswith("sqlite:"):
            engine_kw["connect_args"] = {"check_same_thread": False, "timeout": 20}
        else:
            engine_kw.update({"pool_size": 5, "max_overflow": 10, "pool_recycle": 1800})
        self.engine = create_engine(db_url, **engine_kw)
        if db_url.startswith("sqlite:"):
            @event.listens_for(self.engine, "connect")
            def _sqlite_pragmas(dbapi_connection, _record):  # pragma: no cover - зависит от SQLite
                try:
                    cursor = dbapi_connection.cursor()
                    cursor.execute("PRAGMA journal_mode=WAL")
                    cursor.execute("PRAGMA foreign_keys=ON")
                    cursor.execute("PRAGMA busy_timeout=5000")
                    cursor.close()
                except Exception:
                    pass
        self.SessionLocal = sessionmaker(bind=self.engine, expire_on_commit=False, future=True)
        Base.metadata.create_all(self.engine)
        self._ensure_schema()

        self.ph = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=2, hash_len=32, salt_len=16)
        self._rate_lock = threading.Lock()
        self._rate: dict[str, list[float]] = {}

        self.mail_provider = (os.environ.get("NEEX_MAIL_PROVIDER") or "console").strip().lower()
        self.mail_from = (os.environ.get("NEEX_MAIL_FROM") or "no-reply@neex.local").strip()
        self.mail_from_name = (os.environ.get("NEEX_MAIL_FROM_NAME") or "Neex").strip()
        self.brevo_key = (os.environ.get("NEEX_BREVO_API_KEY") or "").strip()
        self.resend_key = (os.environ.get("NEEX_RESEND_API_KEY") or "").strip()

        default_sms = "console" if self.env != "prod" else "none"
        self.sms_provider = (os.environ.get("NEEX_SMS_PROVIDER") or default_sms).strip().lower()
        self.smsru_key = (os.environ.get("NEEX_SMSRU_API_KEY") or "").strip()
        self.twilio_sid = (os.environ.get("NEEX_TWILIO_SID") or "").strip()
        self.twilio_token = (os.environ.get("NEEX_TWILIO_TOKEN") or "").strip()
        self.twilio_from = (os.environ.get("NEEX_TWILIO_FROM") or "").strip()

        self.google_client_id = (os.environ.get("NEEX_GOOGLE_CLIENT_ID") or "").strip()
        self.google_client_secret = (os.environ.get("NEEX_GOOGLE_CLIENT_SECRET") or "").strip()

        self.allowed_origins = self._build_origins()
        self.log(
            f"Аккаунты: база {self._safe_db_name()}; почта {self.mail_provider}; "
            f"SMS {self.sms_provider}; Google {'вкл' if self.google_configured else 'выкл'}"
        )
        if self.env == "prod" and self.mail_provider == "console":
            self.log("ВНИМАНИЕ: NEEX_MAIL_PROVIDER=console — письма не отправляются.")
        if self.env == "prod" and self.sms_provider == "console":
            self.log("ВНИМАНИЕ: NEEX_SMS_PROVIDER=console — SMS не отправляются.")

    # -------------------------------------------------------------- база

    def _ensure_schema(self) -> None:
        """Добавляет новые колонки в старую базу и создаёт уникальный индекс."""
        try:
            inspector = inspect(self.engine)
            tables = set(inspector.get_table_names())
            is_pg = self.engine.dialect.name == "postgresql"
            with self.engine.begin() as conn:
                if "users" in tables:
                    columns = {column["name"] for column in inspector.get_columns("users")}
                    additions = {
                        "username": "VARCHAR(32)",
                        "coins": "INTEGER NOT NULL DEFAULT 0",
                        "equipped_cosmetics": "JSON" if is_pg else "TEXT",
                        "bio": "VARCHAR(200)",
                        "status_text": "VARCHAR(80)",
                    }
                    for name, ddl in additions.items():
                        if name not in columns:
                            conn.execute(text(f"ALTER TABLE users ADD COLUMN {name} {ddl}"))
                    conn.execute(text(
                        "CREATE UNIQUE INDEX IF NOT EXISTS ux_users_username_lower "
                        "ON users (lower(username))"
                    ))
                if "chat_messages" in tables:
                    columns = {column["name"] for column in inspector.get_columns("chat_messages")}
                    additions = {
                        "kind": "VARCHAR(12) NOT NULL DEFAULT 'text'",
                        "track_id": "VARCHAR(64)",
                        "reply_to_id": "VARCHAR(36)",
                        "reactions": "JSON" if is_pg else "TEXT",
                        "edited_at": "TIMESTAMP",
                        "deleted_at": "TIMESTAMP",
                        "read_at": "TIMESTAMP",
                        "hidden_for": "JSON" if is_pg else "TEXT",
                    }
                    for name, ddl in additions.items():
                        if name not in columns:
                            conn.execute(text(f"ALTER TABLE chat_messages ADD COLUMN {name} {ddl}"))
        except Exception as exc:
            self.log(f"Не удалось обновить схему: {exc}")

    @staticmethod
    def _read_secret(base_dir: Path) -> bytes:
        raw = (os.environ.get("NEEX_SECRET") or "").strip()
        if raw:
            return raw.encode("utf-8")
        path = base_dir / "data" / "secret.key"
        try:
            if path.is_file():
                value = path.read_text(encoding="utf-8").strip()
                if value:
                    return value.encode("utf-8")
            value = secrets.token_hex(32)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(value, encoding="utf-8")
            return value.encode("utf-8")
        except Exception:
            return secrets.token_bytes(32)

    def _safe_db_name(self) -> str:
        url = str(self.engine.url)
        if ":///" in url:
            return url.rsplit("/", 1)[-1]
        return url.split("://", 1)[0]

    @contextmanager
    def db(self) -> Iterator[OrmSession]:
        db = self.SessionLocal()
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    # ---------------------------------------------------------- утилиты

    def _build_origins(self) -> set[str]:
        values: set[str] = set()
        parsed = urllib.parse.urlparse(self.base_url)
        if parsed.netloc:
            values.add(parsed.netloc.lower())
        extra = os.environ.get("NEEX_ALLOWED_ORIGINS") or ""
        for item in extra.split(","):
            item = item.strip()
            if not item:
                continue
            p = urllib.parse.urlparse(item if "://" in item else f"https://{item}")
            if p.netloc:
                values.add(p.netloc.lower())
        return values

    def origin_allowed(self, origin: str, host: str = "") -> bool:
        if not origin:
            return True
        try:
            parsed = urllib.parse.urlparse(origin)
        except Exception:
            return False
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            return False
        allowed = set(self.allowed_origins)
        if host:
            allowed.add(host.lower())
        if self.env != "prod" and (parsed.hostname or "") in {"127.0.0.1", "localhost", "::1"}:
            return True
        return parsed.netloc.lower() in allowed

    def _rate_limit(self, key: str, limit: int, window: float) -> None:
        now_ts = time.time()
        with self._rate_lock:
            bucket = self._rate.setdefault(key, [])
            bucket[:] = [ts for ts in bucket if now_ts - ts < window]
            if len(bucket) >= limit:
                raise AuthError("Слишком много попыток. Подожди немного и попробуй снова.", 429, "rate_limited")
            bucket.append(now_ts)
            if len(self._rate) > 5000:
                for old_key in list(self._rate)[:1000]:
                    self._rate.pop(old_key, None)

    def ip_hash(self, ip: str) -> str:
        return hmac.new(self.secret, f"ip:{ip}".encode("utf-8"), hashlib.sha256).hexdigest()[:32]

    @staticmethod
    def _clip(value: Any, size: int) -> str:
        return str(value or "").strip()[:size]

    @staticmethod
    def _clean_name(value: str) -> str:
        value = " ".join(str(value or "").split())
        value = "".join(ch for ch in value if ch.isprintable())
        return value[:60] or "Слушатель"

    @staticmethod
    def _validate_username(raw: str) -> str:
        value = str(raw or "").strip()
        if value.startswith("@"):
            value = value[1:].strip()
        if not value:
            raise AuthError("Придумай юзернейм", 400, "username_required")
        if len(value) < USERNAME_MIN:
            raise AuthError(f"Юзернейм — минимум {USERNAME_MIN} символа", 400, "username_short")
        if len(value) > USERNAME_MAX:
            raise AuthError(f"Юзернейм — максимум {USERNAME_MAX} символа", 400, "username_long")
        if not USERNAME_RE.fullmatch(value):
            raise AuthError("В юзернейме можно буквы, цифры и _", 400, "username_invalid")
        return value

    @staticmethod
    def _validate_email(raw: str) -> str:
        raw = (raw or "").strip()
        if not raw:
            raise AuthError("Укажи email", 400, "email_required")
        try:
            result = validate_email(raw, check_deliverability=False)
        except EmailNotValidError as exc:
            raise AuthError("Проверь адрес почты", 400, "email_invalid") from exc
        return result.normalized.lower()

    @staticmethod
    def _validate_password(raw: str) -> str:
        value = raw or ""
        if len(value) < 10:
            raise AuthError("Пароль должен быть не короче 10 символов", 400, "password_short")
        if len(value) > 128:
            raise AuthError("Пароль слишком длинный", 400, "password_long")
        if value.lower() in {"1234567890", "qwerty12345", "password12"}:
            raise AuthError("Такой пароль слишком простой", 400, "password_weak")
        return value

    def normalize_phone(self, raw: str) -> tuple[str, str]:
        value = (raw or "").strip()
        if not value:
            raise AuthError("Укажи номер телефона", 400, "phone_required")
        if re_match := value.replace(" ", "").replace("(", "").replace(")", "").replace("-", ""):
            value = re_match
        if value.startswith("8") and len(value) == 11:
            value = "+7" + value[1:]
        try:
            parsed = parse_phone(value, "RU")
        except NumberParseException as exc:
            raise AuthError("Проверь номер телефона", 400, "phone_invalid") from exc
        if not is_valid_number(parsed):
            raise AuthError("Проверь номер телефона", 400, "phone_invalid")
        e164 = format_number(parsed, PhoneNumberFormat.E164)
        pretty = format_number(parsed, PhoneNumberFormat.INTERNATIONAL)
        return e164, pretty

    @staticmethod
    def mask_phone(pretty: str) -> str:
        digits = "".join(ch for ch in pretty if ch.isdigit())
        if len(digits) < 6:
            return "+7 *** *** ** **"
        return f"+{digits[0]} *** *** {digits[-4:-2]} {digits[-2:]}"

    def _visitor_signature(self, visitor_id: str) -> str:
        return hmac.new(self.secret, f"visitor:{visitor_id}".encode("utf-8"), hashlib.sha256).hexdigest()[:32]

    def new_visitor(self) -> tuple[str, str]:
        visitor_id = uuid.uuid4().hex
        return visitor_id, f"{visitor_id}.{self._visitor_signature(visitor_id)}"

    def parse_visitor(self, raw: str) -> str | None:
        if not raw or "." not in raw:
            return None
        visitor_id, signature = raw.rsplit(".", 1)
        if not visitor_id or len(visitor_id) > 40:
            return None
        expected = self._visitor_signature(visitor_id)
        return visitor_id if hmac.compare_digest(signature, expected) else None

    def _phone_hash(self, phone: str, code: str) -> str:
        return hmac.new(self.secret, f"phone:{phone}:{code}".encode("utf-8"), hashlib.sha256).hexdigest()

    def session_cookie(self, token: str) -> str:
        return _cookie_header(SESSION_COOKIE, token, SESSION_DAYS * 86400, secure=self.secure_cookies)

    def csrf_cookie(self, token: str) -> str:
        return _cookie_header(CSRF_COOKIE, token, SESSION_DAYS * 86400, http_only=False, secure=self.secure_cookies)

    def visitor_cookie(self, value: str) -> str:
        return _cookie_header(VISITOR_COOKIE, value, 365 * 86400, secure=self.secure_cookies)

    # Совместимые имена на случай старого кода.
    _session_cookie = session_cookie
    _csrf_cookie = csrf_cookie
    _visitor_cookie = visitor_cookie

    # ------------------------------------------------------------ сессии

    def _user_public(self, user: User) -> dict:
        return {
            "id": user.id,
            "email": user.email,
            "phone": user.phone,
            "phone_masked": self.mask_phone(user.phone) if user.phone else "",
            "username": user.username,
            "display_name": user.display_name,
            "avatar_url": user.avatar_url,
            "bio": user.bio or "",
            "status_text": user.status_text or "",
            "role": user.role,
            "email_verified": bool(user.email_verified_at),
            "phone_verified": bool(user.phone_verified_at),
            "coins": int(user.coins or 0),
            "equipped": dict(user.equipped or {}),
            "equipped_items": cosmetics_public(user.equipped),
            "created_at": iso(user.created_at),
        }

    def _issue_session(self, db: OrmSession, user: User, ip: str, user_agent: str) -> str:
        token = _random_token(32)
        now_ts = utcnow()
        db.add(LoginSession(
            user_id=user.id,
            token_hash=_hash_token(token),
            user_agent=self._clip(user_agent, 500),
            ip_hash=self.ip_hash(ip),
            created_at=now_ts,
            last_seen_at=now_ts,
            expires_at=now_ts + timedelta(days=SESSION_DAYS),
        ))
        user.last_login_at = now_ts
        return token

    def _session_user(self, db: OrmSession, token: str) -> tuple[User, LoginSession] | None:
        if not token:
            return None
        now_ts = utcnow()
        session = db.scalar(
            select(LoginSession).where(
                LoginSession.token_hash == _hash_token(token),
                LoginSession.revoked_at.is_(None),
                LoginSession.expires_at > now_ts,
            )
        )
        if not session:
            return None
        user = db.get(User, session.user_id)
        if not user or user.status != "active":
            return None
        if session.last_seen_at is None or (now_ts - session.last_seen_at).total_seconds() > 60:
            session.last_seen_at = now_ts
        # Продлеваем сессию, пока человек ей пользуется.
        if (session.expires_at - now_ts).total_seconds() < SESSION_RENEW_DAYS * 86400:
            session.expires_at = now_ts + timedelta(days=SESSION_DAYS)
        return user, session

    def current_user(self, token: str) -> dict | None:
        with self.db() as db:
            found = self._session_user(db, token)
            return self._user_public(found[0]) if found else None

    def _audit(self, db: OrmSession, user_id: str | None, event: str, ip: str, user_agent: str, meta: dict | None = None) -> None:
        db.add(AuditLog(
            user_id=user_id,
            event=event[:80],
            ip_hash=self.ip_hash(ip),
            user_agent=self._clip(user_agent, 500),
            meta=meta or {},
        ))

    def revoke_session(self, token: str) -> None:
        if not token:
            return
        with self.db() as db:
            session = db.scalar(select(LoginSession).where(LoginSession.token_hash == _hash_token(token)))
            if session and session.revoked_at is None:
                session.revoked_at = utcnow()

    def _revoke_all_sessions(self, db: OrmSession, user_id: str) -> None:
        now_ts = utcnow()
        for session in db.scalars(select(LoginSession).where(LoginSession.user_id == user_id, LoginSession.revoked_at.is_(None))):
            session.revoked_at = now_ts

    # ------------------------------------------------------------ почта

    def _send_email(self, to: str, subject: str, text: str, html_body: str | None = None) -> bool:
        if self.mail_provider == "console":
            self.log(f"[mail] to={to} subject={subject}\n{text}")
            return True
        try:
            if self.mail_provider == "brevo":
                if not self.brevo_key:
                    raise RuntimeError("NEEX_BREVO_API_KEY не задан")
                payload = {
                    "sender": {"name": self.mail_from_name, "email": self.mail_from},
                    "to": [{"email": to}],
                    "subject": subject,
                    "textContent": text,
                }
                if html_body:
                    payload["htmlContent"] = html_body
                req = urllib.request.Request(
                    "https://api.brevo.com/v3/smtp/email",
                    data=json.dumps(payload).encode("utf-8"),
                    headers={"api-key": self.brevo_key, "Content-Type": "application/json", "Accept": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=12) as response:
                    return 200 <= response.status < 300
            if self.mail_provider == "resend":
                if not self.resend_key:
                    raise RuntimeError("NEEX_RESEND_API_KEY не задан")
                payload = {"from": f"{self.mail_from_name} <{self.mail_from}>", "to": [to], "subject": subject, "text": text}
                if html_body:
                    payload["html"] = html_body
                req = urllib.request.Request(
                    "https://api.resend.com/emails",
                    data=json.dumps(payload).encode("utf-8"),
                    headers={"Authorization": f"Bearer {self.resend_key}", "Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=12) as response:
                    return 200 <= response.status < 300
            if self.mail_provider == "smtp":
                host = os.environ.get("NEEX_SMTP_HOST", "")
                port = int(os.environ.get("NEEX_SMTP_PORT", "587"))
                user = os.environ.get("NEEX_SMTP_USER", "")
                password = os.environ.get("NEEX_SMTP_PASSWORD", "")
                if not host:
                    raise RuntimeError("NEEX_SMTP_HOST не задан")
                msg = EmailMessage()
                msg["From"] = f"{self.mail_from_name} <{self.mail_from}>"
                msg["To"] = to
                msg["Subject"] = subject
                msg.set_content(text)
                if html_body:
                    msg.add_alternative(html_body, subtype="html")
                context = ssl.create_default_context()
                with smtplib.SMTP(host, port, timeout=12) as smtp:
                    smtp.starttls(context=context)
                    if user:
                        smtp.login(user, password)
                    smtp.send_message(msg)
                return True
            raise RuntimeError(f"Неизвестный NEEX_MAIL_PROVIDER: {self.mail_provider}")
        except Exception as exc:
            self.log(f"[mail] ошибка отправки на {to}: {exc}")
            return False

    def _email_shell(self, title: str, intro: str, button: str, link: str, footer: str) -> str:
        safe_title = html.escape(title)
        safe_intro = html.escape(intro)
        safe_button = html.escape(button)
        safe_link = html.escape(link, quote=True)
        safe_footer = html.escape(footer)
        return f"""<!doctype html><html lang="ru"><body style="margin:0;background:#050505;color:#fff;font-family:Arial,sans-serif">
<div style="max-width:560px;margin:0 auto;padding:42px 24px">
<div style="font-size:26px;font-weight:900;letter-spacing:-1px">Neex<span style="color:#8b0000">.</span></div>
<h1 style="font-size:30px;line-height:1.05;margin:30px 0 12px">{safe_title}</h1>
<p style="color:#b7b7b7;font-size:15px;line-height:1.65;margin:0 0 28px">{safe_intro}</p>
<a href="{safe_link}" style="display:inline-block;background:#fff;color:#050505;text-decoration:none;font-weight:700;padding:15px 24px;border-radius:999px">{safe_button}</a>
<p style="color:#777;font-size:12px;line-height:1.6;margin:30px 0 0">Если кнопка не работает, открой ссылку:<br><a href="{safe_link}" style="color:#aaa;word-break:break-all">{safe_link}</a></p>
<p style="color:#555;font-size:11px;line-height:1.6;margin-top:30px;border-top:1px solid #222;padding-top:16px">{safe_footer}</p>
</div></body></html>"""

    def _send_verification(self, user: User, ip: str, user_agent: str) -> dict:
        token = _random_token(32)
        with self.db() as db:
            db.add(EmailToken(
                user_id=user.id,
                kind="verify_email",
                token_hash=_hash_token(token),
                expires_at=utcnow() + timedelta(hours=24),
            ))
            self._audit(db, user.id, "email_verification_sent", ip, user_agent)
        link = f"{self.base_url}/?verify_email={urllib.parse.quote(token, safe='')}"
        text = f"Подтверди почту в Neex:\n\n{link}\n\nСсылка действует 24 часа."
        html_body = self._email_shell(
            "Подтверди почту",
            "Остался один шаг. Подтверди адрес, чтобы защитить аккаунт и получать доступ к своим плейлистам.",
            "Подтвердить почту",
            link,
            "Если ты не создавал аккаунт Neex, просто проигнорируй это письмо.",
        )
        sent = self._send_email(user.email or "", "Подтверди почту в Neex", text, html_body)
        # В локальном режиме письмо некуда отправить — отдаём ссылку прямо в интерфейс.
        dev_link = link if (self.mail_provider == "console" and self.env != "prod") else ""
        configured = self.mail_provider not in ("console", "", "none")
        if not configured:
            sent = False
        return {"sent": sent, "link": dev_link, "configured": configured}

    def register(self, email: str, password: str, display_name: str, ip: str, user_agent: str, username: str = "") -> dict:
        self._rate_limit(f"register:ip:{self.ip_hash(ip)}", 5, 3600)
        normalized = self._validate_email(email)
        secret = self._validate_password(password)
        name = self._clean_name(display_name or normalized.split("@")[0])
        nickname = self._validate_username(username) if str(username or "").strip() else None
        with self.db() as db:
            existing = db.scalar(select(User).where(func.lower(User.email) == normalized))
            if existing:
                raise AuthError("Аккаунт с таким email уже существует. Войди или восстанови пароль.", 409, "email_taken")
            if nickname:
                taken = db.scalar(select(User.id).where(func.lower(User.username) == nickname.lower()))
                if taken:
                    raise AuthError("Этот юзернейм уже занят. Придумай другой.", 409, "username_taken")
            user = User(
                email=normalized,
                username=nickname,
                display_name=name,
                password_hash=self.ph.hash(secret),
            )
            db.add(user)
            try:
                db.flush()
            except IntegrityError as exc:
                text = str(exc).lower()
                if "email" in text:
                    raise AuthError("Аккаунт с таким email уже есть. Войди или восстанови пароль.", 409, "email_taken") from exc
                raise AuthError("Этот юзернейм уже занят. Придумай другой.", 409, "username_taken") from exc
            self._audit(db, user.id, "register", ip, user_agent, {"method": "email"})
            token = self._issue_session(db, user, ip, user_agent)
            user_id = user.id
        verification = self._send_verification(user, ip, user_agent)
        with self.db() as db:
            user = db.get(User, user_id)
            return {
                "user": self._user_public(user),
                "token": token,
                "verification_sent": verification["sent"],
                "verification_url": verification["link"],
                "verification_configured": verification["configured"],
            }

    def username_status(self, raw: str) -> dict:
        try:
            nickname = self._validate_username(raw)
        except AuthError as exc:
            return {"available": False, "code": exc.code, "reason": exc.message}
        with self.db() as db:
            taken = db.scalar(select(User.id).where(func.lower(User.username) == nickname.lower()))
        if taken:
            return {"available": False, "code": "username_taken", "reason": "Этот юзернейм уже занят", "username": nickname}
        return {"available": True, "code": "", "reason": "", "username": nickname}

    def set_username(self, user_id: str, raw: str, ip: str, user_agent: str) -> dict:
        nickname = self._validate_username(raw)
        try:
            with self.db() as db:
                user = db.get(User, user_id)
                if not user or user.status != "active":
                    raise AuthError("Аккаунт не найден", 404, "user_not_found")
                taken = db.scalar(select(User.id).where(
                    func.lower(User.username) == nickname.lower(),
                    User.id != user.id,
                ))
                if taken:
                    raise AuthError("Этот юзернейм уже занят. Придумай другой.", 409, "username_taken")
                old = user.username
                user.username = nickname
                self._audit(db, user.id, "username_changed", ip, user_agent, {"old": old, "new": nickname})
                return {"user": self._user_public(user)}
        except IntegrityError as exc:
            raise AuthError("Этот юзернейм уже занят. Придумай другой.", 409, "username_taken") from exc

    def update_profile(self, user_id: str, display_name: str, bio: str, status_text: str,
                       avatar: str | None, ip: str, user_agent: str) -> dict:
        name = self._clean_name(display_name or "")
        about = " ".join(str(bio or "").split())[:180]
        mood = " ".join(str(status_text or "").split())[:60]
        avatar_value = None
        if avatar is not None:
            raw = str(avatar or "").strip()
            if not raw:
                avatar_value = ""
            else:
                if not raw.startswith("data:image/"):
                    raise AuthError("Аватар должен быть изображением", 400, "avatar_invalid")
                try:
                    head, payload = raw.split(",", 1)
                    mime = head[5:].split(";")[0].lower()
                    if mime not in ("image/jpeg", "image/png", "image/webp"):
                        raise ValueError("mime")
                    blob = base64.b64decode(payload, validate=True)
                except Exception as exc:
                    raise AuthError("Не удалось прочитать изображение", 400, "avatar_invalid") from exc
                if len(blob) > 400_000:
                    raise AuthError("Аватар слишком большой", 400, "avatar_too_large")
                avatar_value = raw
        with self.db() as db:
            user = db.get(User, user_id)
            if not user or user.status != "active":
                raise AuthError("Аккаунт не найден", 404, "user_not_found")
            user.display_name = name
            user.bio = about or None
            user.status_text = mood or None
            if avatar_value is not None:
                user.avatar_url = avatar_value or None
            self._audit(db, user.id, "profile_updated", ip, user_agent)
            return {"user": self._user_public(user)}

    def login(self, email: str, password: str, ip: str, user_agent: str) -> dict:
        normalized = (email or "").strip().lower()
        self._rate_limit(f"login:ip:{self.ip_hash(ip)}", 12, 900)
        self._rate_limit(f"login:email:{hashlib.sha256(normalized.encode()).hexdigest()[:24]}", 8, 900)
        with self.db() as db:
            user = db.scalar(select(User).where(func.lower(User.email) == normalized)) if normalized else None
            if not user and normalized and "@" not in normalized:
                user = db.scalar(select(User).where(func.lower(User.username) == normalized))
            if not user or not user.password_hash or user.status != "active":
                self._audit(db, user.id if user else None, "login_failed", ip, user_agent)
                raise AuthError("Неверный логин или пароль", 401, "invalid_credentials")
            try:
                self.ph.verify(user.password_hash, password or "")
            except (VerifyMismatchError, VerificationError, InvalidHashError):
                self._audit(db, user.id, "login_failed", ip, user_agent)
                raise AuthError("Неверный логин или пароль", 401, "invalid_credentials")
            if self.ph.check_needs_rehash(user.password_hash):
                user.password_hash = self.ph.hash(password)
            token = self._issue_session(db, user, ip, user_agent)
            self._audit(db, user.id, "login", ip, user_agent, {"method": "password"})
            return {"user": self._user_public(user), "token": token}

    def me(self, token: str, csrf_cookie: str) -> tuple[dict | None, str, bool]:
        if csrf_cookie and len(csrf_cookie) >= 24:
            csrf = csrf_cookie
            new_csrf = False
        elif token:
            # Deterministic per session: concurrent /api/auth/me calls cannot
            # hand out two different CSRF tokens to the same browser.
            csrf = hmac.new(
                self.secret, f"csrf:{token}".encode("utf-8"), hashlib.sha256
            ).hexdigest()[:32]
            new_csrf = True
        else:
            csrf = _random_token(24)
            new_csrf = True
        user = self.current_user(token)
        return user, csrf, new_csrf

    def verify_email(self, token: str, ip: str, user_agent: str) -> dict:
        if not token:
            raise AuthError("Ссылка недействительна", 400, "token_invalid")
        token_hash = _hash_token(token)
        with self.db() as db:
            row = db.scalar(
                select(EmailToken).where(
                    EmailToken.token_hash == token_hash,
                    EmailToken.kind == "verify_email",
                    EmailToken.used_at.is_(None),
                    EmailToken.expires_at > utcnow(),
                )
            )
            if not row:
                raise AuthError("Ссылка недействительна или уже истекла", 400, "token_invalid")
            user = db.get(User, row.user_id)
            if not user:
                raise AuthError("Аккаунт не найден", 404, "user_not_found")
            if not user.email_verified_at:
                user.email_verified_at = utcnow()
            row.used_at = utcnow()
            self._audit(db, user.id, "email_verified", ip, user_agent)
            return {"user": self._user_public(user)}

    def resend_verification(self, user_id: str, ip: str, user_agent: str) -> dict:
        self._rate_limit(f"verify:user:{user_id}", 4, 3600)
        with self.db() as db:
            user = db.get(User, user_id)
            if not user:
                raise AuthError("Аккаунт не найден", 404, "user_not_found")
            if user.email_verified_at:
                return {"ok": True, "already_verified": True, "sent": False}
            if not user.email:
                raise AuthError("К аккаунту не привязана почта", 400, "email_missing")
            user_email = user.email
        verification = self._send_verification(user, ip, user_agent)
        if not verification["sent"]:
            raise AuthError("Не удалось отправить письмо. Проверь настройки почты и попробуй позже.", 502, "mail_failed")
        return {
            "ok": True,
            "sent": True,
            "already_verified": False,
            "email": user_email,
            "verification_url": verification["link"],
        }

    def forgot_password(self, email: str, ip: str, user_agent: str) -> dict:
        self._rate_limit(f"forgot:ip:{self.ip_hash(ip)}", 8, 3600)
        normalized = (email or "").strip().lower()
        with self.db() as db:
            user = db.scalar(select(User).where(func.lower(User.email) == normalized)) if normalized else None
            if user and user.status == "active" and user.email:
                token = _random_token(32)
                db.add(EmailToken(
                    user_id=user.id,
                    kind="reset_password",
                    token_hash=_hash_token(token),
                    expires_at=utcnow() + timedelta(hours=1),
                ))
                self._audit(db, user.id, "password_reset_requested", ip, user_agent)
                link = f"{self.base_url}/?reset_password={urllib.parse.quote(token, safe='')}"
                text = f"Сброс пароля Neex:\n\n{link}\n\nСсылка действует 1 час. Если ты не просил сброс, просто проигнорируй письмо."
                html_body = self._email_shell(
                    "Новый пароль",
                    "Мы получили запрос на сброс пароля. Ссылка ниже действует один час и открывается только один раз.",
                    "Задать новый пароль",
                    link,
                    "Если это были не ты, ничего не меняй. Пароль останется прежним.",
                )
                db.flush()
                self._send_email(user.email, "Сброс пароля в Neex", text, html_body)
                # Локальный режим без почтового провайдера: отдаём ссылку прямо в интерфейс.
                if self.mail_provider == "console" and not self.allow_remote and self.env != "prod":
                    return {"ok": True, "reset_url": link}
        return {"ok": True}

    def reset_password(self, token: str, password: str, ip: str, user_agent: str) -> dict:
        if not token:
            raise AuthError("Ссылка недействительна", 400, "token_invalid")
        secret = self._validate_password(password)
        with self.db() as db:
            row = db.scalar(
                select(EmailToken).where(
                    EmailToken.token_hash == _hash_token(token),
                    EmailToken.kind == "reset_password",
                    EmailToken.used_at.is_(None),
                    EmailToken.expires_at > utcnow(),
                )
            )
            if not row:
                raise AuthError("Ссылка недействительна или уже истекла", 400, "token_invalid")
            user = db.get(User, row.user_id)
            if not user:
                raise AuthError("Аккаунт не найден", 404, "user_not_found")
            user.password_hash = self.ph.hash(secret)
            row.used_at = utcnow()
            self._revoke_all_sessions(db, user.id)
            self._audit(db, user.id, "password_reset", ip, user_agent)
        return {"ok": True}

    # ---------------------------------------------------------- телефон

    def _send_sms(self, phone: str, code: str) -> None:
        message = (os.environ.get("NEEX_SMS_TEXT") or DEFAULT_SMS_TEXT).replace("{code}", code)
        if self.sms_provider == "console":
            self.log(f"[sms] {phone}: {message}")
            return
        try:
            if self.sms_provider == "smsru":
                if not self.smsru_key:
                    raise RuntimeError("NEEX_SMSRU_API_KEY не задан")
                params = urllib.parse.urlencode({
                    "api_id": self.smsru_key,
                    "to": phone.lstrip("+"),
                    "msg": message,
                    "json": "1",
                })
                with urllib.request.urlopen(f"https://sms.ru/sms/send?{params}", timeout=12) as response:
                    data = json.loads(response.read().decode("utf-8"))
                if data.get("status") != "OK":
                    raise RuntimeError(data.get("status_text") or "SMS.ru отклонил сообщение")
                items = data.get("sms") or []
                if items and (items[0] or {}).get("status") != "OK":
                    raise RuntimeError((items[0] or {}).get("status_text") or "SMS не отправлено")
                return
            if self.sms_provider == "twilio":
                if not (self.twilio_sid and self.twilio_token and self.twilio_from):
                    raise RuntimeError("Twilio не настроен")
                body = urllib.parse.urlencode({"From": self.twilio_from, "To": phone, "Body": message}).encode("utf-8")
                req = urllib.request.Request(
                    f"https://api.twilio.com/2010-04-01/Accounts/{self.twilio_sid}/Messages.json",
                    data=body,
                    headers={"Content-Type": "application/x-www-form-urlencoded"},
                    method="POST",
                )
                auth = base64.b64encode(f"{self.twilio_sid}:{self.twilio_token}".encode()).decode()
                req.add_header("Authorization", f"Basic {auth}")
                with urllib.request.urlopen(req, timeout=12) as response:
                    if not 200 <= response.status < 300:
                        raise RuntimeError("Twilio отклонил сообщение")
                return
            if self.sms_provider == "none":
                raise AuthError("Вход по телефону пока не подключён", 503, "sms_not_configured")
            raise RuntimeError(f"Неизвестный NEEX_SMS_PROVIDER: {self.sms_provider}")
        except AuthError:
            raise
        except Exception as exc:
            self.log(f"[sms] ошибка отправки на {phone}: {exc}")
            raise AuthError("Не удалось отправить SMS. Попробуй позже.", 502, "sms_failed") from exc

    def phone_start(self, raw_phone: str, ip: str) -> dict:
        e164, pretty = self.normalize_phone(raw_phone)
        self._rate_limit(f"phone:start:phone:{e164}", 3, 600)
        self._rate_limit(f"phone:start:ip:{self.ip_hash(ip)}", 10, 3600)
        if self.sms_provider in {"none", ""}:
            raise AuthError("Вход по телефону пока не подключён", 503, "sms_not_configured")
        code = f"{secrets.randbelow(1_000_000):06d}"
        with self.db() as db:
            row = PhoneCode(
                phone=e164,
                code_hash=self._phone_hash(e164, code),
                purpose="login",
                expires_at=utcnow() + timedelta(seconds=PHONE_CODE_TTL),
                ip_hash=self.ip_hash(ip),
            )
            db.add(row)
            db.flush()
            challenge_id = row.id
            self._audit(db, None, "phone_code_requested", ip, "", {"phone": e164})
        self._send_sms(e164, code)
        result = {
            "challenge_id": challenge_id,
            "phone": pretty,
            "phone_masked": self.mask_phone(pretty),
            "expires_in": PHONE_CODE_TTL,
        }
        if self.sms_provider == "console" and self.env != "prod":
            result["dev_code"] = code
        return result

    def phone_verify(self, challenge_id: str, code: str, ip: str, user_agent: str) -> dict:
        code = "".join(ch for ch in str(code or "") if ch.isdigit())
        if len(code) != 6:
            raise AuthError("Введи шестизначный код", 400, "code_invalid")
        self._rate_limit(f"phone:verify:ip:{self.ip_hash(ip)}", 25, 3600)
        with self.db() as db:
            row = db.get(PhoneCode, challenge_id) if challenge_id else None
            if not row or row.consumed_at is not None:
                raise AuthError("Код недействителен. Запроси новый.", 400, "code_invalid")
            if row.expires_at <= utcnow():
                raise AuthError("Код истёк. Запроси новый.", 400, "code_expired")
            if row.attempts >= PHONE_MAX_ATTEMPTS:
                raise AuthError("Слишком много попыток. Запроси новый код.", 429, "code_locked")
            expected = self._phone_hash(row.phone, code)
            if not hmac.compare_digest(expected, row.code_hash):
                row.attempts += 1
                left = max(0, PHONE_MAX_ATTEMPTS - row.attempts)
                raise AuthError(f"Неверный код. Осталось попыток: {left}", 401, "code_wrong")
            row.consumed_at = utcnow()
            user = db.scalar(select(User).where(User.phone == row.phone))
            created = False
            if not user:
                user = User(
                    phone=row.phone,
                    phone_verified_at=utcnow(),
                    display_name="Слушатель",
                )
                db.add(user)
                db.flush()
                created = True
            elif user.status != "active":
                raise AuthError("Аккаунт недоступен", 403, "user_blocked")
            elif not user.phone_verified_at:
                user.phone_verified_at = utcnow()
            token = self._issue_session(db, user, ip, user_agent)
            self._audit(db, user.id, "phone_login", ip, user_agent, {"created": created})
            return {"user": self._user_public(user), "token": token, "created": created}

    # ------------------------------------------------------------ Google

    @property
    def google_configured(self) -> bool:
        return bool(self.google_client_id and self.google_client_secret)

    def providers(self) -> dict:
        return {
            "email": True,
            "phone": self.sms_provider not in {"none", ""},
            "google": self.google_configured,
            "sms_provider": self.sms_provider,
            "mail_provider": self.mail_provider,
        }

    def google_start(self) -> str:
        if not self.google_configured:
            raise AuthError("Вход через Google не настроен", 503, "google_not_configured")
        state = _random_token(32)
        verifier = _random_token(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        redirect_uri = f"{self.base_url}/api/auth/google/callback"
        with self.db() as db:
            db.add(OAuthState(
                state_hash=_hash_token(state),
                code_verifier=verifier,
                redirect_uri=redirect_uri,
                expires_at=utcnow() + timedelta(minutes=10),
            ))
        params = {
            "client_id": self.google_client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "openid email profile",
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "access_type": "online",
            "prompt": "select_account",
        }
        return "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode(params)

    def google_callback(self, code: str, state: str, ip: str, user_agent: str) -> dict:
        if not self.google_configured:
            raise AuthError("Вход через Google не настроен", 503, "google_not_configured")
        if not code or not state:
            raise AuthError("Google не вернул код авторизации", 400, "oauth_invalid")
        with self.db() as db:
            row = db.scalar(select(OAuthState).where(OAuthState.state_hash == _hash_token(state)))
            if not row or row.used_at is not None or row.expires_at <= utcnow():
                raise AuthError("Ссылка авторизации истекла. Попробуй снова.", 400, "oauth_state")
            row.used_at = utcnow()
            verifier = row.code_verifier
            redirect_uri = row.redirect_uri
        payload = urllib.parse.urlencode({
            "code": code,
            "client_id": self.google_client_id,
            "client_secret": self.google_client_secret,
            "redirect_uri": redirect_uri,
            "grant_type": "authorization_code",
            "code_verifier": verifier,
        }).encode("utf-8")
        req = urllib.request.Request(
            "https://oauth2.googleapis.com/token",
            data=payload,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as response:
                token_data = json.loads(response.read().decode("utf-8"))
        except Exception as exc:
            raise AuthError("Google отклонил вход. Попробуй снова.", 502, "oauth_exchange") from exc
        access_token = token_data.get("access_token")
        if not access_token:
            raise AuthError("Google не вернул токен", 502, "oauth_token")
        req = urllib.request.Request(
            "https://openidconnect.googleapis.com/v1/userinfo",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as response:
                profile = json.loads(response.read().decode("utf-8"))
        except Exception as exc:
            raise AuthError("Не удалось получить профиль Google", 502, "oauth_profile") from exc
        if not profile.get("email") or not profile.get("email_verified"):
            raise AuthError("У Google нет подтверждённого email", 400, "google_email")
        email = str(profile["email"]).strip().lower()
        subject = str(profile.get("sub") or "").strip()
        if not subject:
            raise AuthError("Google не вернул идентификатор", 502, "oauth_sub")
        name = self._clean_name(profile.get("name") or profile.get("given_name") or email.split("@")[0])
        avatar = profile.get("picture") or None
        with self.db() as db:
            identity = db.scalar(select(Identity).where(Identity.provider == "google", Identity.provider_user_id == subject))
            user = db.get(User, identity.user_id) if identity else None
            if not user:
                existing = db.scalar(select(User).where(func.lower(User.email) == email))
                if existing:
                    raise AuthError(
                        "Этот email уже привязан к аккаунту с паролем. Войди по паролю.",
                        409, "email_taken",
                    )
                user = User(email=email, email_verified_at=utcnow(), display_name=name, avatar_url=avatar)
                db.add(user)
                db.flush()
                db.add(Identity(
                    user_id=user.id,
                    provider="google",
                    provider_user_id=subject,
                    provider_email=email,
                ))
                if not user.email_verified_at:
                    user.email_verified_at = utcnow()
                if avatar and not user.avatar_url:
                    user.avatar_url = avatar
            if user.status != "active":
                raise AuthError("Аккаунт недоступен", 403, "user_blocked")
            token = self._issue_session(db, user, ip, user_agent)
            self._audit(db, user.id, "google_login", ip, user_agent)
            return {"user": self._user_public(user), "token": token}

    # ------------------------------------------------------ личный плейлист

    def playlist_ids(self, token: str) -> list[str]:
        user = self.current_user(token)
        if not user:
            return []
        with self.db() as db:
            rows = db.scalars(
                select(UserTrack)
                .where(UserTrack.user_id == user["id"])
                .order_by(UserTrack.position, UserTrack.added_at)
            )
            return [row.track_id for row in rows]

    def playlist_toggle(self, token: str, track_id: str, ip: str) -> dict:
        user = self.current_user(token)
        if not user:
            raise AuthError("Войди в аккаунт, чтобы сохранять треки", 401, "auth_required")
        track_id = (track_id or "").strip()[:64]
        if not track_id:
            raise AuthError("Не указан трек", 400, "track_required")
        with self.db() as db:
            row = db.get(UserTrack, (user["id"], track_id))
            if row:
                db.delete(row)
                saved = False
            else:
                last = db.scalar(
                    select(func.max(UserTrack.position)).where(UserTrack.user_id == user["id"])
                ) or 0
                db.add(UserTrack(user_id=user["id"], track_id=track_id, position=last + 1))
                saved = True
            self._audit(db, user["id"], "playlist_add" if saved else "playlist_remove", ip, "", {"track": track_id})
            db.flush()
            ids = db.scalars(
                select(UserTrack.track_id)
                .where(UserTrack.user_id == user["id"])
                .order_by(UserTrack.position, UserTrack.added_at)
            ).all()
        return {"ok": True, "saved": saved, "track_ids": list(ids)}

    # ------------------------------------------------------------ сообщения

    def _chat_require(self, token: str) -> dict:
        user = self.current_user(token)
        if not user:
            raise AuthError("Войди в аккаунт, чтобы общаться", 401, "auth_required")
        return user

    @staticmethod
    def _chat_pair(first: str, second: str) -> tuple[str, str]:
        return (first, second) if first < second else (second, first)

    @staticmethod
    def _chat_peer_public(user: User) -> dict:
        return {
            "id": user.id,
            "username": user.username,
            "display_name": user.display_name,
            "avatar_url": user.avatar_url,
            "bio": user.bio or "",
            "status_text": user.status_text or "",
            "equipped_items": cosmetics_public(user.equipped),
            "created_at": iso(user.created_at),
        }

    @staticmethod
    def _chat_presence(db: OrmSession, user_id: str) -> dict:
        last = db.scalar(
            select(func.max(Presence.last_seen_at)).where(Presence.user_id == user_id)
        )
        if not last:
            return {"last_seen": None, "online": False}
        return {
            "last_seen": iso(last),
            "online": (utcnow() - last).total_seconds() <= ONLINE_WINDOW,
        }

    @staticmethod
    def _chat_preview(message: ChatMessage) -> str:
        if message.deleted_at:
            return "Сообщение удалено"
        kind = message.kind or "text"
        if kind == "track":
            return "Трек"
        if kind == "gift":
            return "Подарок"
        return message.body or ""

    @staticmethod
    def _chat_message_public(message: ChatMessage, me_id: str,
                             reply: ChatMessage | None = None) -> dict:
        reactions = message.reactions if isinstance(message.reactions, dict) else {}
        deleted = bool(message.deleted_at)
        kind = message.kind or "text"
        gift_payload = None
        if kind == "gift" and not deleted:
            try:
                parsed = json.loads(message.body or "{}")
                if isinstance(parsed, dict):
                    gift_payload = parsed
            except (TypeError, ValueError):
                gift_payload = None
        return {
            "id": message.id,
            "body": "" if deleted or kind == "gift" else (message.body or ""),
            "kind": kind,
            "track_id": message.track_id,
            "sender_id": message.sender_id,
            "mine": message.sender_id == me_id,
            "created_at": iso(message.created_at),
            "edited_at": iso(message.edited_at),
            "deleted": deleted,
            "read": bool(message.read_at),
            "reactions": [
                {"emoji": emoji, "count": len(ids), "mine": me_id in ids}
                for emoji, ids in reactions.items() if ids
            ],
            "gift": gift_payload,
            "reply_to": None if reply is None else {
                "id": reply.id,
                "body": "" if reply.deleted_at else (reply.body or ""),
                "kind": reply.kind or "text",
                "mine": reply.sender_id == me_id,
                "deleted": bool(reply.deleted_at),
            },
        }

    @staticmethod
    def _hidden_for(message: ChatMessage, me_id: str) -> bool:
        raw = message.hidden_for
        if isinstance(raw, list):
            return me_id in raw
        if isinstance(raw, str):
            try:
                return me_id in json.loads(raw)
            except (TypeError, ValueError):
                return False
        return False

    def _chat_messages_public(self, db: OrmSession, thread_id: str, me_id: str,
                              limit: int = 100) -> list[dict]:
        rows = db.scalars(
            select(ChatMessage)
            .where(ChatMessage.thread_id == thread_id)
            .order_by(ChatMessage.created_at.desc())
            .limit(limit)
        ).all()
        rows = [row for row in rows if not self._hidden_for(row, me_id)]
        ordered = list(reversed(rows))
        known = {item.id: item for item in ordered}
        missing = {
            item.reply_to_id for item in ordered
            if item.reply_to_id and item.reply_to_id not in known
        }
        if missing:
            for extra in db.scalars(
                select(ChatMessage).where(ChatMessage.id.in_(missing))
            ).all():
                known[extra.id] = extra
        return [
            self._chat_message_public(item, me_id, known.get(item.reply_to_id))
            for item in ordered
        ]

    def _gifts_public(self, db: OrmSession, user_id: str, limit: int = 24) -> list[dict]:
        rows = db.scalars(
            select(Gift)
            .where(Gift.to_user_id == user_id)
            .order_by(Gift.created_at.desc(), Gift.id.desc())
            .limit(limit)
        ).all()
        editions: dict[str, int] = {}
        issued_by_item: dict[str, int] = {}
        cosmetic_ids = {gift.cosmetic_id for gift in rows}
        if cosmetic_ids:
            all_gifts = db.scalars(
                select(Gift)
                .where(Gift.cosmetic_id.in_(cosmetic_ids))
                .order_by(Gift.created_at, Gift.id)
            ).all()
            for row in all_gifts:
                issued_by_item[row.cosmetic_id] = issued_by_item.get(row.cosmetic_id, 0) + 1
                editions[row.id] = issued_by_item[row.cosmetic_id]
        gifts: list[dict] = []
        for gift in rows:
            item = GIFT_BY_ID.get(gift.cosmetic_id) or COSMETIC_BY_ID.get(gift.cosmetic_id)
            if not item:
                continue
            sender = db.get(User, gift.from_user_id)
            issue_limit = int(item.get("limit") or 0)
            issued = issued_by_item.get(item["id"], 1)
            gifts.append({
                "id": gift.id,
                "from_username": sender.username if sender else "",
                "from_display_name": sender.display_name if sender else "Neex",
                "self": gift.from_user_id == gift.to_user_id,
                "cosmetic_id": item["id"],
                "name": item["name"],
                "type": item["type"],
                "cls": item["cls"],
                "note": gift.note or "",
                "created_at": iso(gift.created_at),
                "edition": editions.get(gift.id, 1),
                "issued": issued,
                "limit": issue_limit,
                "remaining": max(0, issue_limit - issued) if issue_limit else 0,
                "price": int(item.get("price") or 0),
            })
        return gifts

    def _chat_find_peer(self, db: OrmSession, username: str, me_id: str) -> User:
        raw = (username or "").strip().lstrip("@")
        if not raw:
            raise AuthError("Укажи юзернейм", 400, "username_required")
        peer = db.scalar(select(User).where(func.lower(User.username) == raw.lower()))
        if not peer or peer.status != "active" or not peer.username:
            raise AuthError("Пользователь не найден", 404, "user_not_found")
        if peer.id == me_id:
            raise AuthError("Это твой собственный юзернейм", 400, "self_chat")
        return peer

    def _chat_find_thread(self, db: OrmSession, me_id: str, peer_id: str, create: bool = True) -> ChatThread | None:
        low, high = self._chat_pair(me_id, peer_id)
        thread = db.scalar(
            select(ChatThread).where(
                ChatThread.user_low_id == low,
                ChatThread.user_high_id == high,
            )
        )
        if thread is None and create:
            thread = ChatThread(user_low_id=low, user_high_id=high)
            db.add(thread)
            db.flush()
        return thread

    def _chat_set_typing(self, thread_id: str, user_id: str) -> None:
        with self._typing_lock:
            self._typing.setdefault(thread_id, {})[user_id] = time.time()

    def _chat_is_typing(self, thread_id: str, user_id: str) -> bool:
        with self._typing_lock:
            stamp = self._typing.get(thread_id, {}).get(user_id, 0)
        return (time.time() - stamp) < 6

    def chat_search(self, token: str, query: str) -> dict:
        me = self._chat_require(token)
        needle = (query or "").strip().lstrip("@").lower()
        if len(needle) < 2:
            return {"ok": True, "users": []}
        escaped = needle.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        with self.db() as db:
            rows = db.scalars(
                select(User)
                .where(
                    User.status == "active",
                    User.username.is_not(None),
                    User.id != me["id"],
                    or_(
                        func.lower(User.username).like(f"%{escaped}%", escape="\\"),
                        func.lower(User.display_name).like(f"%{escaped}%", escape="\\"),
                    ),
                )
                .order_by(func.lower(User.username))
                .limit(20)
            ).all()
            users = []
            for user in rows:
                entry = self._chat_peer_public(user)
                entry.update(self._chat_presence(db, user.id))
                users.append(entry)
            return {"ok": True, "users": users}

    def chat_list(self, token: str) -> dict:
        me = self._chat_require(token)
        with self.db() as db:
            threads = db.scalars(
                select(ChatThread)
                .where(
                    (ChatThread.user_low_id == me["id"]) | (ChatThread.user_high_id == me["id"])
                )
                .order_by(ChatThread.updated_at.desc())
                .limit(50)
            ).all()
            chats: list[dict] = []
            total = 0
            for thread in threads:
                peer_id = thread.user_high_id if thread.user_low_id == me["id"] else thread.user_low_id
                peer = db.get(User, peer_id)
                if not peer or not peer.username or peer.status != "active":
                    continue
                last = db.scalar(
                    select(ChatMessage)
                    .where(ChatMessage.thread_id == thread.id)
                    .order_by(ChatMessage.created_at.desc())
                    .limit(1)
                )
                if last is None:
                    continue
                unread = db.scalar(
                    select(func.count(ChatMessage.id)).where(
                        ChatMessage.thread_id == thread.id,
                        ChatMessage.sender_id != me["id"],
                        ChatMessage.read_at.is_(None),
                    )
                ) or 0
                total += int(unread)
                peer_data = self._chat_peer_public(peer)
                peer_data.update(self._chat_presence(db, peer.id))
                chats.append({
                    "peer": peer_data,
                    "last": self._chat_message_public(last, me["id"]),
                    "preview": self._chat_preview(last),
                    "unread": int(unread),
                    "updated_at": iso(thread.updated_at),
                })
            return {"ok": True, "chats": chats, "unread": total}

    def chat_thread(self, token: str, username: str) -> dict:
        me = self._chat_require(token)
        with self.db() as db:
            peer = self._chat_find_peer(db, username, me["id"])
            thread = self._chat_find_thread(db, me["id"], peer.id, create=True)
            now_ts = utcnow()
            for row in db.scalars(
                select(ChatMessage).where(
                    ChatMessage.thread_id == thread.id,
                    ChatMessage.sender_id == peer.id,
                    ChatMessage.read_at.is_(None),
                )
            ).all():
                row.read_at = now_ts
            peer_data = self._chat_peer_public(peer)
            peer_data.update(self._chat_presence(db, peer.id))
            return {
                "ok": True,
                "peer": peer_data,
                "messages": self._chat_messages_public(db, thread.id, me["id"]),
                "peer_typing": self._chat_is_typing(thread.id, peer.id),
                "gifts": self._gifts_public(db, peer.id),
            }

    def chat_send(self, token: str, username: str, body: str, ip: str,
                  kind: str = "text", track_id: str = "",
                  reply_to_id: str = "") -> dict:
        me = self._chat_require(token)
        message_kind = "track" if kind == "track" else "text"
        text_value = (body or "").strip()
        if message_kind == "text" and not text_value:
            raise AuthError("Сообщение пустое", 400, "message_empty")
        if len(text_value) > 4000:
            raise AuthError("Сообщение слишком длинное", 400, "message_too_long")
        if message_kind == "track" and not track_id:
            raise AuthError("Трек не выбран", 400, "track_required")
        self._rate_limit(f"chat:{me['id']}", 40, 60)
        with self.db() as db:
            peer = self._chat_find_peer(db, username, me["id"])
            thread = self._chat_find_thread(db, me["id"], peer.id, create=True)
            reply = None
            if reply_to_id:
                reply = db.get(ChatMessage, reply_to_id)
                if not reply or reply.thread_id != thread.id:
                    raise AuthError("Сообщение для ответа не найдено", 404, "reply_not_found")
            now_ts = utcnow()
            message = ChatMessage(
                thread_id=thread.id,
                sender_id=me["id"],
                body=text_value,
                kind=message_kind,
                track_id=track_id or None,
                reply_to_id=reply.id if reply else None,
                created_at=now_ts,
            )
            db.add(message)
            thread.updated_at = now_ts
            db.flush()
            self._chat_set_typing(thread.id, me["id"])
            return {
                "ok": True,
                "message": self._chat_message_public(message, me["id"], reply),
                "peer": self._chat_peer_public(peer),
            }

    def chat_typing(self, token: str, username: str) -> dict:
        me = self._chat_require(token)
        with self.db() as db:
            peer = self._chat_find_peer(db, username, me["id"])
            thread = self._chat_find_thread(db, me["id"], peer.id, create=False)
            if thread:
                self._chat_set_typing(thread.id, me["id"])
        return {"ok": True}

    def _chat_message_in_thread(self, db: OrmSession, thread_id: str,
                                message_id: str) -> ChatMessage:
        message = db.get(ChatMessage, message_id)
        if not message or message.thread_id != thread_id:
            raise AuthError("Сообщение не найдено", 404, "message_not_found")
        return message

    def chat_react(self, token: str, username: str, message_id: str, emoji: str) -> dict:
        me = self._chat_require(token)
        if emoji not in CHAT_REACTIONS:
            raise AuthError("Такой реакции нет", 400, "reaction_invalid")
        with self.db() as db:
            peer = self._chat_find_peer(db, username, me["id"])
            thread = self._chat_find_thread(db, me["id"], peer.id, create=False)
            if not thread:
                raise AuthError("Сообщение не найдено", 404, "message_not_found")
            message = self._chat_message_in_thread(db, thread.id, message_id)
            if message.deleted_at:
                raise AuthError("Сообщение удалено", 400, "message_deleted")
            reactions = dict(message.reactions or {})
            users = list(reactions.get(emoji) or [])
            if me["id"] in users:
                users.remove(me["id"])
            else:
                users.append(me["id"])
            if users:
                reactions[emoji] = users
            else:
                reactions.pop(emoji, None)
            message.reactions = reactions
            db.flush()
            reply = db.get(ChatMessage, message.reply_to_id) if message.reply_to_id else None
            return {"ok": True, "message": self._chat_message_public(message, me["id"], reply)}

    def chat_edit(self, token: str, username: str, message_id: str, body: str) -> dict:
        me = self._chat_require(token)
        text_value = (body or "").strip()
        if not text_value:
            raise AuthError("Сообщение пустое", 400, "message_empty")
        if len(text_value) > 4000:
            raise AuthError("Сообщение слишком длинное", 400, "message_too_long")
        with self.db() as db:
            peer = self._chat_find_peer(db, username, me["id"])
            thread = self._chat_find_thread(db, me["id"], peer.id, create=False)
            if not thread:
                raise AuthError("Сообщение не найдено", 404, "message_not_found")
            message = self._chat_message_in_thread(db, thread.id, message_id)
            if message.sender_id != me["id"]:
                raise AuthError("Можно менять только свои сообщения", 403, "not_owner")
            if message.deleted_at:
                raise AuthError("Сообщение удалено", 400, "message_deleted")
            if (message.kind or "text") == "gift":
                raise AuthError("Подарок нельзя изменить", 400, "gift_not_editable")
            message.body = text_value
            message.edited_at = utcnow()
            db.flush()
            reply = db.get(ChatMessage, message.reply_to_id) if message.reply_to_id else None
            return {"ok": True, "message": self._chat_message_public(message, me["id"], reply)}

    def chat_delete(self, token: str, username: str, message_id: str,
                    mode: str = "both") -> dict:
        me = self._chat_require(token)
        with self.db() as db:
            peer = self._chat_find_peer(db, username, me["id"])
            thread = self._chat_find_thread(db, me["id"], peer.id, create=False)
            if not thread:
                raise AuthError("Сообщение не найдено", 404, "message_not_found")
            message = self._chat_message_in_thread(db, thread.id, message_id)
            if message.sender_id != me["id"]:
                raise AuthError("Можно удалять только свои сообщения", 403, "not_owner")
            if str(mode or "both").lower() in {"me", "self", "local"}:
                hidden = list(message.hidden_for) if isinstance(message.hidden_for, list) else []
                if isinstance(message.hidden_for, str):
                    try:
                        hidden = json.loads(message.hidden_for)
                    except (TypeError, ValueError):
                        hidden = []
                if me["id"] not in hidden:
                    hidden.append(me["id"])
                message.hidden_for = hidden
            else:
                message.deleted_at = utcnow()
                message.body = ""
                message.reactions = {}
            db.flush()
            reply = db.get(ChatMessage, message.reply_to_id) if message.reply_to_id else None
            return {"ok": True, "message": self._chat_message_public(message, me["id"], reply)}

    def playlist_remove(self, token: str, track_id: str, ip: str) -> dict:
        user = self.current_user(token)
        if not user:
            raise AuthError("Войди в аккаунт, чтобы менять плейлист", 401, "auth_required")
        track_id = (track_id or "").strip()[:64]
        if not track_id:
            raise AuthError("Не указан трек", 400, "track_required")
        with self.db() as db:
            row = db.get(UserTrack, (user["id"], track_id))
            if row:
                db.delete(row)
                self._audit(db, user["id"], "playlist_remove", ip, "", {"track": track_id})
                db.flush()
            ids = db.scalars(
                select(UserTrack.track_id)
                .where(UserTrack.user_id == user["id"])
                .order_by(UserTrack.position, UserTrack.added_at)
            ).all()
        return {"ok": True, "saved": False, "track_ids": list(ids)}

    def chat_clear(self, token: str, username: str) -> dict:
        me = self._chat_require(token)
        with self.db() as db:
            peer = self._chat_find_peer(db, username, me["id"])
            thread = self._chat_find_thread(db, me["id"], peer.id, create=False)
            if thread:
                db.execute(delete(ChatMessage).where(ChatMessage.thread_id == thread.id))
                thread.updated_at = utcnow()
                with self._typing_lock:
                    self._typing.pop(thread.id, None)
        return {"ok": True, "cleared": True}

    def chat_gifts(self, token: str, username: str = "") -> dict:
        me = self._chat_require(token)
        with self.db() as db:
            if username:
                target = self._chat_find_peer(db, username, me["id"])
            else:
                target = db.get(User, me["id"])
            if not target:
                raise AuthError("Аккаунт не найден", 404, "user_not_found")
            return {"ok": True, "gifts": self._gifts_public(db, target.id)}

    # ------------------------------------------------------------- магазин

    def _shop_require(self, token: str) -> dict:
        user = self.current_user(token)
        if not user:
            raise AuthError("Войди в аккаунт, чтобы открыть магазин", 401, "auth_required")
        return user

    @staticmethod
    def _shop_period(task: dict) -> str:
        return utcnow().strftime("%Y-%m-%d") if task.get("daily") else ""

    def _shop_task_ready(self, db: OrmSession, user: User, task: dict) -> bool:
        key = task["id"]
        if key == "username":
            return bool(user.username)
        if key == "email":
            return bool(user.email_verified_at)
        if key == "playlist":
            return db.scalar(
                select(UserTrack.user_id).where(UserTrack.user_id == user.id).limit(1)
            ) is not None
        if key == "message":
            return db.scalar(
                select(ChatMessage.id).where(ChatMessage.sender_id == user.id).limit(1)
            ) is not None
        # welcome и daily доступны всем.
        return True

    @staticmethod
    def _shop_drop() -> dict:
        now_ts = utcnow()
        calendar = now_ts.isocalendar()
        pair = SHOP_DROPS[calendar[1] % len(SHOP_DROPS)]
        days_left = 8 - calendar[2]
        end = (now_ts + timedelta(days=days_left)).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        return {"ids": list(pair), "ends_at": iso(end)}

    @staticmethod
    def _shop_daily_reward(prev_streak: int) -> int:
        return 10 + min(max(prev_streak, 0), 6) * 2

    def _shop_claimed_days(self, db: OrmSession, user_id: str) -> set[str]:
        return {
            row.period
            for row in db.scalars(
                select(TaskClaim).where(
                    TaskClaim.user_id == user_id,
                    TaskClaim.task_id == "daily",
                )
            ).all()
            if row.period
        }

    def _shop_streak(self, db: OrmSession, user_id: str) -> int:
        claimed = self._shop_claimed_days(db, user_id)
        day = utcnow().date()
        if day.isoformat() not in claimed:
            day -= timedelta(days=1)
        streak = 0
        while day.isoformat() in claimed:
            streak += 1
            day -= timedelta(days=1)
        return streak

    def _shop_prev_streak(self, db: OrmSession, user_id: str) -> int:
        claimed = self._shop_claimed_days(db, user_id)
        day = utcnow().date() - timedelta(days=1)
        streak = 0
        while day.isoformat() in claimed:
            streak += 1
            day -= timedelta(days=1)
        return streak

    @staticmethod
    def _coin_event(db: OrmSession, user_id: str, amount: int, reason: str,
                    note: str = "") -> None:
        db.add(CoinEvent(
            user_id=user_id,
            amount=int(amount),
            reason=reason,
            note=note[:160] or None,
        ))

    @staticmethod
    def _gift_qty(raw) -> int:
        try:
            qty = int(raw)
        except (TypeError, ValueError):
            raise AuthError("Неверное количество подарков", 400, "invalid_quantity")
        if qty < 1:
            raise AuthError("Количество подарков — минимум 1", 400, "invalid_quantity")
        if qty > 25:
            raise AuthError("Не больше 25 подарков за раз", 400, "invalid_quantity")
        return qty

    @staticmethod
    def _gift_issued(db: OrmSession, cosmetic_id: str) -> int:
        return int(db.scalar(
            select(func.count()).select_from(Gift).where(Gift.cosmetic_id == cosmetic_id)
        ) or 0)

    def _shop_snapshot(self, db: OrmSession, user: User) -> dict:
        owned = {
            row.cosmetic_id
            for row in db.scalars(
                select(UserCosmetic).where(UserCosmetic.user_id == user.id)
            ).all()
        }
        equipped = dict(user.equipped or {})
        drop = self._shop_drop()
        drop_ids = set(drop["ids"])
        items = []
        for catalog_item in SHOP_COSMETICS:
            entry = dict(catalog_item)
            entry["owned"] = catalog_item["id"] in owned
            entry["equipped"] = equipped.get(catalog_item["type"]) == catalog_item["id"]
            entry["drop"] = catalog_item["id"] in drop_ids
            entry["available"] = (not catalog_item.get("limited")) or entry["drop"]
            items.append(entry)
        gift_items = []
        for entry in SHOP_GIFTS:
            item = dict(entry)
            issued = self._gift_issued(db, entry["id"])
            limit = int(item.get("limit") or 0)
            item["edition"] = issued + 1
            item["limit"] = limit
            item["issued"] = issued
            item["remaining"] = max(0, limit - issued) if limit else 25
            gift_items.append(item)
        claimed = {
            (row.task_id, row.period)
            for row in db.scalars(
                select(TaskClaim).where(TaskClaim.user_id == user.id)
            ).all()
        }
        prev_streak = self._shop_prev_streak(db, user.id)
        streak = self._shop_streak(db, user.id)
        daily_reward = self._shop_daily_reward(prev_streak)
        tasks = []
        for task in SHOP_TASKS:
            period = self._shop_period(task)
            ready = self._shop_task_ready(db, user, task)
            done = (task["id"], period) in claimed
            entry = {
                **task,
                "period": period,
                "ready": ready,
                "claimed": done,
                "claimable": ready and not done,
            }
            if task.get("daily"):
                entry["reward"] = daily_reward
                entry["streak"] = streak
            tasks.append(entry)
        history = [
            {
                "amount": int(row.amount),
                "reason": row.reason,
                "note": row.note or "",
                "created_at": iso(row.created_at),
            }
            for row in db.scalars(
                select(CoinEvent)
                .where(CoinEvent.user_id == user.id)
                .order_by(CoinEvent.created_at.desc())
                .limit(30)
            ).all()
        ]
        return {
            "ok": True,
            "coins": int(user.coins or 0),
            "items": items,
            "tasks": tasks,
            "inventory": [dict(entry) for entry in items if entry["owned"]],
            "equipped_items": cosmetics_public(equipped),
            "user": self._user_public(user),
            "drop": {**drop, "items": [dict(entry) for entry in items if entry["id"] in drop_ids]},
            "streak": streak,
            "daily_reward": daily_reward,
            "history": history,
            "gifts": self._gifts_public(db, user.id),
            "gift_items": gift_items,
        }

    def shop_state(self, token: str) -> dict:
        me = self._shop_require(token)
        with self.db() as db:
            user = db.get(User, me["id"])
            if not user:
                raise AuthError("Аккаунт не найден", 404, "user_not_found")
            return self._shop_snapshot(db, user)

    def shop_buy(self, token: str, cosmetic_id: str, ip: str) -> dict:
        me = self._shop_require(token)
        item = COSMETIC_BY_ID.get(str(cosmetic_id or ""))
        if not item:
            raise AuthError("Такой косметики нет", 404, "cosmetic_not_found")
        if item.get("limited") and item["id"] not in self._shop_drop()["ids"]:
            raise AuthError("Этот дроп уже недоступен", 400, "drop_unavailable")
        self._rate_limit(f"shop-buy:{me['id']}", 30, 60)
        with self.db() as db:
            user = db.get(User, me["id"])
            if not user:
                raise AuthError("Аккаунт не найден", 404, "user_not_found")
            owned_rows = db.scalars(
                select(UserCosmetic).where(UserCosmetic.user_id == user.id)
            ).all()
            if any(row.cosmetic_id == item["id"] for row in owned_rows):
                raise AuthError("Это уже есть в инвентаре", 409, "already_owned")
            price = int(item["price"])
            if int(user.coins or 0) < price:
                raise AuthError("Не хватает Neex coins", 400, "not_enough_coins")
            user.coins = int(user.coins or 0) - price
            # Предмет сразу применяется: старый предмет этого слота снимается.
            for row in owned_rows:
                other = COSMETIC_BY_ID.get(row.cosmetic_id)
                if other and other["type"] == item["type"]:
                    row.equipped = False
            db.add(UserCosmetic(user_id=user.id, cosmetic_id=item["id"], equipped=True))
            equipped = dict(user.equipped or {})
            equipped[item["type"]] = item["id"]
            user.equipped = equipped
            self._coin_event(db, user.id, -price, "buy", item["name"])
            db.flush()
            snapshot = self._shop_snapshot(db, user)
            snapshot["item"] = {key: item[key] for key in ("id", "type", "name", "cls", "text") if key in item}
            snapshot["spent"] = price
            return snapshot

    def shop_gift(self, token: str, username: str, cosmetic_id: str, note: str,
                  ip: str, qty=1) -> dict:
        with self._shop_lock:
            return self._shop_gift_impl(token, username, cosmetic_id, note, ip, qty)

    def _shop_gift_impl(self, token: str, username: str, cosmetic_id: str, note: str,
                        ip: str, qty=1) -> dict:
        me = self._shop_require(token)
        item = GIFT_BY_ID.get(str(cosmetic_id or ""))
        if not item:
            raise AuthError("Такого подарка нет", 404, "gift_not_found")
        amount = self._gift_qty(qty)
        self._rate_limit(f"shop-gift:{me['id']}", 20, 60)
        with self.db() as db:
            sender = db.get(User, me["id"])
            if not sender:
                raise AuthError("Аккаунт не найден", 404, "user_not_found")
            recipient = self._chat_find_peer(db, username, me["id"])
            limit = int(item.get("limit") or 0)
            issued_now = self._gift_issued(db, item["id"])
            if limit:
                remaining = max(0, limit - issued_now)
                if remaining <= 0:
                    raise AuthError("Этот подарок уже выдан максимум", 400, "gift_limit")
                if amount > remaining:
                    raise AuthError(f"Осталось только {remaining} экземпляров", 400, "gift_limit")
            price = int(item["price"])
            total = price * amount
            if int(sender.coins or 0) < total:
                raise AuthError("Не хватает Neex coins", 400, "not_enough_coins")
            sender.coins = int(sender.coins or 0) - total
            equipped = dict(recipient.equipped or {})
            equip_for_recipient = False
            owned = db.scalar(
                select(UserCosmetic).where(
                    UserCosmetic.user_id == recipient.id,
                    UserCosmetic.cosmetic_id == item["id"],
                )
            )
            if owned is None:
                if item.get("type") in SHOP_SLOTS and not equipped.get(item["type"]):
                    equipped[item["type"]] = item["id"]
                    recipient.equipped = equipped
                    equip_for_recipient = True
                db.add(UserCosmetic(
                    user_id=recipient.id,
                    cosmetic_id=item["id"],
                    equipped=equip_for_recipient,
                ))
            gift_note = " ".join(str(note or "").split())[:120]
            now_ts = utcnow()
            editions = list(range(issued_now + 1, issued_now + amount + 1))
            for _ in editions:
                db.add(Gift(
                    from_user_id=sender.id,
                    to_user_id=recipient.id,
                    cosmetic_id=item["id"],
                    note=gift_note or None,
                    created_at=now_ts,
                ))
            thread = self._chat_find_thread(db, sender.id, recipient.id, create=True)
            gift_message = ChatMessage(
                thread_id=thread.id,
                sender_id=sender.id,
                body=json.dumps({
                    "id": item["id"],
                    "name": item["name"],
                    "type": item["type"],
                    "cls": item["cls"],
                    "note": gift_note,
                    "edition": editions[0],
                    "editions": editions,
                    "qty": amount,
                    "price": price,
                }, ensure_ascii=False),
                kind="gift",
                created_at=now_ts,
            )
            db.add(gift_message)
            thread.updated_at = now_ts
            self._coin_event(
                db, sender.id, -total, "gift",
                f"Подарок @{recipient.username}: {item['name']} ×{amount}",
            )
            db.flush()
            snapshot = self._shop_snapshot(db, sender)
            snapshot["gift"] = {
                "to_username": recipient.username,
                "to_display_name": recipient.display_name,
                "name": item["name"],
                "price": price,
                "total": total,
                "qty": amount,
                "edition": editions[0],
                "editions": editions,
                "limit": limit,
                "equipped": equip_for_recipient,
                "message_id": gift_message.id,
            }
            return snapshot

    def shop_gift_self(self, token: str, cosmetic_id: str, ip: str, qty=1) -> dict:
        with self._shop_lock:
            return self._shop_gift_self_impl(token, cosmetic_id, ip, qty)

    def _shop_gift_self_impl(self, token: str, cosmetic_id: str, ip: str, qty=1) -> dict:
        me = self._shop_require(token)
        item = GIFT_BY_ID.get(str(cosmetic_id or ""))
        if not item:
            raise AuthError("Такого подарка нет", 404, "gift_not_found")
        amount = self._gift_qty(qty)
        self._rate_limit(f"shop-gift-self:{me['id']}", 20, 60)
        with self.db() as db:
            user = db.get(User, me["id"])
            if not user:
                raise AuthError("Аккаунт не найден", 404, "user_not_found")
            limit = int(item.get("limit") or 0)
            issued_now = self._gift_issued(db, item["id"])
            if limit:
                remaining = max(0, limit - issued_now)
                if remaining <= 0:
                    raise AuthError("Этот подарок уже выдан максимум", 400, "gift_limit")
                if amount > remaining:
                    raise AuthError(f"Осталось только {remaining} экземпляров", 400, "gift_limit")
            price = int(item["price"])
            total = price * amount
            if int(user.coins or 0) < total:
                raise AuthError("Не хватает Neex coins", 400, "not_enough_coins")
            user.coins = int(user.coins or 0) - total
            equipped = dict(user.equipped or {})
            equip_for_user = False
            owned = db.scalar(
                select(UserCosmetic).where(
                    UserCosmetic.user_id == user.id,
                    UserCosmetic.cosmetic_id == item["id"],
                )
            )
            if owned is None:
                if item.get("type") in SHOP_SLOTS and not equipped.get(item["type"]):
                    equipped[item["type"]] = item["id"]
                    user.equipped = equipped
                    equip_for_user = True
                db.add(UserCosmetic(
                    user_id=user.id,
                    cosmetic_id=item["id"],
                    equipped=equip_for_user,
                ))
            now_ts = utcnow()
            editions = list(range(issued_now + 1, issued_now + amount + 1))
            for _ in editions:
                db.add(Gift(
                    from_user_id=user.id,
                    to_user_id=user.id,
                    cosmetic_id=item["id"],
                    note=None,
                    created_at=now_ts,
                ))
            self._coin_event(db, user.id, -total, "gift", f"Подарок себе: {item['name']} ×{amount}")
            db.flush()
            snapshot = self._shop_snapshot(db, user)
            snapshot["gift"] = {
                "to_username": user.username,
                "to_display_name": user.display_name,
                "name": item["name"],
                "price": price,
                "total": total,
                "qty": amount,
                "edition": editions[0],
                "editions": editions,
                "limit": limit,
                "equipped": equip_for_user,
                "self": True,
            }
            return snapshot

    def shop_equip(self, token: str, cosmetic_id: str, equip: bool, ip: str) -> dict:
        me = self._shop_require(token)
        item = COSMETIC_BY_ID.get(str(cosmetic_id or ""))
        if not item:
            raise AuthError("Такой косметики нет", 404, "cosmetic_not_found")
        with self.db() as db:
            user = db.get(User, me["id"])
            if not user:
                raise AuthError("Аккаунт не найден", 404, "user_not_found")
            rows = db.scalars(
                select(UserCosmetic).where(UserCosmetic.user_id == user.id)
            ).all()
            row = next((entry for entry in rows if entry.cosmetic_id == item["id"]), None)
            if not row:
                raise AuthError("Сначала купи этот предмет", 400, "not_owned")
            equipped = dict(user.equipped or {})
            if equip:
                for other in rows:
                    other_item = COSMETIC_BY_ID.get(other.cosmetic_id)
                    if other_item and other_item["type"] == item["type"]:
                        other.equipped = other.cosmetic_id == item["id"]
                equipped[item["type"]] = item["id"]
            else:
                row.equipped = False
                if equipped.get(item["type"]) == item["id"]:
                    equipped.pop(item["type"], None)
            user.equipped = equipped
            db.flush()
            return self._shop_snapshot(db, user)

    def shop_task_claim(self, token: str, task_id: str, ip: str) -> dict:
        me = self._shop_require(token)
        task = next((entry for entry in SHOP_TASKS if entry["id"] == task_id), None)
        if not task:
            raise AuthError("Такого задания нет", 404, "task_not_found")
        self._rate_limit(f"shop-task:{me['id']}", 30, 60)
        period = self._shop_period(task)
        with self.db() as db:
            user = db.get(User, me["id"])
            if not user:
                raise AuthError("Аккаунт не найден", 404, "user_not_found")
            existing = db.scalar(
                select(TaskClaim).where(
                    TaskClaim.user_id == user.id,
                    TaskClaim.task_id == task["id"],
                    TaskClaim.period == period,
                )
            )
            if existing:
                raise AuthError("Награда уже получена", 409, "task_claimed")
            if not self._shop_task_ready(db, user, task):
                raise AuthError("Сначала выполни задание", 400, "task_not_ready")
            if task.get("daily"):
                reward = self._shop_daily_reward(self._shop_prev_streak(db, user.id))
            else:
                reward = int(task["reward"])
            user.coins = int(user.coins or 0) + reward
            db.add(TaskClaim(
                user_id=user.id,
                task_id=task["id"],
                period=period,
                reward=reward,
            ))
            self._coin_event(db, user.id, reward, "task", task["name"])
            db.flush()
            snapshot = self._shop_snapshot(db, user)
            snapshot["reward"] = reward
            return snapshot

    # --------------------------------------------------------- присутствие

    def presence_ping(self, token: str, visitor_raw: str, ip: str) -> tuple[dict, str, bool]:
        visitor_id = self.parse_visitor(visitor_raw)
        new_cookie = False
        if not visitor_id:
            visitor_id, signed = self.new_visitor()
            new_cookie = True
        else:
            signed = visitor_raw
        user = self.current_user(token)
        with self.db() as db:
            now_ts = utcnow()
            row = db.get(Presence, visitor_id)
            if row:
                row.last_seen_at = now_ts
                row.user_id = user["id"] if user else None
            else:
                db.add(Presence(visitor_id=visitor_id, user_id=user["id"] if user else None, last_seen_at=now_ts))
            db.flush()
        return self.presence_payload(), signed, new_cookie

    def presence_payload(self) -> dict:
        cutoff = utcnow() - timedelta(seconds=ONLINE_WINDOW)
        with self.db() as db:
            authenticated = db.scalar(
                select(func.count(func.distinct(Presence.user_id))).where(
                    Presence.last_seen_at >= cutoff,
                    Presence.user_id.is_not(None),
                )
            ) or 0
            guests = db.scalar(
                select(func.count(func.distinct(Presence.visitor_id))).where(
                    Presence.last_seen_at >= cutoff,
                    Presence.user_id.is_(None),
                )
            ) or 0
            return {
                "online": int(authenticated) + int(guests),
                "authenticated": int(authenticated),
                "guests": int(guests),
                "updated_at": iso(utcnow()),
            }

    # -------------------------------------------------------------- CSRF

    @staticmethod
    def csrf_valid(cookie: str, header: str, has_session: bool) -> bool:
        if not has_session:
            return True
        if not cookie or not header:
            return False
        return hmac.compare_digest(str(cookie), str(header))

    @staticmethod
    def csrf_token(cookie: str) -> str:
        if cookie and len(cookie) >= 24:
            return cookie
        return _random_token(24)
