from collections.abc import Callable
from itertools import combinations

import pytest
from verdict_cases import CASES, IM, LI, NM, PA, ST, TO, M, sig, signals

from app.checks.signals import CheckName, LinkFinding, Signal
from app.verdict import Decision, GiveTarget, MatchSource, VerdictCode, decide, pick_entry

COPY = VerdictCode.COPY_DIFFERENT_PAYEE
VERIFIED = VerdictCode.VERIFIED_MATCH
VIA_ORIGINAL = VerdictCode.VERIFIED_MATCH_GIVE_VIA_ORIGINAL
CHARITY = VerdictCode.REGISTERED_CHARITY
NO_MATCH = VerdictCode.NO_MATCH
ORIGINAL = GiveTarget.ORIGINAL_PAGE
SITE = GiveTarget.CHARITY_SITE
CAUSE = GiveTarget.CAUSE_CAMPAIGN

EXPECTED: dict[int, tuple[VerdictCode, str | None, GiveTarget, list[str]]] = {
    1: (COPY, "e1", ORIGINAL, ["PHOTO_MATCH", "PAYEE_DIFFERENT"]),
    2: (COPY, "e1", ORIGINAL, ["STORY_MATCH", "PAYEE_DIFFERENT_PLAIN"]),
    3: (NO_MATCH, None, CAUSE, ["NOTHING_ON_LIST"]),
    4: (VERIFIED, "e2", ORIGINAL, ["STORY_MATCH", "PAYEE_SAME"]),
    5: (VERIFIED, "e1", ORIGINAL, ["PHOTO_MATCH", "PAYEE_SAME", "STORY_MATCH"]),
    6: (VERIFIED, "e1", ORIGINAL, ["LINK_OWN_PAGE"]),
    7: (VIA_ORIGINAL, "e1", ORIGINAL, ["PHOTO_MATCH", "NO_PAYEE"]),
    8: (NO_MATCH, "e1", ORIGINAL, ["LOOKS_LIKE_ENTRY", "NOT_FINISHED:link"]),
    9: (NO_MATCH, "e1", ORIGINAL, ["LOOKS_LIKE_ENTRY", "NOT_FINISHED:image_match"]),
    10: (NO_MATCH, "e1", ORIGINAL, ["LOOKS_LIKE_ENTRY", "NOT_FINISHED:payee"]),
    11: (COPY, "e1", ORIGINAL, ["PHOTO_MATCH", "PAYEE_DIFFERENT_PLAIN"]),
    12: (NO_MATCH, "e1", ORIGINAL, ["LOOKS_LIKE_ENTRY", "NOT_FINISHED:link"]),
    13: (CHARITY, None, SITE, ["CHARITY_REGISTERED", "CHARITY_SITE"]),
    14: (NO_MATCH, None, SITE, ["CHARITY_REGISTERED", "NOT_FINISHED:link"]),
    15: (NO_MATCH, None, SITE, ["CHARITY_REGISTERED", "NOT_FINISHED:image_match"]),
    16: (NO_MATCH, None, CAUSE, ["LOOKALIKE", "NOTHING_ON_LIST"]),
    17: (COPY, "e1", ORIGINAL, ["PHOTO_MATCH", "LOOKALIKE_PLAIN"]),
    18: (NO_MATCH, None, CAUSE, ["TWO_ENTRIES"]),
    19: (NO_MATCH, None, CAUSE, ["NOTHING_TO_CHECK"]),
    20: (NO_MATCH, None, CAUSE, ["NOT_FINISHED:image_match", "NOT_FINISHED:story_match"]),
    22: (NO_MATCH, None, CAUSE, ["NOTHING_ON_LIST"]),
    23: (NO_MATCH, None, CAUSE, ["LINK_UNCHECKED", "NOTHING_ON_LIST"]),
    24: (NO_MATCH, None, SITE, ["CHARITY_SITE_DIFFERENT"]),
    25: (NO_MATCH, None, CAUSE, ["CHARITY_NOT_FOUND", "NOTHING_ON_LIST"]),
    26: (NO_MATCH, "e1", ORIGINAL, ["LOOKS_LIKE_ENTRY", "NOT_FINISHED:payee"]),
    27: (NO_MATCH, "e1", ORIGINAL, ["LOOKS_LIKE_ENTRY", "IMAGE_TEXT_UNREAD"]),
    28: (NO_MATCH, "e1", ORIGINAL, ["LOOKS_LIKE_ENTRY", "PAYEE_UNREADABLE"]),
    29: (NO_MATCH, "e1", ORIGINAL, ["LOOKS_LIKE_ENTRY", "PAYEE_UNREADABLE"]),
}


