from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from app.config import settings
from app.services.sales_kpi_weighted import (
    _norm_kpi_label,
    amounts_match_unit_price,
    bonus_amount,
    booking_client_owner_manager_id,
    booking_package_label,
    brought_booking_manager_id,
    brought_for_plan_item,
    course_brought_from_gross,
    course_brought_force_entry,
    course_brought_month_override,
    course_stage_amount,
    course_stage_credits_for_payments,
    earning_from_brought,
    fio_key,
    is_full_payment,
    kpi_client_excluded_from_brought,
    kpi_skip_for_manager_client,
    kpi_client_owner_manager_id,
    payment_manager_on_board,
    new_sales_for_plan_item,
    build_manager_lines,
    completion_ratio,
    contribution,
    kpi_booking_created_cutoff,
    manual_sale_counts_in_kpi,
    manual_sale_threshold_crossed_at,
    new_sale_waits_for_full_price,
    protocol_brought_waits_for_full_price,
    protocol_full_pay_credits_for_payments,
    sum_specialist_facts_company,
    sum_specialist_facts_for_manager,
)


def test_fio_key_ignores_case_and_spaces():
    assert fio_key("Курбонзода Хусейн") == fio_key("Курбонзода хусейн")
    assert fio_key("  Халилова   Мавлуда ") == fio_key("халилова мавлуда")


def test_kpi_owner_prefers_opened_not_new_lead_manager():
    # Передача карточки новому (3) не забирает Привёл у открывшего (10).
    assert (
        kpi_client_owner_manager_id(
            opened_manager_id=10,
            sale_manager_id=10,
            lead_manager_id=3,
        )
        == 10
    )
    # Смена текущего manager_user_id тоже не переносит.
    assert (
        kpi_client_owner_manager_id(
            opened_manager_id=10,
            sale_manager_id=3,
            lead_manager_id=3,
            fio_crm_manager_id=3,
        )
        == 10
    )
    assert (
        kpi_client_owner_manager_id(
            opened_manager_id=10,
            sale_manager_id=11,
            lead_manager_id=None,
            fio_crm_manager_id=None,
        )
        == 10
    )


def test_mulkiya_skips_nozimov_shahrom_only():
    assert kpi_skip_for_manager_client(12, "Нозимов Шахром")
    assert not kpi_skip_for_manager_client(96, "Нозимов Шахром")


def test_excluded_patients_hidden_from_brought():
    assert kpi_client_excluded_from_brought("Абдулхайзода Румайсо")
    assert kpi_client_excluded_from_brought("Аминзода Самира")
    assert kpi_client_excluded_from_brought("Чаборзода Мухамад Искандар")
    assert kpi_client_excluded_from_brought("Норматзода Эмомали")
    assert kpi_client_excluded_from_brought("Халилова Мавлуда")
    assert not kpi_client_excluded_from_brought("Курбонзода Хусейн")
    # С ноября: Содирбекзода Юсуф у Мавлуды — в Привёл, не в denylist.
    assert not kpi_client_excluded_from_brought("Содирбекзода Юсуф")


def test_makhmadshoev_october_brought_override_3500():
    assert course_brought_month_override(
        ym=date(2026, 10, 1),
        client_name="Махмадшоев Мустафо",
        computed=Decimal("5520.00"),
    ) == Decimal("3500.00")
    assert course_brought_month_override(
        ym=date(2026, 9, 1),
        client_name="Махмадшоев Мустафо",
        computed=Decimal("5520.00"),
    ) == Decimal("5520.00")


def test_kamolzoda_marva_october_force_5800_sitora():
    # Разово окт 2026: 5800 Ситоре (#96), не Новых.
    assert course_brought_force_entry(
        ym=date(2026, 10, 1),
        client_name="Камолзода Марва",
    ) == (96, Decimal("5800.00"))
    assert course_brought_force_entry(
        ym=date(2026, 9, 1),
        client_name="Камолзода Марва",
    ) is None


def test_kpi_owner_fayzaliev_exception_follows_crm_card():
    # Исключение: Файзалиев — KPI у менеджера карточки, не у открывшего и не у чужого lead_id.
    assert (
        kpi_client_owner_manager_id(
            opened_manager_id=10,  # Ситора открыла
            sale_manager_id=10,
            lead_manager_id=10,
            fio_crm_manager_id=7,  # Мулкия на карточке #41470
            client_name="Файзалиев Хабибулло",
        )
        == 7
    )
    # Без исключения — открывший, даже если карточка/лид на другого.
    assert (
        kpi_client_owner_manager_id(
            opened_manager_id=10,
            sale_manager_id=10,
            lead_manager_id=7,
            fio_crm_manager_id=7,
            client_name="Другой Клиент",
        )
        == 10
    )


