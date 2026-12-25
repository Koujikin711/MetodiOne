"""Сборка read-only ЭМК из booking / journey / журнала. Без финансов."""

from __future__ import annotations

import re
from collections import Counter
from datetime import date, datetime
from typing import Iterable

from app.services.lead_card import VISIT_STATUS

_CHIP_ORDER = (
    ("consult", "Консультации"),
    ("eeg", "ЭЭГ / Q-ЭЭГ"),
    ("massage", "Массаж"),
    ("tms", "ТМС"),
    ("osteo", "Остеопатия"),
    ("other", "Другие"),
)

_COMPLAINT_LABELS = {
    "temperature": "Температура",
    "vomiting": "Рвота",
    "stool": "Стул",
    "sleep": "Сон",
    "nutrition": "Питание",
    "medication": "Лекарства",
    "recommendations": "Рекомендации",
    "weight": "Вес",
    "pain": "Боль",
    "rash_or_allergy": "Сыпь / аллергия",
    "other": "Другое",
}


def classify_service(direction: str | None, title: str | None) -> str:
    text = f"{direction or ''} {title or ''}".lower()
    if re.search(r"ээг|eeg|q-?ээг|qeeg", text):
        return "eeg"
    if "массаж" in text:
        return "massage"
    if re.search(r"\bтмс\b|\btms\b", text):
        return "tms"
    if "остеопат" in text:
        return "osteo"
    if any(x in text for x in ("консульт", "невролог", "эндокрин", "приём", "прием", "осмотр")):
        return "consult"
    return "other"


def visit_kind(direction: str | None, title: str | None) -> str:
    key = classify_service(direction, title)
    if key == "eeg":
        return "diag"
    if key in {"massage", "tms", "osteo"}:
        return "proc"
    text = f"{direction or ''} {title or ''}".lower()
    if "курс" in text:
        return "course"
    return "visit"


def build_service_chips(rows: Iterable[tuple[str | None, str | None, str]]) -> list[dict]:
    """rows: (direction_name, service_title, status). Считает только completed."""
    counts: Counter[str] = Counter()
    for direction, title, status in rows:
        if (status or "") != "completed":
            continue
        counts[classify_service(direction, title)] += 1
    out: list[dict] = []
    for key, label in _CHIP_ORDER:
        n = int(counts.get(key, 0))
        if n > 0 or key in {"consult", "other"}:
            out.append({"key": key, "label": label, "count": n})
    # не тащим пустые «другие», если все нули — оставим consult/other с 0 для UI
    if sum(c["count"] for c in out) == 0:
        return [{"key": k, "label": lab, "count": 0} for k, lab in _CHIP_ORDER]
    return [c for c in out if c["count"] > 0 or c["key"] == "consult"]


def age_label(born: date | None, today: date | None = None) -> str | None:
    if born is None:
        return None
    today = today or date.today()
    years = today.year - born.year - ((today.month, today.day) < (born.month, born.day))
    months = today.month - born.month - (today.day < born.day)
    if months < 0:
        months += 12
    if years < 0:
        return None
    if years == 0:
        return f"{months} мес"
    return f"{years} лет {months} мес"


def visit_status_label(code: str) -> str:
    return VISIT_STATUS.get(code, code)


def complaint_label(category: str) -> str:
    return _COMPLAINT_LABELS.get(category, category)


def derive_stages(course_15_status: str, has_completed_visit: bool, has_any_visit: bool) -> tuple[list[str], str | None]:
    stages = ["1-й приём", "Обследования", "2-й приём", "Курс 15", "Заключение"]
    if course_15_status == "completed":
        return stages, "Заключение"
    if course_15_status == "active":
        return stages, "Курс 15"
    if has_completed_visit:
        return stages, "2-й приём"
    if has_any_visit:
        return stages, "1-й приём"
    return stages, None


def _visit_text(direction: str | None, title: str | None) -> str:
    return f"{direction or ''} {title or ''}".lower()


