"""C1 photo match with pHash. Spec: planner A plan section 2; thresholds E12, outcomes E19."""

from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path
from typing import Literal

import imagehash
import numpy as np
from numpy.typing import NDArray
from PIL import Image, ImageChops, ImageOps, ImageStat, UnidentifiedImageError

from app.checks.clip import (
    CLIP_ALONE_MIN,
    CLIP_WITH_WEAK_PHASH_MIN,
    EMBED_ERRORS,
    ClipPair,
    Embedder,
    IndexedVector,
    Vector,
    best_pair,
    clip_pairs,
)
from app.checks.signals import CheckName, EvidenceValue, Outcome, Signal
from app.extract.schema import Extracted
from app.registry.models import PhashVariant, RegistryEntry
from app.shared.logging import get_logger

log = get_logger("checks.image")

AppealVariant = Literal["full", "trimmed", "band", "mirror"]

STRONG_MAX = 6
WEAK_MAX = 10
HASH_BITS = 64
MAX_SIDE = 1024
MAX_PIXELS = 50_000_000
JPEG_DRAFT = (2048, 2048)
MIN_STDDEV = 10.0
TRIM_TOLERANCE = 12
TRIM_MIN_AREA = 0.30
BAND_WIDTH = 256
CHROME_SHARE = 0.6
CHROME_LEVELS = 8
BAND_GAP = 3
BAND_MIN_SHARE = 0.25
# A screenshot row is page when this share of it sits within PAGE_LEVELS of the page colour.
PAGE_LEVELS = 2
# Phone screenshots are tall (about 2 to 1); photos and their crops are not cut by screen_photo.
SCREEN_MIN_RATIO = 1.5
FLAT_HASHES = ("0" * 16, "f" * 16)
TRIM_TABLE = [255 if level > TRIM_TOLERANCE else 0 for level in range(256)]


@dataclass(frozen=True)
class IndexedHash:
    entry_id: str
    image_ref: str
    variant: PhashVariant
    hash: imagehash.ImageHash


@dataclass(frozen=True)
class ImageIndex:
    hashes: tuple[IndexedHash, ...]
    vectors: tuple[IndexedVector, ...] = ()

    def without(self, entry_ids: Collection[str]) -> "ImageIndex":
        return ImageIndex(
            tuple(item for item in self.hashes if item.entry_id not in entry_ids),
            tuple(item for item in self.vectors if item.entry_id not in entry_ids),
        )


@dataclass(frozen=True)
class _AppealImage:
    hashes: dict[AppealVariant, imagehash.ImageHash]
    vectors: dict[str, Vector]


@dataclass(frozen=True)
class _Pair:
    distance: int
    item: IndexedHash
    appeal_index: int
    appeal_variant: AppealVariant

    def sort_key(self) -> tuple[int, str, str, int]:
        return (self.distance, self.item.entry_id, self.item.image_ref, self.appeal_index)


def prepare(img: Image.Image) -> Image.Image:
    """Same steps for appeal and registry photos: upright, no transparency, at most 1024 px."""
    img = ImageOps.exif_transpose(img)
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        flat = Image.new("RGB", rgba.size, "white")
        flat.paste(rgba, mask=rgba.getchannel("A"))
        img = flat
    img = img.convert("RGB")
    img.thumbnail((MAX_SIDE, MAX_SIDE), Image.Resampling.LANCZOS)
    return img


def _phash(img: Image.Image) -> imagehash.ImageHash | None:
    """None for nearly flat images, whose hash sits close to every other flat image."""
    if ImageStat.Stat(img.convert("L")).stddev[0] < MIN_STDDEV:
        return None
    hashed = imagehash.phash(img)
    return None if str(hashed) in FLAT_HASHES else hashed


