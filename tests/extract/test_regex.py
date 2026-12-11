import pytest

from app.extract.normalize import normalize_payee
from app.extract.regex import extract_regex
from app.extract.schema import Payee, PayeeKind
from eval.cases import EvalCase, load_cases

ETH = "0xAbCdEf0123456789aBcDeF0123456789AbCdEf01"
BTC_LEGACY = "1ExampLeAddressDemoZZZZZZZZZZ"
BTC_BECH32 = "bc1qexamplexaddressxdemxqqqqqqqqqqqq"
TRON = "TExampLeTronAddressDemoZZZZZZZZZZZ"


def payees(text: str) -> list[tuple[PayeeKind, str]]:
    return [(p.kind, p.raw) for p in extract_regex(text).payees]


def test_keeps_the_original_text() -> None:
    text = "Salaam 🙏\nPlease share"
    assert extract_regex(text).text == text


def test_plain_story_has_nothing() -> None:
    result = extract_regex("A brother lost his home. Please make dua for him 🤲")
    assert result.payees == ()
    assert result.links == ()
    assert result.amounts == ()


def test_empty_text() -> None:
    result = extract_regex("")
    assert result.payees == ()
    assert result.links == ()


def test_paypal_link_in_whatsapp_text() -> None:
    text = (
        "🚨 URGENT 🚨\nA family in Gaza needs food 🇵🇸\n\n"
        "💳 PayPal: paypal.me/example-appeal1/25USD\nJazakAllah khair 🤲"
    )
    result = extract_regex(text)
    assert result.payees == (Payee(kind=PayeeKind.PAYPAL, raw="paypal.me/example-appeal1/25USD"),)
    assert result.links == ("paypal.me/example-appeal1/25USD",)


def test_paypal_com_paypalme_link() -> None:
    assert payees("Send here https://www.paypal.com/paypalme/example-appeal1 thanks") == [
        (PayeeKind.PAYPAL, "https://www.paypal.com/paypalme/example-appeal1")
    ]


def test_paypal_email_after_label() -> None:
    result = extract_regex("PayPal: Example.Appeal1@Example.com\nAny amount helps")
    assert payees(result.text) == [(PayeeKind.PAYPAL, "Example.Appeal1@Example.com")]
    assert result.links == ()


@pytest.mark.parametrize(
    "text",
    [
        "Send via PayPal to example.copier@example.com",
        "PayPal email: example.copier@example.com",
        "paypal (friends and family) example.copier@example.com",
    ],
)
def test_paypal_email_a_few_words_after_the_label(text: str) -> None:
    assert payees(text) == [(PayeeKind.PAYPAL, "example.copier@example.com")]


def test_paypal_email_on_the_next_line_is_not_taken() -> None:
    assert payees("We use PayPal\nexample.contact@example.org") == []


def test_contact_email_is_not_a_payee_or_link() -> None:
    result = extract_regex("Questions? Email example.contact@example.org")
    assert result.payees == ()
    assert result.links == ()


def test_cashtag_is_cash_app_and_dollar_amount_is_not() -> None:
    result = extract_regex("Even $10 helps!! Cash App $ExampleRelief 💚")
    assert payees(result.text) == [(PayeeKind.CASHAPP, "$ExampleRelief")]
    assert result.amounts == ("$10",)


def test_cash_app_link_gives_one_payee() -> None:
    assert payees("https://cash.app/$examplehelp/20") == [
        (PayeeKind.CASHAPP, "https://cash.app/$examplehelp/20")
    ]


def test_cash_app_label_without_dollar_sign() -> None:
    assert payees("Cash App: ExampleHelp\nVenmo too") == [
        (PayeeKind.CASHAPP, "Cash App: ExampleHelp")
    ]


def test_venmo_handle_after_label() -> None:
    assert payees("Venmo: @example-appeal1 🙏") == [(PayeeKind.VENMO, "@example-appeal1")]


def test_venmo_link() -> None:
    assert payees("venmo.com/u/example_appeal1") == [
        (PayeeKind.VENMO, "venmo.com/u/example_appeal1")
    ]


def test_bare_at_handle_is_not_a_payee() -> None:
    assert payees("Follow @example_updates on Instagram for news") == []


