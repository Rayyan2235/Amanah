import pytest

from app.extract.regex import extract_regex
from app.extract.schema import Payee, PayeeKind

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
    result = extract_regex("Brother Yusuf lost his home. Please make dua for him 🤲")
    assert result.payees == ()
    assert result.links == ()
    assert result.amounts == ()


def test_empty_text() -> None:
    result = extract_regex("")
    assert result.payees == ()
    assert result.links == ()


def test_paypal_link_in_whatsapp_text() -> None:
    text = (
        "🚨 URGENT 🚨\nAhmed's family in Gaza needs food 🇵🇸\n\n"
        "💳 PayPal: paypal.me/example-ahmed/25USD\nJazakAllah khair 🤲"
    )
    result = extract_regex(text)
    assert result.payees == (Payee(kind=PayeeKind.PAYPAL, raw="paypal.me/example-ahmed/25USD"),)
    assert result.links == ("paypal.me/example-ahmed/25USD",)


def test_paypal_com_paypalme_link() -> None:
    assert payees("Send here https://www.paypal.com/paypalme/example-ahmed thanks") == [
        (PayeeKind.PAYPAL, "https://www.paypal.com/paypalme/example-ahmed")
    ]


def test_paypal_email_after_label() -> None:
    result = extract_regex("PayPal: Example.Ahmed@Example.com\nAny amount helps")
    assert payees(result.text) == [(PayeeKind.PAYPAL, "Example.Ahmed@Example.com")]
    assert result.links == ()


def test_contact_email_is_not_a_payee_or_link() -> None:
    result = extract_regex("Questions? Email example.amina@example.org")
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
    assert payees("Venmo: @example-ahmed 🙏") == [(PayeeKind.VENMO, "@example-ahmed")]


def test_venmo_link() -> None:
    assert payees("venmo.com/u/example_ahmed") == [(PayeeKind.VENMO, "venmo.com/u/example_ahmed")]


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


def test_unspaced_and_hyphenated_iban() -> None:
    assert payees("GB82WEST12345698765432 or ps92-pals-0000-0000-0400-1234-5678-9") == [
        (PayeeKind.BANK_ACCOUNT, "GB82WEST12345698765432"),
        (PayeeKind.BANK_ACCOUNT, "ps92-pals-0000-0000-0400-1234-5678-9"),
    ]


def test_capital_words_are_not_an_iban() -> None:
    assert payees("AB12 HELP WITH FOOD NOW") == []


def test_uk_sort_code_and_account() -> None:
    assert payees("Sort code: 20-00-00\nAcc: 12345678\nRef: Ahmed") == [
        (PayeeKind.BANK_ACCOUNT, "20-00-00 Acc: 12345678")
    ]


def test_labelled_account_number() -> None:
    assert payees("Bank Alfalah\nAccount No: 0123 4567 8901\nTitle: Ahmed") == [
        (PayeeKind.BANK_ACCOUNT, "0123 4567 8901")
    ]


def test_mobile_wallet_numbers_are_other() -> None:
    assert payees("JazzCash: 0300-1234567\nZelle: example.ahmed@example.com") == [
        (PayeeKind.OTHER, "0300-1234567"),
        (PayeeKind.OTHER, "example.ahmed@example.com"),
    ]


def test_phone_numbers_and_dates_are_not_payees() -> None:
    assert payees("Call +44 7700 900123 before 12/03/2026, 3pm") == []


@pytest.mark.parametrize(
    "link",
    [
        "https://www.gofundme.com/f/Example-Help-Ahmed?utm_source=whatsapp&attribution_id=sl:9",
        "m.launchgood.com/campaign/example_water_wells#updates",
        "https://www.justgiving.com/crowdfunding/example-help-ahmed",
        "chuffed.org/project/example-family",
        "gofund.me/example123",
        "bit.ly/example1",
        "https://example-charity.org/donate",
    ],
)
def test_campaign_links(link: str) -> None:
    result = extract_regex(f"Donate here 👉 {link}\nShare widely")
    assert result.payees == (Payee(kind=PayeeKind.CAMPAIGN_URL, raw=link),)
    assert result.links == (link,)


def test_trailing_punctuation_and_brackets_are_not_part_of_the_link() -> None:
    text = (
        "(see https://www.gofundme.com/f/example-help-ahmed). Or gofundme.com/f/example-help-amina!"
    )
    assert extract_regex(text).links == (
        "https://www.gofundme.com/f/example-help-ahmed",
        "gofundme.com/f/example-help-amina",
    )


def test_whatsapp_bold_around_a_link() -> None:
    assert extract_regex("*paypal.me/example-ahmed*").links == ("paypal.me/example-ahmed",)


def test_link_glued_to_emoji() -> None:
    assert extract_regex("👉paypal.me/example-ahmed🙏").links == ("paypal.me/example-ahmed",)


def test_invisible_characters_from_forwards_are_ignored() -> None:
    text = "PayPal:\u00a0\u200epaypal.me/example-ahmed\u200b"
    assert payees(text) == [(PayeeKind.PAYPAL, "paypal.me/example-ahmed")]


def test_other_links_are_links_but_not_payees() -> None:
    text = "Watch: https://youtu.be/example1 and instagram.com/example_updates"
    result = extract_regex(text)
    assert result.links == ("https://youtu.be/example1", "instagram.com/example_updates")
    assert result.payees == ()


def test_duplicate_payees_are_kept_once_in_order() -> None:
    text = "paypal.me/example-ahmed\n$ExampleRelief\npaypal.me/example-ahmed again"
    assert payees(text) == [
        (PayeeKind.PAYPAL, "paypal.me/example-ahmed"),
        (PayeeKind.CASHAPP, "$ExampleRelief"),
    ]


def test_swapped_copy_keeps_both_payees() -> None:
    text = "Official: gofundme.com/f/example-help-ahmed\nOr faster via Cash App $ExampleHelpNow"
    assert payees(text) == [
        (PayeeKind.CAMPAIGN_URL, "gofundme.com/f/example-help-ahmed"),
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
