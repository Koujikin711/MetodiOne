from collections.abc import AsyncGenerator
import logging
import re
import ssl
from urllib.parse import unquote

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.engine.url import make_url

from app.config import settings

logger = logging.getLogger("crm.db")

# Публичный TCP Amvera снаружи жив; из контейнера *.tcp-*.amvera.tech часто висит.
_AMVERA_TCP_HOST_IP = {
    "metodione-oct-koujikin.tcp-mia0.amvera.tech": "84.75.220.186",
}
_AMVERA_TCP_HOST_RE = re.compile(
    r"^([a-z0-9-]+)\.tcp-[a-z0-9]+\.amvera\.tech$",
    re.IGNORECASE,
)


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


def _effective_database_url() -> str:
    url = _normalize_database_url(settings.database_url or "")
    if url:
        make_url(url)
        return url
    return "sqlite+aiosqlite:///./crm.db"


def effective_database_url() -> str:
    return _effective_database_url()


def _candidate_hosts(host: str | None) -> list[str]:
    """Сначала внутреннее имя сервиса Amvera, потом TCP-хост, потом IP."""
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
    seen: set[str] = set()
    uniq: list[str] = []
    for item in out:
        if item and item not in seen:
            seen.add(item)
            uniq.append(item)
    return uniq


def _ssl_context():
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def _postgres_connect_args(url: str) -> dict:
    """Amvera TCP отвечает по SSL; plaintext Startup висит до timeout."""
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
    args["ssl"] = _ssl_context()
    return args


def _build_async_creator(url: str):
    """asyncpg connect с перебором host (internal → tcp → ip) и ssl/plain."""
    import asyncpg

    parsed = make_url(url)
    hosts = _candidate_hosts(parsed.host)
    user = parsed.username
    password = unquote(parsed.password) if parsed.password else None
    database = parsed.database
    port = int(parsed.port or 5432)
    base_timeout = 8

    async def _creator():
        errors: list[str] = []
        for host in hosts:
            # Внутренний сервис часто без SSL; TCP-прокси — только SSL.
            ssl_opts: list = [False, _ssl_context()]
            if "amvera.tech" in host or host.replace(".", "").isdigit():
                ssl_opts = [_ssl_context(), False]
            for ssl_opt in ssl_opts:
                mode = "ssl" if ssl_opt else "plain"
                try:
                    conn = await asyncpg.connect(
                        host=host,
                        port=port,
                        user=user,
                        password=password,
                        database=database,
                        timeout=base_timeout,
                        ssl=ssl_opt if ssl_opt else False,
                    )
                    logger.info("postgres connected host=%s mode=%s", host, mode)
                    return conn
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"{host}/{mode}:{type(exc).__name__}")
                    logger.warning(
                        "postgres connect failed host=%s mode=%s err=%s",
                        host,
                        mode,
                        type(exc).__name__,
                    )
        raise TimeoutError("postgres unreachable: " + "; ".join(errors[:8]))

    return _creator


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
                "async_creator": _build_async_creator(url),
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
