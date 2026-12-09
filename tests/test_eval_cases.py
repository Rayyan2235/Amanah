from collections import Counter

from app.verdict.codes import VerdictCode
from eval.cases import (
    TEST_SET_DIR,
    Bucket,
    copy_image_fixtures,
    load_cases,
    load_recorded_http,
    load_sample_registry,
    unknown_image_fixtures,
)

COPY_BUCKETS = {Bucket.EXACT_COPY, Bucket.ALTERED_COPY}


def test_test_set_has_the_fd_buckets_plus_two_planner_a_copies() -> None:
    counts = Counter(case.bucket for case in load_cases())

    assert counts == {
        Bucket.EXACT_COPY: 10,
        Bucket.ALTERED_COPY: 6,
        Bucket.REAL: 6,
        Bucket.REGISTERED_CHARITY: 4,
        Bucket.UNKNOWN: 6,
    }


def test_case_ids_are_unique() -> None:
    ids = [case.id for case in load_cases()]

    assert len(ids) == len(set(ids))


def test_sample_registry_entries_are_marked_sample_with_one_or_two_image_files() -> None:
    entries = load_sample_registry()

    assert 8 <= len(entries) <= 10
    for entry in entries:
        assert entry.sample, entry.id
        assert 1 <= len(entry.images) <= 2, entry.id
        for image in entry.images:
            assert image.path is not None, entry.id
            assert (TEST_SET_DIR / image.path).is_file(), image.path


def test_sample_registry_links_and_payee_urls_stay_on_reserved_example_domains() -> None:
    for entry in load_sample_registry():
        assert entry.official_url.host == "example.org", entry.id
        assert entry.verified_source_url.host == "example.org", entry.id
        assert str(entry.official_url) in entry.payees, entry.id


def test_every_case_expects_the_code_its_bucket_allows() -> None:
    allowed = {
        Bucket.EXACT_COPY: {VerdictCode.COPY_DIFFERENT_PAYEE},
        Bucket.ALTERED_COPY: {VerdictCode.COPY_DIFFERENT_PAYEE},
        Bucket.REAL: {VerdictCode.VERIFIED_MATCH, VerdictCode.VERIFIED_MATCH_GIVE_VIA_ORIGINAL},
        Bucket.REGISTERED_CHARITY: {VerdictCode.REGISTERED_CHARITY},
        Bucket.UNKNOWN: {VerdictCode.NO_MATCH},
    }

    for case in load_cases():
        assert case.expected_code in allowed[case.bucket], case.id


def test_expected_entry_ids_exist_in_the_sample_registry() -> None:
    entry_ids = {entry.id for entry in load_sample_registry()}

    for case in load_cases():
        if case.bucket in COPY_BUCKETS or case.bucket is Bucket.REAL:
            assert case.expected_entry_id in entry_ids, case.id
        else:
            assert case.expected_entry_id is None, case.id


def test_every_case_image_exists() -> None:
    for case in load_cases():
        for path in case.image_paths:
            assert (TEST_SET_DIR / path).is_file(), f"{case.id}: {path}"


def test_copies_never_show_the_payee_of_the_entry_they_copy() -> None:
    entries = {entry.id: entry for entry in load_sample_registry()}

    for case in load_cases():
        if case.bucket not in COPY_BUCKETS:
            continue
        entry = entries[str(case.expected_entry_id)]
        off_platform = [payee for payee in entry.payees if payee != str(entry.official_url)]
        for payee in off_platform:
            assert payee not in case.text, case.id
            assert payee not in (case.image_text or ""), case.id


def test_copy_image_fixtures_pair_each_copy_image_with_its_source_entry() -> None:
    fixtures = copy_image_fixtures()

    assert {fixture.alteration is None for fixture in fixtures} == {True, False}
    assert len({fixture.case_id for fixture in fixtures if fixture.alteration}) == 6
    for fixture in fixtures:
        assert fixture.path.is_file()
        assert fixture.entry is not None
        assert fixture.entry.sample


def test_unknown_image_fixtures_have_no_entry() -> None:
    fixtures = unknown_image_fixtures()

    assert fixtures
    for fixture in fixtures:
        assert fixture.path.is_file()
        assert fixture.entry is None


def test_most_cases_label_a_payee_written_in_the_text() -> None:
    labelled = [case for case in load_cases() if case.expected_payees]

    assert len(labelled) >= 25


def test_recorded_http_holds_a_missing_page_for_the_eval() -> None:
    recorded = load_recorded_http()

    assert any(response.status == 404 for response in recorded.values())
