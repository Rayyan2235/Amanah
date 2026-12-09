from enum import StrEnum

from pydantic import BaseModel, ConfigDict


class CheckName(StrEnum):
    IMAGE = "image_match"
    STORY = "story_match"
    PAYEE = "payee"
    LINK = "link"
    CHARITY = "charity"


class Outcome(StrEnum):
    """What one check found. For PAYEE, MATCHED means same payee as the entry."""

    MATCHED = "matched"
    NOT_MATCHED = "not_matched"
    NO_INPUT = "no_input"
    TIMED_OUT = "timed_out"


EvidenceValue = str | int | float | bool | None


class Signal(BaseModel):
    """One check's result. The verdict reads only these, never the raw appeal."""

    model_config = ConfigDict(frozen=True)

    check: CheckName
    outcome: Outcome
    reason: str
    entry_id: str | None = None
    score: float | None = None
    evidence: dict[str, EvidenceValue] = {}
