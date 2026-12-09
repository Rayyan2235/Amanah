import pytest

from app.extract.normalize import NormalizedPayee, normalize_payee
from app.extract.regex import extract_regex
from app.extract.schema import PayeeKind

ETH = "0xAbCdEf0123456789aBcDeF0123456789AbCdEf01"
BTC_LEGACY = "1ExampLeAddressDemoZZZZZZZZZZ"
BTC_BECH32 = "bc1qexamplexaddressxdemxqqqqqqqqqqqq"
TRON = "TExampLeTronAddressDemoZZZZZZZZZZZ"


def key(raw: str, hint: PayeeKind | None = None) -> str:
    return normalize_payee(raw, hint).key


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("paypal.me/Example-Ahmed", "paypal:example-ahmed"),
        ("https://www.paypal.me/example-ahmed/25USD", "paypal:example-ahmed"),
        ("PayPal.Me/Example-Ahmed?locale.x=en_US", "paypal:example-ahmed"),
        ("paypal.com/paypalme/Example-Ahmed", "paypal:example-ahmed"),
        ("paypal.com/donate/?hosted_button_id=EX12CD", "paypal-button:EX12CD"),
        ("paypal.com/pools/c/8xExample", "paypal-pool:8xExample"),
        ("$ExampleHelp", "cashapp:examplehelp"),
        ("cash.app/$ExampleHelp", "cashapp:examplehelp"),
        ("https://cash.app/$examplehelp/20", "cashapp:examplehelp"),
        ("Cash App: ExampleHelp", "cashapp:examplehelp"),
        ("venmo.com/Example-Ahmed", "venmo:example-ahmed"),
        ("venmo.com/u/Example-Ahmed", "venmo:example-ahmed"),
        ("account.venmo.com/u/Example-Ahmed", "venmo:example-ahmed"),
        ("Venmo: Example-Ahmed", "venmo:example-ahmed"),
        ("venmo:example-ahmed", "venmo:example-ahmed"),
        (BTC_BECH32.upper(), f"crypto:{BTC_BECH32}"),
        (f"bitcoin:{BTC_BECH32}?amount=0.01", f"crypto:{BTC_BECH32}"),
        (BTC_LEGACY, f"crypto:{BTC_LEGACY}"),
        (TRON, f"crypto:{TRON}"),
        (ETH, f"crypto:{ETH.lower()}"),
        ("GB82 WEST 1234 5698 7654 32", "iban:GB82WEST12345698765432"),
        ("gb82-west-1234-5698-7654-32", "iban:GB82WEST12345698765432"),
        ("20-00-00 12345678", "ukacct:200000-12345678"),
        ("Sort 200000 Acc 12345678", "ukacct:200000-12345678"),
        ("20-00-00 Acc: 12345678", "ukacct:200000-12345678"),
        (
            "https://www.gofundme.com/f/Example-Help-Ahmed?utm_source=whatsapp&attribution_id=sl:9",
            "gofundme:example-help-ahmed",
        ),
        ("m.launchgood.com/campaign/example_wells#updates", "launchgood:example_wells"),
        ("launchgood.com/v4/campaign/example_wells?src=wa", "launchgood:example_wells"),
        ("https://www.launchgood.com/campaign/example_wells/", "launchgood:example_wells"),
        ("chuffed.org/project/example-family", "chuffed:example-family"),
        ("justgiving.com/crowdfunding/example-help", "justgiving:example-help"),
        ("justgiving.com/page/example-help", "justgiving:example-help"),
        ("justgiving.com/fundraising/example-help", "justgiving:example-help"),
        (
            "https://Example-Charity.org/Donate/?utm_campaign=x&fbclid=1",
            "url:example-charity.org/Donate",
        ),
        ("https://example.org/give?fund=water&ref=wa", "url:example.org/give?fund=water"),
        ("Western Union to Example Name", "other:Western Union to Example Name"),
    ],
)
def test_keys(raw: str, expected: str) -> None:
    assert key(raw) == expected


def test_detected_kind_wins_over_the_hint() -> None:
    result = normalize_payee("cash.app/$ExampleHelp", PayeeKind.OTHER)
    assert result == NormalizedPayee(kind=PayeeKind.CASHAPP, key="cashapp:examplehelp")


