from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.services.chief_expert_access import assert_owner_admin_or_chief_expert
from app.core.deps import CurrentCompanyId, CurrentUser
from app.database import get_db
from app.models import Company, TariffPlan, UserRole
from app.services.background_events import list_background_events
from app.services.mail import send_email
from app.services.demo_provision import provision_demo_account
from app.schemas.email_types import RelaxedEmailStr
from app.services.tariff import count_company_active_users, count_company_integrations

router = APIRouter(prefix="/system", tags=["system"])


class SmtpConfigRead(BaseModel):
    host: str
    port: int
    user: str
    from_email: str
    has_password: bool
    public_app_url: str
    public_api_base_url: str


class SmtpTestBody(BaseModel):
    to_email: str = Field(..., min_length=3, max_length=320)


class DemoRequestBody(BaseModel):
    full_name: str = Field(..., min_length=2, max_length=255)
    phone: str = Field(..., min_length=7, max_length=32)
    email: RelaxedEmailStr
    message: str | None = Field(default=None, max_length=2000)


@router.get("/smtp", response_model=SmtpConfigRead)
async def smtp_config(current_user: CurrentUser) -> SmtpConfigRead:
    if current_user.role != UserRole.owner:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Только владелец")
    return SmtpConfigRead(
        host=settings.smtp_host,
        port=settings.smtp_port,
        user=settings.smtp_user,
        from_email=settings.smtp_from,
        has_password=bool(settings.smtp_password),
        public_app_url=settings.public_app_url,
        public_api_base_url=settings.public_api_base_url,
    )


@router.post("/smtp/test")
async def smtp_test(body: SmtpTestBody, current_user: CurrentUser) -> dict:
    if current_user.role != UserRole.owner:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Только владелец")
    ok, mail_err = send_email(
        body.to_email.strip(),
        "CRM SMTP test",
        "Тестовое письмо CRM: SMTP настроен корректно.",
    )
    if not ok:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=mail_err
            or "SMTP test failed. Check SMTP_HOST/PORT/USER/PASSWORD/FROM and server network access.",
        )
    return {"ok": True}


class StudioEventBody(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    props: dict | None = None
    path: str | None = Field(default=None, max_length=500)
    lang: str | None = Field(default=None, max_length=16)


@router.post("/studio-event")
async def studio_event(body: StudioEventBody) -> dict:
    """Public fire-and-forget funnel events from the studio landing / demos."""
    # Keep light: structured log only — no auth, no persistence dependency.
    safe_name = body.name.strip()[:120]
    print(
        f"[studio-event] name={safe_name!r} path={body.path!r} lang={body.lang!r} props={body.props!r}",
        flush=True,
    )
    return {"ok": True}


@router.post("/demo-request")
async def demo_request(
    body: DemoRequestBody,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict:
    phone_norm = "".join(ch for ch in body.phone if ch.isdigit())
    if len(phone_norm) < 7:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Некорректный телефон")
    try:
        await provision_demo_account(
            db,
            full_name=body.full_name.strip(),
            phone=body.phone.strip(),
            email=str(body.email).strip(),
            message=(body.message or "").strip() or None,
        )
        await db.commit()
    except ValueError as e:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e)) from e
    except RuntimeError as e:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from e
    except Exception:
        await db.rollback()
        raise
    return {"ok": True, "message": "На указанный email отправлены логин и пароль для входа в демо."}


class BackgroundEventRead(BaseModel):
    ts: str
    source: str
    ok: bool
    message: str
    detail: str | None = None


@router.get("/background-events", response_model=list[BackgroundEventRead])
async def get_background_events(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: CurrentUser,
    limit: int = Query(50, ge=1, le=100),
) -> list[BackgroundEventRead]:
    await assert_owner_admin_or_chief_expert(db, current_user)
    raw = list_background_events(limit)
    return [BackgroundEventRead(**x) for x in raw]


class TariffStatusRead(BaseModel):
    max_active_users: int
    max_integrations: int
    platform_max_active_users: int
    platform_max_integrations: int
    company_override_active_users: int | None = None
    company_override_integrations: int | None = None
    tariff_plan_id: int | None = None
    tariff_plan_name: str | None = None
    active_users: int
    integrations: int


class TariffAccessRead(BaseModel):
    """Текущий тариф компании: разрешённые функции и подсказки по апгрейду."""

    plan_id: int | None = None
    plan_name: str | None = None
    enabled_features: list[str]
    feature_labels: dict[str, str]
    upgrade_hints: dict[str, list[str]]


@router.get("/tariff", response_model=TariffStatusRead)
async def get_tariff_status(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: CurrentUser,
    company_id: CurrentCompanyId,
) -> TariffStatusRead:
    await assert_owner_admin_or_chief_expert(db, current_user)
    from app.services.tariff_effective import effective_tariff_max_active_users, effective_tariff_max_integrations

    au = await count_company_active_users(db, company_id)
    ig = await count_company_integrations(db, company_id)
    eff_u = await effective_tariff_max_active_users(db, company_id)
    eff_i = await effective_tariff_max_integrations(db, company_id)
    comp = await db.get(Company, company_id)
    plan_name = None
    plan_id = None
    if comp and comp.tariff_plan_id:
        pl = await db.get(TariffPlan, comp.tariff_plan_id)
        if pl is not None:
            plan_id = pl.id
            plan_name = pl.name
    return TariffStatusRead(
        max_active_users=eff_u,
        max_integrations=eff_i,
        platform_max_active_users=int(settings.tariff_max_active_users),
        platform_max_integrations=int(settings.tariff_max_integrations),
        company_override_active_users=comp.tariff_max_active_users if comp else None,
        company_override_integrations=comp.tariff_max_integrations if comp else None,
        tariff_plan_id=plan_id,
        tariff_plan_name=plan_name,
        active_users=au,
        integrations=ig,
    )


