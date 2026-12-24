"""Every user facing string. Planner B plan section 1.8, word for word."""

from datetime import date
from enum import StrEnum

from pydantic import BaseModel, ConfigDict

from app.checks.signals import CheckName
from app.registry.models import RegistryEntry
from app.verdict.codes import VerdictCode
from app.verdict.rules import Decision, MatchSource, Reason, ReasonKey


class GiveKind(StrEnum):
    ORIGINAL_PAGE = "original_page"
    CHARITY_SITE = "charity_site"
    CAUSE_CAMPAIGN = "cause_campaign"
    GENERAL_CAMPAIGN = "general_campaign"


class Wording(BaseModel):
    model_config = ConfigDict(frozen=True)

    code: VerdictCode
    label: str
    headline: str
    reasons: tuple[str, ...]
    tips_heading: str | None
    tips: tuple[str, ...]
    give_label: str
    give_subline: str
    footer: str


MONTHS = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)

LABELS = {
    VerdictCode.COPY_DIFFERENT_PAYEE: "Different payment details",
    VerdictCode.VERIFIED_MATCH: "Matches a verified fundraiser",
    VerdictCode.VERIFIED_MATCH_GIVE_VIA_ORIGINAL: "Matches a verified fundraiser",
    VerdictCode.REGISTERED_CHARITY: "Registered charity",
    VerdictCode.NO_MATCH: "No match found",
}

SUBJECTS = {
    MatchSource.PHOTO: "These photos match",
    MatchSource.STORY: "This story matches",
    MatchSource.LINK: "This appeal links to",
}
COPY_PAYEE_HEADLINE = (
    "{subject} a verified fundraiser, but the payment details are different."
    " Give through the original instead."
)
COPY_LINK_HEADLINE = (
    "{subject} a verified fundraiser, but a link in this appeal goes to a different website."
    " Give through the original instead."
)
HEADLINES = {
    VerdictCode.VERIFIED_MATCH: "This matches {name}. {verified_by}",
    VerdictCode.VERIFIED_MATCH_GIVE_VIA_ORIGINAL: (
        "This matches {name}. {verified_by} Give through its official page."
    ),
    VerdictCode.REGISTERED_CHARITY: "{charity} is a registered charity.",
    VerdictCode.NO_MATCH: (
        "We could not verify this appeal. That does not mean anything is wrong with it."
    ),
}

