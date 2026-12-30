"""Ведомость: формулы оклада и начисления."""

from datetime import date
from decimal import Decimal

from app.services.payroll_rules import (
    PayrollFacts,
    accrue,
    carried_company_debt,
    company_balance,
    is_free_gift_session,
    own_visit_count_bucket,
    payroll_name_on,
    payroll_profile,
    referral_procedure_line,
    referrer_change_blocked,
    service_line,
)


def test_service_lines_do_not_mix_speech_and_massage():
    assert service_line("Массаж") == "massage"
    assert service_line("Логомассаж") == "speech_massage"
    assert service_line("ТМС") == "tms"
    assert service_line("Остеопат") == "osteopath"
    assert service_line("Анализы") == "lab"


def test_profiles_follow_role_and_specialization():
    assert payroll_profile("expert", "Невролог") == "neurologist"
    assert payroll_profile("expert", "Невролог курса 15") == "neurologist_referral"
    assert payroll_profile("expert", "Невролог", "Алиев Курс") == "neurologist"
    assert payroll_profile("expert", "Эндокринолог") == "endocrinologist"
    assert payroll_profile("expert", "Массажист") == "massage"
    assert payroll_profile("expert", "Логомассажист") == "speech_massage"
    assert payroll_profile("expert", "Остеопат") == "osteopath"
    assert payroll_profile("expert", "Нутрициолог") == "nutritionist"
    assert payroll_profile("manager", "") == "manager"
    assert payroll_profile("curator", "") == "curator"
    assert payroll_profile("administrator", "") == "administrator"


def test_renamed_employee_keeps_old_months_and_counts_forward_under_the_new_name():
    history = [
        (date(2000, 1, 1), "Саидов Али"),
        (date(2026, 10, 3), "Каримов Бехруз"),
    ]
    assert payroll_name_on(history, date(2026, 9, 30), "Каримов Бехруз") == "Саидов Али"
    assert payroll_name_on(history, date(2026, 10, 31), "Саидов Али") == "Каримов Бехруз"
    assert payroll_name_on([], date(2026, 10, 31), "Невролог без смены") == "Невролог без смены"


def test_free_gift_massage_and_tms_are_not_bonus_sessions():
    assert is_free_gift_session(0, 0, "Массаж") is True
    assert is_free_gift_session(0, 0, "ТМС") is True
    assert is_free_gift_session(150, 0, "Массаж", "подарок") is True
    assert is_free_gift_session(150, 150, "Массаж") is False
    assert is_free_gift_session(200, 0, "ТМС") is False


def test_massage_and_osteopath_free_visits_go_to_free_bucket():
    assert own_visit_count_bucket("massage", True) == "free"
    assert own_visit_count_bucket("osteopath", True) == "free"
    assert own_visit_count_bucket("massage", False) == "paid"
    assert own_visit_count_bucket("osteopath", False) == "paid"
    assert own_visit_count_bucket("tms", True) == "skip"
    assert own_visit_count_bucket("speech_massage", True) == "skip"
    assert own_visit_count_bucket("speech_massage", False) == "paid"
    assert own_visit_count_bucket("tms", False) is None


def test_massage_and_osteopath_formulas_split_paid_and_free():
    # 210 всего = 207 платных + 3 бесп. — бонус от полного счёта
    massage = accrue(
        "massage",
        PayrollFacts(own_sessions=210, own_free_sessions=3),
        card_salary=None,
    )
    osteo = accrue(
        "osteopath",
        PayrollFacts(own_osteopath_paid=Decimal("1000"), own_osteopath_sessions=5, own_free_sessions=2),
        card_salary=None,
    )
    assert "207 платных + 3 бесп." in massage.formula
    assert massage.bonus == Decimal("54.00")
    assert "3 платных + 2 бесп." in osteo.formula
    assert osteo.bonus == Decimal("300.00")


def test_payroll_sheet_starts_with_doctors_then_massage_then_managers():
    from app.services.payroll_rules import payroll_sheet_sort_key

    people = [
        ("manager", "Алибекзода Мавлуда"),
        ("neurologist", "Шокирова Мунира"),
        ("administrator", "Мадина Шакармамадова"),
        ("neurologist", "Замири Ганчина"),
        ("massage", "Азизов Мубин"),
        ("endocrinologist", "Толибзода Аъзамат"),
        ("massage", "Абдулоева Рухшона"),
        ("massage", "Абдуллозода Аниса"),
        ("osteopath", "Каримова Манижа"),
        ("curator", "Холикова Манижа"),
        ("manager", "Саидзода Дилнора"),
    ]
    names = [name for _, name in sorted(people, key=lambda item: payroll_sheet_sort_key(*item))]
    assert names == [
        "Замири Ганчина",
        "Шокирова Мунира",
        "Толибзода Аъзамат",
        "Мадина Шакармамадова",
        "Абдулоева Рухшона",
        "Абдуллозода Аниса",
        "Азизов Мубин",
        "Каримова Манижа",
        "Холикова Манижа",
        "Алибекзода Мавлуда",
        "Саидзода Дилнора",
    ]