@router.get("/tariff-access", response_model=TariffAccessRead)
async def get_tariff_access(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: CurrentUser,
    company_id: CurrentCompanyId,
) -> TariffAccessRead:
    from app.services.tariff_catalog import ALL_FEATURE_KEYS, FEATURE_LABELS
    from app.services.tariff_plan_access import enabled_features_for_company, plan_names_including_feature

    if current_user.role == UserRole.super_owner:
        all_keys = sorted(ALL_FEATURE_KEYS)
        return TariffAccessRead(
            plan_id=None,
            plan_name=None,
            enabled_features=all_keys,
            feature_labels=dict(FEATURE_LABELS),
            upgrade_hints={},
        )
    allowed = await enabled_features_for_company(db, company_id)
    comp = await db.get(Company, company_id)
    plan_id = None
    plan_name = None
    if comp and comp.tariff_plan_id:
        pl = await db.get(TariffPlan, comp.tariff_plan_id)
        if pl is not None:
            plan_id = pl.id
            plan_name = pl.name
    upgrade_hints: dict[str, list[str]] = {}
    for key in sorted(ALL_FEATURE_KEYS):
        if key not in allowed:
            upgrade_hints[key] = await plan_names_including_feature(db, key)
    return TariffAccessRead(
        plan_id=plan_id,
        plan_name=plan_name,
        enabled_features=sorted(allowed),
        feature_labels=dict(FEATURE_LABELS),
        upgrade_hints=upgrade_hints,
    )


class ArchiveEveningStatsRead(BaseModel):
    day: str | None = None
    assigned: int = 0
    managers: int = 0
    ran_today: bool = False
    has_run: bool = False


class ArchiveReactivateBody(BaseModel):
    """Ручная раздача из Архива: каждому eligible-менеджеру по N лидов."""

    leads_per_manager: int = Field(20, ge=1, le=100)


class ArchiveManagerAssignRead(BaseModel):
    manager_id: int
    manager_name: str | None = None
    quota: int
    assigned: int


class ArchiveReactivateResult(BaseModel):
    assigned: int
    leads_per_manager: int
    managers_total: int
    pool_needed: int
    pool_available: int
    batch_id: str | None = None
    per_manager: list[ArchiveManagerAssignRead]
    skipped_managers: list[ArchiveManagerAssignRead]
    skip_reason: str | None = None


@router.get("/archive-evening-stats", response_model=ArchiveEveningStatsRead)
async def get_archive_evening_stats(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: CurrentUser,
    company_id: CurrentCompanyId,
) -> ArchiveEveningStatsRead:
    """Метка раздачи Архива — только owner/admin (менеджерам 403)."""
    if current_user.role not in (UserRole.owner, UserRole.admin, UserRole.super_owner):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Только администратор")
    from app.services.archive_evening_reactivate import get_latest_archive_evening_stats

    data = await get_latest_archive_evening_stats(db, company_id=company_id)
    return ArchiveEveningStatsRead(**data)


@router.post("/archive-evening-reactivate", response_model=ArchiveReactivateResult)
async def run_archive_evening_reactivate_now(
    body: ArchiveReactivateBody,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: CurrentUser,
    company_id: CurrentCompanyId,
) -> ArchiveReactivateResult:
    """
    Разовая раздача из Архива → «Новый лид» каждому eligible-менеджеру.

    Не зависит от дневного окна 09:00–11:59 и отметки «уже сегодня».
    Учитывает accepts_new_leads, квоту 0, блок Манижи; force_quota=N всем остальным.
    Фильтры пула: Архив, первое обращение ≥ 60 дней, cooldown 14 дней, не из Удачно/Отказ.
    """
    if current_user.role not in (UserRole.owner, UserRole.admin, UserRole.super_owner):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Только администратор")

    from app.services.archive_evening_reactivate import (
        mark_manual_archive_reactivate,
        reactivate_company_archive_leads_report,
    )

    report = await reactivate_company_archive_leads_report(
        db,
        company_id=company_id,
        leads_per_manager=int(body.leads_per_manager),
        force_quota=int(body.leads_per_manager),
        source="archive_manual",
    )
    await mark_manual_archive_reactivate(
        db,
        company_id=company_id,
        user_id=int(current_user.id),
        report=report,
    )
    await db.commit()
    return ArchiveReactivateResult(
        assigned=report.assigned,
        leads_per_manager=report.leads_per_manager,
        managers_total=report.managers_total,
        pool_needed=report.pool_needed,
        pool_available=report.pool_available,
        batch_id=report.batch_id,
        per_manager=[
            ArchiveManagerAssignRead(
                manager_id=r.manager_id,
                manager_name=r.manager_name,
                quota=r.quota,
                assigned=r.assigned,
            )
            for r in report.per_manager
        ],
        skipped_managers=[
            ArchiveManagerAssignRead(
                manager_id=r.manager_id,
                manager_name=r.manager_name,
                quota=r.quota,
                assigned=r.assigned,
            )
            for r in report.skipped_managers
        ],
        skip_reason=report.skip_reason,
    )

