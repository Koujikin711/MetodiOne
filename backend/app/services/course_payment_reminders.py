"""Предупреждение о конце месячного срока оплаты курса."""

from __future__ import annotations

from datetime import UTC, date, datetime, time
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Lead, Task, TaskStatus, User
from app.models.curator_journal import CuratorCourseFlow, CuratorFlowMembership
from app.services.course_flow_from_kpi import sale_local_day
from app.services.task_repeat import as_clinic_naive
from app.services.task_team_chat import notify_manager_task_in_chat

_BOOKING_TZ = ZoneInfo("Asia/Dushanbe")


def payment_reminder_marker(membership_id: int, ends_on: date) -> str:
    return f"[course-pay:{int(membership_id)}:{ends_on.isoformat()}]"


async def run_course_payment_reminder_tick(db: AsyncSession) -> int:
    """За 3 дня до конца месячной оплаты ставит задачу менеджеру. Без менеджера — куратору."""
    from app.routers.curator_journal import _program_by_membership

    today = sale_local_day(datetime.now(UTC))
    flows = list(
        (
            await db.execute(
                select(CuratorCourseFlow).where(CuratorCourseFlow.status == "active")
            )
        ).scalars().all()
    )
    if not flows:
        return 0
    flow_by_id = {int(flow.id): flow for flow in flows}
    members = list(
        (
            await db.execute(
                select(CuratorFlowMembership).where(
                    CuratorFlowMembership.flow_id.in_(list(flow_by_id)),
                    CuratorFlowMembership.left_on.is_(None),
                )
            )
        ).scalars().all()
    )
    if not members:
        return 0

    by_company: dict[int, list[CuratorFlowMembership]] = {}
    for member in members:
        by_company.setdefault(int(member.company_id), []).append(member)

    created = 0
    for company_id, company_members in by_company.items():
        programs = await _program_by_membership(
            db, company_id=company_id, memberships=company_members
        )
        for member in company_members:
            program = programs.get(int(member.id)) or {}
            if not program.get("payment_warn"):
                continue
            ends_on = program.get("payment_period_ends_on")
            if not isinstance(ends_on, date):
                continue
            marker = payment_reminder_marker(int(member.id), ends_on)
            existing = (
                await db.execute(
                    select(Task.id).where(
                        Task.company_id == company_id,
                        Task.description.contains(marker),
                    ).limit(1)
                )
            ).scalar_one_or_none()
            if existing is not None:
                continue
            assignee = await _assignee_for_member(db, member, flow_by_id.get(int(member.flow_id)))
            if assignee is None:
                continue
            days_left = int(program.get("payment_days_remaining") or 0)
            when = "сегодня" if days_left <= 0 else f"через {days_left} дн."
            end_label = ends_on.strftime("%d.%m.%Y")
            task = Task(
                company_id=company_id,
                title=f"Срок оплаты заканчивается: {member.display_name}"[:255],
                deadline=as_clinic_naive(datetime.combine(ends_on, time(18, 0), tzinfo=_BOOKING_TZ)),
                status=TaskStatus.pending,
                assigned_to=int(assignee.id),
                created_by_user_id=None,
                description=(
                    f"Месячный срок оплаты заканчивается {when}, {end_label}.\n"
                    f"Телефон: {member.phone or '—'}\n"
                    f"{marker}"
                ),
                related_lead_id=int(member.lead_id) if member.lead_id is not None else None,
            )
            db.add(task)
            await db.flush()
            await notify_manager_task_in_chat(
                db,
                company_id=company_id,
                creator=None,
                assignee=assignee,
                task=task,
            )
            created += 1
    return created


async def _assignee_for_member(
    db: AsyncSession,
    member: CuratorFlowMembership,
    flow: CuratorCourseFlow | None,
) -> User | None:
    manager_id = None
    if member.lead_id is not None:
        lead = await db.get(Lead, int(member.lead_id))
        if lead is not None and lead.manager_id is not None:
            manager_id = int(lead.manager_id)
    if manager_id is not None:
        manager = await db.get(User, manager_id)
        if manager is not None and manager.is_active and manager.company_id == member.company_id:
            return manager
    if flow is not None and flow.curator_user_id is not None:
        curator = await db.get(User, int(flow.curator_user_id))
        if curator is not None and curator.is_active and curator.company_id == member.company_id:
            return curator
    return None