def test_neurologist_and_endocrinologist_use_the_same_percents_on_their_own_cash():
    facts = PayrollFacts(
        osteopath_paid=Decimal("1000"),
        tms_paid=Decimal("200"),
        lab_paid=Decimal("100"),
        massage_paid=Decimal("300"),
    )
    neuro = accrue("neurologist", facts, card_salary=None)
    endo = accrue("endocrinologist", facts, card_salary=None)
    # 3%*1000 + 5%*200 + 5%*100 + 5%*300 = 30+10+5+15 = 60
    assert neuro.base_salary == Decimal("5000")
    assert endo.base_salary == Decimal("3000")
    assert neuro.bonus == endo.bonus == Decimal("60.00")


def test_referral_neurologist_gets_flat_per_main_course():
    line = accrue("neurologist_referral", PayrollFacts(referred_main_courses=4), card_salary=None)
    assert line.base_salary == Decimal("3000")
    assert line.bonus == Decimal("400.00")


def test_massage_bonus_starts_after_session_floor():
    under = accrue("massage", PayrollFacts(own_sessions=208), card_salary=None)
    over = accrue("massage", PayrollFacts(own_sessions=210), card_salary=None)
    speech = accrue("speech_massage", PayrollFacts(own_sessions=262), card_salary=None)
    assert under.base_salary == Decimal("3000")
    assert under.bonus == Decimal("0.00")
    assert over.bonus == Decimal("54.00")
    assert speech.base_salary == Decimal("4500")
    assert speech.bonus == Decimal("54.00")


def test_osteopath_is_thirty_percent_of_own_sessions():
    line = accrue("osteopath", PayrollFacts(own_osteopath_paid=Decimal("1000")), card_salary=Decimal("999"))
    assert line.base_salary == Decimal("0")
    assert line.bonus == Decimal("300.00")


def test_carried_company_debt_uses_last_typed_amount():
    rows = [
        ("2026-08", Decimal("1000")),
        ("2026-09", None),
        ("2026-11", Decimal("4000")),
    ]
    assert carried_company_debt(rows, "2026-10") == Decimal("1000")
    assert carried_company_debt(rows, "2026-11") == Decimal("4000")
    assert carried_company_debt([("2026-09", Decimal("0"))], "2026-10") == Decimal("0")


def test_company_balance_is_unpaid_salary_not_patient_debt():
    owed = company_balance([(Decimal("2000"), Decimal("0")), (Decimal("2500"), Decimal("2000"))])
    assert owed == Decimal("2500")
    overpaid = company_balance([(Decimal("2000"), Decimal("3500"))])
    assert overpaid == Decimal("-1500")


def test_manager_bonus_waits_for_first_payments_and_debt_stays_visible():
    low = accrue(
        "manager",
        PayrollFacts(first_course_payments=Decimal("26000"), kpi_bonus=Decimal("800"), open_debt=Decimal("1500")),
        card_salary=Decimal("100"),
    )
    high = accrue(
        "manager",
        PayrollFacts(first_course_payments=Decimal("26000.01"), kpi_bonus=Decimal("800"), open_debt=Decimal("1500")),
        card_salary=None,
    )
    assert low.base_salary == Decimal("2000")
    assert low.bonus == Decimal("0.00")
    assert low.debt == Decimal("0")
    assert high.bonus == Decimal("800.00")