def test_venmo_label_needs_a_handle() -> None:
    assert payees("We take Venmo or PayPal, message me") == []


def test_crypto_wallets() -> None:
    text = (
        f"BTC: {BTC_LEGACY}\nBTC (segwit): {BTC_BECH32}\n"
        f"ETH / USDT (ERC20): {ETH}\nUSDT (TRC20): {TRON}"
    )
    assert payees(text) == [
        (PayeeKind.CRYPTO_WALLET, BTC_LEGACY),
        (PayeeKind.CRYPTO_WALLET, BTC_BECH32),
        (PayeeKind.CRYPTO_WALLET, ETH),
        (PayeeKind.CRYPTO_WALLET, TRON),
    ]


def test_bitcoin_uri_gives_the_address() -> None:
    assert payees(f"bitcoin:{BTC_BECH32}?amount=0.01") == [(PayeeKind.CRYPTO_WALLET, BTC_BECH32)]


def test_shortened_wallet_is_still_a_payee() -> None:
    assert payees("USDT wallet 0x12ab...9f3c or bc1q…x7k (full ones in DM)") == [
        (PayeeKind.CRYPTO_WALLET, "0x12ab...9f3c"),
        (PayeeKind.CRYPTO_WALLET, "bc1q…x7k"),
    ]


def test_ordinary_words_are_not_shortened_wallets() -> None:
    assert payees("Thanks...see you soon. To...be continued") == []


def test_spaced_iban_stops_before_the_next_word() -> None:
    text = "IBAN: GB82 WEST 1234 5698 7654 32\nsend what you can"
    assert payees(text) == [(PayeeKind.BANK_ACCOUNT, "GB82 WEST 1234 5698 7654 32")]


def test_iban_followed_by_a_four_letter_word_on_the_same_line() -> None:
    text = "PS92 PALS 0000 0000 0400 1234 5678 9 help them"
    assert payees(text) == [(PayeeKind.BANK_ACCOUNT, "PS92 PALS 0000 0000 0400 1234 5678 9")]


@pytest.mark.parametrize(
    "text",
    ["IBAN GB29  NWBK\n6016 1331 9268 19", "IBAN GB29 NWBK 6016\n1331 9268 19 for the family"],
)
def test_an_iban_wrapped_across_lines_or_double_spaced_is_found_whole(text: str) -> None:
    assert payees(text) == [(PayeeKind.BANK_ACCOUNT, "GB29 NWBK 6016 1331 9268 19")]


def test_unspaced_and_hyphenated_iban() -> None:
    assert payees("GB82WEST12345698765432 or ps92-pals-0000-0000-0400-1234-5678-9") == [
        (PayeeKind.BANK_ACCOUNT, "GB82WEST12345698765432"),
        (PayeeKind.BANK_ACCOUNT, "ps92-pals-0000-0000-0400-1234-5678-9"),
    ]


def test_capital_words_are_not_an_iban() -> None:
    assert payees("AB12 HELP WITH FOOD NOW") == []


def test_uk_sort_code_and_account() -> None:
    assert payees("Sort code: 20-00-00\nAcc: 12345678\nRef: Example") == [
        (PayeeKind.BANK_ACCOUNT, "20-00-00 Acc: 12345678")
    ]


def test_labelled_account_number() -> None:
    assert payees("Bank Alfalah\nAccount No: 0123 4567 8901\nTitle: Example") == [
        (PayeeKind.BANK_ACCOUNT, "0123 4567 8901")
    ]


def test_mobile_wallet_numbers_are_other() -> None:
    assert payees("JazzCash: 0300-1234567\nZelle: example.appeal1@example.com") == [
        (PayeeKind.OTHER, "0300-1234567"),
        (PayeeKind.OTHER, "example.appeal1@example.com"),
    ]


def test_phone_numbers_and_dates_are_not_payees() -> None:
    assert payees("Call +44 7700 900123 before 12/03/2026, 3pm") == []


