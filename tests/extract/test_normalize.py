import pytest

from app.extract.normalize import NormalizedPayee, names_platform, normalize_payee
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
        ("paypal.me/Example-Appeal1", "paypal:example-appeal1"),
        ("https://www.paypal.me/example-appeal1/25USD", "paypal:example-appeal1"),
        ("PayPal.Me/Example-Appeal1?locale.x=en_US", "paypal:example-appeal1"),
        ("paypal.com/paypalme/Example-Appeal1", "paypal:example-appeal1"),
        ("paypal.com/donate/?hosted_button_id=EX12CD", "paypal-button:EX12CD"),
        ("paypal.com/pools/c/example8x", "paypal-pool:example8x"),
        ("$ExampleHelp", "cashapp:examplehelp"),
        ("cash.app/$ExampleHelp", "cashapp:examplehelp"),
        ("https://cash.app/$examplehelp/20", "cashapp:examplehelp"),
        ("Cash App: ExampleHelp", "cashapp:examplehelp"),
        ("venmo.com/Example-Appeal1", "venmo:example-appeal1"),
        ("venmo.com/u/Example-Appeal1", "venmo:example-appeal1"),
        ("account.venmo.com/u/Example-Appeal1", "venmo:example-appeal1"),
        ("Venmo: Example-Appeal1", "venmo:example-appeal1"),
        ("venmo:example-appeal1", "venmo:example-appeal1"),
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
            "https://www.gofundme.com/f/Example-Appeal-2?utm_source=whatsapp&attribution_id=sl:9",
            "gofundme:example-appeal-2",
        ),
        ("m.launchgood.com/campaign/example_wells#updates", "launchgood:example_wells"),
        ("launchgood.com/v4/campaign/example_wells?src=wa", "launchgood:example_wells"),
        ("https://www.launchgood.com/campaign/example_wells/", "launchgood:example_wells"),
        ("chuffed.org/project/example-family", "chuffed:example-family"),
        ("justgiving.com/crowdfunding/example-help", "justgiving:example-help"),
        ("justgiving.com/page/example-help", "justgiving:example-help"),
        ("justgiving.com/fundraising/example-help", "justgiving:example-help"),
        (
            "https://Charity.Example.org/Donate/?utm_campaign=x&fbclid=1",
            "url:charity.example.org/Donate",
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
    assert key("Example.Appeal1+gaza@Example.com", PayeeKind.PAYPAL) == (
        "paypal-email:example.appeal1+gaza@example.com"
    )
    assert key("paypal:Example.Appeal1@Example.com") == "paypal-email:example.appeal1@example.com"
    assert key("Example.Appeal1@Example.com") == "other:example.appeal1@example.com"


def test_bare_at_handle_is_venmo_only_when_the_hint_says_so() -> None:
    assert key("@Example-Appeal1", PayeeKind.VENMO) == "venmo:example-appeal1"
    assert key("@Example-Appeal1") == "other:@Example-Appeal1"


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


@pytest.mark.parametrize("raw", ["bit.ly/example1", "gofund.me/example123", "tinyurl.com/example1"])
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
        ("paypal.me/example-appeal1", "paypal.me/exampleappeal1"),
        ("paypal.me/example-appeal1", "paypal.me/example-appeal1-2"),
        ("venmo.com/u/Example_Appeal1", "venmo:example-appeal1"),
        ("venmo.com/u/example.appeal1", "venmo.com/u/exampleappeal1"),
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
        "PayPal: Example.Appeal1@Example.com or paypal.me/example-appeal1\n"
        "Cash App: ExampleHelp, $ExampleRelief, cash.app/$examplehelp\n"
        "Venmo: @example-appeal1\n"
        f"BTC {BTC_LEGACY} {BTC_BECH32} ETH {ETH} USDT {TRON} or 0x12ab...9f3c\n"
        "IBAN GB82 WEST 1234 5698 7654 32\nSort code: 20-00-00\nAcc: 12345678\n"
        "Account No: 0123 4567 8901\nJazzCash: 0300-1234567\n"
        "gofundme.com/f/example-help bit.ly/example1 https://example.org/donate"
    )
    found = extract_regex(text).payees
    assert len(found) == 18
    for payee in found:
        assert normalize_payee(payee.raw, payee.kind).kind is payee.kind, payee


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Venmo @Example-Appeal1", "venmo:example-appeal1"),
        ("Venmo: Example-Appeal1", "venmo:example-appeal1"),
        ("Cash App $ExampleHelp", "cashapp:examplehelp"),
        ("PayPal email: Example.Appeal1@Example.com", "paypal-email:example.appeal1@example.com"),
        ("Zelle: Example.Appeal1@Example.com", "other:example.appeal1@example.com"),
        ("40-07-12 account 11597698", "ukacct:400712-11597698"),
        ("00-00-00, account 00012345", "ukacct:000000-00012345"),
        ("gofundme.com/en-gb/f/Example-Appeal-2", "gofundme:example-appeal-2"),
        ("https://www.gofundme.com/fr/f/example-appeal-2", "gofundme:example-appeal-2"),
    ],
)
def test_labels_and_locales(raw: str, expected: str) -> None:
    assert key(raw) == expected


