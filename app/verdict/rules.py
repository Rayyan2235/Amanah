"""Signals in, decision out. Planner B plan section 1, with signal-meanings-settled.md.

Fail closed: a positive result needs every check finished; a copy needs only its own proof.
"""

from collections.abc import Callable, Sequence
from enum import StrEnum

from pydantic import BaseModel, ConfigDict

from app.checks.signals import CheckName, EvidenceValue, LinkFinding, Outcome, Signal
from app.verdict.codes import VerdictCode


class MatchSource(StrEnum):
    PHOTO = "photo"
    STORY = "story"
    LINK = "link"


class GiveTarget(StrEnum):
    ORIGINAL_PAGE = "original_page"
    CHARITY_SITE = "charity_site"
    CAUSE_CAMPAIGN = "cause_campaign"


class ReasonKey(StrEnum):
    PHOTO_MATCH = "PHOTO_MATCH"
    PHOTO_MATCH_NO_SCORE = "PHOTO_MATCH_NO_SCORE"
    STORY_MATCH = "STORY_MATCH"
    STORY_MATCH_NO_SCORE = "STORY_MATCH_NO_SCORE"
    LINK_OWN_PAGE = "LINK_OWN_PAGE"
    PAYEE_SAME = "PAYEE_SAME"
    PAYEE_DIFFERENT = "PAYEE_DIFFERENT"
    PAYEE_DIFFERENT_PLAIN = "PAYEE_DIFFERENT_PLAIN"
    NO_PAYEE = "NO_PAYEE"
    LOOKALIKE = "LOOKALIKE"
    LOOKALIKE_PLAIN = "LOOKALIKE_PLAIN"
    PAGE_MISSING = "PAGE_MISSING"
    PAGE_MISSING_PLAIN = "PAGE_MISSING_PLAIN"
    LINK_UNCHECKED = "LINK_UNCHECKED"
    LINK_UNCHECKED_PLAIN = "LINK_UNCHECKED_PLAIN"
    CHARITY_REGISTERED = "CHARITY_REGISTERED"
    CHARITY_REGISTERED_NO_NUMBER = "CHARITY_REGISTERED_NO_NUMBER"
    CHARITY_SITE = "CHARITY_SITE"
    CHARITY_SITE_DIFFERENT = "CHARITY_SITE_DIFFERENT"
    CHARITY_NOT_FOUND = "CHARITY_NOT_FOUND"
    NOT_FINISHED = "NOT_FINISHED"
    LOOKS_LIKE_ENTRY = "LOOKS_LIKE_ENTRY"
    IMAGE_TEXT_UNREAD = "IMAGE_TEXT_UNREAD"
    PAYEE_UNREADABLE = "PAYEE_UNREADABLE"
    TWO_ENTRIES = "TWO_ENTRIES"
    NOTHING_ON_LIST = "NOTHING_ON_LIST"
    NOTHING_TO_CHECK = "NOTHING_TO_CHECK"


class Reason(BaseModel):
    model_config = ConfigDict(frozen=True)

    key: ReasonKey
    params: dict[str, str] = {}


class EntryPick(BaseModel):
    model_config = ConfigDict(frozen=True)

    entry_id: str | None
    source: MatchSource | None
    conflict: bool


class Decision(BaseModel):
    model_config = ConfigDict(frozen=True)

    code: VerdictCode
    entry_id: str | None
    source: MatchSource | None
    reasons: tuple[Reason, ...]
    give_target: GiveTarget
    charity_website: str | None


class _Payee(StrEnum):
    SAME = "same"
    DIFFERENT = "different"
    NONE = "none"
    UNKNOWN = "unknown"


_SOURCE_CHECKS = {
    MatchSource.PHOTO: CheckName.IMAGE,
    MatchSource.STORY: CheckName.STORY,
    MatchSource.LINK: CheckName.LINK,
}
_LINK_NOT_OK = {
    LinkFinding.LOOKALIKE_DOMAIN,
    LinkFinding.BAD_SCHEME,
    LinkFinding.BLOCKED_ADDRESS,
    LinkFinding.PAGE_MISSING,
    LinkFinding.SHORTENER,
}
_PAYEE_UNREAD = ("unreadable", "partial")
_LINK_UNCHECKED = {LinkFinding.SHORTENER, LinkFinding.BAD_SCHEME, LinkFinding.BLOCKED_ADDRESS}
_POSITIVE_CAP = 3
_NO_MATCH_CAP = 2


