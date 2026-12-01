from collections.abc import AsyncGenerator
import ssl

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.engine.url import make_url

from app.config import settings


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

        # Validate early to fail with a clear error in logs.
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
    # metodione-oct-koujikin.tcp-mia0.amvera.tech → metodione-oct-koujikin, metodione-oct
    if ".tcp-" in h.lower() and ".amvera.tech" in h.lower():
        short = h.split(".tcp-", 1)[0]
        out.append(short)
        if short.endswith("-koujikin") and len(short) > len("-koujikin"):
            out.append(short[: -len("-koujikin")])
    seen: set[str] = set()
    uniq: list[str] = []
    for item in out:
        if item and item not in seen:
            seen.add(item)
            uniq.append(item)
    return uniq


def _postgres_connect_args(url: str) -> dict:
    """Amvera TCP (*.tcp-*.amvera.tech) отвечает только по SSL; plaintext Startup висит до timeout."""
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
