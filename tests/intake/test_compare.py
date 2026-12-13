"""Plan section 9.6: the payee rows mark only the characters that differ, like with like."""

from app.intake.compare import payee_rows


def marked(pieces: list[tuple[str, bool]]) -> list[str]:
    return [text for text, differs in pieces if differs]


def joined(pieces: list[tuple[str, bool]]) -> str:
    return "".join(text for text, _ in pieces)


def test_two_web_addresses_mark_only_the_part_that_differs() -> None:
    appeal, verified = payee_rows("example.net/help", "example.org/help")

    assert marked(appeal) == ["net"] and marked(verified) == ["org"]
    assert joined(appeal) == "example.net/help" and joined(verified) == "example.org/help"


def test_a_site_name_alone_is_compared_with_the_site_name_alone() -> None:
    """The link check names a site with no path, so nothing compared the path and neither slip
    shows one."""
    for appeal in ("example.net", "example.net/"):
        shown, verified = payee_rows(appeal, "example.org/demo/water-well")

        assert marked(shown) == ["net"] and marked(verified) == ["org"]
        assert joined(shown) == appeal and joined(verified) == "example.org"


def test_the_same_site_name_alone_marks_nothing() -> None:
    shown, verified = payee_rows("example.org", "example.org/demo/water-well")

    assert marked(shown) == marked(verified) == []


def test_the_appeals_own_text_is_shown_exactly_with_its_marks() -> None:
    """Case is ignored when comparing, never when showing: path case can matter to a donor."""
    appeal, verified = payee_rows("www.Example.net/Give/", "example.org/give")

    assert joined(appeal) == "www.Example.net/Give/"
    assert marked(appeal) == ["www.", "net", "/"] and marked(verified) == ["org"]


def test_a_one_digit_swap_in_the_last_four_marks_that_digit() -> None:
    appeal, verified = payee_rows("a bank account ending 1234", "a bank account ending 1294")

    assert marked(appeal) == ["3"] and marked(verified) == ["9"]
    assert joined(appeal) == "a bank account ending 1234"


def test_a_bank_account_against_a_web_address_is_not_marked() -> None:
    appeal, verified = payee_rows("a bank account ending 1234", "example.org/help")

    assert appeal == [("a bank account ending 1234", False)]
    assert verified == [("example.org/help", False)]


def test_values_that_differ_only_in_case_get_no_marks() -> None:
    appeal, verified = payee_rows("Example.ORG/help", "example.org/help")

    assert appeal == [("Example.ORG/help", False)] and not marked(verified)


def test_other_kinds_are_shown_as_given_and_never_marked() -> None:
    appeal, verified = payee_rows("@example-copier on Venmo", "@example-fund on Venmo")

    assert appeal == [("@example-copier on Venmo", False)]
    assert verified == [("@example-fund on Venmo", False)]


def test_text_that_lower_case_lengthens_is_shown_without_marks() -> None:
    """The dotted capital I lower-cases to two characters, so indexes would no longer line up."""
    appeal, verified = payee_rows("example.net/\u0130", "example.org/x")

    assert appeal == [("example.net/\u0130", False)] and verified == [("example.org/x", False)]


def test_a_stray_matching_letter_does_not_split_a_web_mark() -> None:
    """A lone "n" shared by "net" and "fund" is chance, not a match, so the mark stays whole."""
    appeal, verified = payee_rows("example.net/pay", "example.org/demo/surgery-fund")

    assert appeal == [("example.", False), ("net/pay", True)]
    assert verified == [("example.", False), ("org/demo/surgery-fund", True)]


def test_three_matching_letters_do_not_split_a_web_mark_either() -> None:
    """T5.10: copier and water share "er-" by chance, and at the new size the cut was plain."""
    appeal, verified = payee_rows("paypal.me/example-copier-1", "example.org/demo/water-well")

    assert marked(appeal) == ["paypal.me/", "-copier-1"]
    assert marked(verified) == [".org/demo/water-well"]