def test_booking_owner_prefers_lead_over_creator():
    assert (
        booking_client_owner_manager_id(
            lead_manager_id=3,
            created_by=10,
            created_role="manager",
            responsible_id=10,
            responsible_role="manager",
        )
        == 3
    )
    assert (
        booking_client_owner_manager_id(
            lead_manager_id=None,
            created_by=10,
            created_role="manager",
            responsible_id=None,
            responsible_role=None,
        )
        == 10
    )


def test_administrator_new_record_counts_for_administrator():
    assert (
        booking_client_owner_manager_id(
            lead_manager_id=20,
            created_by=101,
            created_role="administrator",
            responsible_id=None,
            responsible_role=None,
            new_record=True,
        )
        == 101
    )
    assert (
        booking_client_owner_manager_id(
            lead_manager_id=20,
            created_by=101,
            created_role="administrator",
            responsible_id=None,
            responsible_role=None,
            new_record=False,
        )
        == 20
    )
    assert (
        booking_client_owner_manager_id(
            lead_manager_id=101,
            lead_manager_role="administrator",
            created_by=101,
            created_role="administrator",
            responsible_id=None,
            responsible_role=None,
            new_record=False,
        )
        is None
    )


def test_sheet_formula_example():
    """Как в Google Sheets: 14/37@25% + 1/5@25% → вклад ~14.46%, бонус ~1446 при фонде 10000."""
    c1 = completion_ratio(14, 37)
    c2 = completion_ratio(1, 5)
    assert c1 is not None and c1 <= 1
    assert c2 == Decimal("0.2")
    total = contribution(c1, Decimal("25")) + contribution(c2, Decimal("25"))
    assert Decimal("0.1445") <= total <= Decimal("0.1447")
    assert bonus_amount(total, Decimal("10000")) == Decimal("1446.00")


def test_plan_line_uses_brought_money_for_that_service():
    detail = {(7, 3, 9): Decimal("800.00"), (7, 3, 4): Decimal("100.00"), (8, 3, 9): Decimal("50.00")}
    manual = {(7, "протокол"): Decimal("1500.00")}
    assert brought_for_plan_item(
        manager_id=7,
        source_type="direction",
        name="Курс 15",
        direction_id=None,
        direction_ids=[9],
        specialist_ids=[3],
        detail=detail,
        manual=manual,
    ) == Decimal("800.00")
    assert brought_for_plan_item(
        manager_id=7,
        source_type="manual",
        name="Протокол",
        direction_id=None,
        direction_ids=[],
        specialist_ids=[],
        detail=detail,
        manual=manual,
    ) == Decimal("1500.00")


def test_direction_item_matches_service_name_not_expert_cabinet():
    """Кабинет эксперта (консультация/массаж) не обнуляет оплату самой услуги."""
    detail = {
        (7, 8, 3, Decimal("1300.00")): Decimal("2600.00"),
        (7, 8, 6, Decimal("150.00")): Decimal("150.00"),
        (7, 8, 6, Decimal("1300.00")): Decimal("400.00"),
        (7, 16, 24, Decimal("500.00")): Decimal("500.00"),
        (7, 16, 7, Decimal("500.00")): Decimal("150.00"),
    }
    names = {3: "Курс 15", 6: "Консультация", 7: "Массаж", 24: "Остиопат"}
    assert brought_for_plan_item(
        manager_id=7,
        source_type="direction",
        name="Курс 15",
        direction_id=6,
        direction_ids=[],
        specialist_ids=[8],
        detail=detail,
        manual={},
        direction_names=names,
        unit_price=Decimal("1300"),
    ) == Decimal("3000.00")
    assert brought_for_plan_item(
        manager_id=7,
        source_type="direction",
        name="Остеопат",
        direction_id=7,
        direction_ids=[],
        specialist_ids=[16],
        detail=detail,
        manual={},
        direction_names=names,
    ) == Decimal("500.00")


