"""Unit tests for archive daytime reactivate helpers."""

from datetime import date, datetime
from zoneinfo import ZoneInfo

from app.services.archive_evening_reactivate import (
    ARCHIVE_BURST_DAY,
    ARCHIVE_BURST_PER_MANAGER,
    FIRST_CONTACT_MIN_DAYS,
    LEADS_PER_MANAGER,
    MANUAL_AUDIT_ACTION,
    REACTIVATE_HOUR_END,
    REACTIVATE_HOUR_START,
    _is_reactivate_window,
    get_latest_archive_evening_stats,
    mark_manual_archive_reactivate,
    reactivate_company_archive_leads_report,
)


def test_reactivate_constants():
    assert LEADS_PER_MANAGER == 6
    assert ARCHIVE_BURST_PER_MANAGER == 30
    assert ARCHIVE_BURST_DAY == date(2026, 11, 6)
    assert FIRST_CONTACT_MIN_DAYS == 60
    assert REACTIVATE_HOUR_START == 9
    assert REACTIVATE_HOUR_END == 11
    assert MANUAL_AUDIT_ACTION == "archive_manual_reactivate"


def test_reactivate_window_asia_dushanbe():
    tz = ZoneInfo("Asia/Dushanbe")
    assert _is_reactivate_window(datetime(2026, 8, 18, 9, 0, tzinfo=tz)) is True
    assert _is_reactivate_window(datetime(2026, 8, 18, 10, 5, tzinfo=tz)) is True
    assert _is_reactivate_window(datetime(2026, 8, 18, 11, 59, tzinfo=tz)) is True
    assert _is_reactivate_window(datetime(2026, 8, 18, 8, 59, tzinfo=tz)) is False
    assert _is_reactivate_window(datetime(2026, 8, 18, 12, 0, tzinfo=tz)) is False
    assert _is_reactivate_window(datetime(2026, 8, 18, 13, 30, tzinfo=tz)) is False


def test_get_latest_stats_helper_importable():
    assert callable(get_latest_archive_evening_stats)


def test_manual_reactivate_helpers_importable():
    assert callable(reactivate_company_archive_leads_report)
    assert callable(mark_manual_archive_reactivate)


def test_reclassify_lead_by_activity_importable():
    from app.services.lead_sales_stages import reclassify_lead_by_activity

    assert callable(reclassify_lead_by_activity)
