from collections.abc import AsyncGenerator
import ssl

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.engine.url import make_url

from app.config import settings


# Если DNS контейнера Amvera к *.tcp-*.amvera.tech зависает — коннект по IP.
_AMVERA_TCP_HOST_IP = {
    "metodione-oct-koujikin.tcp-mia0.amvera.tech": "84.75.220.186",
}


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
        parsed = make_url(url)
        host = (parsed.host or "").lower()
        if host in _AMVERA_TCP_HOST_IP:
            # IP обходит сломанный DNS/hairpin к TCP-прокси; SSL уже без verify hostname.
            try:
                url = parsed.set(host=_AMVERA_TCP_HOST_IP[host]).render_as_string(
                    hide_password=False,
                )
                make_url(url)
            except Exception:
                # Не валим старт API, если rewrite не удался.
                pass
        return url
    return "sqlite+aiosqlite:///./crm.db"
def effective_database_url() -> str:
    return _effective_database_url()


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
    # Amvera TCP / удалённый PG: без SSL Startup висит до connect timeout.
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
