"""C2 story match, planner A section 6 tests 1 to 11, on the sample and shipped registries."""

import re
from functools import cache

import pytest

from app.checks.signals import CheckName, Outcome, Signal
from app.checks.story import (
    MATCH_MIN,
    StoryIndex,
    build_story_index,
    check_story,
    normalize,
    story_scores,
)
from app.extract.schema import Extracted
from app.registry.loader import load_registry
from app.registry.models import RegistryEntry
from eval.cases import Bucket, EvalCase, load_cases, load_sample_registry

AHMED = (
    "Ahmed Al Masri is seven years old and lives with his mother and three sisters in a rented "
    "room in Rafah. Shrapnel injured his right leg in March, and the wound has become infected. "
    "Doctors at the field hospital say he needs two operations and a course of antibiotics that "
    "the family cannot afford. His mother sells bread at the market each morning, but it barely "
    "covers the rent. Every donation goes to the hospital pharmacy, and we will share receipts."
)
ARABIC = (
    "أحمد طفل في السابعة من عمره يعيش مع أمه وإخوته الثلاثة في خيمة صغيرة قرب مدينة إدلب. "
    "أصيب أحمد بمرض في القلب ويحتاج إلى عملية جراحية عاجلة في مستشفى الأطفال. "
    "والده توفي العام الماضي ولا تستطيع الأسرة دفع تكاليف العلاج. "
    "كل تبرع يذهب مباشرة إلى المستشفى وسننشر الإيصال هنا."
)
# Not a fundraiser: long text for the reverse direction tests.
ALLOTMENT = (
    "The allotment society on the edge of town held its spring meeting in the church hall on "
    "Saturday. Members agreed to replace the rotten fence along the canal path and to share the "
    "cost of a new water butt for every plot that lacks one. The secretary read out the rota for "
    "the communal compost bays, and several people volunteered to turn the heaps in May. There "
    "was a long discussion about slugs, which did well in the wet autumn, and about whether "
    "copper tape is worth the price. Most growers said beer traps work as well as anything. "
    "Seed potatoes arrive next week and can be collected from the shed on Tuesday evenings. "
    "The early varieties sold out, so late orders will get maincrop only. "
    "The society thanked the retired head teacher who has kept the minutes for eleven years and "
    "is stepping down in June. A new treasurer was elected without a vote, since nobody else "
    "stood. The accounts show a small surplus, most of it from the plant sale in September. "
    "Rents stay the same this year. Plot holders who have not paid by the end of the month will "
    "get a reminder letter, and after that the plot may be offered to the waiting list, which "
    "now has nineteen names on it. "
    "Children from the primary school will visit in the summer term to plant sunflowers on the "
    "spare bed near the gate. A local beekeeper offered to place two hives at the far corner, "
    "away from the paths, and members voted in favour as long as the hives are fenced. "
    "Someone asked about the rats seen near the bins, and the committee promised to speak to "
    "the council about collection days. The next work party is on the first Sunday of April, "
    "starting at ten, when the paths will be weeded and the wood chip spread. Tea and cake will "
    "be provided, as always, by whoever remembers to bring them. "
    "Finally the chair reminded everyone that bonfires are not allowed between April and "
    "October, that hosepipes must not be left running, and that the gate code changes on the "
    "first of every quarter. The meeting closed just before nine, and most people stayed on to "
    "argue about the best way to grow parsnips in heavy clay. "
    "In the weeks after the meeting the weather turned dry and bright. The fence was finished "
    "ahead of schedule by a team of six, who found an old horseshoe and two clay pipes while "
    "digging the post holes. The horseshoe now hangs above the shed door for luck. "
    "Broad beans sown in November came through the frost with only a few losses, and the "
    "rhubarb on the shared bed was ready to pull by the middle of the month. "
    "One member began a small library of gardening books on a shelf in the shed, with a "
    "notebook for borrowing, and within a fortnight most of the books were out. "
    "The canal trust repainted the lock gates nearby, and walkers often stop at the fence to "
    "ask what is growing. Several have since put their names down for a plot. "
    "The tool store was cleared out on a wet Wednesday, and three broken wheelbarrows went to "
    "the scrap merchant, who paid enough for a new set of hand forks. Later in spring a fox "
    "was seen crossing the bottom path at dusk, and the hen keepers checked their wire twice."
)


