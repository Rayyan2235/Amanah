"""C3: does the appeal send money only where the matched fundraiser does? Planner A section 3.

One different payee beats any number of same ones, and an unreadable payee blocks MATCHED.
"""

import re
from collections.abc import Iterable

from app.checks.signals import CheckName, EvidenceValue, Outcome, Signal
from app.extract.normalize import NormalizedPayee, normalize_payee
from app.extract.schema import Extracted, Payee, PayeeKind
from app.registry.models import RegistryEntry

MAX_DISPLAY = 80

_BANK_PREFIXES = ("iban", "ukacct", "bank")
# A long number that starts with + is a phone, which the appeal already showed the donor.
_LONG_NUMBER = re.compile(r"(?<![+\d])(?<!\d[ -])\d(?:[ -]?\d){11,}")


def check_payee(extracted: Extracted, entry: RegistryEntry | None) -> Signal:
    if entry is None:
        return _no_input(
            None, "There is no matched fundraiser to compare the payment details with.", "no_entry"
        )
    appeal = [(payee, normalize_payee(payee.raw, payee.kind)) for payee in extracted.payees]
    appeal = [(payee, norm) for payee, norm in appeal if norm.note != "not_a_payee"]
    if not appeal:
        return _no_input(entry.id, "The appeal shows no payment details.", "no_payee")

    readable = [(payee, norm) for payee, norm in appeal if norm.comparable]
    unreadable = [norm for _, norm in appeal if not norm.comparable]
    entry_norms = [norm for norm in map(normalize_payee, entry.payees) if norm.comparable]
    entry_keys = {norm.key for norm in entry_norms}
    different = [(payee, norm) for payee, norm in readable if norm.key not in entry_keys]
    display = _shorten(_display(*different[0])) if different else None
    evidence: dict[str, EvidenceValue] = {
        "appeal_keys": _join(_shown_key(norm, payee.kind) for payee, norm in readable),
        "entry_keys": _join(sorted(_shown_key(norm) for norm in entry_norms)),
        "different_keys": _join(_shown_key(norm, payee.kind) for payee, norm in different),
        "uncomparable_count": len(unreadable),
        "uncomparable_notes": _join(norm.note or "" for norm in unreadable),
        "no_input_reason": None,
        "appeal_payee_display": display,
    }

    if different:
        reason = f"The appeal sends money to {display}, which is not one of the verified"
        reason += " fundraiser's payment details."
        return _signal(entry.id, Outcome.NOT_MATCHED, reason, evidence)
    if not readable:
        reason = "The payment details could not be read in full, so they were not compared."
        return _signal(
            entry.id, Outcome.NO_INPUT, reason, evidence | {"no_input_reason": "unreadable"}
        )
    if not unreadable:
        reason = "The payment details are the same as the verified fundraiser's."
        return _signal(entry.id, Outcome.MATCHED, reason, evidence)
    reason = "Some payment details match, but others could not be read in full."
    return _signal(entry.id, Outcome.NO_INPUT, reason, evidence | {"no_input_reason": "partial"})


def _is_bank(norm: NormalizedPayee, hint: PayeeKind | None = None) -> bool:
    return PayeeKind.BANK_ACCOUNT in (norm.kind, hint) or norm.key.split(":")[0] in _BANK_PREFIXES


def _last_four(value: str) -> str:
    return re.sub(r"\D", "", value)[-4:]


def _mask(text: str) -> str:
    return _LONG_NUMBER.sub(lambda match: f"...{_last_four(match.group())}", text)


def _shown_key(norm: NormalizedPayee, hint: PayeeKind | None = None) -> str:
    """A key safe to log: no full account or card number (E44)."""
    prefix, _, value = norm.key.partition(":")
    if _is_bank(norm, hint):
        return f"{prefix}:...{_last_four(value)}"
    return _mask(norm.key) if prefix == "other" else norm.key


def _display(payee: Payee, norm: NormalizedPayee) -> str:
    """The payee as a donor should see it, with no full account or card number (E44).

    Only an "other" payee can be a card: wallets, handles and links keep their own form.
    """
    prefix, _, value = norm.key.partition(":")
    if _is_bank(norm, payee.kind):
        return f"a bank account ending {_last_four(value)}"
    if prefix == "other":
        card = _LONG_NUMBER.search(payee.raw)
        return f"a card or account number ending {_last_four(card.group())}" if card else payee.raw
    if prefix == "crypto":
        return f"{value[:6]}...{value[-4:]}"
    if prefix == "cashapp":
        return f"${value}"
    if prefix == "venmo":
        return f"@{value} on Venmo"
    if prefix == "paypal":
        return f"paypal.me/{value}"
    if norm.kind is PayeeKind.CAMPAIGN_URL or prefix in ("url", "paypal-button", "paypal-pool"):
        return _readable_url(payee.raw)
    return payee.raw


def _shorten(text: str) -> str:
    """A long link would push the WhatsApp reply past Twilio's 1,600 characters, so no reply
    would arrive at all. The start of the address is what a donor compares."""
    return text if len(text) <= MAX_DISPLAY else text[: MAX_DISPLAY - 3] + "..."


def _readable_url(raw: str) -> str:
    without_scheme = re.sub(r"^https?://(www\.)?", "", raw, flags=re.IGNORECASE)
    return re.split(r"[?#]", without_scheme, maxsplit=1)[0].rstrip("/")


def _no_input(entry_id: str | None, reason: str, why: str) -> Signal:
    return _signal(entry_id, Outcome.NO_INPUT, reason, {"no_input_reason": why})


def _signal(
    entry_id: str | None, outcome: Outcome, reason: str, evidence: dict[str, EvidenceValue]
) -> Signal:
    return Signal(
        check=CheckName.PAYEE, outcome=outcome, reason=reason, entry_id=entry_id, evidence=evidence
    )


def _join(values: Iterable[str]) -> str:
    return ", ".join(dict.fromkeys(value for value in values if value))
