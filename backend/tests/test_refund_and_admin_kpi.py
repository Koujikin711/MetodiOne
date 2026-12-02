"""Возвраты в одну графу «Возврат» и KPI администратора клиники."""

import asyncio
from decimal import Decimal
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.database_migrate import ensure_booking_refund_brief_category
from app.models import FinanceOsvRow, UserRole
from app.services.finance_osv_classify import classify_osv_row
from app.services.sales_kpi_weighted import (
    KPI_SELLER_ROLES,
    _is_manager_role,
    brought_booking_manager_id,
)


def _row(**kw) -> FinanceOsvRow:
    base = dict(revenue=Decimal("0"), expense=Decimal("0"), article=None, brief_category=None, basis=None)
    base.update(kw)
    return FinanceOsvRow(**base)


def test_refund_group_both_ways():
    # кнопка «Возврат» в записи: −сумма
    a = classify_osv_row(_row(expense=Decimal("-300"), article="Поступления", brief_category="Возврат"))
    # строка в расходах: +сумма, «Кратко» = Возврат, статья любая (ФОТ)
    b = classify_osv_row(_row(expense=Decimal("200"), article="ФОТ", brief_category="Возврат"))
    assert a.dds_group == "refunds"
    assert b.dds_group == "refunds"


def test_administrator_is_kpi_seller():
    assert UserRole.administrator in KPI_SELLER_ROLES
    assert _is_manager_role(UserRole.administrator)
    assert not _is_manager_role(UserRole.expert)
    assert brought_booking_manager_id(101, UserRole.administrator, None, None) == 101


def test_booking_refund_brief_patch(tmp_path: Path):
    async def run() -> None:
        engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'r.db'}")
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "CREATE TABLE finance_osv_rows "
                    "(id INTEGER PRIMARY KEY, source TEXT, brief_category TEXT)"
                )
            )
            await conn.execute(
                text(
                    "INSERT INTO finance_osv_rows VALUES "
                    "(1, 'booking_refund', 'Выручка'), (2, 'manual', 'Расход'), (3, 'booking_refund', NULL)"
                )
            )
            await ensure_booking_refund_brief_category(conn, "sqlite+aiosqlite:///")
            await ensure_booking_refund_brief_category(conn, "sqlite+aiosqlite:///")
            rows = dict((await conn.execute(text("SELECT id, brief_category FROM finance_osv_rows"))).all())
        await engine.dispose()
        assert rows == {1: "Возврат", 2: "Расход", 3: "Возврат"}

    asyncio.run(run())