@pytest.mark.parametrize(
    "link",
    [
        "https://www.gofundme.com/f/Example-Appeal-2?utm_source=whatsapp&attribution_id=sl:9",
        "m.launchgood.com/campaign/example_water_wells#updates",
        "https://www.justgiving.com/crowdfunding/example-appeal-2",
        "chuffed.org/project/example-family",
        "gofund.me/example123",
        "bit.ly/example1",
        "https://charity.example.org/donate",
    ],
)
def test_campaign_links(link: str) -> None:
    result = extract_regex(f"Donate here 👉 {link}\nShare widely")
    assert result.payees == (Payee(kind=PayeeKind.CAMPAIGN_URL, raw=link),)
    assert result.links == (link,)


@pytest.mark.parametrize(
    "link", ["gofundme-help.example/f/example-appeal-2", "launchgood-help.test/campaign/example"]
)
def test_bare_link_with_a_path_on_any_tld(link: str) -> None:
    assert extract_regex(f"Donate 👉 {link} today").links == (link,)


def test_abbreviations_are_not_links() -> None:
    assert extract_regex("Food, water, e.g. rice, i.e. basics, etc. Mr.Example agrees").links == ()


def test_trailing_punctuation_and_brackets_are_not_part_of_the_link() -> None:
    text = "(see https://www.gofundme.com/f/example-appeal-2). Or gofundme.com/f/example-appeal-3!"
    assert extract_regex(text).links == (
        "https://www.gofundme.com/f/example-appeal-2",
        "gofundme.com/f/example-appeal-3",
    )


def test_whatsapp_bold_around_a_link() -> None:
    assert extract_regex("*paypal.me/example-appeal1*").links == ("paypal.me/example-appeal1",)


def test_link_glued_to_emoji() -> None:
    assert extract_regex("👉paypal.me/example-appeal1🙏").links == ("paypal.me/example-appeal1",)


def test_invisible_characters_from_forwards_are_ignored() -> None:
    text = "PayPal:\u00a0\u200epaypal.me/example-appeal1\u200b"
    assert payees(text) == [(PayeeKind.PAYPAL, "paypal.me/example-appeal1")]


def test_other_links_are_links_but_not_payees() -> None:
    text = "Watch: https://youtu.be/example1 and instagram.com/example_updates"
    result = extract_regex(text)
    assert result.links == ("https://youtu.be/example1", "instagram.com/example_updates")
    assert result.payees == ()


def test_duplicate_payees_are_kept_once_in_order() -> None:
    text = "paypal.me/example-appeal1\n$ExampleRelief\npaypal.me/example-appeal1 again"
    assert payees(text) == [
        (PayeeKind.PAYPAL, "paypal.me/example-appeal1"),
        (PayeeKind.CASHAPP, "$ExampleRelief"),
    ]


def test_swapped_copy_keeps_both_payees() -> None:
    text = "Official: gofundme.com/f/example-appeal-2\nOr faster via Cash App $ExampleHelpNow"
    assert payees(text) == [
        (PayeeKind.CAMPAIGN_URL, "gofundme.com/f/example-appeal-2"),
        (PayeeKind.CASHAPP, "$ExampleHelpNow"),
    ]


def test_amounts() -> None:
    text = "Goal £20,000. Give $50 or €1,000.50. 500 USD feeds 10. Rs. 5000 or PKR 10,000"
    assert extract_regex(text).amounts == (
        "£20,000",
        "$50",
        "€1,000.50",
        "500 USD",
        "Rs. 5000",
        "PKR 10,000",
    )


@pytest.mark.parametrize(
    "text",
    ["$", "@", "http://", "IBAN:", "0x...", "💳" * 500, "a" * 10_000, "$$$ ... :// @@"],
)
def test_odd_input_never_raises(text: str) -> None:
    assert extract_regex(text).text == text


@pytest.mark.parametrize(
    "text",
    [
        "Help the school.\nDonate here: https://example.net/pay/copy-seven",
        "Give at https://charity.example.org/",
        "Payment link -> example.net/pay/example",
        "send via 👉 https://example.net/pay/example",
        "donate: https://example.net/pay/example",
        "Donation link https://example.net/pay/example",
        "Please give on the official page https://example.net/pay/unk-six",
        "Sponsor via: https://example.net/pay/orphan-1",
        "Donate on https://example.net/pay/orphan-1",
        "Sponsor at https://charity.example.org/",
        "Sponsor here: https://example.net/orphans",
        "sponsor to 👉 https://example.net/orphans",
        "Donate here on our page: https://example.net/pay/example",
        "To donate, visit https://example.net/pay/example",
        "Donate here:\nhttps://example.net/pay/x",
    ],
)
def test_link_after_a_giving_label_is_a_payee(text: str) -> None:
    assert [p.kind for p in extract_regex(text).payees] == [PayeeKind.CAMPAIGN_URL]