def test_email_is_paypal_only_when_the_hint_says_so() -> None:
    assert key("Example.Ahmed+gaza@Example.com", PayeeKind.PAYPAL) == (
        "paypal-email:example.ahmed+gaza@example.com"
    )
    assert key("paypal:Example.Ahmed@Example.com") == "paypal-email:example.ahmed@example.com"
    assert key("Example.Ahmed@Example.com") == "other:example.ahmed@example.com"


def test_bare_at_handle_is_venmo_only_when_the_hint_says_so() -> None:
    assert key("@Example-Ahmed", PayeeKind.VENMO) == "venmo:example-ahmed"
    assert key("@Example-Ahmed") == "other:@Example-Ahmed"


def test_phone_for_a_mobile_wallet() -> None:
    assert key("0300-123 4567", PayeeKind.OTHER) == "other:03001234567"
    assert key("+44 7700 900123", PayeeKind.OTHER) == "other:+447700900123"


def test_account_number_without_bank_code() -> None:
    result = normalize_payee("0123 4567 8901", PayeeKind.BANK_ACCOUNT)
    assert result == NormalizedPayee(
        kind=PayeeKind.BANK_ACCOUNT, key="bank:012345678901", note="no_bank_code"
    )


def test_invalid_iban_keeps_its_key_with_a_note() -> None:
    result = normalize_payee("GB83 WEST 1234 5698 7654 32")
    assert result.key == "iban:GB83WEST12345698765432"
    assert result.comparable
    assert result.note == "iban_invalid"


def test_valid_iban_has_no_note() -> None:
    assert normalize_payee("PS71 PALS 0000 0000 0400 1234 5678 9").note is None


@pytest.mark.parametrize("raw", ["0x12ab...9f3c", "bc1q…x7k", "0x12AB..9F3C"])
def test_shortened_wallets_cannot_be_compared(raw: str) -> None:
    result = normalize_payee(raw)
    assert result.kind is PayeeKind.CRYPTO_WALLET
    assert not result.comparable
    assert result.note == "truncated"


@pytest.mark.parametrize("raw", ["bit.ly/example1", "gofund.me/example123", "tinyurl.com/ex"])
def test_shorteners_cannot_be_compared(raw: str) -> None:
    result = normalize_payee(raw)
    assert result.kind is PayeeKind.CAMPAIGN_URL
    assert not result.comparable
    assert result.note == "shortener"


def test_base58_wallets_keep_their_case() -> None:
    assert key(BTC_LEGACY) != key(BTC_LEGACY.lower())


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("paypal.me/example-ahmed", "paypal.me/exampleahmed"),
        ("paypal.me/example-ahmed", "paypal.me/example-ahmed-2"),
        ("venmo.com/u/Example_Ahmed", "venmo:example-ahmed"),
        ("venmo.com/u/example.ahmed", "venmo.com/u/exampleahmed"),
        ("$Example_Help", "$ExampleHelp"),
        ("gofundme.com/f/example-help", "gofundme.com/f/examplehelp"),
    ],
)
def test_never_removes_hyphens_underscores_digits_or_dots(first: str, second: str) -> None:
    assert key(first) != key(second)


@pytest.mark.parametrize("raw", ["", "   ", "https://", "$", "@", "paypal:", "😀" * 50])
def test_odd_input_never_raises(raw: str) -> None:
    assert normalize_payee(raw).key


def test_every_payee_the_regex_extractor_finds_keeps_its_kind() -> None:
    text = (
        "PayPal: Example.Ahmed@Example.com or paypal.me/example-ahmed\n"
        "Cash App: ExampleHelp, $ExampleRelief, cash.app/$examplehelp\n"
        "Venmo: @example-ahmed\n"
        f"BTC {BTC_LEGACY} {BTC_BECH32} ETH {ETH} USDT {TRON} or 0x12ab...9f3c\n"
        "IBAN GB82 WEST 1234 5698 7654 32\nSort code: 20-00-00\nAcc: 12345678\n"
        "Account No: 0123 4567 8901\nJazzCash: 0300-1234567\n"
        "gofundme.com/f/example-help bit.ly/example1 https://example.org/donate"
    )
    found = extract_regex(text).payees
    assert len(found) == 18
    for payee in found:
        assert normalize_payee(payee.raw, payee.kind).kind is payee.kind, payee
