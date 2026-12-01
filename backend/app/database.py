from collections.abc import AsyncGenerator
import logging
import re
import ssl

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.engine.url import make_url

from app.config import settings

logger = logging.getLogger("crm.db")

_AMVERA_TCP_HOST_RE = re.compile(
    r"^([a-z0-9-]+)\.tcp-[a-z0-9]+\.amvera\.tech$",
    re.IGNORECASE,
)
_AMVERA_TCP_HOST_IP = {
    "metodione-oct-koujikin.tcp-mia0.amvera.tech": "84.75.220.186",
}


def _normalize_database_url(raw: str) -> str:
    url = (raw or "").strip()
    if not url:
        return ""
    if url.lower().startswith("database_url="):
        url = url.split("=", 1)[1].strip()
    if (url.startswith('"') and url.endswith('"')) or (url.startswith("'") and url.endswith("'")):
        url = url[1:-1].strip()

    low = url.lower()
    if low.startswith("postgres://"):
        url = "postgresql+asyncpg://" + url[len("postgres://") :]
    elif low.startswith("postgresql://") and not low.startswith("postgresql+"):
        url = "postgresql+asyncpg://" + url[len("postgresql://") :]
    return url


def _prefer_amvera_internal_host(url: str) -> str:
    """*.tcp-*.amvera.tech снаружи ок, из контейнера часто висит — пробуем имя сервиса.

    Amvera в одном проекте резолвит сервис PostgreSQL по short-name без .tcp-...
    """
    try:
        parsed = make_url(url)
    except Exception:
        return url
    host = parsed.host or ""
    m = _AMVERA_TCP_HOST_RE.match(host)
    if not m:
        return url
    internal = m.group(1)
    try:
        return parsed.set(host=internal).render_as_string(hide_password=False)
    except Exception:
        # fallback: грубая замена хоста
        return url.replace(f"@{host}", f"@{internal}").replace(f"@{host}:", f"@{internal}:")


def _effective_database_url() -> str:
    url = _normalize_database_url(settings.database_url or "")
    if not url:
        return "sqlite+aiosqlite:///./crm.db"
    make_url(url)
    # Сначала внутренний хост (без tcp-прокси).
    preferred = _prefer_amvera_internal_host(url)
    try:
        make_url(preferred)
        if preferred != url:
            logger.info(
                "DATABASE_URL host rewrite %s -> %s",
                make_url(url).host,
                make_url(preferred).host,
            )
        return preferred
    except Exception:
        return url


def effective_database_url() -> str:
    return _effective_database_url()


def _candidate_hosts(host: str | None) -> list[str]:
    h = (host or "").strip()
    out: list[str] = []
    m = _AMVERA_TCP_HOST_RE.match(h)
    if m:
        out.append(m.group(1))
    if h:
        out.append(h)
    ip = _AMVERA_TCP_HOST_IP.get(h.lower())
    if ip:
        out.append(ip)
    # если уже переписали на internal — добавим исходный tcp и ip из map по short name
    if h and "." not in h:
        for tcp_host, ip in _AMVERA_TCP_HOST_IP.items():
            if tcp_host.startswith(h + "."):
                out.append(tcp_host)
                out.append(ip)
    seen: set[str] = set()
    uniq: list[str] = []
    for item in out:
        if item and item not in seen:
            seen.add(item)
            uniq.append(item)
    return uniq


def _postgres_connect_args(url: str) -> dict:
    """SSL для удалённого PG. Внутренний Amvera-сервис может принять и plain — asyncpg
    с ssl=context к нему обычно тоже ок (или сервер откажет быстро).
    """
    args: dict = {"timeout": 8}
    try:
        parsed = make_url(url)
    except Exception:
        return args
    host = (parsed.host or "").lower()
    if not host or host in {"localhost", "127.0.0.1", "::1"}:
        return args
    q = {str(k).lower(): str(v).lower() for k, v in dict(parsed.query or {}).items()}
    sslmode = q.get("sslmode") or q.get("ssl") or ""
    if sslmode in {"disable", "false", "0", "off"}:
        return args
    # Для short-name (internal) не форсим SSL — иначе hang/ошибка на plain-only.
    if "." not in host and "amvera" not in host:
        return args
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    args["ssl"] = ctx
    return args


def _engine_kwargs() -> dict:
    url = _effective_database_url()
    kw: dict = {"echo": False, "pool_pre_ping": True}
    if "asyncpg" in url or url.startswith("postgresql"):
        kw.update(
            {
                "pool_size": max(1, int(settings.db_pool_size)),
                "max_overflow": max(0, int(settings.db_max_overflow)),
                "pool_timeout": max(1, int(settings.db_pool_timeout)),
                "pool_recycle": max(60, int(settings.db_pool_recycle_seconds)),
                "connect_args": _postgres_connect_args(url),
            }
        )
    return kw


engine = create_async_engine(_effective_database_url(), **_engine_kwargs())

AsyncSessionLocal = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False,
)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
