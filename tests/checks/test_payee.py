import pytest

from app.checks import payee
from app.checks.payee import check_payee
from app.checks.signals import CheckName, Outcome, Signal
from app.extract.regex import extract_regex
from app.extract.schema import Extracted, Payee, PayeeKind
from app.registry.models import RegistryEntry
from eval.cases import Bucket, EvalCase, load_cases, load_sample_registry

GOFUNDME = "gofundme.com/f/example-appeal-2"


def entry(*payees: str) -> RegistryEntry:
    url = "https://example.org/fundraisers/example-appeal"
    return RegistryEntry.model_validate(
        {
            "id": "e1",
            "name": "Example appeal",
            "cause": "medical",
            "story_text": "A made up story for tests.",
            "official_url": url,
            "payees": payees,
            "verified_by": "It is a made up entry for tests.",
            "verified_source_url": url,
        }
    )


def appeal(*payees: tuple[PayeeKind, str]) -> Extracted:
    return Extracted(text="", payees=tuple(Payee(kind=k, raw=r) for k, r in payees))


def check(appeal_payees: list[tuple[PayeeKind, str]], entry_payees: list[str]) -> Signal:
    return check_payee(appeal(*appeal_payees), entry(*entry_payees))


PP, CA, VE = PayeeKind.PAYPAL, PayeeKind.CASHAPP, PayeeKind.VENMO
CW, BA, CU = PayeeKind.CRYPTO_WALLET, PayeeKind.BANK_ACCOUNT, PayeeKind.CAMPAIGN_URL
ETH = "0xAbCdEf0123456789aBcDeF0123456789AbCdEf01"
BTC_LEGACY = "1ExampLeAddressDemoZZZZZZZZZZ"

CASES = {
    1: ([(PP, "paypal.me/Example-Appeal1/25USD")], ["paypal.me/example-appeal1"], Outcome.MATCHED),
    2: ([(PP, "paypal.me/example-appeal1-2")], ["paypal.me/example-appeal1"], Outcome.NOT_MATCHED),
    3: (
        [
            (
                CU,
                "https://www.gofundme.com/f/Example-Appeal-2?utm_source=whatsapp&attribution_id=sl:9",
            )
        ],
        [GOFUNDME],
        Outcome.MATCHED,
    ),
    4: ([(CU, GOFUNDME), (CA, "$ExampleCopier2")], [GOFUNDME], Outcome.NOT_MATCHED),
    5: ([(BA, "GB82 WEST 1234 5698 7654 32")], ["GB82WEST12345698765432"], Outcome.MATCHED),
    6: ([(CW, ETH)], [ETH.lower()], Outcome.MATCHED),
    7: ([(CW, BTC_LEGACY)], [BTC_LEGACY.lower()], Outcome.NOT_MATCHED),
    8: ([(CW, "0x12ab...9f3c")], [ETH], Outcome.NO_INPUT),
    9: ([(CU, "bit.ly/example1")], [GOFUNDME], Outcome.NO_INPUT),
    10: ([], [GOFUNDME], Outcome.NO_INPUT),
    12: ([(VE, "venmo.com/u/Example_Appeal1")], ["venmo:example-appeal1"], Outcome.NOT_MATCHED),
    13: (
        [(CU, "launchgood.com/v4/campaign/example_wells?src=wa")],
        ["https://www.launchgood.com/campaign/example_wells"],
        Outcome.MATCHED,
    ),
    14: ([(PayeeKind.OTHER, "cash.app/$ExampleHelp")], ["$examplehelp"], Outcome.MATCHED),
    15: ([(BA, "GB29 NWBK 6016 1331 9268 19")], [GOFUNDME], Outcome.NOT_MATCHED),
    16: (
        [(PP, "Example.Appeal1@Example.com")],
        ["paypal:example.appeal1@example.com"],
        Outcome.MATCHED,
    ),
    17: (
        [(PayeeKind.OTHER, "example.appeal1@example.com")],
        ["paypal:example.appeal1@example.com"],
        Outcome.NOT_MATCHED,
    ),
    18: ([(CU, "gofundme.com/en-gb/f/Example-Appeal-2")], [GOFUNDME], Outcome.MATCHED),
    19: ([(CU, "t.co/example123")], [GOFUNDME], Outcome.NO_INPUT),
}