def pick_entry(signals: Sequence[Signal]) -> EntryPick:
    """Which registry entry the appeal is about. Different entries are a conflict."""
    by_check = _index(signals)
    candidates = [
        (signal.entry_id, source)
        for source, check in _SOURCE_CHECKS.items()
        if (signal := by_check.get(check)) is not None
        and signal.outcome is Outcome.MATCHED
        and signal.entry_id is not None
    ]
    ids = {entry_id for entry_id, _ in candidates}
    if not ids:
        return EntryPick(entry_id=None, source=None, conflict=False)
    if len(ids) > 1:
        return EntryPick(entry_id=None, source=None, conflict=True)
    entry_id, source = candidates[0]
    return EntryPick(entry_id=entry_id, source=source, conflict=False)


def decide(signals: Sequence[Signal]) -> Decision:
    return _Facts(signals).decide()


class _Facts:
    def __init__(self, signals: Sequence[Signal]) -> None:
        self.by_check = _index(signals)
        self.incomplete = [check for check in CheckName if not self.finished(check)]
        self.pick = pick_entry(signals)
        self.entry_id = self.pick.entry_id
        link = self.by_check.get(CheckName.LINK)
        self.finding = _finding(link) if link and link.outcome is not Outcome.TIMED_OUT else None
        self.link_ok = self.finished(CheckName.LINK) and self.finding not in _LINK_NOT_OK
        self.lookalike = self.finding is LinkFinding.LOOKALIKE_DOMAIN
        self.own_page = self.matched(CheckName.LINK, self.entry_id)
        self.payee = self._payee_state()
        charity = self.by_check.get(CheckName.CHARITY)
        self.charity = charity.evidence if charity else {}
        self.charity_outcome = charity.outcome if charity else None
        self.registered = self.charity_outcome is Outcome.MATCHED or (
            self.charity_outcome is Outcome.NOT_MATCHED and self.charity.get("registered") is True
        )
        website = _text(self.charity, "website")
        self.charity_website = website if self.registered else None

    def finished(self, check: CheckName) -> bool:
        signal = self.by_check.get(check)
        return signal is not None and signal.outcome is not Outcome.TIMED_OUT

    def matched(self, check: CheckName, entry_id: str | None) -> bool:
        signal = self.by_check.get(check)
        return (
            entry_id is not None
            and signal is not None
            and signal.outcome is Outcome.MATCHED
            and signal.entry_id == entry_id
        )

    def _payee_state(self) -> _Payee:
        signal = self.by_check.get(CheckName.PAYEE)
        if signal is None:
            return _Payee.UNKNOWN
        if signal.outcome is Outcome.NO_INPUT:
            # Payment details that could not be read in full were never compared, so they
            # cannot count as "no payment details" (a short link or a cut off wallet).
            if signal.evidence.get("no_input_reason") in _PAYEE_UNREAD:
                return _Payee.UNKNOWN
            return _Payee.NONE
        if signal.entry_id is None or signal.entry_id != self.entry_id:
            return _Payee.UNKNOWN
        if signal.outcome is Outcome.MATCHED:
            return _Payee.SAME
        if signal.outcome is Outcome.NOT_MATCHED:
            return _Payee.DIFFERENT
        return _Payee.UNKNOWN

    def decide(self) -> Decision:
        has_entry = self.entry_id is not None
        unsure = bool(self.incomplete) or self.payee is _Payee.UNKNOWN
        rules: list[tuple[bool, VerdictCode, Callable[[], list[Reason]]]] = [
            (self.pick.conflict, VerdictCode.NO_MATCH, self.no_match_reasons),
            (
                has_entry and (self.payee is _Payee.DIFFERENT or self.lookalike),
                VerdictCode.COPY_DIFFERENT_PAYEE,
                self.copy_reasons,
            ),
            (has_entry and unsure, VerdictCode.NO_MATCH, self.unfinished_reasons),
            (
                has_entry and (self.payee is _Payee.SAME or self.own_page),
                VerdictCode.VERIFIED_MATCH,
                self.verified_reasons,
            ),
            (
                has_entry and self.payee is _Payee.NONE,
                VerdictCode.VERIFIED_MATCH_GIVE_VIA_ORIGINAL,
                self.via_original_reasons,
            ),
            (
                not has_entry
                and self.charity_outcome is Outcome.MATCHED
                and not self.incomplete
                and self.link_ok,
                VerdictCode.REGISTERED_CHARITY,
                self.charity_reasons,
            ),
        ]
        code, reasons = next(
            ((code, build) for fires, code, build in rules if fires),
            (VerdictCode.NO_MATCH, self.no_match_reasons),
        )
        cap = _NO_MATCH_CAP if code is VerdictCode.NO_MATCH else _POSITIVE_CAP
        return Decision(
            code=code,
            entry_id=self.entry_id,
            source=self.pick.source,
            reasons=tuple(_unique(reasons()))[:cap],
            give_target=self.give_target(code),
            charity_website=self.charity_website,
        )

    def give_target(self, code: VerdictCode) -> GiveTarget:
        if self.entry_id is not None:
            return GiveTarget.ORIGINAL_PAGE
        if code is VerdictCode.REGISTERED_CHARITY or self.charity_website:
            return GiveTarget.CHARITY_SITE
        return GiveTarget.CAUSE_CAMPAIGN

    def match_reason(self, source: MatchSource | None) -> list[Reason]:
        if source is None:
            return []
        if source is MatchSource.LINK:
            return [Reason(key=ReasonKey.LINK_OWN_PAGE)]
        signal = self.by_check[_SOURCE_CHECKS[source]]
        photo = source is MatchSource.PHOTO
        if signal.score is None:
            key = ReasonKey.PHOTO_MATCH_NO_SCORE if photo else ReasonKey.STORY_MATCH_NO_SCORE
            return [Reason(key=key)]
        pct = str(min(100, max(0, round(signal.score * 100))))
        key = ReasonKey.PHOTO_MATCH if photo else ReasonKey.STORY_MATCH
        return [Reason(key=key, params={"pct": pct})]

    def second_match_reason(self) -> list[Reason]:
        others = [
            source
            for source, check in _SOURCE_CHECKS.items()
            if source is not self.pick.source and self.matched(check, self.entry_id)
        ]
        return self.match_reason(others[0]) if others else []

    def around_match(self, middle: Reason) -> list[Reason]:
        """The match reason first, then the given reason, then a second match if any."""
        return [*self.match_reason(self.pick.source), middle, *self.second_match_reason()]

    def copy_reasons(self) -> list[Reason]:
        if self.payee is _Payee.DIFFERENT:
            display = _text(self.by_check[CheckName.PAYEE].evidence, "appeal_payee_display")
            proof = (
                Reason(key=ReasonKey.PAYEE_DIFFERENT, params={"appeal_payee_display": display})
                if display
                else Reason(key=ReasonKey.PAYEE_DIFFERENT_PLAIN)
            )
        else:
            proof = self.lookalike_reason()
        return self.around_match(proof)

    def verified_reasons(self) -> list[Reason]:
        second = ReasonKey.PAYEE_SAME if self.payee is _Payee.SAME else ReasonKey.LINK_OWN_PAGE
        return self.around_match(Reason(key=second))

    def via_original_reasons(self) -> list[Reason]:
        return self.around_match(Reason(key=ReasonKey.NO_PAYEE))

    def charity_reasons(self) -> list[Reason]:
        website = _text(self.charity, "website")
        site = [Reason(key=ReasonKey.CHARITY_SITE, params={"website": website})] if website else []
        return [self.charity_registered_reason(), *site]

    def unfinished_reasons(self) -> list[Reason]:
        payee = self.by_check.get(CheckName.PAYEE)
        if (
            payee is not None
            and payee.outcome is Outcome.TIMED_OUT
            and payee.evidence.get("error") == "image_text_unread"
        ):
            second = Reason(key=ReasonKey.IMAGE_TEXT_UNREAD)
        elif payee is not None and payee.evidence.get("no_input_reason") in _PAYEE_UNREAD:
            second = Reason(key=ReasonKey.PAYEE_UNREADABLE)
        else:
            check = self.incomplete[0] if self.incomplete else CheckName.PAYEE
            second = _not_finished(check)
        return [Reason(key=ReasonKey.LOOKS_LIKE_ENTRY), second]

    def no_match_reasons(self) -> list[Reason]:
        reasons: list[Reason] = []
        if self.pick.conflict:
            reasons.append(Reason(key=ReasonKey.TWO_ENTRIES))
        if self.lookalike:
            reasons.append(self.lookalike_reason())
        if self.charity_outcome is Outcome.NOT_MATCHED and self.registered:
            reasons.append(
                Reason(key=ReasonKey.CHARITY_SITE_DIFFERENT, params=self.charity_params())
            )
        if self.charity_outcome is Outcome.MATCHED:
            reasons.append(self.charity_registered_reason())
        if self.charity_outcome is Outcome.NOT_MATCHED and not self.registered:
            reasons.append(Reason(key=ReasonKey.CHARITY_NOT_FOUND, params=self.charity_params()))
        if self.finding is LinkFinding.PAGE_MISSING:
            reasons.append(self.link_reason(ReasonKey.PAGE_MISSING, ReasonKey.PAGE_MISSING_PLAIN))
        if self.finding in _LINK_UNCHECKED:
            reasons.append(
                self.link_reason(ReasonKey.LINK_UNCHECKED, ReasonKey.LINK_UNCHECKED_PLAIN)
            )
        reasons.extend(_not_finished(check) for check in self.incomplete)
        if not self.pick.conflict and self.photo_or_story_read():
            reasons.append(Reason(key=ReasonKey.NOTHING_ON_LIST))
        return reasons or [Reason(key=ReasonKey.NOTHING_TO_CHECK)]

    def photo_or_story_read(self) -> bool:
        checks = (CheckName.IMAGE, CheckName.STORY)
        return all(self.finished(c) for c in checks) and any(
            self.by_check[c].outcome is not Outcome.NO_INPUT for c in checks
        )

    def lookalike_reason(self) -> Reason:
        link = self.by_check[CheckName.LINK].evidence
        worst, original = _text(link, "worst_domain"), _text(link, "lookalike_of")
        if worst and original:
            return Reason(
                key=ReasonKey.LOOKALIKE, params={"worst_domain": worst, "lookalike_of": original}
            )
        return Reason(key=ReasonKey.LOOKALIKE_PLAIN)

    def link_reason(self, named: ReasonKey, plain: ReasonKey) -> Reason:
        worst = _text(self.by_check[CheckName.LINK].evidence, "worst_domain")
        return Reason(key=named, params={"worst_domain": worst}) if worst else Reason(key=plain)

    def charity_params(self) -> dict[str, str]:
        fields = {"charity": "charity_name", "register": "register_name", "number": "number"}
        return {name: value for name, key in fields.items() if (value := _text(self.charity, key))}

    def charity_registered_reason(self) -> Reason:
        params = self.charity_params()
        if "number" in params:
            return Reason(key=ReasonKey.CHARITY_REGISTERED, params=params)
        return Reason(key=ReasonKey.CHARITY_REGISTERED_NO_NUMBER, params=params)


def _index(signals: Sequence[Signal]) -> dict[CheckName, Signal]:
    by_check: dict[CheckName, Signal] = {}
    for signal in signals:
        if signal.check in by_check:
            raise ValueError(f"two signals for the {signal.check} check")
        by_check[signal.check] = signal
    return by_check


def _finding(link: Signal) -> LinkFinding | None:
    raw = link.evidence.get("finding")
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise TypeError(f"the link finding must be a string, not {raw!r}")
    return LinkFinding(raw)


def _text(evidence: dict[str, EvidenceValue], key: str) -> str | None:
    value = evidence.get(key)
    if isinstance(value, bool) or value is None or value == "":
        return None
    return str(value)


def _not_finished(check: CheckName) -> Reason:
    return Reason(key=ReasonKey.NOT_FINISHED, params={"check": check.value})


def _unique(reasons: list[Reason]) -> list[Reason]:
    kept: list[Reason] = []
    for reason in reasons:
        if reason not in kept:
            kept.append(reason)
    return kept