REASON_TEXT = {
    ReasonKey.PHOTO_MATCH: "The photo matches {name} ({pct}% similar). {verified_by}",
    ReasonKey.PHOTO_MATCH_NO_SCORE: "The photo matches {name}. {verified_by}",
    ReasonKey.STORY_MATCH: "{pct}% of the story matches {name}. {verified_by}",
    ReasonKey.STORY_MATCH_NO_SCORE: "The story matches {name}. {verified_by}",
    ReasonKey.LINK_OWN_PAGE: "The link goes to the fundraiser's own page on {entry_domain}.",
    ReasonKey.PAYEE_SAME: "The payment details are the same as on the fundraiser's own page.",
    ReasonKey.PAYEE_DIFFERENT: (
        "This appeal asks for money to go to {appeal_payee_display}."
        " That is not listed on the fundraiser's own page."
    ),
    ReasonKey.PAYEE_DIFFERENT_PLAIN: (
        "The payment details in this appeal are not the ones on the fundraiser's own page."
    ),
    ReasonKey.NO_PAYEE: "We found no payment details in this message.",
    ReasonKey.LOOKALIKE: (
        "The link {worst_domain} looks like {lookalike_of} but is a different website."
    ),
    ReasonKey.LOOKALIKE_PLAIN: (
        "A link in this appeal looks like a known website but is a different one."
    ),
    ReasonKey.PAGE_MISSING: "The link {worst_domain} did not open a page when we checked.",
    ReasonKey.PAGE_MISSING_PLAIN: "The link in this appeal did not open a page when we checked.",
    ReasonKey.LINK_UNCHECKED: "We could not check where the link {worst_domain} goes.",
    ReasonKey.LINK_UNCHECKED_PLAIN: "We could not check where the link in this appeal goes.",
    ReasonKey.CHARITY_REGISTERED: "{charity} is on the {register}, number {number}.",
    ReasonKey.CHARITY_REGISTERED_NO_NUMBER: "{charity} is on the {register}.",
    ReasonKey.CHARITY_SITE: "The link goes to {website}, the website the register lists for it.",
    ReasonKey.CHARITY_SITE_DIFFERENT: (
        "{charity} is on the {register}, but the payment details here are not on the website"
        " the register lists for it."
    ),
    ReasonKey.CHARITY_NOT_FOUND: (
        "We could not find charity number {number} on the charity registers we check."
    ),
    ReasonKey.NOT_FINISHED: "We could not finish the {check_words}.",
    ReasonKey.LOOKS_LIKE_ENTRY: (
        "It looks like {name}, a fundraiser on our verified list, but not every check finished,"
        " so we cannot call it verified."
    ),
    ReasonKey.IMAGE_TEXT_UNREAD: (
        "We could not read the text in the screenshot, so we could not check the payment details."
    ),
    ReasonKey.PAYEE_UNREADABLE: (
        "We could not read all the payment details, so we could not compare them."
    ),
    ReasonKey.TWO_ENTRIES: (
        "Parts of this appeal match two different verified fundraisers,"
        " so we cannot tell which one it is."
    ),
    ReasonKey.NOTHING_ON_LIST: "It does not match any fundraiser on our verified list yet.",
    ReasonKey.NOTHING_TO_CHECK: (
        "We could not find a photo, story, link or payment details to check."
    ),
}

CHECK_WORDS = {
    CheckName.IMAGE: "photo check",
    CheckName.STORY: "story check",
    CheckName.PAYEE: "payment check",
    CheckName.LINK: "link check",
    CheckName.CHARITY: "charity register check",
}

TIPS_HEADING = "Before you give:"
TIPS = (
    "Ask the person who shared it how they know the family or group.",
    "Look for the same appeal on a platform such as LaunchGood, and give there if you find it.",
    "Not sure? Use the give safely link in this result.",
)

GIVE_THROUGH_ORIGINAL = "Give through the original"
# The caller joins "{give}", the general give link, since templates may not import the give layer.
_GIVE_SAFELY = "\n\nGive safely: {give}"
WHATSAPP_REPLIES = {
    "checking": "Checking this appeal now. Your answer follows in a few seconds.",
    "welcome": (
        "Forward a donation appeal here, or send a screenshot of one. We compare it with real "
        "fundraisers and show you a safe place to give."
    ),
    "empty": "Send a message, a link or a screenshot to check.",
    "too_many": "Add up to 3 screenshots at a time.",
    "wrong_type": "We can read JPG, PNG or WebP screenshots.",
    "unreadable": (
        "We could not open that screenshot. Please send it again, or paste the appeal as text."
        + _GIVE_SAFELY
    ),
    "timeout": (
        "We could not finish checking this in time. Please send it again in a minute."
        + _GIVE_SAFELY
    ),
    "failure": "Something went wrong while checking this. Please send it again." + _GIVE_SAFELY,
    "off": "WhatsApp checking is not switched on yet.",
    "rate_limited": "Too many checks from this number in a minute. Please try again shortly.",
}
GIVE_LABELS = {
    GiveKind.ORIGINAL_PAGE: "Give on the official page",
    GiveKind.CHARITY_SITE: "Give on the charity's website",
    GiveKind.CAUSE_CAMPAIGN: "Give to a reviewed campaign",
    GiveKind.GENERAL_CAMPAIGN: "Give to a reviewed campaign",
}
CAUSE_SUBLINE = "{campaign} on LaunchGood"
GENERAL_SUBLINE = "A list of campaigns LaunchGood has reviewed"