@pytest.mark.parametrize("host", ["t.co", "buff.ly", "rebrand.ly", "tiny.cc", "lnkd.in"])
def test_more_shorteners(host: str) -> None:
    assert normalize_payee(f"{host}/example1").note == "shortener"


@pytest.mark.parametrize(
    ("host", "dressed_up"),
    [
        ("gofundme-help.example", True),
        ("paypal-donate.example", True),
        ("launchgood.secure-pay.example", True),
        ("gofundmesupport.example", True),
        ("help-venmo.example", True),
        ("www.gofundme.com", False),
        ("paypal.me", False),
        ("example.org", False),
        ("venmorelief.example", False),
        ("ketto-help.example", True),
        ("milaap-pay.example", True),
        ("crowdfunder-appeal.example", True),
        ("gogetfunding.secure.example", True),
        ("go-fund-me.example", True),
        ("cash-app.example", True),
        ("ven-mo.example", True),
        ("cash-for-books.example", False),
    ],
)
def test_names_platform(host: str, dressed_up: bool) -> None:
    assert names_platform(host) is dressed_up


@pytest.mark.parametrize(
    "raw",
    [
        "https://help.gofundme.com/hc/en-us",
        "https://www.gofundme.com/c/safety/gofundme-giving-guarantee",
        "gofundme.com",
        "https://www.paypal.com/us/webapps/mpp/ua/useragreement-full",
        "https://www.paypal.com/donate",
        "launchgood.com/discover",
        "cash.app",
        "venmo.com",
    ],
)
def test_a_platform_page_without_a_campaign_or_handle_is_not_a_payee(raw: str) -> None:
    norm = normalize_payee(raw)
    assert (norm.comparable, norm.note) == (False, "not_a_payee")


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("https://de.gofundme.com/f/example-appeal", "gofundme:example-appeal"),
        ("donorbox.org/example-appeal", "url:donorbox.org/example-appeal"),
    ],
)
def test_campaign_pages_stay_comparable(raw: str, expected: str) -> None:
    norm = normalize_payee(raw)
    assert (norm.key, norm.comparable) == (expected, True)


@pytest.mark.parametrize("raw", ["GoFundMe.org", "https://www.gofundme.org/", "donorbox.org"])
def test_a_bare_platform_domain_is_not_a_payee(raw: str) -> None:
    assert normalize_payee(raw).note == "not_a_payee"


def test_a_gofundme_org_fund_page_is_compared() -> None:
    norm = normalize_payee("https://www.gofundme.org/current-funds/example-fund")
    assert (norm.key, norm.comparable) == ("url:gofundme.org/current-funds/example-fund", True)


def test_a_c_is_an_account_label() -> None:
    assert normalize_payee("40-07-12 A/C: 11597698").key == "ukacct:400712-11597698"


def test_an_account_without_its_sort_code_cannot_be_compared() -> None:
    norm = normalize_payee("11597698", PayeeKind.BANK_ACCOUNT)
    assert (norm.key, norm.comparable, norm.note) == ("bank:11597698", False, "partial_bank")
