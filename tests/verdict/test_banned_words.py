import re
from collections.abc import Iterator

import pytest
from verdict_cases import CASES, render_case

from app.checks import charity
from app.verdict import VerdictCode, Wording, templates

BANNED = re.compile(
    r"\b(scam|scammer|scams|fraud|fraudulent|fake|hoax|liar|stolen|steal|criminal)\b",
    re.IGNORECASE,
)


def strings(value: object) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from strings(item)
    elif isinstance(value, tuple | list):
        for item in value:
            yield from strings(item)


def rendered_text(wording: Wording) -> list[str]:
    return [
        wording.label,
        wording.headline,
        *wording.reasons,
        *(wording.tips_heading or "",),
        *wording.tips,
        wording.give_label,
        wording.give_subline,
        wording.footer,
    ]


TEMPLATE_STRINGS = [
    text for name, value in vars(templates).items() if name.isupper() for text in strings(value)
]
# C5's reasons reach the donor too, through the signal (plan section 7.7, test 17).
CHECK_STRINGS = list(strings(charity.REASONS))
RENDERED = {case: render_case(case) for case in CASES}


def test_templates_were_collected() -> None:
    assert len(TEMPLATE_STRINGS) > 40


@pytest.mark.parametrize("text", TEMPLATE_STRINGS)
def test_no_banned_word_in_any_template(text: str) -> None:
    assert not BANNED.search(text)


@pytest.mark.parametrize("case", sorted(RENDERED))
def test_no_banned_word_in_any_rendering(case: int) -> None:
    for text in rendered_text(RENDERED[case]):
        assert not BANNED.search(text), text


@pytest.mark.parametrize("text", TEMPLATE_STRINGS)
def test_verified_by_amanah_only_in_the_not_verified_footer(text: str) -> None:
    for match in re.finditer(r"verified by amanah", text, re.IGNORECASE):
        assert text[max(0, match.start() - 4) : match.end()] == "Not verified by Amanah"


@pytest.mark.parametrize("case", sorted(RENDERED))
def test_every_rendering_has_a_reason_and_a_give_button(case: int) -> None:
    wording = RENDERED[case]
    assert wording.reasons
    assert wording.give_label


@pytest.mark.parametrize("case", sorted(RENDERED))
def test_no_match_says_it_is_not_a_judgement(case: int) -> None:
    wording = RENDERED[case]
    if wording.code is VerdictCode.NO_MATCH:
        assert "That does not mean anything is wrong with it." in wording.headline
        assert wording.footer.startswith("Not verified by Amanah on ")


@pytest.mark.parametrize("text", CHECK_STRINGS)
def test_17_no_banned_word_in_a_charity_reason(text: str) -> None:
    assert not BANNED.search(text)