def test_course_line_includes_form_payments_and_booking_payments():
    """Протокол из формы и оплата той же услуги в записи складываются."""
    detail = {
        (7, 8, 8, Decimal("3000.00")): Decimal("2400.00"),
        (7, 8, 3, Decimal("1300.00")): Decimal("1300.00"),
    }
    assert brought_for_plan_item(
        manager_id=7,
        source_type="manual",
        name="Протокол",
        direction_id=None,
        direction_ids=[],
        specialist_ids=[],
        detail=detail,
        manual={(7, "протокол"): Decimal("100.00")},
        direction_names={8: "Протокол", 3: "Курс 15"},
    ) == Decimal("2500.00")


def test_marked_service_counts_every_payment_of_that_name():
    """Оплата услуги считается, даже если эксперт не отмечен в строке плана."""
    detail = {(7, 99, 3, Decimal("1300.00")): Decimal("500.00")}
    assert brought_for_plan_item(
        manager_id=7,
        source_type="direction",
        name="Курс 15",
        direction_id=6,
        direction_ids=[],
        specialist_ids=[8],
        detail=detail,
        manual={},
        direction_names={3: "Курс 15", 6: "Консультация"},
        unit_price=Decimal("1300"),
    ) == Decimal("500.00")


def test_booking_payment_goes_to_responsible_manager():
    assert brought_booking_manager_id(1, "admin", 7, "manager") == 7
    assert brought_booking_manager_id(7, "manager", None, None) == 7
    assert brought_booking_manager_id(1, "admin", 4, "expert") is None


def test_service_earning_is_percent_of_brought_not_full_price():
    """10% от вошедших 400, а не от цены 1000. Возврат уменьшает заработок."""
    assert earning_from_brought(Decimal("400"), Decimal("10")) == Decimal("40.00")
    assert earning_from_brought(Decimal("100"), Decimal("0")) == Decimal("0.00")
    assert earning_from_brought(Decimal("0"), Decimal("15")) == Decimal("0.00")
    assert earning_from_brought(Decimal("-200"), Decimal("10")) == Decimal("-20.00")


def test_new_sales_are_opened_this_month_not_later_payments():
    """Два новых визита «Курс 15». Доплата старого курса в число не входит: её нет в счётчике."""
    assert new_sales_for_plan_item(
        manager_id=7,
        source_type="direction",
        name="Курс 15",
        direction_id=6,
        direction_ids=[],
        specialist_ids=[8],
        sale_counts={(7, 8, 3, Decimal("1300.00")): 2, (7, 8, 6, Decimal("150.00")): 4},
        manual_counts={},
        direction_names={3: "Курс 15", 6: "Консультация"},
        unit_price=Decimal("1300"),
    ) == 2
    assert new_sales_for_plan_item(
        manager_id=7,
        source_type="manual",
        name="Протокол",
        direction_id=None,
        direction_ids=[],
        specialist_ids=[],
        sale_counts={(7, 8, 8, Decimal("3000.00")): 1},
        manual_counts={(7, "протокол"): 2},
        direction_names={8: "Протокол"},
    ) == 3


def test_full_payment_is_paid_at_least_the_service_price():
    assert is_full_payment(Decimal("1300"), Decimal("1300"))
    assert is_full_payment(Decimal("1300"), Decimal("1500"))
    assert not is_full_payment(Decimal("1300"), Decimal("200"))
    assert not is_full_payment(Decimal("0"), Decimal("200"))


def test_refund_does_not_eat_another_clients_consultation_payment():
    """Возврат по одному визиту не уводит «Привёл» другого клиента в минус."""
    detail = {(96, 9, 6, Decimal("250.00")): Decimal("250.00")}
    refunds = {(96, 6, 6, Decimal("5600.00")): Decimal("600.00")}
    names = {6: "Консультация"}
    assert brought_for_plan_item(
        manager_id=96,
        source_type="direction",
        name="Консультация",
        direction_id=6,
        direction_ids=[],
        specialist_ids=[],
        detail=detail,
        manual={},
        direction_names=names,
        refund_detail=refunds,
    ) == Decimal("250.00")


