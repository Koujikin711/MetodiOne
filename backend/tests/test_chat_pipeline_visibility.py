"""Visibility of chat threads by lead vs thread pipeline."""

from sqlalchemy import select

from app.models import ChatThread, Lead
from app.routers.chat import _apply_lead_created_month, _thread_pipeline_allowed


def test_thread_pipeline_allowed_uses_or():
    clause = _thread_pipeline_allowed({1, 2})
    # SQLAlchemy BooleanClauseList — оба столбца в выражении.
    sql = str(clause.compile(compile_kwargs={"literal_binds": True}))
    assert "chat_threads.pipeline_id" in sql.lower() or "pipeline_id" in sql.lower()
    assert " OR " in sql.upper()


def test_chat_month_follows_last_message():
    query = _apply_lead_created_month(
        select(ChatThread.id).outerjoin(Lead, Lead.id == ChatThread.lead_id),
        year_month="2026-10",
    )
    sql = str(query.compile(compile_kwargs={"literal_binds": True})).lower()
    assert "chat_messages" in sql
    assert "max" in sql
    assert "reactivated_at" in sql
    assert "created_at" in sql


def test_chat_month_includes_active_leads_in_current_month():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from app.config import settings
    from app.models import PipelineStage

    try:
        tz = ZoneInfo(settings.booking_timezone or "Asia/Dushanbe")
    except Exception:
        tz = ZoneInfo("Asia/Dushanbe")
    current_ym = datetime.now(tz).strftime("%Y-%m")

    query = _apply_lead_created_month(
        select(ChatThread.id)
        .outerjoin(Lead, Lead.id == ChatThread.lead_id)
        .outerjoin(PipelineStage, PipelineStage.id == Lead.status_id),
        year_month=current_ym,
    )
    sql = str(query.compile(compile_kwargs={"literal_binds": True})).lower()
    assert "pipeline_stages.name" in sql or "pipeline_stage" in sql
    assert "удачно" in sql
    assert "отказ" in sql
    assert "архив" in sql
