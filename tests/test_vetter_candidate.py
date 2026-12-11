"""Planner A section 8, tests 1 and 3: which unmatched appeals wait for a volunteer vetter."""

import pytest
from test_pipeline import E1, IM, LI, NI, NM, PA, M, gives, make_deps, payee_gives, run, sig

from app.checks.signals import LinkFinding
from app.pipeline import Channel, CheckResult, vetter_candidate
from app.registry.vetter import STORY_LIMIT, Candidate, QueuedPayee

pytestmark = pytest.mark.anyio

CAMPAIGN = "https://www.gofundme.com/f/example-x"
TEXT = f"Please help Ahmed rebuild. Give at {CAMPAIGN} or paypal.me/example-ahmed"


async def unmatched(
    text: str = TEXT, *, finding: LinkFinding | None = LinkFinding.KNOWN, final_url: str = CAMPAIGN
) -> CheckResult:
    outcome = NM if finding else NI
    link = sig(LI, outcome, finding=finding, final_url=final_url, page_title="Help Ahmed rebuild")
    return await run(make_deps(link=gives(link)), text)


def candidate_of(
    result: CheckResult, channel: Channel = Channel.WEB, *, example: bool = False
) -> Candidate | None:
    return vetter_candidate(result, channel, example=example, public_id="aB3dE5fG7hJ9kL1m")


async def test_1_an_unmatched_appeal_on_a_known_campaign_page_is_a_candidate() -> None:
    candidate = candidate_of(await unmatched())

    assert candidate is not None
    assert candidate.campaign_key == "gofundme:example-x"
    assert candidate.official_url == CAMPAIGN
    assert candidate.page_title == "Help Ahmed rebuild"
    assert candidate.story_text == TEXT
    assert candidate.check_public_id == "aB3dE5fG7hJ9kL1m"
    assert QueuedPayee(kind="paypal", raw="paypal.me/example-ahmed") in candidate.payees
    assert CAMPAIGN in candidate.links


async def test_whatsapp_appeals_are_candidates_too() -> None:
    assert candidate_of(await unmatched(), Channel.WHATSAPP) is not None


def test_a_candidate_holds_nothing_about_the_sender() -> None:
    """The evidence is exactly these fields: no phone number, sender hash or address."""
    assert set(Candidate.model_fields) == {
        "campaign_key",
        "official_url",
        "page_title",
        "payees",
        "links",
        "story_text",
        "check_public_id",
    }
    assert Candidate.model_config.get("extra") == "forbid"


async def test_the_story_is_cut_to_the_limit() -> None:
    candidate = candidate_of(await unmatched(f"{TEXT} {'word ' * 2000}"))

    assert candidate is not None
    assert len(candidate.story_text) == STORY_LIMIT == 4000


async def test_3_a_verified_match_is_no_candidate() -> None:
    deps = make_deps(image=gives(sig(IM, M, "e1")), payee=payee_gives(sig(PA, M, "e1")))
    result = await run(deps, f"{TEXT} {E1.official_url}")

    assert result.code.value == "VERIFIED_MATCH"
    assert candidate_of(result) is None


async def test_3_example_and_eval_checks_are_no_candidates() -> None:
    result = await unmatched()

    assert candidate_of(result, example=True) is None
    assert candidate_of(result, Channel.EVAL) is None


@pytest.mark.parametrize(
    ("finding", "final_url"),
    [
        (LinkFinding.LOOKALIKE_DOMAIN, "https://www.gofundme-help.example/f/example-x"),
        (LinkFinding.UNKNOWN_DOMAIN, "https://www.example.org/fund"),
        (LinkFinding.KNOWN, "https://www.gofundme.com/"),
        (LinkFinding.KNOWN, "https://paypal.me/example-ahmed"),
        (None, ""),
    ],
    ids=["lookalike", "unknown domain", "platform home page", "payment handle", "no link"],
)
async def test_3_only_a_campaign_page_on_a_known_platform_is_a_candidate(
    finding: LinkFinding | None, final_url: str
) -> None:
    assert candidate_of(await unmatched(finding=finding, final_url=final_url)) is None


async def test_3_an_appeal_with_only_a_bank_account_is_no_candidate() -> None:
    result = await unmatched("Send to sort code 12-34-56 account 12345678", finding=None)

    assert candidate_of(result) is None