def test_brought_is_any_incoming_minus_refund_not_full_price():
    """Зашло 500 из 1300, возврат 100. В заработок 400, не вся цена."""
    detail = {(7, 8, 3, Decimal("1300.00")): Decimal("500.00")}
    refunds = {(7, 8, 3, Decimal("1300.00")): Decimal("100.00")}
    assert brought_for_plan_item(
        manager_id=7,
        source_type="direction",
        name="Курс 15",
        direction_id=6,
        direction_ids=[],
        specialist_ids=[8],
        detail=detail,
        manual={},
        direction_names={3: "Курс 15", 6: "Консультация"},
        unit_price=Decimal("1300"),
        refund_detail=refunds,
    ) == Decimal("400.00")
    assert brought_for_plan_item(
        manager_id=7,
        source_type="manual",
        name="Протокол",
        direction_id=None,
        direction_ids=[],
        specialist_ids=[],
        detail={},
        manual={(7, "протокол"): Decimal("1000.00")},
        manual_refunds={(7, "протокол"): Decimal("300.00")},
    ) == Decimal("700.00")


def test_overachievement_capped():
    assert completion_ratio(100, 10) == Decimal("1")
    assert contribution(Decimal("1"), Decimal("25")) == Decimal("0.2500")


def test_completed_protocol_stays_in_kpi_when_first_payment_clears_threshold():
    """1500+1500 за протокол 3000: закрытие «завершён» не выкидывает августовский факт."""
    assert manual_sale_counts_in_kpi(Decimal("3000"), Decimal("1500"), "completed")
    assert manual_sale_counts_in_kpi(Decimal("3000"), Decimal("1500"), "active")
    assert manual_sale_counts_in_kpi(Decimal("3000"), Decimal("3000"), "active")
    assert not manual_sale_counts_in_kpi(Decimal("3000"), Decimal("500"), "completed")
    assert not manual_sale_counts_in_kpi(Decimal("3000"), Decimal("1500"), "returned")
    assert not manual_sale_counts_in_kpi(Decimal("3000"), Decimal("1500"), "refused")


def test_threshold_stays_open_until_cumulative_payment_crosses_it():
    """500 в день продажи не хватает. Доплата, которая переходит 25%, ставит факт на свою дату. Вторая доплата месяц не двигает."""
    opened = datetime(2026, 9, 8, 9, 40, tzinfo=UTC)
    topup = datetime(2026, 9, 25, 7, 0, tzinfo=UTC)
    crossed = manual_sale_threshold_crossed_at(
        service_amount=Decimal("3000"),
        paid_amount=Decimal("3000"),
        sold_at=opened,
        payments=[(opened, Decimal("500")), (topup, Decimal("2500"))],
    )
    assert crossed == topup

    august = datetime(2026, 8, 31, 4, 32, tzinfo=UTC)
    september = datetime(2026, 9, 4, 10, 58, tzinfo=UTC)
    already = manual_sale_threshold_crossed_at(
        service_amount=Decimal("3000"),
        paid_amount=Decimal("3000"),
        sold_at=august,
        payments=[(september, Decimal("1500"))],
    )
    assert already == august

    assert (
        manual_sale_threshold_crossed_at(
            service_amount=Decimal("3000"),
            paid_amount=Decimal("400"),
            sold_at=opened,
            payments=[(opened, Decimal("400"))],
        )
        is None
    )

    # Доплата задним числом раньше продажи не переписывает прошлый месяц: факт в день заведения.
    backdated = datetime(2026, 1, 7, 7, 0, tzinfo=UTC)
    registered = datetime(2026, 9, 10, 7, 51, tzinfo=UTC)
    assert (
        manual_sale_threshold_crossed_at(
            service_amount=Decimal("17000"),
            paid_amount=Decimal("12000"),
            sold_at=registered,
            payments=[(backdated, Decimal("9000")), (registered, Decimal("3000"))],
        )
        == registered
    )


def test_norm_kpi_label():
    assert _norm_kpi_label("  CRM  Модули ") == "crm модули"
    assert _norm_kpi_label(None) == ""


def test_kpi_booking_created_cutoff_from_july():
    assert kpi_booking_created_cutoff(date(2026, 6, 1)) is None
    cutoff = kpi_booking_created_cutoff(date(2026, 7, 1))
    assert cutoff is not None
    local = cutoff.astimezone(ZoneInfo(settings.booking_timezone))
    assert local.year == 2026 and local.month == 7 and local.day == 1
    assert local.hour == 0 and local.minute == 0
    assert kpi_booking_created_cutoff(date(2026, 8, 1)) == cutoff


