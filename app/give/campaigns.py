"""The hand picked campaigns give safely links to. Planner B section 3.4."""

from datetime import date
from functools import cache
from pathlib import Path
from typing import Literal, get_args

from pydantic import BaseModel, ConfigDict, TypeAdapter

CauseWord = Literal[
    "palestine",
    "sudan",
    "yemen",
    "syria",
    "lebanon",
    "afghanistan",
    "rohingya",
    "medical",
    "orphans",
    "water",
    "food",
    "education",
    "masjid",
    "refugees",
    "disaster",
    "other",
]
CAUSE_WORDS: tuple[CauseWord, ...] = get_args(CauseWord)
CAMPAIGNS_FILE = Path(__file__).parent / "data" / "campaigns.json"


class GiveCampaign(BaseModel):
    model_config = ConfigDict(frozen=True)

    cause: CauseWord
    name: str
    url: str
    organizer: str
    badges: str
    ends_on: date | None
    checked_on: date
    source: str

    def active_on(self, today: date) -> bool:
        return self.ends_on is None or self.ends_on >= today


@cache
def load_campaigns(path: Path = CAMPAIGNS_FILE) -> tuple[GiveCampaign, ...]:
    return TypeAdapter(tuple[GiveCampaign, ...]).validate_json(path.read_bytes())
