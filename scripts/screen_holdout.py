"""Held-out check for screen_photo (planner A's review of #15, the E46 rule applied to images).

Builds a phone-screenshot copy of photos that are not in eval/test_set and compares each copy
with every original, with and without the screen variant. No download: the photos are
scikit-image's bundled samples and the two demo registry photos. Four originals have a pale
sky: camera's own, and three built here by adding a near-white sky above a photo.

Run from the repo root: uv run python -m scripts.screen_holdout
"""

import sys
from pathlib import Path

import numpy as np
import skimage
from PIL import Image, ImageDraw

from app.checks.clip import Embedder, Vector, load_embedder
from app.checks.image import _appeal_shapes, prepare, screen_photo
from app.registry.loader import DATA_DIR
from app.shared.config import CLIP_MODEL_PATH

SAMPLES = Path(skimage.__file__).parent / "data"
PLAIN = ["camera", "cell", "ihc", "moon", "page", "text"]
WITH_SKY = ["astronaut", "motorcycle_left", "clock_motion"]
DEMO = ["demo-surgery-fund-1.jpg", "demo-water-well-1.jpg"]
SCREEN = (1080, 2340)


def with_pale_sky(img: Image.Image) -> Image.Image:
    sky = Image.new("RGB", (img.width, img.height // 2), (247, 248, 250))
    tall = Image.new("RGB", (img.width, img.height + sky.height))
    tall.paste(sky, (0, 0))
    tall.paste(img, (0, sky.height))
    return tall


def originals() -> dict[str, Image.Image]:
    found = {name: Image.open(SAMPLES / f"{name}.png").convert("RGB") for name in PLAIN}
    for name in WITH_SKY:
        found[f"{name}+sky"] = with_pale_sky(Image.open(SAMPLES / f"{name}.png").convert("RGB"))
    for name in DEMO:
        found[name] = Image.open(DATA_DIR / "images" / name).convert("RGB")
    return found


def screenshot(photo: Image.Image) -> Image.Image:
    """A white phone screen: status bar, a post header, the photo, text rows and a nav bar."""
    screen = Image.new("RGB", SCREEN, "white")
    draw = ImageDraw.Draw(screen)
    draw.text((40, 30), "9:41", fill="black", font_size=36)
    draw.ellipse((40, 120, 150, 230), fill=(120, 140, 170))
    draw.text((180, 150), "Neighbours helping neighbours", fill="black", font_size=40)
    shown = photo.resize((SCREEN[0], round(photo.height * SCREEN[0] / photo.width)))
    screen.paste(shown, (0, 280))
    below = 280 + shown.height + 40
    for row, line in enumerate(
        [
            "Like    Comment    Share",
            "Please help, every bit counts.",
            "Send to paypal.me/ExampleHeldOut",
        ]
    ):
        draw.text((40, below + row * 70), line, fill="black", font_size=40)
    draw.rectangle((0, SCREEN[1] - 140, SCREEN[0], SCREEN[1]), fill=(242, 242, 242))
    return screen


def appeal_vectors(embed: Embedder, img: Image.Image, screen: bool) -> list[Vector]:
    prepared = prepare(img)
    shapes = _appeal_shapes(prepared)
    vectors = [embed(shape) for variant, shape in shapes.items() if variant in ("full", "band")]
    cut = screen_photo(prepared) if screen else None
    return vectors + ([embed(cut)] if cut is not None else [])


def main() -> int:
    embed = load_embedder(CLIP_MODEL_PATH)
    if embed is None:
        raise SystemExit("CLIP model missing: run uv run python -m scripts.fetch_clip_model")
    photos = originals()
    stored = {name: embed(prepare(img)) for name, img in photos.items()}
    out = sys.stdout
    out.write("| Copy | Own, without | Own, with | Best other, without | Best other, with |\n")
    out.write("|---|---|---|---|---|\n")
    for name, img in photos.items():
        own: list[float] = []
        other: list[float] = []
        for screen in (False, True):
            vectors = appeal_vectors(embed, screenshot(img), screen)
            scores = {
                key: max(float(np.dot(v, vec)) for v in vectors) for key, vec in stored.items()
            }
            own.append(scores.pop(name))
            other.append(max(scores.values()))
        cells = [name, *(f"{score:.3f}" for score in (*own, *other))]
        out.write("| " + " | ".join(cells) + " |\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
