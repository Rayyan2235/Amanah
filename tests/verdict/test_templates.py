import re
from datetime import date

import pytest
from verdict_cases import CASES, CHECKED_ON, E1, render_case

from app.verdict import (
    GiveKind,
    Reason,
    ReasonKey,
    VerdictCode,
    Wording,
    decide,
    format_date,
    render,
    to_whatsapp_text,
)
from app.verdict.templates import REASON_TEXT

VB = "It is a LaunchGood campaign that LaunchGood screens before it goes live."
CHECKED = (
    "Checked by Amanah on 10 December 2026. Amanah compares appeals with a list of fundraisers,"
    " each screened or listed by its platform or tied to a registered charity."
    " It does not check families itself."
)
NOT_VERIFIED = (
    "Not verified by Amanah on 10 December 2026. Amanah compares appeals with a list of"
    " fundraisers, each screened or listed by its platform or tied to a registered charity."
    " It does not judge people."
)
NO_MATCH_HEADLINE = "We could not verify this appeal. That does not mean anything is wrong with it."
TIPS = (
    "Ask the person who shared it how they know the family or group.",
    "Look for the same appeal on a platform such as LaunchGood, and give there if you find it.",
    "Not sure? Use the give safely link in this result.",
)

SNAPSHOTS: dict[int, Wording] = {
    1: Wording(
        code=VerdictCode.COPY_DIFFERENT_PAYEE,
        label="Different payment details",
        headline=(
            "These photos match a verified fundraiser, but the payment details are different."
            " Give through the original instead."
        ),
        reasons=(
            f"The photo matches Example surgery fund (95% similar). {VB}",
            (
                "This appeal asks for money to go to paypal.me/example-copier-1."
                " That is not listed on the fundraiser's own page."
            ),
        ),
        tips_heading=None,
        tips=(),
        give_label="Give through the original",
        give_subline="launchgood.com",
        footer=CHECKED,
    ),
    5: Wording(
        code=VerdictCode.VERIFIED_MATCH,
        label="Matches a verified fundraiser",
        headline=f"This matches Example surgery fund. {VB}",
        reasons=(
            f"The photo matches Example surgery fund (97% similar). {VB}",
            "The payment details are the same as on the fundraiser's own page.",
            f"88% of the story matches Example surgery fund. {VB}",
        ),
        tips_heading=None,
        tips=(),
        give_label="Give on the official page",
        give_subline="launchgood.com",
        footer=CHECKED,
    ),
    7: Wording(
        code=VerdictCode.VERIFIED_MATCH_GIVE_VIA_ORIGINAL,
        label="Matches a verified fundraiser",
        headline=f"This matches Example surgery fund. {VB} Give through its official page.",
        reasons=(
            f"The photo matches Example surgery fund (95% similar). {VB}",
            "We found no payment details in this message.",
        ),
        tips_heading=None,
        tips=(),
        give_label="Give on the official page",
        give_subline="launchgood.com",
        footer=CHECKED,
    ),
    8: Wording(
        code=VerdictCode.NO_MATCH,
        label="No match found",
        headline=NO_MATCH_HEADLINE,
        reasons=(
            (
                "It looks like Example surgery fund, a fundraiser on our verified list, but not"
                " every check finished, so we cannot call it verified."
            ),
            "We could not finish the link check.",
        ),
        tips_heading="Before you give:",
        tips=TIPS,
        give_label="Give on the official page",
        give_subline="launchgood.com",
        footer=NOT_VERIFIED,
    ),
    13: Wording(
        code=VerdictCode.REGISTERED_CHARITY,
        label="Registered charity",
        headline="Example Relief Trust is a registered charity.",
        reasons=(
            (
                "Example Relief Trust is on the Charity Commission register for England and"
                " Wales, number 1234567."
            ),
            "The link goes to examplerelief.example, the website the register lists for it.",
        ),
        tips_heading=None,
        tips=(),
        give_label="Give on the charity's website",
        give_subline="examplerelief.example",
        footer=CHECKED,
    ),
    16: Wording(
        code=VerdictCode.NO_MATCH,
        label="No match found",
        headline=NO_MATCH_HEADLINE,
        reasons=(
            (
                "The link launchgood-help.example looks like launchgood.com"
                " but is a different website."
            ),
            "It does not match any fundraiser on our verified list yet.",
        ),
        tips_heading="Before you give:",
        tips=TIPS,
        give_label="Give to a reviewed campaign",
        give_subline="Example winter appeal on LaunchGood",
        footer=NOT_VERIFIED,
    ),
}

