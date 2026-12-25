from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import and_, exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models import (
    BookingAppointment,
    ChatMessage,
    ChatThread,
    Integration,
    IntegrationProvider,
    Lead,
    PipelineStage,
    SystemAuditEvent,
    User,
)
from app.services.audit import write_audit_event
from app.services.chat_thread_state import touch_thread_on_message
from app.services.green_api_send import send_green_text
from app.services.phone_match import whatsapp_e164_digits

_DEFAULT_TEMPLATES = {
    "greeting": "Здравствуйте, {name}! Спасибо за сообщение.",
    "confirm": "Вы записаны на {date} в {time}. Ответственный менеджер: {manager}.",
    "reminder_24h": "Напоминание: ваша запись {date} в {time}.",
    "reminder_2h": "Через 2 часа запись: {date} в {time}.",
    "reactivation": "Мы давно не общались. Готовы снова помочь вам.",
    "waiting_callback": (
        "Здравствуйте, {name}! Напоминаем: сегодня в {time} ({date}) с вами свяжется менеджер {manager}."
    ),
}


def _templates_from_integration_config(config: dict | None) -> dict[str, str]:
    if not isinstance(config, dict):
        return dict(_DEFAULT_TEMPLATES)
    raw = config.get("templates")
    out = dict(_DEFAULT_TEMPLATES)
    if isinstance(raw, dict):
        for k in _DEFAULT_TEMPLATES:
            v = raw.get(k)
            if isinstance(v, str) and v.strip():
                out[k] = v.strip()
    return out


def _render_template(text: str, ctx: dict[str, str]) -> str:
    out = text
    for k, v in ctx.items():
        out = out.replace("{" + k + "}", v)
    return out


def _chat_id_from_thread_or_phone(thread: ChatThread | None, phone: str | None) -> str | None:
    """chatId для Green API: всегда E.164 с кодом 992 для локальных TJ-номеров."""
    if thread and (thread.external_chat_id or "").strip():
        ext = thread.external_chat_id.strip()
        local = ext.split("@", 1)[0]
        digits = whatsapp_e164_digits(local)
        if digits:
            return f"{digits}@c.us"
        return ext
    digits = whatsapp_e164_digits(phone)
    return f"{digits}@c.us" if digits else None


def _booking_notify_phone(lead: Lead | None, appointment: BookingAppointment) -> str | None:
    """Номер для оповещения: телефон карточки, иначе телефон в записи."""
    for raw in (
        (lead.phone if lead else None),
        getattr(appointment, "patient_phone", None),
    ):
        if raw and str(raw).strip():
            return str(raw).strip()
    return None


async def _has_event(db: AsyncSession, *, entity_type: str, entity_id: int | None, action: str) -> bool:
    q = select(
        exists().where(
            and_(
                SystemAuditEvent.entity_type == entity_type,
                SystemAuditEvent.entity_id == entity_id,
                SystemAuditEvent.action == action,
            )
        )
    )
    return bool((await db.execute(q)).scalar())


async def _active_green_integration_for_pipeline(
    db: AsyncSession,
    pipeline_id: int | None,
    *,
    also_pipeline_ids: list[int | None] | None = None,
) -> Integration | None:
    """Green API для подтверждения записи.

    Сначала воронка лида/треда/записи; если WhatsApp висит на другой воронке
    (клиника vs продажи) — любой активный GREEN API, как в чате.
    """
    prefer: list[int] = []
    for raw in (pipeline_id, *(also_pipeline_ids or [])):
        if raw is None:
            continue
        pid = int(raw)
        if pid not in prefer:
            prefer.append(pid)
    if prefer:
        row = (
            await db.execute(
                select(Integration)
                .where(
                    Integration.provider == IntegrationProvider.green_api,
                    Integration.is_active.is_(True),
                    Integration.pipeline_id.in_(prefer),
                )
                .order_by(Integration.id.desc())
                .limit(1)
            )
        ).scalars().first()
        if row is not None:
            return row
    return (
        await db.execute(
            select(Integration)
            .where(
                Integration.provider == IntegrationProvider.green_api,
                Integration.is_active.is_(True),
            )
            .order_by(Integration.id.desc())
            .limit(1)
        )
    ).scalars().first()