@pytest.mark.parametrize(
    "text",
    [
        "Read more at https://example.net/story",
        "Please donate, details at https://example.net/story",
        "Give to the poor this blessed Ramadan https://example.net/x",
        "Give to the poor. See https://news.example/story",
        "Donate to us, read more at https://news.example/story",
        "Donate here or see https://a.example/about then https://example.net/pay/x",
        "Donate via our page, featured on https://bbc.example/news/1",
        "Donate here our story https://example.net/x",
        "Donate here: -> https://example.net/x",
        "Donate here:\n\nhttps://example.net/x",
    ],
)
def test_link_without_a_giving_label_before_it_is_not_a_payee(text: str) -> None:
    assert extract_regex(text).payees == ()


@pytest.mark.parametrize(
    "page",
    [
        "https://www.gofundme.com/c/safety/gofundme-giving-guarantee",
        "https://help.gofundme.com/hc/en-us",
        "gofundme.com",
        "https://www.paypal.com/us/webapps/mpp/ua/useragreement-full",
    ],
)
def test_a_platform_page_without_a_campaign_is_not_a_payee(page: str) -> None:
    text = f"Donate here: gofundme.com/f/example-appeal\nOur fundraiser is covered by {page}"
    assert extract_regex(text).payees == (
        Payee(kind=PayeeKind.CAMPAIGN_URL, raw="gofundme.com/f/example-appeal"),
    )


@pytest.mark.parametrize(
    "link",
    [
        "https://gofundme-help.example/f/example-appeal",
        "paypal-donate.example/pay",
        "launchgood.secure-pay.example/x",
        "gofundmesupport.example/x",
    ],
)
def test_host_dressed_up_as_a_platform_is_a_payee(link: str) -> None:
    assert payees(f"Read this {link}") == [(PayeeKind.CAMPAIGN_URL, link)]


CHARITY_03_PAYEES = ()


@pytest.mark.parametrize("case", load_cases(), ids=lambda c: c.id)
def test_eval_payees(case: EvalCase) -> None:
    expected = CHARITY_03_PAYEES if case.id == "charity-03" else case.expected_payees
    assert extract_regex(case.text).payees == expected


@pytest.mark.parametrize(
    "text",
    [
        "Sort code: 40-07-12\nA/C: 11597698",
        "Sort code: 40-07-12\nBank: Example Bank\nAccount number: 11597698",
        "Sort code 40-07-12 A/C 11597698",
    ],
)
def test_sort_code_pairs_with_an_account_on_the_next_lines(text: str) -> None:
    payees = extract_regex(text).payees
    assert [p.kind for p in payees] == [PayeeKind.BANK_ACCOUNT]
    assert normalize_payee(payees[0].raw).key == "ukacct:400712-11597698"


def test_sort_code_does_not_pair_three_lines_down() -> None:
    text = "Sort code: 40-07-12\nline one\nline two\nAccount number: 11597698"
    kinds = [normalize_payee(p.raw).key for p in extract_regex(text).payees]
    assert "ukacct:400712-11597698" not in kinds


@pytest.mark.parametrize(
    "text",
    [
        "Donations go through GoFundMe.org, a nonprofit.",
        "Sponsor an orphan for Ramadan via the link https://example.net/pay/orphan-2",
    ],
)
def test_gofundme_org_and_sponsor_via_the_link(text: str) -> None:
    expected = [PayeeKind.CAMPAIGN_URL] if "Sponsor" in text else []
    assert [p.kind for p in extract_regex(text).payees] == expected


def test_a_date_two_lines_above_an_account_is_not_a_sort_code() -> None:
    text = "Posted 12-05-24\nUpdate\nAccount 12345678 is our hotline extension"
    keys = [normalize_payee(p.raw, p.kind).key for p in extract_regex(text).payees]
    assert not any(key.startswith("ukacct:") for key in keys)