def is_course15_visit(direction: str | None, title: str | None) -> bool:
    return bool(re.search(r"курс\s*15|курси\s*15", _visit_text(direction, title)))


def is_exam_visit(direction: str | None, title: str | None, kind: str | None = None) -> bool:
    if (kind or "") == "diag":
        return True
    return bool(re.search(r"обслед|ээг|диагност|q-?ээг|узи|анализ", _visit_text(direction, title)))


def is_first_visit(direction: str | None, title: str | None, kind: str | None = None) -> bool:
    if is_course15_visit(direction, title) or is_exam_visit(direction, title, kind):
        return False
    if (kind or "") in {"proc", "course", "diag"}:
        return False
    text = _visit_text(direction, title)
    if re.search(r"влок|акупункт|массаж|\bтмс\b|остеопат", text):
        return False
    if classify_service(direction, title) == "consult":
        return True
    return bool(re.search(r"консульт|невролог|эндокрин|приём|прием|осмотр", text))


def mark_chart_stages(
    visits: Iterable[tuple[datetime | None, str | None, str | None, str | None, str | None]],
    *,
    course_15_status: str,
    membership_flow: str | None,
    membership_joined_on: date | None = None,
) -> list[dict]:
    """Отметки этапов по выполненным записям онлайн-записи.

    visits: (start_at, status, direction, title, kind)
    """
    first_at = None
    exam_at = None
    course_at = None
    for start_at, status, direction, title, kind in visits:
        if (status or "") != "completed" or start_at is None:
            continue
        if is_first_visit(direction, title, kind) and (first_at is None or start_at < first_at):
            first_at = start_at
        if is_exam_visit(direction, title, kind) and (exam_at is None or start_at < exam_at):
            exam_at = start_at
        if is_course15_visit(direction, title) and (course_at is None or start_at < course_at):
            course_at = start_at

    on_main = bool(membership_flow and re.search(r"основн", membership_flow, re.I))
    c15 = course_15_status or "none"
    course_done = course_at is not None or c15 in {"active", "completed"}

    if on_main:
        labels = ["1-й приём", "Обследования", "Курс 15", "Основной курс"]
        current = "Основной курс"
    elif c15 == "active":
        labels = ["1-й приём", "Обследования", "Курс 15", "Заключение"]
        current = "Курс 15"
    elif c15 == "completed":
        labels = ["1-й приём", "Обследования", "Курс 15", "Заключение"]
        current = "Заключение"
    elif exam_at is not None:
        labels = ["1-й приём", "Обследования", "Курс 15", "Заключение"]
        current = "Обследования"
    elif first_at is not None:
        labels = ["1-й приём", "Обследования", "Курс 15", "Заключение"]
        current = "1-й приём"
    else:
        labels = ["1-й приём", "Обследования", "Курс 15", "Заключение"]
        current = None

    done_at = {
        "1-й приём": first_at,
        "Обследования": exam_at,
        "Курс 15": course_at,
        "Основной курс": membership_joined_on if on_main else None,
        "Заключение": None,
    }
    done_flag = {
        "1-й приём": first_at is not None,
        "Обследования": exam_at is not None,
        "Курс 15": course_done,
        "Основной курс": on_main,
        "Заключение": current == "Заключение",
    }
    out: list[dict] = []
    for label in labels:
        is_current = label == current
        done = bool(done_flag.get(label)) and not is_current
        out.append(
            {
                "label": label,
                "done": done,
                "current": is_current,
                "at": done_at.get(label),
            }
        )
    return out


def format_complaint_value(
    *,
    numeric_value: float | None,
    unit: str | None,
    count_value: int | None,
    text_value: str | None,
) -> str | None:
    parts: list[str] = []
    if numeric_value is not None:
        parts.append(f"{numeric_value:g}{(' ' + unit) if unit else ''}".strip())
    if count_value is not None:
        parts.append(str(count_value))
    if text_value and text_value.strip():
        parts.append(text_value.strip())
    return " · ".join(parts) if parts else None


def iso_dt(value: datetime | None) -> datetime | None:
    return value