def test_desk_facts_add_to_manager_line():
    item = SimpleNamespace(
        id=7,
        name="CRM модули",
        source_type="manual",
        direction_id=None,
        plan_qty=10,
        weight_percent=Decimal("100"),
    )
    raw = build_manager_lines(
        manager_id=3,
        manager_name="Менеджер",
        items=[item],
        direction_facts={},
        specialist_facts={},
        item_specialists={},
        manual_facts={},
        desk_facts={(3, 7): 2},
        bonus_fund=Decimal("10000"),
    )
    assert raw["lines"][0]["fact_qty"] == 2
    assert raw["total_contribution"] == Decimal("0.2000")


def test_amounts_match_unit_price_tol():
    assert amounts_match_unit_price(Decimal("1300"), Decimal("1300"))
    assert amounts_match_unit_price(Decimal("1300.50"), Decimal("1300"))
    assert not amounts_match_unit_price(Decimal("150"), Decimal("1300"))
    assert not amounts_match_unit_price(Decimal("16000"), Decimal("1300"))
    # Без цены фильтра нет — всё подходит
    assert amounts_match_unit_price(Decimal("150"), Decimal("0"))


def test_kurs15_excludes_consultation_and_full_course():
    """Мухитдинзода 150 и Сатторов 16000 не входят в «Курс 15» (1300)."""
    item = SimpleNamespace(
        id=2,
        name="Курс 15",
        source_type="direction",
        direction_id=6,
        plan_qty=37,
        weight_percent=Decimal("25"),
    )
    # specialist 9 = Толибзода: 1300×2 + 150×1; specialist 8: 16000×1
    specialist_facts = {
        (1, 9, Decimal("1300.00")): 2,
        (1, 9, Decimal("150.00")): 1,
        (1, 8, Decimal("16000.00")): 1,
        (1, 8, Decimal("1300.00")): 1,
    }
    raw = build_manager_lines(
        manager_id=1,
        manager_name="Мадina",
        items=[item],
        direction_facts={},
        specialist_facts=specialist_facts,
        item_specialists={2: [8, 9]},
        manual_facts={},
        desk_facts={},
        bonus_fund=Decimal("10000"),
        unit_price_by_label={"курс 15": Decimal("1300")},
    )
    assert raw["lines"][0]["fact_qty"] == 3

    company = sum_specialist_facts_company(
        {
            (9, Decimal("1300.00")): 2,
            (9, Decimal("150.00")): 1,
            (8, Decimal("16000.00")): 1,
            (8, Decimal("1300.00")): 1,
        },
        specialist_ids=[8, 9],
        unit_price=Decimal("1300"),
    )
    assert company == 3
    assert sum_specialist_facts_for_manager(
        specialist_facts,
        manager_id=1,
        specialist_ids=[8, 9],
        unit_price=None,
    ) == 5


def test_selected_services_ignore_name_price():
    """Отмеченные услуги продукта считаются сами, без фильтра цены по имени."""
    item = SimpleNamespace(
        id=2,
        name="Остеопат",
        source_type="direction",
        direction_id=None,
        plan_qty=10,
        weight_percent=Decimal("15"),
    )
    raw = build_manager_lines(
        manager_id=1,
        manager_name="Дилнора",
        items=[item],
        direction_facts={},
        specialist_facts={(1, 9, Decimal("150.00")): 7},
        item_specialists={2: [9]},
        manual_facts={},
        bonus_fund=Decimal("10000"),
        unit_price_by_label={"остеопат": Decimal("1000")},
        item_direction_ids={2: [4]},
        service_facts={(1, 9, 4): 3, (1, 8, 4): 5, (1, 9, 6): 9},
    )
    assert raw["lines"][0]["fact_qty"] == 3


def test_protocol_brought_waits_until_the_price_is_closed():
    assert protocol_brought_waits_for_full_price("Протокол") is True
    assert protocol_brought_waits_for_full_price("Курс") is False
    # Аванс Курс 15 идёт в Привёл сразу. В «Новых» — только полная цена.
    assert protocol_brought_waits_for_full_price("Курс 15") is False
    assert new_sale_waits_for_full_price("Курс 15") is True
    assert new_sale_waits_for_full_price("Протокол") is True
    assert new_sale_waits_for_full_price("Курс") is False


def test_protocol_full_pay_credits_entire_backlog_on_close_month():
    """Протокол: сентябрь 400+2000 не в Привёл; октябрь при закрытии — все 3000."""
    t1 = datetime(2026, 9, 19, 12, 0, tzinfo=UTC)
    t2 = datetime(2026, 9, 25, 12, 0, tzinfo=UTC)
    t3 = datetime(2026, 10, 17, 12, 0, tzinfo=UTC)
    credits = protocol_full_pay_credits_for_payments(
        service_amount=Decimal("3000"),
        payments=[
            (t1, Decimal("400"), 7),
            (t2, Decimal("2000"), 7),
            (t3, Decimal("600"), 7),
        ],
    )
    assert credits == [(t3, 7, Decimal("3000.00"))]


