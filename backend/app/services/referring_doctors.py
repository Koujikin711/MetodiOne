"""Врачи, которых можно указать в «Направил» (невролог / эндокринолог)."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import BookingSpecialist, User
from app.services.payroll_rules import payroll_profile


async def load_referring_doctors(
    db: AsyncSession,
    *,
    company_id: int,
) -> dict[int, tuple[str, str]]:
    """user_id → (ФИО, специализация)."""
    rows = (
        await db.execute(
            select(BookingSpecialist, User)
            .join(User, User.id == BookingSpecialist.crm_user_id)
            .where(
                BookingSpecialist.company_id == company_id,
                BookingSpecialist.is_active.is_(True),
                BookingSpecialist.crm_user_id.is_not(None),
                User.company_id == company_id,
                User.is_active.is_(True),
            )
        )
    ).all()
    out: dict[int, tuple[str, str]] = {}
    for spec, user in rows:
        profile = payroll_profile("expert", spec.specialization)
        if profile not in ("neurologist", "endocrinologist", "neurologist_referral"):
            continue
        title = (spec.specialization or "").strip() or "Врач"
        out[int(user.id)] = ((user.full_name or spec.full_name or "").strip(), title)
    return out