def entry(entry_id: str, story: str, name: str = "A fundraiser") -> RegistryEntry:
    url = f"https://example.org/{entry_id}"
    return RegistryEntry.model_validate(
        {
            "id": entry_id,
            "name": name,
            "cause": "medical",
            "story_text": story,
            "official_url": url,
            "payees": [url],
            "verified_by": "It is a made up entry for tests.",
            "verified_source_url": url,
        }
    )


def sample_story(entry_id: str) -> str:
    return next(e.story_text for e in load_sample_registry() if e.id == entry_id)


@cache
def registry() -> tuple[RegistryEntry, ...]:
    return (
        *load_sample_registry(),
        *load_registry(),
        entry("test-ahmed", AHMED, "Help Ahmed recover"),
        entry("test-arabic", ARABIC),
    )


@cache
def index() -> StoryIndex:
    return build_story_index(registry())


def check(text: str, *names: str, story_index: StoryIndex | None = None) -> Signal:
    return check_story(Extracted(text=text, names=names), story_index or index())


def typo(text: str, count: int) -> str:
    """Swap two neighbouring letters at `count` points spread through the text."""
    chars = list(text)
    step = len(chars) // (count + 1)
    for i in range(1, count + 1):
        at = i * step
        chars[at], chars[at + 1] = chars[at + 1], chars[at]
    return "".join(chars)


def test_1_a_full_copy_with_its_paypal_link_swapped_matches() -> None:
    story = sample_story("sample-eye-surgery")
    signal = check(f"{story}\n\nPlease send what you can to paypal.me/ExampleSomeoneElse")

    assert (signal.check, signal.outcome) == (CheckName.STORY, Outcome.MATCHED)
    assert signal.entry_id == "sample-eye-surgery"
    assert signal.score is not None and signal.score > 0.9
    assert signal.reason == (
        f"{round(signal.score * 100)}% of this text matches the story of a verified fundraiser."
    )


