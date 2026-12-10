from typing import get_args

from app.extract.llm import CauseWord as LlmCauseWord
from app.give.campaigns import CAUSE_WORDS


def test_11_the_llm_fills_the_same_cause_words_the_give_router_routes() -> None:
    assert get_args(LlmCauseWord) == CAUSE_WORDS