ABOUT = (
    "Amanah compares appeals with a list of fundraisers, each screened or listed by its platform"
    " or tied to a registered charity."
)
CHECKED_FOOTER = "Checked by Amanah on {date}. " + ABOUT + " It does not check families itself."
NOT_VERIFIED_FOOTER = "Not verified by Amanah on {date}. " + ABOUT + " It does not judge people."


def format_date(day: date) -> str:
    return f"{day.day} {MONTHS[day.month - 1]} {day.year}"


def render(
    decision: Decision,
    *,
    entry: RegistryEntry | None,
    give_kind: GiveKind,
    give_detail: str,
    checked_on: date,
) -> Wording:
    """Raises ValueError when a template needs the entry and there is none."""
    fields = _entry_fields(entry)
    reasons = tuple(_fill(REASON_TEXT[r.key], fields | _reason_params(r)) for r in decision.reasons)
    no_match = decision.code is VerdictCode.NO_MATCH
    return Wording(
        code=decision.code,
        label=LABELS[decision.code],
        headline=_headline(decision, fields),
        reasons=reasons,
        tips_heading=TIPS_HEADING if no_match else None,
        tips=TIPS if no_match else (),
        give_label=_give_label(decision.code, give_kind),
        give_subline=_give_subline(give_kind, give_detail),
        footer=(NOT_VERIFIED_FOOTER if no_match else CHECKED_FOOTER).format(
            date=format_date(checked_on)
        ),
    )


def to_whatsapp_text(wording: Wording, give_url: str) -> str:
    blocks = [
        f"*{wording.label}*\n{wording.headline}",
        "\n".join(f"- {reason}" for reason in wording.reasons),
    ]
    if wording.tips_heading:
        blocks.append("\n".join([wording.tips_heading, *(f"- {tip}" for tip in wording.tips)]))
    blocks += [f"{wording.give_label}: {give_url}", wording.footer]
    return "\n\n".join(blocks)


def _entry_fields(entry: RegistryEntry | None) -> dict[str, str]:
    if entry is None:
        return {}
    host = (entry.official_url.host or "").removeprefix("www.")
    return {"name": entry.name, "verified_by": entry.verified_by, "entry_domain": host}


def _reason_params(reason: Reason) -> dict[str, str]:
    check = reason.params.get("check")
    if check is None:
        return reason.params
    return reason.params | {"check_words": CHECK_WORDS[CheckName(check)]}


def _headline(decision: Decision, fields: dict[str, str]) -> str:
    if decision.code is not VerdictCode.COPY_DIFFERENT_PAYEE:
        params = fields | {k: v for r in decision.reasons for k, v in r.params.items()}
        return _fill(HEADLINES[decision.code], params)
    if decision.source is None:
        raise ValueError("a copy result needs a match source")
    payee_keys = {ReasonKey.PAYEE_DIFFERENT, ReasonKey.PAYEE_DIFFERENT_PLAIN}
    payee = any(r.key in payee_keys for r in decision.reasons)
    template = COPY_PAYEE_HEADLINE if payee else COPY_LINK_HEADLINE
    return template.format(subject=SUBJECTS[decision.source])


def _give_label(code: VerdictCode, kind: GiveKind) -> str:
    if kind is GiveKind.ORIGINAL_PAGE and code is VerdictCode.COPY_DIFFERENT_PAYEE:
        return GIVE_THROUGH_ORIGINAL
    return GIVE_LABELS[kind]


def _give_subline(kind: GiveKind, detail: str) -> str:
    if kind is GiveKind.CAUSE_CAMPAIGN:
        return CAUSE_SUBLINE.format(campaign=detail)
    if kind is GiveKind.GENERAL_CAMPAIGN:
        return GENERAL_SUBLINE
    return detail


def _fill(template: str, params: dict[str, str]) -> str:
    try:
        return template.format_map(params)
    except KeyError as missing:
        raise ValueError(f"the wording needs {missing.args[0]}") from missing