SPOT_CHECKS = {
    2: f"91% of the story matches Example surgery fund. {VB}",
    6: "The link goes to the fundraiser's own page on launchgood.com.",
    9: "We could not finish the photo check.",
    10: "We could not finish the payment check.",
    14: "We could not finish the link check.",
    18: (
        "Parts of this appeal match two different verified fundraisers,"
        " so we cannot tell which one it is."
    ),
    19: "We could not find a photo, story, link or payment details to check.",
    23: "We could not check where the link bit.ly goes.",
    24: (
        "Example Relief Trust is on the Charity Commission register for England and Wales,"
        " but the payment details here are not on the website the register lists for it."
    ),
    25: "We could not find charity number 7654321 on the charity registers we check.",
    27: "We could not read the text in the screenshot, so we could not check the payment details.",
    28: "We could not read all the payment details, so we could not compare them.",
}


@pytest.mark.parametrize("case", sorted(SNAPSHOTS))
def test_snapshots(case: int) -> None:
    assert render_case(case) == SNAPSHOTS[case]


@pytest.mark.parametrize("case", sorted(SPOT_CHECKS))
def test_reason_wording(case: int) -> None:
    assert SPOT_CHECKS[case] in render_case(case).reasons


def test_copy_with_a_lookalike_link_uses_the_link_ending() -> None:
    assert render_case(17).headline == (
        "These photos match a verified fundraiser,"
        " but a link in this appeal goes to a different website."
        " Give through the original instead."
    )


def test_copy_found_by_story_names_the_story() -> None:
    assert render_case(2).headline.startswith("This story matches a verified fundraiser")


def test_whatsapp_copy() -> None:
    text = to_whatsapp_text(
        SNAPSHOTS[1], "https://www.launchgood.com/campaign/example_surgery_fund"
    )
    assert text == (
        "*Different payment details*\n"
        "These photos match a verified fundraiser, but the payment details are different."
        " Give through the original instead.\n"
        "\n"
        f"- The photo matches Example surgery fund (95% similar). {VB}\n"
        "- This appeal asks for money to go to paypal.me/example-copier-1."
        " That is not listed on the fundraiser's own page.\n"
        "\n"
        "Give through the original: https://www.launchgood.com/campaign/example_surgery_fund\n"
        "\n"
        f"{CHECKED}"
    )


def test_whatsapp_no_match_has_tips() -> None:
    text = to_whatsapp_text(SNAPSHOTS[16], "https://www.launchgood.com/campaign/example_winter")
    assert text == (
        "*No match found*\n"
        f"{NO_MATCH_HEADLINE}\n"
        "\n"
        "- The link launchgood-help.example looks like launchgood.com but is a different website.\n"
        "- It does not match any fundraiser on our verified list yet.\n"
        "\n"
        "Before you give:\n"
        f"- {TIPS[0]}\n- {TIPS[1]}\n- {TIPS[2]}\n"
        "\n"
        "Give to a reviewed campaign: https://www.launchgood.com/campaign/example_winter\n"
        "\n"
        f"{NOT_VERIFIED}"
    )


def test_general_campaign_button() -> None:
    wording = render(
        decide(CASES[19]),
        entry=None,
        give_kind=GiveKind.GENERAL_CAMPAIGN,
        give_detail="LaunchGood",
        checked_on=CHECKED_ON,
    )
    assert (wording.give_label, wording.give_subline) == (
        "Give to a reviewed campaign",
        "A list of campaigns LaunchGood has reviewed",
    )


def test_every_reason_key_has_a_template() -> None:
    assert set(REASON_TEXT) == set(ReasonKey)


@pytest.mark.parametrize("key", list(ReasonKey))
def test_every_template_fills_with_fixture_params(key: ReasonKey) -> None:
    params = {
        "pct": "90",
        "appeal_payee_display": "a bank account ending 4821",
        "worst_domain": "example.net",
        "lookalike_of": "example.org",
        "charity": "Example Relief Trust",
        "register": "Example register",
        "number": "1234567",
        "website": "examplerelief.example",
        "check": "link",
    }
    decision = decide(CASES[5]).model_copy(update={"reasons": (Reason(key=key, params=params),)})
    wording = render(
        decision,
        entry=E1,
        give_kind=GiveKind.ORIGINAL_PAGE,
        give_detail="launchgood.com",
        checked_on=CHECKED_ON,
    )
    assert not re.search(r"[{}]", " ".join(wording.reasons))


def test_entry_is_needed_for_a_match() -> None:
    with pytest.raises(ValueError, match="name"):
        render(
            decide(CASES[1]),
            entry=None,
            give_kind=GiveKind.ORIGINAL_PAGE,
            give_detail="launchgood.com",
            checked_on=CHECKED_ON,
        )


def test_format_date() -> None:
    assert format_date(date(2026, 12, 9)) == "9 December 2026"
    assert format_date(date(2027, 1, 31)) == "31 January 2027"


@pytest.mark.parametrize(
    ("key", "text"),
    [
        (
            ReasonKey.PAGE_MISSING_PLAIN,
            "The link in this appeal did not open a page when we checked.",
        ),
        (ReasonKey.LINK_UNCHECKED_PLAIN, "We could not check where the link in this appeal goes."),
    ],
)
def test_plain_link_reasons_need_no_domain(key: ReasonKey, text: str) -> None:
    assert REASON_TEXT[key] == text