def test_protocol_full_pay_later_topup_only_new_amount():
    t_close = datetime(2026, 9, 10, 12, 0, tzinfo=UTC)
    t_extra = datetime(2026, 10, 5, 12, 0, tzinfo=UTC)
    credits = protocol_full_pay_credits_for_payments(
        service_amount=Decimal("3000"),
        payments=[
            (t_close, Decimal("3000"), 7),
            (t_extra, Decimal("200"), 7),
        ],
    )
    assert credits == [
        (t_close, 7, Decimal("3000.00")),
        (t_extra, 7, Decimal("200.00")),
    ]
    assert is_full_payment(3000, 1000) is False
    assert is_full_payment(3000, 3500) is True


def test_course_stage_amount_mins_by_price_tier():
    """Мин. для зачёта: 15–17 000 → 5000; 10 000 → 3000. Потолка нет."""
    assert course_stage_amount(Decimal("15000")) == Decimal("5000.00")
    assert course_stage_amount(Decimal("17000")) == Decimal("5000.00")
    assert course_stage_amount(Decimal("16000")) == Decimal("5000.00")
    assert course_stage_amount(Decimal("10000")) == Decimal("3000.00")
    assert course_stage_amount(Decimal("6000")) == Decimal("2000.00")


def test_course_brought_from_gross_as_paid_after_minimum():
    """Ниже мин. — 0; от мин. и выше — вся оплата как есть (в т.ч. 15к/17к)."""
    assert course_brought_from_gross(Decimal("17000"), Decimal("4999")) == Decimal("0.00")
    assert course_brought_from_gross(Decimal("17000"), Decimal("5000")) == Decimal("5000.00")
    assert course_brought_from_gross(Decimal("17000"), Decimal("5600")) == Decimal("5600.00")
    assert course_brought_from_gross(Decimal("17000"), Decimal("11200")) == Decimal("11200.00")
    assert course_brought_from_gross(Decimal("17000"), Decimal("17000")) == Decimal("17000.00")
    assert course_brought_from_gross(Decimal("15000"), Decimal("15000")) == Decimal("15000.00")
    assert course_brought_from_gross(Decimal("10000"), Decimal("2999")) == Decimal("0.00")
    assert course_brought_from_gross(Decimal("10000"), Decimal("3000")) == Decimal("3000.00")
    assert course_brought_from_gross(Decimal("10000"), Decimal("6000")) == Decimal("6000.00")


def test_november_payment_of_inactive_opener_stays_out_of_october():
    """Октябрь уже посчитан открывшему. Ноябрьская доплата идёт текущему менеджеру, не в октябрь."""
    active = {20, 96, 12}
    october = datetime(2026, 10, 16, 7, 0, tzinfo=UTC)
    november = datetime(2026, 11, 3, 7, 0, tzinfo=UTC)
    assert payment_manager_on_board(
        owner_id=9, sale_manager_id=96, paid_at=october, active_manager_ids=active,
    ) == 9
    assert payment_manager_on_board(
        owner_id=9, sale_manager_id=96, paid_at=november, active_manager_ids=active,
    ) == 96
    assert payment_manager_on_board(
        owner_id=96, sale_manager_id=20, paid_at=november, active_manager_ids=active,
    ) == 96
    payments = [
        (datetime(2026, 9, 26, 7, 0, tzinfo=UTC), Decimal("5600"), 9),
        (november, Decimal("5600"), 96),
    ]
    credits = course_stage_credits_for_payments(service_amount=Decimal("17000"), payments=payments)
    november_only = [c for c in credits if c[0].month == 11]
    october_only = [c for c in credits if c[0].month == 10]
    assert october_only == []
    assert november_only == [(november, 96, Decimal("5600.00"))]