async def _thread_for_lead_green(db: AsyncSession, lead: Lead) -> ChatThread | None:
    q = (
        select(ChatThread)
        .where(
            ChatThread.lead_id == lead.id,
            ChatThread.provider == IntegrationProvider.green_api.value,
        )
        .order_by(ChatThread.id.desc())
        .limit(1)
    )
    return (await db.execute(q)).scalars().first()


async def _thread_already_has_confirm_text(
    db: AsyncSession,
    *,
    thread_id: int,
    text: str,
) -> bool:
    """Тот же текст подтверждения уже в исходящих (ручная отправка из чата)."""
    needle = (text or "").strip()
    if not needle:
        return False
    row = (
        await db.execute(
            select(ChatMessage.id)
            .where(
                ChatMessage.thread_id == thread_id,
                ChatMessage.direction == "out",
                ChatMessage.delivery_status == "sent",
                ChatMessage.text == needle,
            )
            .order_by(ChatMessage.id.desc())
            .limit(1)
        )
    ).first()
    return row is not None


async def _log_outgoing_message(
    db: AsyncSession,
    *,
    thread: ChatThread,
    text: str,
    delivery_status: str,
    provider_message_id: str | None,
) -> None:
    db.add(
        ChatMessage(
            thread_id=thread.id,
            author_user_id=None,
            direction="out",
            text=text or " ",
            message_type="text",
            delivery_status=delivery_status,
            provider_message_id=provider_message_id,
            created_at=datetime.now(UTC),
        )
    )
    touch_thread_on_message(thread, "out")
    await db.flush()


def booking_message_manager_name(responsible_name: str | None, lead_manager_name: str | None) -> str | None:
    """Имя в WhatsApp: кто стоит на записи, иначе менеджер карточки клиента."""
    for raw in (responsible_name, lead_manager_name):
        name = (raw or "").strip()
        if name:
            return name
    return None


async def _booking_message_manager_name(
    db: AsyncSession,
    appointment: BookingAppointment,
    lead: Lead,
) -> str | None:
    responsible = (
        await db.get(User, appointment.responsible_manager_id) if appointment.responsible_manager_id else None
    )
    card_manager = await db.get(User, lead.manager_id) if lead.manager_id else None
    return booking_message_manager_name(
        responsible.full_name if responsible else None,
        card_manager.full_name if card_manager else None,
    )


