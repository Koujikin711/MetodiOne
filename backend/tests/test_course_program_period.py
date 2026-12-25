"""Phase 8E: Course 90-day program period (no Booking-as-end)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from app.models.patient_purchase import PatientPurchase
from app.services.course_program_period import (
    COURSE_DURATION_DAYS,
    classify_course_program_period,
    day_in_program,
    extend_program_to_flow_end,
    day_is_paused,
    pause_extension_days,
    payment_period_fields,
    resolve_course_program_start,
)


def _p(
    *,
    id: int,
    kind: str = "main_course",
    name: str = "Курс",
    source_id: int | None = None,
    source_type: str = "kpi_manual_sale",
    status: str = "active",
    at: datetime,
) -> PatientPurchase:
    return PatientPurchase(
        id=id,
        company_id=1,
        lead_id=10,
        source_type=source_type,
        source_id=source_id if source_id is not None else id,
        product_kind=kind,
        product_name=name,
        service_amount=Decimal("17000"),
        paid_amount=Decimal("17000"),
        status=status,
        purchased_at=at,
    )


def test_duration_is_90_days():
    assert COURSE_DURATION_DAYS == 90


def test_canonical_start_prefers_kpi_sale_match():
    joined = date(2026, 6, 10)
    purchase_at = datetime(2026, 6, 1, tzinfo=UTC)
    other_at = datetime(2026, 5, 1, tzinfo=UTC)
    started, source, pid = resolve_course_program_start(
        joined_on=joined,
        kpi_sale_id=55,
        purchases=[
            _p(id=1, source_id=99, at=other_at),
            _p(id=2, source_id=55, at=purchase_at),
        ],
    )
    assert started == date(2026, 6, 1)
    assert source == "purchase"
    assert pid == 2


def test_canonical_start_closest_purchase_when_no_kpi():
    joined = date(2026, 6, 10)
    started, source, pid = resolve_course_program_start(
        joined_on=joined,
        kpi_sale_id=None,
        purchases=[
            _p(id=1, at=datetime(2026, 1, 1, tzinfo=UTC)),
            _p(id=2, at=datetime(2026, 6, 8, tzinfo=UTC)),
        ],
    )
    assert started == date(2026, 6, 8)
    assert source == "purchase"
    assert pid == 2


def test_canonical_start_falls_back_to_joined_on():
    started, source, pid = resolve_course_program_start(
        joined_on=date(2026, 7, 1),
        kpi_sale_id=None,
        purchases=[_p(id=1, kind="protocol", name="Протокол", at=datetime(2026, 7, 1, tzinfo=UTC))],
    )
    assert started == date(2026, 7, 1)
    assert source == "membership_joined"
    assert pid is None


def test_ignores_cancelled_and_returned_purchases():
    started, source, _ = resolve_course_program_start(
        joined_on=date(2026, 6, 1),
        kpi_sale_id=None,
        purchases=[
            _p(id=1, status="cancelled", at=datetime(2026, 6, 1, tzinfo=UTC)),
            _p(id=2, status="returned", at=datetime(2026, 6, 2, tzinfo=UTC)),
        ],
    )
    assert source == "membership_joined"
    assert started == date(2026, 6, 1)


def test_active_mid_term():
    start = date(2026, 6, 1)
    now = start + timedelta(days=30)
    info = classify_course_program_period(
        joined_on=start,
        purchases=[_p(id=1, at=datetime(2026, 6, 1, tzinfo=UTC))],
        now=now,
        ending_soon_days=14,
    )
    assert info["program_status"] == "active"
    assert info["program_days_remaining"] == 60
    assert info["program_expected_end_on"] == date(2026, 8, 30)
    assert info["program_day_index"] == 31


def test_ending_soon_configurable():
    start = date(2026, 6, 1)
    now = start + timedelta(days=80)  # 10 days left of 90
    info = classify_course_program_period(
        joined_on=start,
        purchases=[_p(id=1, at=datetime(2026, 6, 1, tzinfo=UTC))],
        now=now,
        ending_soon_days=14,
    )
    assert info["program_status"] == "ending_soon"
    assert info["program_days_remaining"] == 10


def test_ended_still_derived_without_booking():
    """Absence of Booking must NOT be required to mark program ended — only +90d."""
    start = date(2026, 1, 1)
    now = start + timedelta(days=100)
    info = classify_course_program_period(
        joined_on=start,
        purchases=[],  # no purchases, no bookings — still ended by calendar
        now=now,
        ending_soon_days=14,
    )
    assert info["program_start_source"] == "membership_joined"
    assert info["program_status"] == "ended"
    assert info["program_days_remaining"] < 0


def test_pause_days_shift_expected_end():
    start = date(2026, 6, 1)
    now = date(2026, 7, 1)
    info = classify_course_program_period(
        joined_on=start,
        purchases=[],
        now=now,
        pause_days=5,
    )
    assert info["program_expected_end_on"] == start + timedelta(days=90 + 5)
    assert info["program_day_index"] == (now - start).days + 1 - 5


def test_pause_extension_counts_closed_and_open_intervals():
    today = date(2026, 9, 30)
    assert pause_extension_days([(date(2026, 9, 28), date(2026, 9, 30))], today) == 2
    assert pause_extension_days([(date(2026, 9, 30), None)], today) == 1
    assert pause_extension_days([(date(2026, 10, 1), None)], today) == 0


def test_day_in_program_uses_personal_start_and_end():
    assert day_in_program(date(2026, 10, 19), date(2026, 10, 19), date(2027, 1, 17))
    assert not day_in_program(date(2026, 10, 18), date(2026, 10, 19), date(2027, 1, 17))
    assert not day_in_program(date(2027, 1, 18), date(2026, 10, 19), date(2027, 1, 17))


def test_flow_end_keeps_stream_open_until_clinic_date():
    start = date(2026, 9, 16)
    today = date(2026, 12, 25)
    info = classify_course_program_period(joined_on=start, purchases=[], now=today)
    assert info["program_status"] == "ended"
    extended = extend_program_to_flow_end(
        info,
        flow_ends_on=date(2027, 1, 31),
        today=today,
    )
    assert extended["program_expected_end_on"] == date(2027, 1, 31)
    assert extended["program_status"] == "active"
    assert day_in_program(today, extended["program_started_on"], extended["program_expected_end_on"])


def test_payment_warns_three_days_before_month_end():
    start = date(2026, 10, 19)
    before = payment_period_fields(started_on=start, today=date(2026, 11, 14))
    assert before["payment_period_ends_on"] == date(2026, 11, 18)
    assert before["payment_warn"] is False
    soon = payment_period_fields(started_on=start, today=date(2026, 11, 15))
    assert soon["payment_days_remaining"] == 3
    assert soon["payment_warn"] is True
    last = payment_period_fields(started_on=start, today=date(2026, 11, 18))
    assert last["payment_days_remaining"] == 0
    assert last["payment_warn"] is True
    next_month = payment_period_fields(started_on=start, today=date(2026, 11, 19))
    assert next_month["payment_month_no"] == 2
    assert next_month["payment_warn"] is False


def test_payment_month_shifts_with_pause():
    start = date(2026, 10, 19)
    info = payment_period_fields(started_on=start, today=date(2026, 11, 20), pause_days=5)
    assert info["payment_period_ends_on"] == date(2026, 11, 23)


def test_day_is_paused_skips_future_and_resume_day():
    today = date(2026, 9, 30)
    intervals = [(date(2026, 9, 28), date(2026, 9, 30))]
    assert day_is_paused(intervals, date(2026, 9, 28), today)
    assert day_is_paused(intervals, date(2026, 9, 29), today)
    assert not day_is_paused(intervals, date(2026, 9, 30), today)
    open_pause = [(date(2026, 9, 30), None)]
    assert day_is_paused(open_pause, date(2026, 9, 30), today)
    assert not day_is_paused(open_pause, date(2026, 10, 1), today)