def test_2_the_first_half_with_please_share_on_top_matches() -> None:
    sentences = re.split(r"(?<=\.) ", AHMED)
    half = " ".join(sentences[: len(sentences) // 2 + 1])
    signal = check(f"Please share!! {half}")

    assert (signal.outcome, signal.entry_id) == (Outcome.MATCHED, "test-ahmed")


def test_3_ten_typos_and_a_respelled_name_still_match() -> None:
    signal = check(typo(AHMED, 10).replace("Ahmed", "Ahmad"))

    assert (signal.outcome, signal.entry_id) == (Outcome.MATCHED, "test-ahmed")


def test_4_a_separate_appeal_with_the_same_cause_and_city_does_not_match() -> None:
    signal = check(
        "My nephew Osman is twelve and lives in Kassala, Sudan. He was born with cataracts in "
        "both eyes and can no longer read the board at school. A clinic in Khartoum has offered "
        "to operate, but we need help with the travel and the hospital fees. Any amount helps, "
        "and we will send photos after the surgery. Please keep our family in your prayers."
    )

    assert signal.outcome is Outcome.NOT_MATCHED


def test_5_short_text_is_no_input() -> None:
    signal = check("Please donate to help my family in Gaza")

    assert (signal.outcome, signal.entry_id, signal.score) == (Outcome.NO_INPUT, None, None)
    assert signal.reason == "The appeal has too little text to compare."


def test_6_an_arabic_copy_with_diacritics_and_other_alef_forms_matches() -> None:
    plain = ARABIC.replace("أ", "ا").replace("إ", "ا").replace("ة", "ه")
    marked = re.sub(r"([\u0628-\u064a])", "\\1\u064e", plain, count=60).replace("حمد", "حـمد")
    signal = check(marked)

    assert (signal.outcome, signal.entry_id) == (Outcome.MATCHED, "test-arabic")


PARAPHRASE = (
    "Please help Ahmed Al Masri, a boy of seven who lives in Rafah with his mother and three "
    "sisters. In March shrapnel hit his right leg and the wound has become infected. Doctors "
    "want to operate twice and give him antibiotics, but the family cannot pay. His mother sells "
    "bread every morning and it is not enough. Your gift goes straight to the pharmacy."
)


def test_7_a_paraphrase_matches_only_when_the_child_s_name_agrees() -> None:
    with_name = check(PARAPHRASE, "Ahmed Al-Masri")
    without = check(PARAPHRASE)

    assert without.score is not None and 0.40 <= without.score < MATCH_MIN
    assert (without.outcome, without.entry_id) == (Outcome.NOT_MATCHED, "test-ahmed")
    assert (with_name.outcome, with_name.entry_id) == (Outcome.MATCHED, "test-ahmed")
    assert with_name.evidence["name_matched"] == "Ahmed Al-Masri"
    assert with_name.reason == (
        f"{round(without.score * 100)}% of this text matches a verified fundraiser's story, "
        "and the name Ahmed Al-Masri agrees."
    )


def test_8_equally_close_entries_go_to_the_lower_id_every_time() -> None:
    twins = build_story_index([entry("twin-b", AHMED), entry("twin-a", AHMED)])

    results = {check(AHMED, story_index=twins).entry_id for _ in range(5)}

    assert results == {"twin-a"}


def test_9_generic_fundraising_phrases_do_not_match() -> None:
    signal = check(
        "Please donate whatever you can. Any amount helps, no matter how small. Please share "
        "this with your friends and family. May Allah reward you for your generosity. Every "
        "donation makes a difference and we are so grateful for your support. Thank you for "
        "helping us in this difficult time."
    )

    assert signal.outcome is Outcome.NOT_MATCHED


def test_10_a_full_page_story_longer_than_the_stored_start_matches_by_reverse() -> None:
    stored = next(e for e in load_registry() if len(e.story_text) >= 1400)
    page = f"{stored.story_text}\n\n{ALLOTMENT[:1500]}\n\nDonate: paypal.me/ExampleSomeoneElse"
    signal = check(page)

    assert (signal.outcome, signal.entry_id) == (Outcome.MATCHED, stored.id)


def test_11_a_long_text_quoting_one_stored_sentence_does_not_match() -> None:
    quoted = sample_story("sample-masjid-roof").split(". ")[0]
    signal = check(f"{ALLOTMENT[:1500]} {quoted}. {ALLOTMENT[1500:]}")

    assert len(ALLOTMENT) > 2900
    assert (signal.outcome, signal.entry_id) == (Outcome.NOT_MATCHED, None)


def test_a_short_story_padded_to_three_times_its_length_matches_by_reverse() -> None:
    story = sample_story("sample-masjid-roof")
    signal = check(f"{story} {ALLOTMENT[: 2 * len(story)]}")

    assert (signal.outcome, signal.entry_id) == (Outcome.MATCHED, "sample-masjid-roof")


def test_evidence_records_the_runner_up_and_the_threshold() -> None:
    signal = check(sample_story("sample-eye-surgery"))

    assert signal.evidence["appeal_chars"] == len(normalize(sample_story("sample-eye-surgery")))
    assert isinstance(signal.evidence["second_score"], float)
    assert signal.evidence["threshold"] == 0.70


def test_links_and_hosts_go_but_a_missing_space_after_a_full_stop_stays() -> None:
    text = "Help the families.They need food. Visit gofundme.com, bit.ly/demo or example.org/x now."

    assert normalize(text) == "help the families they need food visit or now"


def test_arabic_digits_survive_while_marks_go() -> None:
    assert normalize("\u0661\u0662\u0663 \u0623\u064e\u062d\u0652\u0645\u064e\u062f") == (
        "\u0661\u0662\u0663 \u0627\u062d\u0645\u062f"
    )


@pytest.mark.parametrize("names", [(), ("Someone Else",)])
def test_below_040_names_nothing(names: tuple[str, ...]) -> None:
    signal = check(ALLOTMENT, *names)

    assert (signal.outcome, signal.entry_id) == (Outcome.NOT_MATCHED, None)


COPIES = (Bucket.EXACT_COPY, Bucket.ALTERED_COPY, Bucket.REAL)


@pytest.mark.parametrize("case", load_cases(), ids=lambda case: case.id)
def test_eval_copies_match_their_entry_and_nothing_else_matches(case: EvalCase) -> None:
    signal = check(case.text)

    if signal.outcome is Outcome.NO_INPUT:
        assert len(normalize(case.text)) < 150
    elif case.bucket in COPIES:
        assert (signal.outcome, signal.entry_id) == (Outcome.MATCHED, case.expected_entry_id)
    else:
        assert signal.outcome is Outcome.NOT_MATCHED


# Tuning set (E46): built copies of the 38 seeded real rows, never the eval cases.
GENERIC = (
    (
        "Please donate whatever you can. Any amount helps, no matter how small. Please share "
        "this with your friends and family. May Allah reward you for your generosity. Every "
        "donation makes a difference and we are so grateful for your support in this time."
    ),
    (
        "Families are suffering and they need our help now more than ever. Your donation will "
        "provide food, clean water, shelter and medical care to those who have lost everything. "
        "Together we can make a difference. Give today and share this appeal with everyone."
    ),
    (
        "This Ramadan, please remember those in need. Your zakat and sadaqah can change a life. "
        "We are a small team of volunteers and every penny goes to the people on the ground. "
        "Thank you for your kindness, and may your fast be accepted."
    ),
)


@cache
def real_rows() -> tuple[RegistryEntry, ...]:
    return tuple(e for e in load_registry() if not e.id.startswith("demo-"))


@cache
def real_index() -> StoryIndex:
    return build_story_index(real_rows())


def built_copies(story: str) -> dict[str, str]:
    parts = [p for p in re.split(r"(?<=[.!?])\s+|\n+", story.strip()) if p]
    half = story[: story.rfind(" ", 0, len(story) // 2)]
    return {
        "first half": half,
        "reordered": " ".join(reversed(parts)),
        "payee swapped": f"Please share!! {story}\n\nDonate here: paypal.me/ExampleTuningCopy",
        "typos": typo(story, 10),
    }


@cache
def tuning_scores() -> tuple[list[tuple[float, str]], list[tuple[float, str]]]:
    """Copy scores against their own entry, and non copy scores for every other pair."""
    copies: list[tuple[float, str]] = []
    others: list[tuple[float, str]] = []
    for row in real_rows():
        for kind, text in built_copies(row.story_text).items():
            copies.append((story_scores(text, real_index())[row.id], f"{row.id} {kind}"))
        scores = story_scores(row.story_text, real_index())
        others.extend((v, f"{row.id} vs {k}") for k, v in scores.items() if k != row.id)
    for i, text in enumerate(GENERIC):
        others.extend(
            (v, f"generic {i} vs {k}") for k, v in story_scores(text, real_index()).items()
        )
    return sorted(copies), sorted(others, reverse=True)


def test_the_threshold_is_halfway_between_built_copies_and_non_copies() -> None:
    copies, others = tuning_scores()
    lowest, highest = copies[0][0], others[0][0]

    assert len(real_rows()) == 38
    assert lowest - highest >= 0.15, (copies[:3], others[:3])
    assert round((lowest + highest) / 2 * 20) / 20 == MATCH_MIN


@pytest.mark.parametrize("row", real_rows(), ids=lambda row: row.id)
def test_every_built_copy_of_a_real_row_matches_its_entry(row: RegistryEntry) -> None:
    for kind, text in built_copies(row.story_text).items():
        signal = check_story(Extracted(text=text), real_index())

        assert (signal.outcome, signal.entry_id) == (Outcome.MATCHED, row.id), kind
