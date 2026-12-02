"""Разовый патч: карточки из записи в воронке 8 → воронка 2 «Медицина»."""

import asyncio
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.database_migrate import ensure_move_booking_leads_to_medicine_pipeline


def test_leads_and_appointments_move_to_medicine(tmp_path: Path):
    async def run() -> None:
        engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 't.db'}")
        async with engine.begin() as conn:
            await conn.execute(text("CREATE TABLE pipelines (id INTEGER PRIMARY KEY, company_id INTEGER)"))
            await conn.execute(
                text(
                    "CREATE TABLE pipeline_stages "
                    "(id INTEGER PRIMARY KEY, pipeline_id INTEGER, name TEXT)"
                )
            )
            await conn.execute(text("CREATE TABLE leads (id INTEGER PRIMARY KEY, status_id INTEGER)"))
            await conn.execute(
                text(
                    "CREATE TABLE booking_appointments "
                    "(id INTEGER PRIMARY KEY, lead_id INTEGER, pipeline_id INTEGER)"
                )
            )
            await conn.execute(text("INSERT INTO pipelines VALUES (2, 1), (8, 1)"))
            await conn.execute(
                text(
                    "INSERT INTO pipeline_stages VALUES "
                    "(118, 2, 'Удачно'), (117, 2, 'В ожидании'), (162, 8, 'Удачно'), (161, 8, 'В ожидании')"
                )
            )
            await conn.execute(text("INSERT INTO leads VALUES (1, 162), (2, 161), (3, 118)"))
            await conn.execute(
                text("INSERT INTO booking_appointments VALUES (10, 1, 8), (11, 2, NULL), (12, 3, 2)")
            )

            await ensure_move_booking_leads_to_medicine_pipeline(conn, "sqlite+aiosqlite:///")
            await ensure_move_booking_leads_to_medicine_pipeline(conn, "sqlite+aiosqlite:///")

            leads = dict((await conn.execute(text("SELECT id, status_id FROM leads"))).all())
            appts = dict(
                (await conn.execute(text("SELECT id, pipeline_id FROM booking_appointments"))).all()
            )
        await engine.dispose()
        assert leads == {1: 118, 2: 117, 3: 118}
        assert appts == {10: 2, 11: 2, 12: 2}

    asyncio.run(run())


def test_other_company_pipeline_is_left_alone(tmp_path: Path):
    async def run() -> None:
        engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 't2.db'}")
        async with engine.begin() as conn:
            await conn.execute(text("CREATE TABLE pipelines (id INTEGER PRIMARY KEY, company_id INTEGER)"))
            await conn.execute(
                text("CREATE TABLE pipeline_stages (id INTEGER PRIMARY KEY, pipeline_id INTEGER, name TEXT)")
            )
            await conn.execute(text("CREATE TABLE leads (id INTEGER PRIMARY KEY, status_id INTEGER)"))
            await conn.execute(
                text(
                    "CREATE TABLE booking_appointments "
                    "(id INTEGER PRIMARY KEY, lead_id INTEGER, pipeline_id INTEGER)"
                )
            )
            await conn.execute(text("INSERT INTO pipelines VALUES (2, 1), (8, 5)"))
            await conn.execute(
                text("INSERT INTO pipeline_stages VALUES (118, 2, 'Удачно'), (162, 8, 'Удачно')")
            )
            await conn.execute(text("INSERT INTO leads VALUES (1, 162)"))
            await conn.execute(text("INSERT INTO booking_appointments VALUES (10, 1, 8)"))

            await ensure_move_booking_leads_to_medicine_pipeline(conn, "sqlite+aiosqlite:///")

            status = (await conn.execute(text("SELECT status_id FROM leads WHERE id = 1"))).scalar_one()
        await engine.dispose()
        assert status == 162

    asyncio.run(run())
