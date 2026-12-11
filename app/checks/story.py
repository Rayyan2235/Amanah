"""C2 story match: idf weighted character 5 gram containment (E11). Spec: planner A section 6."""

import math
import re
import unicodedata
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

from rapidfuzz import fuzz

from app.checks.signals import CheckName, EvidenceValue, Outcome, Signal
from app.extract.schema import Extracted
from app.registry.models import RegistryEntry

GRAM = 5
MIN_CHARS = 150
# Tuned on built copies of the 38 real rows, never the eval (E46): halfway between the lowest
# copy (0.870) and the highest non copy (0.490), rounded to 0.05. Frozen Thursday.
MATCH_MIN = 0.70
NAME_MATCH_MIN = 0.40
NAME_RATIO_MIN = 90
# Reverse containment only while the appeal is at most this many times the stored story:
# a longer text holds most common grams of a short story by chance.
REVERSE_MAX_RATIO = 4
NO_MATCH = "The text does not match any verified fundraiser's story."

# A bare host needs one of these, so a missing space after a full stop is not a domain.
BARE_TLDS = ("com", "org", "net", "io", "co", "uk", "info", "app", "ly", "gl")
# Copiers swap exactly these, so they count neither for nor against a match.
SWAPPED = re.compile(
    r"\S+@\S+"
    r"|https?://\S+|www\.\S+|\b(?:[a-z0-9-]+\.)+[a-z]{2,}/\S*"
    rf"|\b(?:[a-z0-9-]+\.)+(?:{'|'.join(BARE_TLDS)})\b"
    r"|\$[a-z]\w*|@\w+"
    r"|\b[a-z]{2}\d{2}(?:\s?[a-z0-9]{4}){2,8}(?:\s?[a-z0-9]{1,3})?\b"
    r"|\b0x[0-9a-f]{40}\b|\b(?:bc1|[13])[a-z0-9]{25,59}\b"
    r"|\d(?:[\s-]?\d){5,}"
)
ARABIC_MARKS = re.compile("[\u064b-\u065f\u0670\u0640]")
ARABIC_LETTERS = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ة": "ه", "ى": "ي"})
NOT_WORD = re.compile(r"[\W_]+")
CAPITALISED_RUN = re.compile(r"\b[A-Z][\w'-]*(?:[ \t]+[A-Z][\w'-]*)+")


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold()
    text = SWAPPED.sub(" ", text)
    text = ARABIC_MARKS.sub("", text).translate(ARABIC_LETTERS)
    return NOT_WORD.sub(" ", text).strip()


def shingles(normalized: str) -> frozenset[str]:
    return frozenset(normalized[i : i + GRAM] for i in range(len(normalized) - GRAM + 1))


@dataclass(frozen=True)
class _Story:
    entry_id: str
    chars: int
    grams: frozenset[str]
    weight: float
    names: tuple[str, ...]


@dataclass(frozen=True)
class StoryIndex:
    stories: tuple[_Story, ...]
    idf: dict[str, float]
    unseen_idf: float

    def weight(self, grams: frozenset[str]) -> float:
        return sum(self.idf.get(g, self.unseen_idf) for g in grams)


def build_story_index(entries: Sequence[RegistryEntry]) -> StoryIndex:
    """Run once at boot. idf(s) = log((N + 1) / (df(s) + 1)) + 1 over the N stories."""
    texts = [normalize(entry.story_text) for entry in entries]
    grams = [shingles(text) for text in texts]
    df = Counter(g for story in grams for g in story)
    n = len(entries)
    idf = {g: math.log((n + 1) / (count + 1)) + 1 for g, count in df.items()}
    stories = tuple(
        _Story(
            entry.id,
            len(text),
            story,
            sum(idf[g] for g in story),
            tuple(
                normalize(name) for name in (entry.name, *CAPITALISED_RUN.findall(entry.story_text))
            ),
        )
        for entry, text, story in zip(entries, texts, grams, strict=True)
    )
    return StoryIndex(stories, idf, math.log(n + 1) + 1)


@dataclass(frozen=True)
class _Appeal:
    chars: int
    grams: frozenset[str]
    weight: float


def _score(appeal: _Appeal, story: _Story, index: StoryIndex) -> float:
    """The larger of forward and reverse containment: stored stories keep only a page's start."""
    shared = index.weight(appeal.grams & story.grams)
    forward = shared / appeal.weight
    if not story.weight or appeal.chars > REVERSE_MAX_RATIO * story.chars:
        return forward
    return max(forward, shared / story.weight)


def _scores(normalized: str, index: StoryIndex) -> list[tuple[float, _Story]]:
    grams = shingles(normalized)
    appeal = _Appeal(len(normalized), grams, index.weight(grams))
    return [(_score(appeal, story, index), story) for story in index.stories]


def story_scores(text: str, index: StoryIndex) -> dict[str, float]:
    """The score against every stored story, by entry id, with no length minimum. For tuning."""
    return {story.entry_id: score for score, story in _scores(normalize(text), index)}


def _best_name(names: Sequence[str], story: _Story) -> tuple[str | None, float | None]:
    best: tuple[str | None, float | None] = (None, None)
    for name in names:
        wanted = normalize(name)
        if not wanted:
            continue
        ratio = max((fuzz.token_sort_ratio(wanted, known) for known in story.names), default=0.0)
        if best[1] is None or ratio > best[1]:
            best = (name, ratio)
    return best


def check_story(extracted: Extracted, index: StoryIndex) -> Signal:
    text = normalize(extracted.text)
    if len(text) < MIN_CHARS:
        return _signal(
            Outcome.NO_INPUT, "The appeal has too little text to compare.", None, None, len(text)
        )
    ranked = sorted(_scores(text, index), key=lambda pair: (-pair[0], pair[1].entry_id))
    if not ranked:
        reason = NO_MATCH
        return _signal(Outcome.NOT_MATCHED, reason, None, 0.0, len(text))
    score, story = ranked[0]
    second = ranked[1][0] if len(ranked) > 1 else 0.0
    name, ratio = _best_name(extracted.names, story)
    pct = round(score * 100)
    if score >= MATCH_MIN:
        outcome = Outcome.MATCHED
        reason = f"{pct}% of this text matches the story of a verified fundraiser."
    elif score >= NAME_MATCH_MIN and ratio is not None and ratio >= NAME_RATIO_MIN:
        outcome = Outcome.MATCHED
        reason = (
            f"{pct}% of this text matches a verified fundraiser's story, "
            f"and the name {name} agrees."
        )
    else:
        outcome = Outcome.NOT_MATCHED
        reason = NO_MATCH
    entry_id = story.entry_id if score >= NAME_MATCH_MIN else None
    agreed = name if ratio is not None and ratio >= NAME_RATIO_MIN else None
    return _signal(outcome, reason, entry_id, score, len(text), second, agreed, ratio)


def _signal(
    outcome: Outcome,
    reason: str,
    entry_id: str | None,
    score: float | None,
    chars: int,
    second: float | None = None,
    name: str | None = None,
    ratio: float | None = None,
) -> Signal:
    evidence: dict[str, EvidenceValue] = {
        "appeal_chars": chars,
        "best_score": round(score, 3) if score is not None else None,
        "second_score": round(second, 3) if second is not None else None,
        "name_matched": name,
        "name_ratio": round(ratio, 1) if ratio is not None else None,
        "threshold": MATCH_MIN,
    }
    return Signal(
        check=CheckName.STORY,
        outcome=outcome,
        reason=reason,
        entry_id=entry_id,
        score=round(score, 3) if score is not None else None,
        evidence=evidence,
    )