def _ensure_utc_dt(dt: datetime) -> datetime:
    """Naive из БД = UTC; иначе приводим к UTC перед конвертацией в booking TZ."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _booking_local_start(appt: BookingAppointment) -> datetime:
    tz = ZoneInfo(settings.booking_timezone or "Asia/Dushanbe")
    return _ensure_utc_dt(appt.start_at).astimezone(tz)


def _booking_ctx(appt: BookingAppointment, manager_name: str | None) -> dict[str, str]:
    local_start = _booking_local_start(appt)
    return {
        "name": (appt.patient_name or "Клиент").strip() or "Клиент",
        "date": local_start.strftime("%d.%m.%Y"),
        "time": local_start.strftime("%H:%M"),
        "manager": (manager_name or "не назначен").strip() or "не назначен",
    }


def _appointment_still_upcoming(appt: BookingAppointment, *, grace_minutes: int = 5) -> bool:
    """Не слать «Вы записаны…» по уже прошедшим слотам (ввод задним числом)."""
    local_start = _booking_local_start(appt)
    now_local = datetime.now(UTC).astimezone(local_start.tzinfo)
    return local_start >= now_local - timedelta(minutes=grace_minutes)


async def send_welcome_if_first_incoming(
    db: AsyncSession,
    *,
    lead: Lead,
    thread: ChatThread,
    integration: Integration,
) -> None:
    if await _has_event(db, entity_type="lead", entity_id=lead.id, action="whatsapp_welcome_sent"):
        return
    cfg = integration.config if isinstance(integration.config, dict) else {}
    tpl = _templates_from_integration_config(cfg).get("greeting", _DEFAULT_TEMPLATES["greeting"])
    text = _render_template(
        tpl,
        {
            "name": (lead.name or "Клиент").strip() or "Клиент",
            "date": "",
            "time": "",
            "manager": "",
        },
    ).strip()
    if not text:
        return
    chat_id = _chat_id_from_thread_or_phone(thread, lead.phone)
    if not chat_id:
        return
    ok, err, provider_id = send_green_text(cfg, chat_id, text)
    await _log_outgoing_message(
        db,
        thread=thread,
        text=text,
        delivery_status=("sent" if ok else "failed"),
        provider_message_id=provider_id,
    )
    await write_audit_event(
        db,
        entity_type="lead",
        entity_id=lead.id,
        action="whatsapp_welcome_sent",
        current_user=None,
        details=None if ok else f"send_failed={err}",
    )


async def booking_whatsapp_confirmation_sent(db: AsyncSession, appointment_id: int) -> bool:
    return await _has_event(
        db,
        entity_type="booking_appointment",
        entity_id=appointment_id,
        action="whatsapp_confirm_sent",
    )


async def booking_whatsapp_confirmation_sent_ids(
    db: AsyncSession,
    appointment_ids: list[int],
) -> set[int]:
    """Какие записи уже получили WA-подтверждение — одним запросом."""
    ids = [int(x) for x in appointment_ids if x is not None]
    if not ids:
        return set()
    rows = (
        await db.execute(
            select(SystemAuditEvent.entity_id).where(
                SystemAuditEvent.entity_type == "booking_appointment",
                SystemAuditEvent.action == "whatsapp_confirm_sent",
                SystemAuditEvent.entity_id.in_(ids),
            )
        )
    ).all()
    return {int(r[0]) for r in rows if r[0] is not None}


async def send_booking_confirmation_if_needed(
    db: AsyncSession,
    *,
    appointment: BookingAppointment,
) -> bool:
    """Отправляет подтверждение записи в WhatsApp. Возвращает True, если сообщение ушло успешно."""
    if appointment.lead_id is None:
        return False
    if appointment.start_at is None or not _appointment_still_upcoming(appointment):
        return False
    if await booking_whatsapp_confirmation_sent(db, appointment.id):
        return True
    lead = await db.get(Lead, appointment.lead_id)
    if lead is None:
        return False
    await db.refresh(lead, ["stage"])
    pipeline_id = lead.stage.pipeline_id if lead.stage else None
    thread = await _thread_for_lead_green(db, lead)
    appt_pipeline = getattr(appointment, "pipeline_id", None)
    thread_pipeline = thread.pipeline_id if thread is not None else None
    integ = await _active_green_integration_for_pipeline(
        db,
        pipeline_id,
        also_pipeline_ids=[appt_pipeline, thread_pipeline],
    )
    if integ is None:
        await write_audit_event(
            db,
            entity_type="booking_appointment",
            entity_id=appointment.id,
            action="whatsapp_confirm_failed",
            current_user=None,
            details=(
                f"send_failed=no_green_integration "
                f"lead_pipeline={pipeline_id!r} appt_pipeline={appt_pipeline!r} "
                f"thread_pipeline={thread_pipeline!r}"
            ),
        )
        return False
    manager_name = await _booking_message_manager_name(db, appointment, lead)
    text = _render_template(
        _templates_from_integration_config(integ.config).get("confirm", _DEFAULT_TEMPLATES["confirm"]),
        _booking_ctx(appointment, manager_name),
    ).strip()
    if not text:
        return False
    phone = _booking_notify_phone(lead, appointment)
    chat_id = _chat_id_from_thread_or_phone(thread, phone)
    if not chat_id:
        await write_audit_event(
            db,
            entity_type="booking_appointment",
            entity_id=appointment.id,
            action="whatsapp_confirm_failed",
            current_user=None,
            details="send_failed=no_phone_or_chat_id",
        )
        return False
    # Уже ушло вручную из чата — только зафиксировать, без дубля.
    if thread is not None and await _thread_already_has_confirm_text(db, thread_id=int(thread.id), text=text):
        await write_audit_event(
            db,
            entity_type="booking_appointment",
            entity_id=appointment.id,
            action="whatsapp_confirm_sent",
            current_user=None,
            details="already_in_chat",
        )
        return True
    ok, err, provider_id = send_green_text(integ.config or {}, chat_id, text)
    if thread is not None:
        await _log_outgoing_message(
            db,
            thread=thread,
            text=text,
            delivery_status=("sent" if ok else "failed"),
            provider_message_id=provider_id,
        )
    if not ok:
        await write_audit_event(
            db,
            entity_type="booking_appointment",
            entity_id=appointment.id,
            action="whatsapp_confirm_failed",
            current_user=None,
            details=f"send_failed={err}",
        )
        return False
    await write_audit_event(
        db,
        entity_type="booking_appointment",
        entity_id=appointment.id,
        action="whatsapp_confirm_sent",
        current_user=None,
        details=None,
    )
    return True


async def run_whatsapp_reminder_tick(db: AsyncSession) -> int:
    now = datetime.now(UTC)
    window_24_from = now + timedelta(hours=23, minutes=45)
    window_24_to = now + timedelta(hours=24, minutes=15)
    window_2_from = now + timedelta(hours=1, minutes=45)
    window_2_to = now + timedelta(hours=2, minutes=15)

    q = (
        select(BookingAppointment)
        .where(
            BookingAppointment.status == "booked",
            BookingAppointment.start_at >= now + timedelta(minutes=90),
            BookingAppointment.start_at <= now + timedelta(hours=25),
            BookingAppointment.lead_id.is_not(None),
        )
        .order_by(BookingAppointment.start_at.asc())
    )
    appointments = (await db.execute(q)).scalars().all()
    sent = 0
    for appt in appointments:
        start_utc = _ensure_utc_dt(appt.start_at)
        action = None
        template_key = None
        if window_24_from <= start_utc <= window_24_to:
            action = "whatsapp_reminder_24h_sent"
            template_key = "reminder_24h"
        elif window_2_from <= start_utc <= window_2_to:
            action = "whatsapp_reminder_2h_sent"
            template_key = "reminder_2h"
        if action is None:
            continue
        if await _has_event(
            db,
            entity_type="booking_appointment",
            entity_id=appt.id,
            action=action,
        ):
            continue

        lead = await db.get(Lead, appt.lead_id)
        if lead is None:
            continue
        await db.refresh(lead, ["stage"])
        pipeline_id = lead.stage.pipeline_id if lead.stage else None
        thread = await _thread_for_lead_green(db, lead)
        integ = await _active_green_integration_for_pipeline(
            db,
            pipeline_id,
            also_pipeline_ids=[
                getattr(appt, "pipeline_id", None),
                thread.pipeline_id if thread is not None else None,
            ],
        )
        if integ is None:
            continue
        manager_name = await _booking_message_manager_name(db, appt, lead)
        text = _render_template(
            _templates_from_integration_config(integ.config).get(template_key, _DEFAULT_TEMPLATES[template_key]),
            _booking_ctx(appt, manager_name),
        ).strip()
        if not text:
            continue
        phone = _booking_notify_phone(lead, appt)
        chat_id = _chat_id_from_thread_or_phone(thread, phone)
        if not chat_id:
            # Не пишем *_sent — иначе окно напоминания «сгорит» без доставки.
            await write_audit_event(
                db,
                entity_type="booking_appointment",
                entity_id=appt.id,
                action="whatsapp_reminder_failed",
                current_user=None,
                details=f"{action}:no_phone_or_chat_id",
            )
            continue
        ok, err, provider_id = send_green_text(integ.config or {}, chat_id, text)
        if thread is not None:
            await _log_outgoing_message(
                db,
                thread=thread,
                text=text,
                delivery_status=("sent" if ok else "failed"),
                provider_message_id=provider_id,
            )
        if not ok:
            await write_audit_event(
                db,
                entity_type="booking_appointment",
                entity_id=appt.id,
                action="whatsapp_reminder_failed",
                current_user=None,
                details=f"{action}:{err}",
            )
            continue
        await write_audit_event(
            db,
            entity_type="booking_appointment",
            entity_id=appt.id,
            action=action,
            current_user=None,
            details=None,
        )
        sent += 1
    return sent

