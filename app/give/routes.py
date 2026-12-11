"""GET /give/{public_id}: count the tap, then send the donor to the give link saved with the
result."""

from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.responses import PlainTextResponse, RedirectResponse, Response

from app.give.router import GENERAL_FALLBACK
from app.shared.config import MissingSecretError
from app.shared.db import DatabaseError, connect, is_public_id
from app.shared.logging import get_logger

TapCounter = Callable[[str], Awaitable[str | None]]

router = APIRouter()
_LOG = get_logger(__name__)
_NOT_FOUND = "We could not find that result."


async def count_tap(public_id: str) -> str | None:
    """Add one to the result's give_taps and return its saved give_url, or None if unknown."""
    async with await connect() as conn:
        cursor = await conn.execute(
            "update check_result set give_taps = give_taps + 1 where public_id = %s"
            " returning give_url",
            (public_id,),
        )
        row = await cursor.fetchone()
        await conn.commit()
    return None if row is None else str(row["give_url"])


def tap_counter() -> TapCounter:
    return count_tap


@router.get("/give/{public_id}")
async def give(public_id: str, counter: Annotated[TapCounter, Depends(tap_counter)]) -> Response:
    """Only ever the saved URL: nothing in the request can choose where this goes (E33).

    When the database fails or is not set up, the tap goes uncounted but the donor still lands
    somewhere safe. A sequential number is not a public id, so it is never looked up.
    """
    if not is_public_id(public_id):
        return PlainTextResponse(_NOT_FOUND, status_code=404)
    try:
        url = await counter(public_id)
    except (DatabaseError, MissingSecretError) as error:
        _LOG.error("give tap not counted after %s", type(error).__name__)
        return RedirectResponse(GENERAL_FALLBACK.url, status_code=302)
    if url is None:
        return PlainTextResponse(_NOT_FOUND, status_code=404)
    return RedirectResponse(url, status_code=302)
