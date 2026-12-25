"""ЭМК: openapi, классификация услуг, chips только completed."""

from fastapi.testclient import TestClient

from app.main import app
from datetime import datetime

from app.services.emr_chart import build_service_chips, classify_service, mark_chart_stages, visit_kind


def test_emr_openapi_paths():
    client = TestClient(app)
    r = client.get("/openapi.json")
    assert r.status_code == 200
    paths = r.json()["paths"]
    assert "/api/emr/search" in paths
    assert "/api/emr/{lead_id}" in paths


def test_classify_service_keywords():
    assert classify_service("ЭЭГ", None) == "eeg"
    assert classify_service(None, "Массаж спины") == "massage"
    assert classify_service("ТМС", "") == "tms"
    assert classify_service("Остеопатия", None) == "osteo"
    assert classify_service("Неврология", "Консультация") == "consult"
    assert classify_service("Прочее", "Капельница") == "other"


def test_visit_kind():
    assert visit_kind("ЭЭГ", None) == "diag"
    assert visit_kind(None, "Массаж") == "proc"
    assert visit_kind("Неврология", "Приём") == "visit"


def test_chips_count_only_completed():
    rows = [
        ("ЭЭГ", None, "completed"),
        ("ЭЭГ", None, "booked"),
        ("Массаж", None, "completed"),
        ("Массаж", None, "cancelled"),
        ("Неврология", "Консультация", "completed"),
    ]
    chips = {c["key"]: c["count"] for c in build_service_chips(rows)}
    assert chips["eeg"] == 1
    assert chips["massage"] == 1
    assert chips["consult"] == 1
    assert "amount" not in chips


def test_stage_marks_follow_completed_booking_visits():
    visits = [
        (datetime(2026, 8, 21, 6, 0), "completed", "Неврология", "Консультация", "visit"),
        (datetime(2026, 8, 22, 6, 0), "completed", "ЭЭГ", "Q-ЭЭГ", "diag"),
        (datetime(2026, 8, 25, 6, 0), "booked", "Курс 15", "Курс 15", "course"),
        (datetime(2026, 9, 1, 6, 0), "completed", "Курс 15", "Курс 15 день 1", "course"),
    ]
    marks = {
        row["label"]: row
        for row in mark_chart_stages(
            visits,
            course_15_status="completed",
            membership_flow="Основной курс · поток 9",
        )
    }
    assert marks["1-й приём"]["done"] is True
    assert marks["Обследования"]["done"] is True
    assert marks["Курс 15"]["done"] is True
    assert marks["Основной курс"]["current"] is True
    assert marks["Основной курс"]["done"] is False


def test_stage_marks_skip_missing_exam_and_course():
    visits = [
        (datetime(2026, 8, 21, 6, 0), "completed", "Неврология", "Консультация", "visit"),
    ]
    marks = {
        row["label"]: row
        for row in mark_chart_stages(
            visits,
            course_15_status="none",
            membership_flow="Основной курс · поток 9",
        )
    }
    assert marks["1-й приём"]["done"] is True
    assert marks["Обследования"]["done"] is False
    assert marks["Курс 15"]["done"] is False
    assert marks["Основной курс"]["current"] is True


def test_stage_marks_ignore_vlok_as_first_visit():
    visits = [
        (datetime(2026, 10, 8, 6, 0), "completed", "Неврология", "Консультация", "visit"),
        (datetime(2026, 12, 18, 9, 0), "completed", "ВЛОК", "ВЛОК", "visit"),
        (datetime(2026, 10, 12, 6, 0), "completed", "ЭЭГ", "Q-ЭЭГ", "diag"),
        (datetime(2026, 11, 1, 6, 0), "completed", "Курс 15", "Курс 15", "course"),
    ]
    marks = {
        row["label"]: row
        for row in mark_chart_stages(
            visits,
            course_15_status="none",
            membership_flow="Основной курс · поток 9",
        )
    }
    assert marks["1-й приём"]["done"] is True
    assert marks["1-й приём"]["at"] == datetime(2026, 10, 8, 6, 0)
    assert marks["Обследования"]["done"] is True
    assert marks["Курс 15"]["done"] is True
    assert marks["Основной курс"]["current"] is True