def test_referral_visit_counts_paid_procedure_and_skips_gifts():
    from app.services.payroll_facts import referral_rows_from_visits
    from app.services.payroll_rules import referral_line_accrual, referral_visit_paid

    assert referral_visit_paid(500, 200, "Остеопатия") == ("osteopath", Decimal("200"))
    assert referral_visit_paid(500, 0, "ТМС") is None
    assert referral_visit_paid(0, 0, "Массаж", "подарок") is None
    assert referral_visit_paid(300, 300, "Массаж", "подарочный") is None
    assert referral_visit_paid(1300, 1300, "Курс 15") is None
    assert referral_visit_paid(400, 400, "Логомассаж") is None
    assert referral_line_accrual("osteopath", Decimal("1000")) == Decimal("30.00")
    assert referral_line_accrual("tms", Decimal("600")) == Decimal("30.00")

    rows = referral_rows_from_visits(
        [
            (7, "Ганчина", 1000, 1000, None, None, "Остеопатия"),
            (7, "Ганчина", 600, 600, "ТМС", None, "Неврология"),
            (7, "Ганчина", 0, 0, "Массаж", "подарок", "Массаж"),
            (7, "Ганчина", 400, 0, None, None, "Анализы"),
            (8, "Мунира", 200, 200, None, None, "Массаж"),
            (8, "Мунира", 1300, 1300, None, None, "Курс 15"),
        ]
    )
    assert [row["full_name"] for row in rows] == ["Ганчина", "Мунира"]
    ganchina = rows[0]
    assert ganchina["services"]["osteopath"]["count"] == 1
    assert ganchina["services"]["osteopath"]["paid_amount"] == Decimal("1000")
    assert ganchina["services"]["osteopath"]["accrual"] == Decimal("30.00")
    assert ganchina["services"]["tms"]["count"] == 1
    assert ganchina["services"]["lab"]["count"] == 0
    assert ganchina["services"]["massage"]["count"] == 0
    assert ganchina["count_total"] == 2
    assert ganchina["accrual_total"] == Decimal("60.00")
    assert rows[1]["services"]["massage"]["count"] == 1
    assert rows[1]["accrual_total"] == Decimal("10.00")


def test_extra_service_referral_uzi_and_procedure():
    from app.services.payroll_facts import referral_rows_from_visits
    from app.services.payroll_rules import referral_extra_service_paid

    assert referral_extra_service_paid(500, "УЗИ") == ("uzi", Decimal("500"))
    assert referral_extra_service_paid(100, "Анализы") == ("lab", Decimal("100"))
    assert referral_extra_service_paid(200, "Остиопат") == ("osteopath", Decimal("200"))
    rows = referral_rows_from_visits(
        [
            (7, "Ганчина", 300, 300, "УЗИ", "__extra_service__", "УЗИ"),
            (7, "Ганчина", 150, 150, "Другое", "__extra_service__", "Другое"),
        ]
    )
    assert rows[0]["services"]["uzi"]["count"] == 1
    assert rows[0]["services"]["procedure"]["count"] == 1
    assert rows[0]["services"]["uzi"]["accrual"] == Decimal("15.00")
    assert rows[0]["services"]["procedure"]["accrual"] == Decimal("7.50")


def test_referral_lines_skip_speech_and_courses():
    assert referral_procedure_line("Массаж") == "massage"
    assert referral_procedure_line("Логомассаж") is None
    assert referral_procedure_line("Курс 15") is None
    assert referral_procedure_line("Остеопатия") == "osteopath"
    assert referral_procedure_line("ТМС") == "tms"
    assert referral_procedure_line("Анализы") == "lab"
    assert referral_procedure_line("Неврология", "Массаж спины") == "massage"
    assert referral_procedure_line("Массаж", "Логомассаж") is None
    assert referral_procedure_line("УЗИ") == "uzi"
    assert referral_procedure_line("ВЛОК") == "procedure"


def test_filled_referrer_stays_unless_owner_or_funnel_admin():
    assert referrer_change_blocked(None, 1, "administrator") is None
    assert referrer_change_blocked(2, 2, "administrator") is None
    assert referrer_change_blocked(2, 3, "administrator") == "Направившего врача менять нельзя"
    assert referrer_change_blocked(2, 3, "expert") == "Направившего врача менять нельзя"
    assert referrer_change_blocked(2, 3, "owner") is None
    assert referrer_change_blocked(2, 3, "admin") is None


def test_expert_and_curator_accrue_on_one_card():
    from app.services.payroll_rules import accrue_with_extra_curator

    facts = PayrollFacts(debt_collected=Decimal("5000"), own_sessions=10)
    row = accrue_with_extra_curator(
        "massage",
        facts,
        card_salary=None,
        also_curator=True,
    )
    assert row.base_salary == Decimal("5000")
    assert row.bonus == Decimal("100.00")
    assert "Эксперт:" in row.formula
    assert "Куратор:" in row.formula


def test_curator_admin_and_nutritionist():
    curator = accrue("curator", PayrollFacts(debt_collected=Decimal("5000")), card_salary=None)
    admin = accrue("administrator", PayrollFacts(single_procedure_paid=Decimal("10000")), card_salary=None)
    food = accrue("nutritionist", PayrollFacts(), card_salary=Decimal("1"))
    assert curator.base_salary == Decimal("2000")
    assert curator.bonus == Decimal("100.00")
    assert curator.debt == Decimal("0")
    assert admin.base_salary == Decimal("3500")
    assert admin.bonus == Decimal("200.00")
    assert food.base_salary == Decimal("4000")
    assert food.bonus == Decimal("0")
