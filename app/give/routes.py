"""GET /give/{id}: count the tap, then send the donor to the give link saved with the result."""

from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.responses import PlainTextResponse, RedirectResponse, Response

from app.shared.db import connect

TapCounter = Callable[[int], Awaitable[str | None]]

router = APIRouter()


async def count_tap(result_id: int) -> str | None:
    """Add one to the result's give_taps and return its saved give_url, or None if unknown."""
    async with await connect() as conn:
        cursor = await conn.execute(
            "update check_result set give_taps = give_taps + 1 where id = %s returning give_url",
            (result_id,),
        )
        row = await cursor.fetchone()
        await conn.commit()
    return None if row is None else str(row["give_url"])


def tap_counter() -> TapCounter:
    return count_tap


@router.get("/give/{result_id}")
async def give(result_id: int, counter: Annotated[TapCounter, Depends(tap_counter)]) -> Response:
    """Only ever the saved URL: nothing in the request can choose where this goes (E33)."""
    url = await counter(result_id)
    if url is None:
        return PlainTextResponse("We could not find that result.", status_code=404)
    return RedirectResponse(url, status_code=302)