def test_course_stage_credits_as_paid_after_minimum():
    """5000 открывает; доплата < мин. цены (3000 на 17к) сама не в Привёл — копится до мин."""
    t0 = datetime(2026, 10, 1, 12, 0, tzinfo=UTC)
    t1 = datetime(2026, 10, 10, 12, 0, tzinfo=UTC)
    t2 = datetime(2026, 10, 20, 12, 0, tzinfo=UTC)
    credits = course_stage_credits_for_payments(
        service_amount=Decimal("15000"),
        payments=[
            (t0, Decimal("5000"), 7),
            (t1, Decimal("3000"), 7),
            (t2, Decimal("2000"), 7),
        ],
    )
    assert [(c[0], c[2]) for c in credits] == [
        (t0, Decimal("5000.00")),
        (t2, Decimal("5000.00")),
    ]

    # Махмадов: 17 000, уже 5400, доплата 3000 — 3000 НЕ в Привёл (мин. 5000)
    t_open = datetime(2026, 9, 14, 12, 0, tzinfo=UTC)
    t_top = datetime(2026, 10, 19, 12, 0, tzinfo=UTC)
    makh = course_stage_credits_for_payments(
        service_amount=Decimal("17000"),
        payments=[
            (t_open, Decimal("5400"), 7),
            (t_top, Decimal("3000"), 7),
        ],
    )
    assert makh == [(t_open, 7, Decimal("5400.00"))]

    once = course_stage_credits_for_payments(
        service_amount=Decimal("15000"),
        payments=[(t0, Decimal("15000"), 7)],
    )
    assert once == [(t0, 7, Decimal("15000.00"))]

    full17 = course_stage_credits_for_payments(
        service_amount=Decimal("17000"),
        payments=[(t0, Decimal("17000"), 7)],
    )
    assert full17 == [(t0, 7, Decimal("17000.00"))]

    t_sep = datetime(2026, 9, 19, 12, 0, tzinfo=UTC)
    t_oct = datetime(2026, 10, 26, 12, 0, tzinfo=UTC)
    c17 = course_stage_credits_for_payments(
        service_amount=Decimal("17000"),
        payments=[
            (t_sep, Decimal("5600"), 7),
            (t_oct, Decimal("5600"), 7),
        ],
    )
    assert c17 == [
        (t_sep, 7, Decimal("5600.00")),
        (t_oct, 7, Decimal("5600.00")),
    ]

    # Два мелких платежа: зачёт при накоплении ≥ 5000 — вся сумма 6000
    t_a = datetime(2026, 10, 1, 12, 0, tzinfo=UTC)
    t_b = datetime(2026, 10, 5, 12, 0, tzinfo=UTC)
    split = course_stage_credits_for_payments(
        service_amount=Decimal("17000"),
        payments=[(t_a, Decimal("3000"), 7), (t_b, Decimal("3000"), 7)],
    )
    assert split == [(t_b, 7, Decimal("6000.00"))]

    # Курс ~10 000: мин. 3000 — доплата 3000 уже проходит
    low = course_stage_credits_for_payments(
        service_amount=Decimal("10000"),
        payments=[
            (t0, Decimal("3000"), 7),
            (t1, Decimal("3000"), 7),
        ],
    )
    assert low == [
        (t0, 7, Decimal("3000.00")),
        (t1, 7, Decimal("3000.00")),
    ]


def test_makhmadov_mavlonchon_october_force_5600_mulkiya():
    assert course_brought_force_entry(
        ym=date(2026, 10, 1),
        client_name="Махмадов Мавлончон",
    ) == ("mulkiya", Decimal("5600.00"))
    assert course_brought_force_entry(
        ym=date(2026, 9, 1),
        client_name="Махмадов Мавлончон",
    ) is None


def test_booking_package_label_uses_service_title_not_doctor_cabinet():
    assert booking_package_label("Курс 15", "Невролог") == "Курс 15"
    assert booking_package_label("Курс", "Консультация") == "Курс"
    assert booking_package_label("Протокол", "Эндокринолог") == "Протокол"
    assert booking_package_label("Курс 15", "Курс 15") is None
    assert booking_package_label("Консультация", "Невролог") is None


def test_khurshedzoda_and_taygunov_october_force_sitora():
    assert course_brought_force_entry(
        ym=date(2026, 10, 1),
        client_name="Хуршедзода Абдулло",
    ) == (96, Decimal("5600.00"))
    assert course_brought_force_entry(
        ym=date(2026, 10, 1),
        client_name="Тайгунов Тайгун",
    ) == (96, Decimal("0.00"))
    assert course_brought_force_entry(
        ym=date(2026, 9, 1),
        client_name="Хуршедзода Абдулло",
    ) is None
