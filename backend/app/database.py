from collections.abc import AsyncGenerator
import logging
import re
import ssl

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.engine.url import make_url

from app.config import settings

logger = logging.getLogger("crm.db")

# Amvera CNPG: из приложения в том же/другом проекте — внутренний rw-сервис, не *.tcp-*.
# Docs: cnpg-<project_slug>-rw; Domains tab may also show amvera-<user>-cnpg-<slug>-rw.
_AMVERA_TCP_TO_INTERNAL = {
    "metodione-oct-koujikin.tcp-mia0.amvera.tech": "cnpg-metodione-oct-rw",
    "metodione-db-metoditj.tcp-mia0.amvera.tech": "cnpg-metodione-db-rw",
    "amvera-metoditj-cnpg-metodione-db-rw": "cnpg-metodione-db-rw",
}
_AMVERA_TCP_HOST_RE = re.compile(
    r"^([a-z0-9-]+)\.tcp-[a-z0-9]+\.amvera\.tech$",
    re.IGNORECASE,
)
_AMVERA_OWNER_SUFFIXES = ("-koujikin", "-metoditj")


def _effective_database_url() -> str:
    url = (settings.database_url or "").strip()
    if url:
        # Amvera/CI sometimes provides values with quotes or even "DATABASE_URL=...".
        # Also accept "postgres://..." which is common but not explicit about driver.
        if url.lower().startswith("database_url="):
            url = url.split("=", 1)[1].strip()
        if (url.startswith('"') and url.endswith('"')) or (url.startswith("'") and url.endswith("'")):
            url = url[1:-1].strip()

        low = url.lower()
        if low.startswith("postgres://"):
            url = "postgresql+asyncpg://" + url[len("postgres://") :]
        elif low.startswith("postgresql://") and not low.startswith("postgresql+"):
            url = "postgresql+asyncpg://" + url[len("postgresql://") :]

        parsed = make_url(url)
        host = (parsed.host or "").lower()
        internal = _AMVERA_TCP_TO_INTERNAL.get(host)
        if internal is None:
            m = _AMVERA_TCP_HOST_RE.match(host)
            if m:
                # metodione-db-metoditj.tcp-… → cnpg-metodione-db-rw (strip owner suffix)
                slug = m.group(1)
                for suffix in _AMVERA_OWNER_SUFFIXES:
                    if slug.endswith(suffix):
                        slug = slug[: -len(suffix)]
                        break
                internal = f"cnpg-{slug}-rw"
        if internal:
            try:
                url = parsed.set(host=internal).render_as_string(hide_password=False)
                make_url(url)
                logger.info("DATABASE_URL host %s -> %s", host, internal)
            except Exception:
                logger.exception("DATABASE_URL internal host rewrite failed")
        else:
            make_url(url)
        return url
    return "sqlite+aiosqlite:///./crm.db"


def effective_database_url() -> str:
    return _effective_database_url()


def _candidate_hosts(host: str | None) -> list[str]:
    """Для /health/db: возможные имена Postgres в Amvera."""
    h = (host or "").strip()
    if not h:
        return []
    out = [h]
    mapped = _AMVERA_TCP_TO_INTERNAL.get(h.lower())
    if mapped:
        out.insert(0, mapped)
    if ".tcp-" in h.lower() and ".amvera.tech" in h.lower():
        short = h.split(".tcp-", 1)[0]
        out.append(short)
        for suffix in _AMVERA_OWNER_SUFFIXES:
            if short.endswith(suffix) and len(short) > len(suffix):
                base = short[: -len(suffix)]
                out.append(base)
                out.insert(0, f"cnpg-{base}-rw")
                break
    if h.startswith("cnpg-") and h.endswith("-rw"):
        out.append(h)
    seen: set[str] = set()
    uniq: list[str] = []
    for item in out:
        if item and item not in seen:
            seen.add(item)
            uniq.append(item)
    return uniq


def _postgres_connect_args(url: str) -> dict:
    """SSL только для внешнего TCP-прокси. Внутренний cnpg-*-rw — plain."""
    args: dict = {"timeout": 12}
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
    # CloudNativePG service внутри кластера Amvera — без SSL.
    if (
        host.startswith("cnpg-")
        or host.startswith("amvera-")
        or ("." not in host and "amvera" not in host)
    ):
        return args
    if ".tcp-" in host and "amvera.tech" in host:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        args["ssl"] = ctx
        return args
    # Прочий удалённый PG — SSL по умолчанию.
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
            }
        )
        kw["connect_args"] = _postgres_connect_args(url)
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
