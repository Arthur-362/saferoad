"""Роли и вход администратора.

Две роли:
  * посетитель (viewer) — без входа; видит только публичный сайт и публичные эндпоинты /api/...;
  * администратор (admin) — после входа на /admin; ему доступны эндпоинты /api/admin/... и страницы консоли.

Как это устроено (без внешних библиотек):
  * пароль берётся из переменной ADMIN_PASSWORD; если её нет — при первом запуске создаётся случайный пароль,
    сохраняется в data/.admin_password (файл в .gitignore) и печатается в консоль. В репозитории паролей нет;
  * сессия — подписанная HMAC-SHA256 cookie (HttpOnly, SameSite=Strict), срок действия ограничен;
    ключ подписи — SECRET_KEY из окружения или случайный в data/.secret_key;
  * сравнение паролей — постоянного времени; повторные неверные попытки с одного адреса временно блокируются.
"""
import base64
import hashlib
import hmac
import json
import os
import secrets
import threading
import time

from fastapi import HTTPException, Request

from .config import DATA_DIR
from .logger import logger

COOKIE = "saferoad_session"
SESSION_TTL = int(os.environ.get("SESSION_HOURS", "8")) * 3600
ADMIN_USER = os.environ.get("ADMIN_USER", "admin")
MAX_FAILS, LOCK_SECONDS = 5, 60

_PASS_FILE = DATA_DIR / ".admin_password"
_KEY_FILE = DATA_DIR / ".secret_key"
_fails: dict[str, list[float]] = {}
_lock = threading.Lock()


def _persisted(path, nbytes: int = 24) -> str:
    """Секрет из файла; если файла нет — создаём случайный (права только для владельца)."""
    if path.exists():
        return path.read_text(encoding="utf-8").strip()
    value = secrets.token_urlsafe(nbytes)
    path.write_text(value, encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:       # Windows
        pass
    return value


def admin_password() -> str:
    env = os.environ.get("ADMIN_PASSWORD")
    return env if env else _persisted(_PASS_FILE, 9)


def _secret() -> bytes:
    return (os.environ.get("SECRET_KEY") or _persisted(_KEY_FILE, 32)).encode()


def announce() -> None:
    """Подсказка при старте: как войти в панель администратора."""
    if os.environ.get("ADMIN_PASSWORD"):
        logger.info("Панель администратора: /admin (пользователь «%s», пароль из ADMIN_PASSWORD).", ADMIN_USER)
    else:
        logger.warning("Панель администратора: /admin | пользователь: %s | пароль: %s  (файл %s; задать свой — ADMIN_PASSWORD)",
                       ADMIN_USER, admin_password(), _PASS_FILE.name)


# ---------- токен сессии ----------

def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def make_token(user: str) -> str:
    payload = _b64(json.dumps({"u": user, "exp": int(time.time()) + SESSION_TTL}).encode())
    sig = _b64(hmac.new(_secret(), payload.encode(), hashlib.sha256).digest())
    return f"{payload}.{sig}"


def read_token(token: str | None) -> str | None:
    if not token or "." not in token:
        return None
    payload, sig = token.rsplit(".", 1)
    good = _b64(hmac.new(_secret(), payload.encode(), hashlib.sha256).digest())
    if not hmac.compare_digest(sig, good):
        return None
    try:
        data = json.loads(_unb64(payload))
    except (ValueError, json.JSONDecodeError):
        return None
    return data.get("u") if data.get("exp", 0) > time.time() else None


# ---------- проверка входа ----------

def _client(request: Request) -> str:
    return request.client.host if request.client else "?"


def check_login(request: Request, user: str, password: str) -> bool:
    ip, now = _client(request), time.time()
    with _lock:
        recent = [t for t in _fails.get(ip, []) if now - t < LOCK_SECONDS]
        _fails[ip] = recent
        if len(recent) >= MAX_FAILS:
            raise HTTPException(429, f"Слишком много неудачных попыток. Подождите {LOCK_SECONDS} секунд.")
    ok_user = hmac.compare_digest(user.encode(), ADMIN_USER.encode())
    ok_pass = hmac.compare_digest(password.encode(), admin_password().encode())
    if ok_user and ok_pass:
        with _lock:
            _fails.pop(ip, None)
        logger.info("Вход администратора выполнен (%s)", ip)
        return True
    with _lock:
        _fails.setdefault(ip, []).append(now)
    logger.warning("Неудачная попытка входа в панель администратора (%s)", ip)
    return False


# ---------- зависимости FastAPI ----------

def current_admin(request: Request) -> str | None:
    return read_token(request.cookies.get(COOKIE))


def is_admin(request: Request) -> bool:
    return current_admin(request) is not None


def require_admin(request: Request) -> str:
    """Зависимость для всех эндпоинтов /api/admin/*: без входа — 401."""
    user = current_admin(request)
    if not user:
        raise HTTPException(401, "Требуется вход администратора.")
    return user
