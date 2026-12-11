"""Needs Postgres at DATABASE_URL. Run with `pytest -m db`; CI runs them on every PR."""

import pytest
from test_pipeline import IM, PA, M, gives, make_deps, payee_gives, sig

from app.intake.web import LivePipeline
from app.pipeline import LiveDeps
from app.shared.db import connect, create_schema

pytestmark = [pytest.mark.db, pytest.mark.anyio]


async def test_a_saved_result_renders_the_same_card_without_the_appeal_text() -> None:
    deps = make_deps(image=gives(sig(IM, M, "e1")), payee=payee_gives(sig(PA, M, "e1")))
    async with await connect() as conn:
        await create_schema(conn)
        await conn.commit()
    live = LivePipeline(LiveDeps(deps, lambda registry: deps))

    card = await live.check("Please help.", (), example=True)
    assert card.public_id is not None
    saved = await live.saved(card.public_id)

    assert saved is not None
    # The footer's date is the row's created_at, while these deps fix today at 2026-12-10.
    assert saved.wording.model_copy(update={"footer": ""}) == card.wording.model_copy(
        update={"footer": ""}
    )
    assert saved.entry == card.entry and saved.give_url == card.give_url
    assert saved.appeal_text == ""


async def test_an_unknown_id_has_no_saved_result() -> None:
    deps = make_deps()
    async with await connect() as conn:
        await create_schema(conn)
        await conn.commit()

    live = LivePipeline(LiveDeps(deps, lambda registry: deps))

    assert await live.saved("zZ9yY8xX7wW6vV5u") is None
