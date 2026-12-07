"""Дневная раздача архивных лидов менеджерам как «Новый лид».

Правило: из «Архив», первое обращение ≥ 2 месяцев назад → каждому активному
менеджеру компании в «Новый лид» (раз в календарный день, 09:00–11:59).
Квота: users.daily_archive_leads_quota или дефолт LEADS_PER_MANAGER (=6).
Манижа Холикова не участвует.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models import (
    ChatMessage,
    ChatThread,
    Company,
    Lead,
    Pipeline,
    PipelineStage,
    SystemAuditEvent,
    User,
    UserRole,
)
from app.services.lead_assignment import list_company_manager_ids
from app.services.lead_sales_stages import ARCHIVE_STAGE_NAME, stage_id_by_name_in_pipeline
from app.services.manager_new_leads_block import is_kholikova_manizha

logger = logging.getLogger(__name__)

LEADS_PER_MANAGER = 6
FIRST_CONTACT_MIN_DAYS = 60
# Не брать снова лиды, реактивированные недавно (цикл «игнор → Архив → снова»).
REACTIVATION_COOLDOWN_DAYS = 14
REACTIVATE_HOUR_START = 9  # booking_timezone, inclusive
REACTIVATE_HOUR_END = 11  # inclusive → 09:00–11:59
AUDIT_ACTION = "archive_evening_reactivate_done"
MANUAL_AUDIT_ACTION = "archive_manual_reactivate"
# Разово 6.11.2026: по 30 архивных лидов, сверх обычной дневной шестёрки.
ARCHIVE_BURST_DAY = date(2026, 11, 6)
ARCHIVE_BURST_PER_MANAGER = 30
ARCHIVE_BURST_ACTION = "archive_reactivate_burst_2026-11-06"
_BATCH = 2000


@dataclass
class ManagerAssignRow:
    manager_id: int
    manager_name: str | None
    quota: int
    assigned: int


@dataclass
class ArchiveReactivateReport:
    assigned: int = 0
    leads_per_manager: int = LEADS_PER_MANAGER
    managers_total: int = 0
    pool_needed: int = 0
    pool_available: int = 0
    batch_id: str | None = None
    per_manager: list[ManagerAssignRow] = field(default_factory=list)
    skipped_managers: list[ManagerAssignRow] = field(default_factory=list)
    skip_reason: str | None = None


def _tz() -> ZoneInfo:
    try:
        return ZoneInfo(settings.booking_timezone or "Asia/Dushanbe")
    except Exception:
        return ZoneInfo("Asia/Dushanbe")


def _local_now() -> datetime:
    return datetime.now(UTC).astimezone(_tz())


def _is_reactivate_window(local: datetime | None = None) -> bool:
    clock = local or _local_now()
    return REACTIVATE_HOUR_START <= clock.hour <= REACTIVATE_HOUR_END


async def _already_done_today(db: AsyncSession, *, company_id: int, day_key: str) -> bool:
    row = await db.scalar(
        select(SystemAuditEvent.id)
        .where(
            SystemAuditEvent.company_id == company_id,
            SystemAuditEvent.action == AUDIT_ACTION,
            SystemAuditEvent.details == day_key,
        )
        .limit(1),
    )
    return row is not None


async def _mark_done_today(
    db: AsyncSession,
    *,
    company_id: int,
    day_key: str,
    assigned: int,
    managers: int,
) -> None:
    db.add(
        SystemAuditEvent(
            company_id=company_id,
            entity_type="company",
            entity_id=company_id,
            action=AUDIT_ACTION,
            details=day_key,
            user_id=None,
        ),
    )
    db.add(
        SystemAuditEvent(
            company_id=company_id,
            entity_type="company",
            entity_id=company_id,
            action="archive_evening_reactivate_stats",
            details=f"day={day_key};managers={managers};assigned={assigned}",
            user_id=None,
        ),
    )
    await db.flush()


async def _archive_stage_ids_for_company(db: AsyncSession, *, company_id: int) -> list[int]:
    rows = (
        await db.execute(
            select(PipelineStage.id).where(
                PipelineStage.company_id == company_id,
                PipelineStage.name == ARCHIVE_STAGE_NAME,
            ),
        )
    ).all()
    return [int(r[0]) for r in rows]


async def _new_stage_id_by_pipeline(
    db: AsyncSession,
    *,
    company_id: int,
) -> dict[int, int]:
    """pipeline_id → status_id «Новый лид»."""
    out: dict[int, int] = {}
    pipes = (
        await db.execute(
            select(Pipeline.id).where(Pipeline.company_id == company_id).order_by(Pipeline.id.asc()),
        )
    ).scalars().all()
    for pid in pipes:
        sid = await stage_id_by_name_in_pipeline(db, pipeline_id=int(pid), name="Новый лид")
        if sid is None:
            sid = await stage_id_by_name_in_pipeline(db, pipeline_id=int(pid), name="Новый")
        if sid is not None:
            out[int(pid)] = int(sid)
    return out


async def _pipeline_id_for_stage(db: AsyncSession, *, stage_id: int) -> int | None:
    return await db.scalar(select(PipelineStage.pipeline_id).where(PipelineStage.id == stage_id).limit(1))


async def _pick_archive_pool(
    db: AsyncSession,
    *,
    company_id: int,
    archive_stage_ids: list[int],
    need: int,
    now: datetime,
) -> list[tuple[int, int]]:
    """
    Возвращает [(lead_id, status_id), ...] — самые старые по первому обращению.
    status_id нужен, чтобы узнать pipeline для «Новый лид».
    """
    if need <= 0 or not archive_stage_ids:
        return []

    cutoff = now - timedelta(days=FIRST_CONTACT_MIN_DAYS)
    cooldown = now - timedelta(days=REACTIVATION_COOLDOWN_DAYS)

    first_in = (
        select(
            ChatThread.lead_id.label("lead_id"),
            func.min(ChatMessage.created_at).label("first_at"),
        )
        .join(ChatMessage, ChatMessage.thread_id == ChatThread.id)
        .where(
            ChatThread.company_id == company_id,
            ChatThread.lead_id.is_not(None),
            ChatMessage.direction == "in",
        )
        .group_by(ChatThread.lead_id)
        .subquery()
    )

    first_contact = func.coalesce(first_in.c.first_at, Lead.created_at)

    q = (
        select(Lead.id, Lead.status_id)
        .outerjoin(first_in, first_in.c.lead_id == Lead.id)
        .where(
            Lead.company_id == company_id,
            Lead.status_id.in_(archive_stage_ids),
            first_contact.is_not(None),
            first_contact <= cutoff,
            or_(Lead.reactivated_at.is_(None), Lead.reactivated_at < cooldown),
            # Не раздаём закрытые сделки/отказы снова как «Новый лид».
            or_(
                Lead.archived_from_stage.is_(None),
                ~Lead.archived_from_stage.in_(("Удачно", "Отказ")),
            ),
        )
        .order_by(first_contact.asc(), Lead.id.asc())
        .limit(need)
    )
    rows = (await db.execute(q)).all()
    return [(int(r[0]), int(r[1])) for r in rows]


async def list_company_manager_quotas(
    db: AsyncSession,
    *,
    company_id: int,
    default_quota: int = LEADS_PER_MANAGER,
    force_quota: int | None = None,
) -> list[tuple[int, int]]:
    """[(manager_id, daily_quota), ...] — персональная квота или дефолт.

    force_quota подменяет число, но не включает тех, у кого квота явно 0.
    """
    rows = (
        await db.execute(
            select(User.id, User.daily_archive_leads_quota, User.full_name).where(
                User.company_id == company_id,
                User.role == UserRole.manager,
                User.is_active.is_(True),
                User.accepts_new_leads.is_(True),
            ).order_by(User.id.asc()),
        )
    ).all()
    out: list[tuple[int, int]] = []
    for uid, quota, full_name in rows:
        if is_kholikova_manizha(full_name):
            continue
        if quota is not None and int(quota) <= 0:
            continue
        q = int(force_quota) if force_quota is not None else (
            int(quota) if quota is not None else int(default_quota)
        )
        if q <= 0:
            continue
        out.append((int(uid), q))
    return out


async def _manager_names_map(db: AsyncSession, manager_ids: list[int]) -> dict[int, str | None]:
    if not manager_ids:
        return {}
    rows = (
        await db.execute(select(User.id, User.full_name).where(User.id.in_(manager_ids)))
    ).all()
    return {int(r[0]): (str(r[1]) if r[1] else None) for r in rows}


async def reactivate_company_archive_leads_report(
    db: AsyncSession,
    *,
    company_id: int,
    now: datetime | None = None,
    leads_per_manager: int = LEADS_PER_MANAGER,
    force_quota: int | None = None,
    source: str = "archive_evening",
) -> ArchiveReactivateReport:
    """Раздаёт архив по менеджерам; возвращает детальный отчёт по квотам."""
    clock = now or datetime.now(UTC)
    if clock.tzinfo is None:
        clock = clock.replace(tzinfo=UTC)

    effective_per = int(force_quota) if force_quota is not None else int(leads_per_manager)
    report = ArchiveReactivateReport(leads_per_manager=max(1, effective_per))

    managers = await list_company_manager_quotas(
        db,
        company_id=company_id,
        default_quota=leads_per_manager,
        force_quota=force_quota,
    )
    report.managers_total = len(managers)
    names = await _manager_names_map(db, [mid for mid, _ in managers])
    if not managers:
        report.skip_reason = "no_eligible_managers"
        return report

    archive_ids = await _archive_stage_ids_for_company(db, company_id=company_id)
    if not archive_ids:
        report.skip_reason = "no_archive_stage"
        report.skipped_managers = [
            ManagerAssignRow(manager_id=mid, manager_name=names.get(mid), quota=q, assigned=0)
            for mid, q in managers
        ]
        return report

    new_by_pipe = await _new_stage_id_by_pipeline(db, company_id=company_id)
    if not new_by_pipe:
        report.skip_reason = "no_new_lead_stage"
        report.skipped_managers = [
            ManagerAssignRow(manager_id=mid, manager_name=names.get(mid), quota=q, assigned=0)
            for mid, q in managers
        ]
        return report

    need = sum(q for _, q in managers)
    report.pool_needed = need
    pool = await _pick_archive_pool(
        db,
        company_id=company_id,
        archive_stage_ids=archive_ids,
        need=need,
        now=clock,
    )
    report.pool_available = len(pool)
    if not pool:
        report.skip_reason = "empty_archive_pool"
        report.skipped_managers = [
            ManagerAssignRow(manager_id=mid, manager_name=names.get(mid), quota=q, assigned=0)
            for mid, q in managers
        ]
        return report

    # status_id → pipeline_id cache
    stage_pipe: dict[int, int] = {}
    for _, sid in pool:
        if sid not in stage_pipe:
            pid = await _pipeline_id_for_stage(db, stage_id=sid)
            if pid is not None:
                stage_pipe[sid] = int(pid)

    batch_id = uuid.uuid4().hex[:12]
    report.batch_id = batch_id
    assigned = 0
    cursor = 0
    for mid, quota in managers:
        chunk = pool[cursor : cursor + quota]
        cursor += quota
        got = 0
        for lead_id, status_id in chunk:
            pipe_id = stage_pipe.get(status_id)
            new_sid = new_by_pipe.get(pipe_id) if pipe_id is not None else None
            if new_sid is None:
                continue
            await db.execute(
                update(Lead)
                .where(Lead.id == lead_id, Lead.company_id == company_id)
                .values(
                    status_id=int(new_sid),
                    manager_id=int(mid),
                    reactivated_at=clock,
                ),
            )
            db.add(
                SystemAuditEvent(
                    company_id=company_id,
                    entity_type="lead",
                    entity_id=lead_id,
                    action="manager_reassigned",
                    details=(
                        f"batch_id={batch_id};source={source};manager_id={mid};quota={quota}"
                    ),
                    user_id=None,
                ),
            )
            assigned += 1
            got += 1
        row = ManagerAssignRow(
            manager_id=int(mid),
            manager_name=names.get(mid),
            quota=int(quota),
            assigned=got,
        )
        if got > 0:
            report.per_manager.append(row)
        else:
            report.skipped_managers.append(row)

    report.assigned = assigned
    if assigned < need and report.skip_reason is None:
        report.skip_reason = "pool_exhausted"
    await db.flush()
    return report


async def reactivate_company_archive_leads(
    db: AsyncSession,
    *,
    company_id: int,
    now: datetime | None = None,
    leads_per_manager: int = LEADS_PER_MANAGER,
    force_quota: int | None = None,
) -> int:
    """Раздаёт архив по менеджерам компании. Возвращает число назначенных лидов."""
    report = await reactivate_company_archive_leads_report(
        db,
        company_id=company_id,
        now=now,
        leads_per_manager=leads_per_manager,
        force_quota=force_quota,
    )
    return int(report.assigned)


async def mark_manual_archive_reactivate(
    db: AsyncSession,
    *,
    company_id: int,
    user_id: int | None,
    report: ArchiveReactivateReport,
) -> None:
    """Аудит ручной раздачи + обновление админ-метки статистики."""
    local = _local_now()
    day_key = local.strftime("%Y-%m-%d")
    details = (
        f"day={day_key};managers={report.managers_total};assigned={report.assigned};"
        f"per={report.leads_per_manager};batch_id={report.batch_id or '-'};source=manual"
    )
    db.add(
        SystemAuditEvent(
            company_id=company_id,
            entity_type="company",
            entity_id=company_id,
            action=MANUAL_AUDIT_ACTION,
            details=details,
            user_id=user_id,
        ),
    )
    db.add(
        SystemAuditEvent(
            company_id=company_id,
            entity_type="company",
            entity_id=company_id,
            action="archive_evening_reactivate_stats",
            details=f"day={day_key};managers={report.managers_total};assigned={report.assigned}",
            user_id=user_id,
        ),
    )
    await db.flush()


async def get_latest_archive_evening_stats(
    db: AsyncSession,
    *,
    company_id: int,
) -> dict[str, object]:
    """Последняя дневная раздача Архива для админ-метки."""
    local = _local_now()
    today = local.strftime("%Y-%m-%d")
    row = (
        await db.execute(
            select(SystemAuditEvent)
            .where(
                SystemAuditEvent.company_id == company_id,
                SystemAuditEvent.action == "archive_evening_reactivate_stats",
            )
            .order_by(SystemAuditEvent.id.desc())
            .limit(1),
        )
    ).scalar_one_or_none()

    day: str | None = None
    assigned = 0
    managers = 0
    if row is not None and row.details:
        parts = {}
        for chunk in str(row.details).split(";"):
            if "=" in chunk:
                k, v = chunk.split("=", 1)
                parts[k.strip()] = v.strip()
        day = parts.get("day")
        try:
            assigned = int(parts.get("assigned") or 0)
        except ValueError:
            assigned = 0
        try:
            managers = int(parts.get("managers") or 0)
        except ValueError:
            managers = 0

    return {
        "day": day,
        "assigned": assigned,
        "managers": managers,
        "ran_today": bool(day and day == today),
        "has_run": day is not None,
    }


async def run_archive_evening_reactivate_tick(
    db: AsyncSession,
    *,
    force: bool = False,
    local_now: datetime | None = None,
) -> int:
    """
    Тик раз в ~минуту из _reminder_loop.
    В окне 09:00–11:59 локального TZ (booking_timezone) — по одному прогону на компанию в день.
    force=True — игнор окна (для тестов/ручного вызова).
    """
    local = local_now or _local_now()
    if not force and not _is_reactivate_window(local):
        return 0

    day_key = local.strftime("%Y-%m-%d")
    now_utc = datetime.now(UTC)
    total = 0

    companies = (
        await db.execute(select(Company.id).order_by(Company.id.asc()))
    ).scalars().all()

    for cid in companies:
        company_id = int(cid)
        if await _already_done_today(db, company_id=company_id, day_key=day_key):
            continue
        managers = await list_company_manager_ids(db, company_id=company_id)
        if not managers:
            await _mark_done_today(db, company_id=company_id, day_key=day_key, assigned=0, managers=0)
            continue
        n = await reactivate_company_archive_leads(
            db,
            company_id=company_id,
            now=now_utc,
        )
        await _mark_done_today(
            db,
            company_id=company_id,
            day_key=day_key,
            assigned=n,
            managers=len(managers),
        )
        if n:
            logger.info(
                "archive daytime reactivate company=%s assigned=%s managers=%s",
                company_id,
                n,
                len(managers),
            )
        total += n

    return total


async def run_archive_reactivate_recent_days_now(
    db: AsyncSession,
    *,
    local_now: datetime | None = None,
) -> int:
    """Сразу раздаёт архив за вчера и сегодня, если за этот день отметки ещё нет.

    Окно 09:00–11:59 не проверяется. Повторный старт не раздаёт день второй раз.
    """
    local = local_now or _local_now()
    days = (local.date() - timedelta(days=1), local.date())
    now_utc = datetime.now(UTC)
    total = 0
    companies = (await db.execute(select(Company.id).order_by(Company.id.asc()))).scalars().all()
    for day in days:
        day_key = day.isoformat()
        for cid in companies:
            company_id = int(cid)
            if await _already_done_today(db, company_id=company_id, day_key=day_key):
                logger.info("archive catch-up skip company=%s day=%s already done", company_id, day_key)
                continue
            managers = await list_company_manager_ids(db, company_id=company_id)
            if not managers:
                await _mark_done_today(db, company_id=company_id, day_key=day_key, assigned=0, managers=0)
                continue
            n = await reactivate_company_archive_leads(db, company_id=company_id, now=now_utc)
            await _mark_done_today(
                db,
                company_id=company_id,
                day_key=day_key,
                assigned=n,
                managers=len(managers),
            )
            logger.info(
                "archive catch-up company=%s day=%s assigned=%s managers=%s",
                company_id,
                day_key,
                n,
                len(managers),
            )
            total += n
    return total


async def run_archive_burst_once(db: AsyncSession) -> int:
    """6.11.2026: один раз по 30 архивных лидов каждому. Повторный старт не шлёт снова."""
    if _local_now().date() != ARCHIVE_BURST_DAY:
        return 0
    companies = (await db.execute(select(Company.id).order_by(Company.id.asc()))).scalars().all()
    total = 0
    now_utc = datetime.now(UTC)
    for cid in companies:
        company_id = int(cid)
        already = await db.scalar(
            select(SystemAuditEvent.id)
            .where(
                SystemAuditEvent.company_id == company_id,
                SystemAuditEvent.action == ARCHIVE_BURST_ACTION,
            )
            .limit(1),
        )
        if already is not None:
            continue
        n = await reactivate_company_archive_leads(
            db,
            company_id=company_id,
            now=now_utc,
            leads_per_manager=ARCHIVE_BURST_PER_MANAGER,
            force_quota=ARCHIVE_BURST_PER_MANAGER,
        )
        db.add(
            SystemAuditEvent(
                company_id=company_id,
                entity_type="company",
                entity_id=company_id,
                action=ARCHIVE_BURST_ACTION,
                details=f"assigned={n};per_manager={ARCHIVE_BURST_PER_MANAGER}",
                user_id=None,
            ),
        )
        await db.flush()
        logger.info("archive burst company=%s assigned=%s", company_id, n)
        total += n
    return total