@pytest.mark.parametrize("case", sorted(CASES))
def test_planner_a_cases(case: int) -> None:
    appeal_payees, entry_payees, outcome = CASES[case]
    signal = check(appeal_payees, entry_payees)
    assert signal.outcome is outcome
    assert signal.check is CheckName.PAYEE
    assert signal.entry_id == "e1"
    assert signal.score is None


def test_no_entry() -> None:
    signal = check_payee(appeal((PP, "paypal.me/example-appeal1")), None)
    assert (signal.outcome, signal.entry_id) == (Outcome.NO_INPUT, None)
    assert signal.evidence["no_input_reason"] == "no_entry"


@pytest.mark.parametrize(
    ("case", "reason"), [(8, "unreadable"), (9, "unreadable"), (10, "no_payee"), (19, "unreadable")]
)
def test_no_input_reasons(case: int, reason: str) -> None:
    appeal_payees, entry_payees, _ = CASES[case]
    assert check(appeal_payees, entry_payees).evidence["no_input_reason"] == reason


def test_shortener_note() -> None:
    evidence = check(*CASES[9][:2]).evidence
    assert (evidence["uncomparable_count"], evidence["uncomparable_notes"]) == (1, "shortener")


def test_match_with_an_unreadable_payee_is_partial() -> None:
    signal = check([(CU, GOFUNDME), (CW, "0x12ab...9f3c")], [GOFUNDME])
    assert signal.outcome is Outcome.NO_INPUT
    assert signal.evidence["no_input_reason"] == "partial"


def test_one_different_payee_beats_any_number_of_same() -> None:
    evidence = check(*CASES[4][:2]).evidence
    assert evidence["different_keys"] == "cashapp:examplecopier2"
    assert evidence["appeal_payee_display"] == "$examplecopier2"


def test_bank_account_is_masked_everywhere_a_donor_sees_it() -> None:
    signal = check(*CASES[15][:2])
    assert signal.evidence["appeal_payee_display"] == "a bank account ending 6819"
    assert "1331" not in signal.reason


@pytest.mark.parametrize(
    ("payee", "display"),
    [
        ((PP, "paypal.me/Example-Copier-1/25USD"), "paypal.me/example-copier-1"),
        ((VE, "@Example-Copier-5"), "@example-copier-5 on Venmo"),
        (
            (CU, "https://www.gofundme.com/f/Example-Copy?utm_source=wa"),
            "gofundme.com/f/Example-Copy",
        ),
        ((CW, ETH), "0xabcd...ef01"),
        ((BA, "20-00-00 Acc: 12345678"), "a bank account ending 5678"),
        ((PP, "Example.Copier@Example.com"), "Example.Copier@Example.com"),
        ((PayeeKind.OTHER, "0300-1234567"), "0300-1234567"),
    ],
)
def test_display(payee: tuple[PayeeKind, str], display: str) -> None:
    assert check([payee], [GOFUNDME]).evidence["appeal_payee_display"] == display


def test_a_long_payee_is_shortened_so_the_whatsapp_reply_fits() -> None:
    long_link = "https://www.gofundme.com/f/" + "example-copy-" * 100
    shown = check([(CU, long_link)], [GOFUNDME]).evidence["appeal_payee_display"]
    assert shown == "gofundme.com/f/" + ("example-copy-" * 100)[: payee.MAX_DISPLAY - 18] + "..."
    assert len(str(shown)) == payee.MAX_DISPLAY


def test_matched_has_no_display() -> None:
    assert check(*CASES[1][:2]).evidence["appeal_payee_display"] is None


def test_giving_label_link_is_compared_as_a_payee() -> None:
    extracted = extract_regex("Help the school.\nDonate here: https://example.net/pay/copy-seven")
    signal = check_payee(extracted, entry("https://example.org/fundraisers/example-appeal"))
    assert signal.outcome is Outcome.NOT_MATCHED


REGISTRY = {e.id: e for e in load_sample_registry()}
EVAL_CASES = [c for c in load_cases() if c.expected_entry_id and extract_regex(c.text).payees]


