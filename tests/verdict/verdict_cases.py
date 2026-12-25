"""Made up signals and entries from planner B's rule table (plan section 1.10)."""

from datetime import date

from app.checks.signals import CheckName, EvidenceValue, LinkFinding, Outcome, Signal
from app.registry.models import RegistryEntry
from app.verdict import GiveKind, GiveTarget, Wording, decide, render

IM, ST, PA, LI, CH = (
    CheckName.IMAGE,
    CheckName.STORY,
    CheckName.PAYEE,
    CheckName.LINK,
    CheckName.CHARITY,
)
M, NM, NI, TO = Outcome.MATCHED, Outcome.NOT_MATCHED, Outcome.NO_INPUT, Outcome.TIMED_OUT

VERIFIED_BY = "It is a LaunchGood campaign that LaunchGood screens before it goes live."
CHECKED_ON = date(2026, 12, 10)


def entry(entry_id: str, name: str, slug: str) -> RegistryEntry:
    url = f"https://www.launchgood.com/campaign/{slug}"
    return RegistryEntry.model_validate(
        {
            "id": entry_id,
            "name": name,
            "cause": "medical",
            "story_text": "A made up story for tests.",
            "official_url": url,
            "payees": (url,),
            "verified_by": VERIFIED_BY,
            "verified_source_url": url,
        }
    )


E1 = entry("e1", "Example surgery fund", "example_surgery_fund")
E2 = entry("e2", "Example clean water fund", "example_clean_water_fund")
ENTRIES = {"e1": E1, "e2": E2}


def sig(
    check: CheckName,
    outcome: Outcome,
    entry_id: str | None = None,
    score: float | None = None,
    *,
    evidence: dict[str, EvidenceValue] | None = None,
    **more: EvidenceValue,
) -> Signal:
    return Signal(
        check=check,
        outcome=outcome,
        reason="test",
        entry_id=entry_id,
        score=score,
        evidence=(evidence or {}) | more,
    )


def signals(*given: Signal) -> list[Signal]:
    """All five checks: the ones given, the rest NO_INPUT."""
    named = {s.check for s in given}
    return [*given, *(sig(check, NI) for check in CheckName if check not in named)]


CHARITY_FOUND: dict[str, EvidenceValue] = {
    "charity_name": "Example Relief Trust",
    "register_name": "Charity Commission register for England and Wales",
    "number": "1234567",
    "website": "examplerelief.example",
    "registered": True,
}
UNKNOWN = LinkFinding.UNKNOWN_DOMAIN
COPIER = "paypal.me/example-copier-1"

CASES: dict[int, list[Signal]] = {
    1: signals(
        sig(IM, M, "e1", 0.95),
        sig(ST, NM),
        sig(PA, NM, "e1", appeal_payee_display=COPIER),
        sig(LI, NM),
    ),
    2: signals(sig(IM, NM, "e1"), sig(ST, M, "e1", 0.91), sig(PA, NM, "e1")),
    3: signals(sig(IM, NM, "e1", phash_strength="weak"), sig(ST, NM), sig(LI, NM, finding=UNKNOWN)),
    4: signals(sig(IM, NM, "e1"), sig(ST, M, "e2", 0.90), sig(PA, M, "e2"), sig(LI, NM)),
    5: signals(sig(IM, M, "e1", 0.97), sig(ST, M, "e1", 0.88), sig(PA, M, "e1"), sig(LI, NM)),
    6: signals(sig(LI, M, "e1", finding=LinkFinding.ENTRY_PAGE), sig(ST, NM)),
    7: signals(sig(IM, M, "e1", 0.95)),
    8: signals(sig(IM, M, "e1", 0.95), sig(PA, M, "e1"), sig(LI, TO, error="timeout")),
    9: signals(sig(IM, TO), sig(ST, M, "e1", 0.92), sig(PA, M, "e1"), sig(LI, NM)),
    10: signals(sig(IM, M, "e1", 0.95), sig(PA, TO)),
    11: signals(sig(IM, M, "e1", 0.95), sig(PA, NM, "e1"), sig(LI, TO)),
    12: [sig(IM, M, "e1", 0.95), sig(PA, M, "e1"), sig(ST, NM), sig(CH, NI)],
    13: signals(sig(CH, M, evidence=CHARITY_FOUND), sig(LI, NM, finding=UNKNOWN), sig(ST, NM)),
    14: signals(sig(CH, M, evidence=CHARITY_FOUND), sig(LI, TO)),
    15: signals(sig(CH, M, evidence=CHARITY_FOUND), sig(LI, NM, finding=UNKNOWN), sig(IM, TO)),
    16: signals(
        sig(
            LI,
            NM,
            finding=LinkFinding.LOOKALIKE_DOMAIN,
            worst_domain="launchgood-help.example",
            lookalike_of="launchgood.com",
        ),
        sig(ST, NM),
    ),
    17: signals(
        sig(IM, M, "e1", 0.95), sig(PA, M, "e1"), sig(LI, NM, finding=LinkFinding.LOOKALIKE_DOMAIN)
    ),
    18: signals(sig(IM, M, "e1", 0.95), sig(ST, M, "e2", 0.93)),
    19: signals(),
    20: [sig(check, TO) for check in CheckName],
    22: signals(sig(IM, M, None, 0.95), sig(ST, NM)),
    23: signals(sig(LI, NM, finding=LinkFinding.SHORTENER, worst_domain="bit.ly"), sig(ST, NM)),
    24: signals(
        sig(CH, NM, evidence=CHARITY_FOUND | {"website": "examplerelief.example"}),
        sig(LI, NM, finding=UNKNOWN),
    ),
    # The real check sets no charity_name when the number is not on the register.
    25: signals(sig(CH, NM, number="7654321", registered=False), sig(ST, NM)),
    26: signals(sig(IM, M, "e1", 0.95), sig(PA, M, "e2")),
    27: signals(sig(IM, M, "e1", 0.95), sig(PA, TO, error="image_text_unread")),
    # A payee that could not be read (a short link, a cut off wallet) is not "no payee".
    28: signals(sig(IM, M, "e1", 0.95), sig(PA, NI, "e1", no_input_reason="unreadable")),
    29: signals(
        sig(IM, M, "e1", 0.95),
        sig(PA, NI, "e1", no_input_reason="partial"),
        sig(LI, M, "e1", finding=LinkFinding.ENTRY_PAGE),
    ),
}

CAMPAIGN = "Example winter appeal"
GIVE_KINDS = {
    GiveTarget.ORIGINAL_PAGE: (GiveKind.ORIGINAL_PAGE, "launchgood.com"),
    GiveTarget.CHARITY_SITE: (GiveKind.CHARITY_SITE, "examplerelief.example"),
    GiveTarget.CAUSE_CAMPAIGN: (GiveKind.CAUSE_CAMPAIGN, CAMPAIGN),
}


def render_case(case: int) -> Wording:
    decision = decide(CASES[case])
    give_kind, give_detail = GIVE_KINDS[decision.give_target]
    return render(
        decision,
        entry=ENTRIES.get(decision.entry_id or ""),
        give_kind=give_kind,
        give_detail=give_detail,
        checked_on=CHECKED_ON,
    )