def _centre_crop(img: Image.Image, ratio_w: int, ratio_h: int) -> Image.Image:
    width, height = img.size
    crop_w = min(width, height * ratio_w // ratio_h)
    crop_h = min(height, width * ratio_h // ratio_w)
    left, top = (width - crop_w) // 2, (height - crop_h) // 2
    return img.crop((left, top, left + crop_w, top + crop_h))


def _trimmed(img: Image.Image) -> Image.Image | None:
    corner = img.getpixel((0, 0))
    diff = ImageChops.difference(img, Image.new("RGB", img.size, corner)).convert("L")
    box = diff.point(TRIM_TABLE).getbbox()
    if box is None or box == (0, 0, *img.size):
        return None
    area = (box[2] - box[0]) * (box[3] - box[1])
    return img.crop(box) if area >= TRIM_MIN_AREA * img.width * img.height else None


def _photo_lines(gray: NDArray[np.uint8]) -> NDArray[np.bool_]:
    """True for each row that looks like photo, not app chrome (a flat row with some text)."""
    shares = np.empty(gray.shape[0])
    for row, levels in enumerate(gray):
        counts = np.bincount(levels, minlength=256)
        mode = int(counts.argmax())
        near = counts[max(0, mode - CHROME_LEVELS) : mode + CHROME_LEVELS + 1].sum()
        shares[row] = near / gray.shape[1]
    return shares < CHROME_SHARE


def _longest_run(lines: NDArray[np.bool_]) -> tuple[int, int] | None:
    """The longest run of True after closing gaps of BAND_GAP or fewer lines."""
    closed = lines.copy()
    true_at = np.flatnonzero(lines)
    for before, after in pairwise(true_at):
        if 1 < after - before <= BAND_GAP + 1:
            closed[before:after] = True
    best: tuple[int, int] | None = None
    start: int | None = None
    for i, value in enumerate([*closed.tolist(), False]):
        if value and start is None:
            start = i
        elif not value and start is not None:
            if best is None or i - start > best[1] - best[0]:
                best = (start, i)
            start = None
    if best is None or best[1] - best[0] < BAND_MIN_SHARE * len(lines):
        return None
    return best


def _band(img: Image.Image) -> Image.Image | None:
    """Cut the photo out of a screenshot of a social post."""
    scale = BAND_WIDTH / img.width
    small = img.convert("L").resize((BAND_WIDTH, max(1, round(img.height * scale))))
    gray: NDArray[np.uint8] = np.asarray(small, dtype=np.uint8)
    rows = _longest_run(_photo_lines(gray))
    if rows is None:
        return None
    cols = _longest_run(_photo_lines(gray[rows[0] : rows[1]].T.copy())) or (0, BAND_WIDTH)
    box = (cols[0], rows[0], cols[1], rows[1])
    if box == (0, 0, BAND_WIDTH, gray.shape[0]):
        return None
    left, top, right, bottom = (round(edge / scale) for edge in box)
    return img.crop((left, top, right, bottom))


def screen_photo(img: Image.Image) -> Image.Image | None:
    """The photo in a screenshot, for CLIP only: the longest run of rows that are not page.

    _band treats any flat row as app chrome, so a white sky on a white page is lost there.
    Here a row is page only when it is mostly the page's own colour, the commonest level in
    the picture. A pale sky a few levels off white stays with the photo (eval case alt-07).
    """
    if img.height < SCREEN_MIN_RATIO * img.width:
        return None
    scale = BAND_WIDTH / img.width
    small = img.convert("L").resize((BAND_WIDTH, max(1, round(img.height * scale))))
    gray: NDArray[np.uint8] = np.asarray(small, dtype=np.uint8)
    page = int(np.bincount(gray.ravel(), minlength=256).argmax())
    near_page = np.abs(gray.astype(np.int16) - page) <= PAGE_LEVELS
    rows = _longest_run(near_page.mean(axis=1) < CHROME_SHARE)
    if rows is None or rows == (0, gray.shape[0]):
        return None
    return img.crop((0, round(rows[0] / scale), img.width, round(rows[1] / scale)))


def _registry_shapes(img: Image.Image) -> dict[PhashVariant, Image.Image]:
    return {"full": img, "square": _centre_crop(img, 1, 1), "portrait": _centre_crop(img, 4, 5)}


def _appeal_shapes(img: Image.Image) -> dict[AppealVariant, Image.Image]:
    makers: dict[AppealVariant, Callable[[Image.Image], Image.Image | None]] = {
        "full": lambda full: full,
        "trimmed": _trimmed,
        "band": _band,
        "mirror": ImageOps.mirror,
    }
    shapes: dict[AppealVariant, Image.Image] = {}
    for variant, make in makers.items():
        shape = make(img)
        if shape is not None:
            shapes[variant] = shape
    return shapes


def _hash_shapes[V: str](shapes: dict[V, Image.Image]) -> dict[V, imagehash.ImageHash]:
    hashed: dict[V, imagehash.ImageHash] = {}
    for variant, shape in shapes.items():
        h = _phash(shape)
        if h is not None:
            hashed[variant] = h
    return hashed


def hash_appeal_image(img: Image.Image) -> dict[AppealVariant, imagehash.ImageHash]:
    return _hash_shapes(_appeal_shapes(prepare(img)))


def _registry_hashes(img: Image.Image) -> dict[PhashVariant, imagehash.ImageHash]:
    return _hash_shapes(_registry_shapes(prepare(img)))


def hash_registry_photo(img: Image.Image) -> dict[PhashVariant, str]:
    """The `phashes` stored for a real registry photo (E20)."""
    return {variant: str(h) for variant, h in _registry_hashes(img).items()}


def build_image_index(
    entries: Sequence[RegistryEntry], base_dir: Path, embed: Embedder | None = None
) -> ImageIndex:
    """Run once at boot. Image paths are relative to base_dir."""
    items: list[IndexedHash] = []
    vectors: list[IndexedVector] = []
    for entry in entries:
        for image in entry.images:
            ref = image.path or str(image.source_url)
            hashes: dict[PhashVariant, imagehash.ImageHash] = {}
            if image.path is not None:
                with Image.open(base_dir / image.path) as img:
                    prepared = prepare(img)
                hashes = _hash_shapes(_registry_shapes(prepared))
                if embed is not None:
                    try:
                        vectors.append(IndexedVector(entry.id, ref, embed(prepared)))
                    except EMBED_ERRORS:
                        log.warning("CLIP could not embed %s; it keeps its pHashes only.", ref)
            elif embed is not None and image.clip_vec is not None:
                stored = np.array(image.clip_vec, dtype=np.float32)
                vectors.append(IndexedVector(entry.id, ref, stored))
            for variant, hex_hash in image.phashes.items():
                hashes[variant] = imagehash.hex_to_hash(hex_hash)
            items.extend(IndexedHash(entry.id, ref, v, h) for v, h in hashes.items())
    return ImageIndex(tuple(items), tuple(vectors))


def _read_files(paths: Sequence[str], embed: Embedder | None) -> list[_AppealImage]:
    read: list[_AppealImage] = []
    for i, path in enumerate(paths):
        try:
            with Image.open(path) as img:
                read.append(_read_capped(img, embed, i))
        except (UnidentifiedImageError, Image.DecompressionBombError, OSError):
            read.append(_AppealImage({}, {}))
    return read


def _read_capped(img: Image.Image, embed: Embedder | None, i: int) -> _AppealImage:
    """Image.open reads only the header, so the size check runs before any decoding (E41)."""
    if img.width * img.height > MAX_PIXELS:
        return _AppealImage({}, {})
    img.draft("RGB", JPEG_DRAFT)
    prepared = prepare(img)
    shapes = _appeal_shapes(prepared)
    hashes = _hash_shapes(shapes)
    if not hashes or embed is None:
        return _AppealImage(hashes, {})
    try:
        vectors = {v: embed(shape) for v, shape in shapes.items() if v in ("full", "band")}
        screen = screen_photo(prepared)
        if screen is not None:
            vectors["screen"] = embed(screen)
    except EMBED_ERRORS:
        log.warning("CLIP could not embed appeal photo %d; it is checked with pHash only.", i)
        vectors = {}
    return _AppealImage(hashes, dict(vectors))


def check_image(extracted: Extracted, index: ImageIndex, embed: Embedder | None = None) -> Signal:
    """pHash first; CLIP, when an embedder is given, catches crops and edits (E12, E18, E19)."""
    if not extracted.image_paths:
        return _signal(Outcome.NO_INPUT, "The appeal has no photo.", None, 0, 0)
    read = _read_files(extracted.image_paths, embed)
    unreadable = sum(not image.hashes for image in read)
    checked = len(read) - unreadable
    if not checked:
        reason = "The photos could not be read or carry too little detail to compare."
        return _signal(Outcome.NO_INPUT, reason, None, checked, unreadable)
    pairs = [
        _Pair(int(appeal_hash - item.hash), item, i, variant)
        for i, image in enumerate(read)
        for variant, appeal_hash in image.hashes.items()
        for item in index.hashes
    ]
    best = min(pairs, key=_Pair.sort_key, default=None)
    clips = clip_pairs([image.vectors for image in read], index.vectors)
    strength = _strength(best)
    if best is not None and strength == "strong":
        reason = (
            "A photo matches a verified fundraiser photo "
            f"(pHash distance {best.distance} of {HASH_BITS})."
        )
        support = best_pair(clips, best.item.entry_id)
        return _signal(Outcome.MATCHED, reason, best, checked, unreadable, clip=support)
    alone = best_pair(clips)
    if alone is not None and alone.cosine >= CLIP_ALONE_MIN:
        return _clip_match(alone, pairs, checked, unreadable)
    weak = sorted((p for p in pairs if _strength(p) == "weak"), key=_Pair.sort_key)
    for pair in weak:
        support = best_pair(clips, pair.item.entry_id)
        if support is not None and support.cosine >= CLIP_WITH_WEAK_PHASH_MIN:
            return _clip_match(support, pairs, checked, unreadable)
    if best is not None and strength == "weak":
        reason = (
            "A photo is somewhat similar to a verified fundraiser photo "
            f"(distance {best.distance} of {HASH_BITS}), which is not enough on its own."
        )
        return _signal(Outcome.NOT_MATCHED, reason, best, checked, unreadable, clip=alone)
    reason = "No verified fundraiser photo is close to these photos."
    return _signal(Outcome.NOT_MATCHED, reason, best, checked, unreadable, entry=False, clip=alone)


def _clip_match(clip: ClipPair, pairs: list[_Pair], checked: int, unreadable: int) -> Signal:
    """The pHash fields come from the CLIP entry's own best pHash pair, if it has one."""
    reason = (
        "A photo shows the same picture as a verified fundraiser photo, "
        f"possibly cropped or edited ({round(clip.cosine * 100)}% similar)."
    )
    own = [p for p in pairs if p.item.entry_id == clip.item.entry_id]
    best = min(own, key=_Pair.sort_key, default=None)
    signal = _signal(Outcome.MATCHED, reason, best, checked, unreadable, clip=clip)
    evidence = signal.evidence | {
        "appeal_image_index": clip.appeal_index,
        "appeal_variant": clip.appeal_variant,
        "registry_image": clip.item.image_ref,
        "registry_variant": "full",
    }
    return signal.model_copy(
        update={
            "entry_id": clip.item.entry_id,
            "score": round(clip.cosine, 3),
            "evidence": evidence,
        }
    )


def _strength(best: _Pair | None) -> str:
    if best is None or best.distance > WEAK_MAX:
        return "none"
    return "strong" if best.distance <= STRONG_MAX else "weak"


def _signal(
    outcome: Outcome,
    reason: str,
    best: _Pair | None,
    checked: int,
    unreadable: int,
    entry: bool = True,
    clip: ClipPair | None = None,
) -> Signal:
    evidence: dict[str, EvidenceValue] = {
        "phash_distance": best.distance if best else None,
        "phash_strength": _strength(best),
        "appeal_image_index": best.appeal_index if best else None,
        "appeal_variant": best.appeal_variant if best else None,
        "registry_image": best.item.image_ref if best else None,
        "registry_variant": best.item.variant if best else None,
        "images_checked": checked,
        "images_unreadable": unreadable,
        "clip_cosine": round(clip.cosine, 4) if clip else None,
    }
    return Signal(
        check=CheckName.IMAGE,
        outcome=outcome,
        reason=reason,
        entry_id=best.item.entry_id if best and entry else None,
        score=round(1 - best.distance / HASH_BITS, 3) if best else None,
        evidence=evidence,
    )