@pytest.mark.parametrize("case", EVAL_CASES, ids=lambda c: c.id)
def test_eval_copies_differ_and_real_appeals_match(case: EvalCase) -> None:
    signal = check_payee(extract_regex(case.text), REGISTRY[str(case.expected_entry_id)])
    copy = case.bucket in (Bucket.EXACT_COPY, Bucket.ALTERED_COPY)
    assert signal.outcome is (Outcome.NOT_MATCHED if copy else Outcome.MATCHED)


@pytest.mark.parametrize(
    "page",
    [
        "https://www.gofundme.com/c/safety/gofundme-giving-guarantee",
        "https://help.gofundme.com/hc/en-us",
    ],
)
def test_platform_page_beside_the_campaign_is_dropped(page: str) -> None:
    signal = check([(CU, "gofundme.com/f/example-appeal-2"), (CU, page)], [GOFUNDME])
    assert signal.outcome is Outcome.MATCHED
    assert signal.evidence["uncomparable_count"] == 0


def test_only_platform_pages_means_no_payee() -> None:
    signal = check([(CU, "https://help.gofundme.com/hc/en-us")], [GOFUNDME])
    assert (signal.outcome, signal.evidence["no_input_reason"]) == (Outcome.NO_INPUT, "no_payee")


def test_long_numbers_show_only_their_last_four_digits() -> None:
    signal = check(
        [(BA, "routing 021000021 account 123456789012"), (PayeeKind.OTHER, "4111 1111 1111 1111")],
        [GOFUNDME],
    )
    assert signal.outcome is Outcome.NOT_MATCHED
    shown = [signal.reason, *(str(signal.evidence[k]) for k in ("appeal_keys", "different_keys"))]
    shown.append(str(signal.evidence["appeal_payee_display"]))
    for text in shown:
        assert "123456789012" not in text
        assert "4111111111111111" not in text.replace(" ", "")
        assert "021000021" not in text
    assert "9012" in signal.reason
    assert "...9012" in str(signal.evidence["appeal_keys"])
    assert "...1111" in str(signal.evidence["appeal_keys"])


def test_iban_keys_are_masked_in_evidence() -> None:
    signal = check([(BA, "GB82 WEST 1234 5698 7654 32")], ["GB33BUKB20201555555555"])
    for key in ("appeal_keys", "different_keys", "entry_keys"):
        assert str(signal.evidence[key]).startswith("iban:..."), key


def test_a_card_number_reads_as_a_card_or_account_number() -> None:
    signal = check([(PayeeKind.OTHER, "4111 1111 1111 1111")], [GOFUNDME])
    assert signal.evidence["appeal_payee_display"] == "a card or account number ending 1111"
    assert "a card or account number ending 1111" in signal.reason


def test_a_long_phone_number_stays_as_written() -> None:
    signal = check([(PayeeKind.OTHER, "+44 7700 900 123")], [GOFUNDME])
    assert signal.evidence["appeal_payee_display"] == "+44 7700 900 123"
    assert signal.evidence["appeal_keys"] == "other:+447700900123"


def test_l28_bank_details_match_their_entry() -> None:
    appeal_payees = extract_regex("Sort code: 40-07-12\nA/C: 11597698").payees
    signal = check_payee(
        Extracted(text="", payees=appeal_payees), entry("sort code 40-07-12, account 11597698")
    )
    assert signal.outcome is Outcome.MATCHED


@pytest.mark.parametrize(
    ("payee", "display", "key"),
    [
        (
            (CW, "0x1234567890123456789012345678901234567890"),
            "0x1234...7890",
            "crypto:0x1234567890123456789012345678901234567890",
        ),
        (
            (CU, "https://www.gofundme.com/f/example-123456789012"),
            "gofundme.com/f/example-123456789012",
            "gofundme:example-123456789012",
        ),
        (
            (PP, "paypal.me/example123456789012"),
            "paypal.me/example123456789012",
            "paypal:example123456789012",
        ),
    ],
)
def test_only_other_payees_are_read_as_cards(
    payee: tuple[PayeeKind, str], display: str, key: str
) -> None:
    signal = check([payee], [GOFUNDME])
    assert (signal.evidence["appeal_payee_display"], signal.evidence["appeal_keys"]) == (
        display,
        key,
    )