def reason_keys(decision: Decision) -> list[str]:
    return [
        f"{r.key}:{r.params['check']}" if "check" in r.params else str(r.key)
        for r in decision.reasons
    ]


@pytest.mark.parametrize("case", sorted(EXPECTED))
def test_rule_table(case: int) -> None:
    code, entry_id, give_target, keys = EXPECTED[case]
    decision = decide(CASES[case])
    assert (decision.code, decision.entry_id, decision.give_target) == (code, entry_id, give_target)
    assert reason_keys(decision) == keys


def test_two_signals_for_one_check_raise() -> None:
    with pytest.raises(ValueError, match="image_match"):
        decide([*CASES[7], sig(IM, NM)])


def test_an_unknown_link_finding_raises() -> None:
    with pytest.raises(ValueError):
        decide(signals(sig(LI, NM, finding="looks_fine")))


def test_registered_charity_gives_its_website() -> None:
    assert decide(CASES[13]).charity_website == "examplerelief.example"


def test_weak_photo_on_another_entry_is_not_a_conflict() -> None:
    pick = pick_entry(CASES[4])
    assert (pick.entry_id, pick.source, pick.conflict) == ("e2", MatchSource.STORY, False)


def test_photo_outranks_story_and_link_on_the_same_entry() -> None:
    pick = pick_entry(signals(sig(LI, M, "e1"), sig(ST, M, "e1", 0.9), sig(IM, M, "e1", 0.9)))
    assert pick.source is MatchSource.PHOTO


SUBSETS = [set(c) for n in range(1, 6) for c in combinations(CheckName, n)]
Change = Callable[[list[Signal], set[CheckName]], list[Signal]]


def timed_out(base: list[Signal], checks: set[CheckName]) -> list[Signal]:
    return [sig(s.check, TO) if s.check in checks else s for s in base]


def removed(base: list[Signal], checks: set[CheckName]) -> list[Signal]:
    return [s for s in base if s.check not in checks]


@pytest.mark.parametrize("base", [5, 7, 13])
@pytest.mark.parametrize("checks", SUBSETS, ids=lambda c: "+".join(sorted(c)))
@pytest.mark.parametrize("change", [timed_out, removed], ids=["timed_out", "removed"])
def test_unfinished_checks_never_give_a_positive_result(
    base: int, checks: set[CheckName], change: Change
) -> None:
    assert decide(change(CASES[base], checks)).code is NO_MATCH


@pytest.mark.parametrize("checks", SUBSETS, ids=lambda c: "+".join(sorted(c)))
@pytest.mark.parametrize("change", [timed_out, removed], ids=["timed_out", "removed"])
def test_copy_stands_unless_its_own_proof_is_unfinished(
    checks: set[CheckName], change: Change
) -> None:
    expected = NO_MATCH if checks & {IM, PA} else COPY
    assert decide(change(CASES[1], checks)).code is expected


def test_every_subset_is_swept() -> None:
    assert len(SUBSETS) == 31


@pytest.mark.parametrize(
    ("finding", "named", "plain"),
    [
        (LinkFinding.PAGE_MISSING, "PAGE_MISSING", "PAGE_MISSING_PLAIN"),
        (LinkFinding.SHORTENER, "LINK_UNCHECKED", "LINK_UNCHECKED_PLAIN"),
    ],
)
def test_link_reasons_name_the_domain_only_when_the_check_gave_one(
    finding: LinkFinding, named: str, plain: str
) -> None:
    with_domain = decide(signals(sig(LI, NM, finding=finding, worst_domain="example.net")))
    without = decide(signals(sig(LI, NM, finding=finding)))
    assert (with_domain.reasons[0].key, with_domain.reasons[0].params) == (
        named,
        {"worst_domain": "example.net"},
    )
    assert (without.reasons[0].key, without.reasons[0].params) == (plain, {})
