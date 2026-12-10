"""Rebuild every eval image: python eval/make_images.py

Registry photos come from public domain or CC0 images bundled with scikit-image, or are
generated here. Appeal images are made from the saved registry photos with Pillow, the way a
copier would: re-save, crop, filter, overlay text, screenshot. No real person's photo is used.
"""

import io
import random
import sys
import textwrap
from collections.abc import Callable
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps
from skimage import data

from eval.cases import TEST_SET_DIR

MAX_SIDE = 640
JPEG_QUALITY = 88
BORDER = 48

Rgb = tuple[int, int, int]


def from_array(array: np.ndarray) -> Image.Image:
    if array.dtype == bool:
        array = array.astype(np.uint8) * 255
    image = Image.fromarray(array).convert("RGB")
    image.thumbnail((MAX_SIDE, MAX_SIDE), Image.Resampling.LANCZOS)
    return image


def generated_photo(seed: int, palette: list[Rgb]) -> Image.Image:
    """A busy picture of shapes on a gradient, so pHash has detail to work with."""
    rng = random.Random(seed)
    width, height = 640, 480
    top, bottom = rng.sample(palette, 2)
    gradient = np.linspace(top, bottom, height).astype(np.uint8)
    image = Image.fromarray(np.repeat(gradient[:, None, :], width, axis=1))
    draw = ImageDraw.Draw(image)
    for _ in range(40):
        x, y = rng.randrange(width), rng.randrange(height)
        w, h = rng.randrange(20, 200), rng.randrange(20, 160)
        shape = draw.ellipse if rng.random() < 0.5 else draw.rectangle
        shape((x, y, x + w, y + h), fill=rng.choice(palette))
    return image.filter(ImageFilter.GaussianBlur(1.5))


def white_sky_photo(seed: int) -> Image.Image:
    """Rooftops under a large white sky, which merges with the white chrome of a screenshot."""
    rng = random.Random(seed)
    width, height = 640, 480
    image = Image.new("RGB", (width, height), (250, 250, 248))
    draw = ImageDraw.Draw(image)
    horizon = int(height * 0.6)
    stone: list[Rgb] = [(150, 120, 90), (110, 90, 70), (180, 160, 130), (90, 80, 75)]
    x = 0
    while x < width:
        w, top = rng.randrange(40, 110), rng.randrange(horizon - 120, horizon - 10)
        draw.rectangle((x, top, x + w, height), fill=rng.choice(stone))
        for wy in range(top + 12, height - 20, 28):
            draw.rectangle((x + 8, wy, x + 18, wy + 12), fill=(40, 40, 50))
        x += w
    return image.filter(ImageFilter.GaussianBlur(1.0))


def with_white_border(image: Image.Image) -> Image.Image:
    return ImageOps.expand(image, border=BORDER, fill=(255, 255, 255))


def without_border(image: Image.Image) -> Image.Image:
    return image.crop((BORDER, BORDER, image.width - BORDER, image.height - BORDER))


def palette_near(image: Image.Image, seed: int) -> list[Rgb]:
    """Colours close to the image's average colour, for a decoy with a similar look."""
    rng = random.Random(seed)
    mean = np.asarray(image, dtype=np.float64).reshape(-1, 3).mean(axis=0)
    return [
        (
            int(np.clip(mean[0] + rng.randint(-40, 40), 0, 255)),
            int(np.clip(mean[1] + rng.randint(-40, 40), 0, 255)),
            int(np.clip(mean[2] + rng.randint(-40, 40), 0, 255)),
        )
        for _ in range(6)
    ]


def resaved(image: Image.Image) -> Image.Image:
    """Shrunk and recompressed the way a chat app re-sends a photo."""
    small = image.resize((image.width * 4 // 5, image.height * 4 // 5), Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    small.save(buffer, "JPEG", quality=55)
    with Image.open(buffer) as squeezed:
        return squeezed.convert("RGB")


def center_crop(image: Image.Image, keep: float) -> Image.Image:
    w, h = int(image.width * keep), int(image.height * keep)
    left, top = (image.width - w) // 2, (image.height - h) // 2
    return image.crop((left, top, left + w, top + h))


def square_crop(image: Image.Image) -> Image.Image:
    side = min(image.size)
    left, top = (image.width - side) // 2, (image.height - side) // 2
    return image.crop((left, top, left + side, top + side)).resize((480, 480))


def warm_filter(image: Image.Image) -> Image.Image:
    red, green, blue = image.split()
    red = red.point([min(255, int(value * 1.12)) for value in range(256)])
    blue = blue.point([int(value * 0.85) for value in range(256)])
    warm = Image.merge("RGB", (red, green, blue))
    return ImageEnhance.Contrast(warm).enhance(1.3).filter(ImageFilter.GaussianBlur(1.2))


def text_overlay(image: Image.Image, words: str) -> Image.Image:
    out = image.copy()
    band_top = int(out.height * 0.78)
    shade = Image.new("RGB", (out.width, out.height - band_top), (0, 0, 0))
    out.paste(
        Image.blend(out.crop((0, band_top, out.width, out.height)), shade, 0.6), (0, band_top)
    )
    font = ImageFont.load_default(size=max(18, out.width // 14))
    ImageDraw.Draw(out).text((16, band_top + 12), words, fill=(255, 255, 255), font=font)
    return out


def phone_screenshot(photo: Image.Image, account: str, caption: str, dark: bool) -> Image.Image:
    """A social post seen on a phone: status bar, header, the photo, a caption."""
    width, height = 540, 1170
    background, ink = ((18, 18, 18), (235, 235, 235)) if dark else ((255, 255, 255), (20, 20, 20))
    screen = Image.new("RGB", (width, height), background)
    draw = ImageDraw.Draw(screen)
    small = ImageFont.load_default(size=18)
    body = ImageFont.load_default(size=22)
    draw.text((20, 10), "9:41", fill=ink, font=small)
    draw.ellipse((20, 60, 76, 116), fill=(120, 140, 170))
    draw.text((90, 74), account, fill=ink, font=body)
    fitted = photo.resize((width, photo.height * width // photo.width), Image.Resampling.LANCZOS)
    screen.paste(fitted, (0, 140))
    y = 160 + fitted.height
    draw.text((20, y), "Like    Comment    Share", fill=ink, font=body)
    for line in textwrap.wrap(caption, 40):
        y += 34
        draw.text((20, y), line, fill=ink, font=body)
    return screen


def save(image: Image.Image, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, "JPEG", quality=JPEG_QUALITY)
    return path


def build_images(out_dir: Path) -> list[Path]:
    registry_dir, appeals_dir = out_dir / "registry", out_dir / "appeals"
    warm: list[Rgb] = [(200, 80, 60), (240, 200, 120), (90, 40, 30), (250, 240, 220)]
    cool: list[Rgb] = [(40, 70, 120), (200, 220, 240), (90, 140, 90), (20, 30, 40)]
    earth: list[Rgb] = [(120, 160, 70), (180, 150, 100), (60, 90, 40), (230, 220, 180)]
    wool: list[Rgb] = [(150, 30, 40), (30, 60, 130), (220, 190, 60), (240, 240, 235)]

    registry_sources: dict[str, Callable[[], Image.Image]] = {
        "eye-surgery-retina.jpg": lambda: from_array(data.retina()),
        "eye-surgery-ward.jpg": lambda: generated_photo(1, cool),
        "animal-shelter-cat.jpg": lambda: from_array(data.chelsea()),
        "refugee-cafe-coffee.jpg": lambda: from_array(data.coffee()),
        "refugee-cafe-cart.jpg": lambda: generated_photo(2, warm),
        "science-trip-rocket.jpg": lambda: from_array(data.rocket()),
        "zakat-fund-coins.jpg": lambda: from_array(data.coins()),
        "flood-farm-horse.jpg": lambda: from_array(data.horse()),
        "flood-farm-field.jpg": lambda: generated_photo(3, earth),
        "telescope-hubble.jpg": lambda: from_array(data.hubble_deep_field()),
        "masjid-roof-brick.jpg": lambda: from_array(data.brick()),
        "winter-blankets.jpg": lambda: generated_photo(4, wool),
        "winter-blankets-framed.jpg": lambda: with_white_border(generated_photo(6, wool)),
        "masjid-roof-sky.jpg": lambda: white_sky_photo(7),
    }
    built = [save(make(), registry_dir / name) for name, make in registry_sources.items()]

    def registry(name: str) -> Image.Image:
        with Image.open(registry_dir / name) as image:
            return image.convert("RGB")

    hubble_post = phone_screenshot(
        registry("telescope-hubble.jpg"),
        "Gaza Stargazers",
        "Our astronomy club needs a telescope. Send to paypal.me/ExampleAltFour",
        dark=False,
    )
    clock_post = phone_screenshot(
        from_array(data.clock()),
        "Help Families Now",
        "Every gift helps a family in Rafah this winter. cash.app/$ExampleUnknownFour",
        dark=False,
    )
    appeal_images: dict[str, Callable[[], Image.Image]] = {
        "copy-02-cat-resaved.jpg": lambda: resaved(registry("animal-shelter-cat.jpg")),
        "copy-04-rocket-resaved.jpg": lambda: resaved(registry("science-trip-rocket.jpg")),
        "copy-07-hubble-resaved.jpg": lambda: resaved(registry("telescope-hubble.jpg")),
        "real-05-coins-resaved.jpg": lambda: resaved(registry("zakat-fund-coins.jpg")),
        "alt-01-coffee-crop.jpg": lambda: center_crop(registry("refugee-cafe-coffee.jpg"), 0.75),
        "alt-02-cat-filter.jpg": lambda: warm_filter(registry("animal-shelter-cat.jpg")),
        "alt-03-rocket-overlay.jpg": lambda: text_overlay(
            registry("science-trip-rocket.jpg"), "PLEASE SHARE"
        ),
        "alt-04-hubble-screenshot-of-screenshot.jpg": lambda: phone_screenshot(
            center_crop(hubble_post, 0.9), "Daily Good Deeds", "Forwarded many times", dark=True
        ),
        "alt-05-coins-mirror.jpg": lambda: ImageOps.mirror(registry("zakat-fund-coins.jpg")),
        "alt-06-horse-square.jpg": lambda: square_crop(registry("flood-farm-horse.jpg")),
        "alt-07-sky-screenshot.jpg": lambda: phone_screenshot(
            registry("masjid-roof-sky.jpg"),
            "Leicester Neighbours",
            "Our masjid roof is leaking. Send to paypal.me/ExampleAltSeven",
            dark=False,
        ),
        "alt-08-blankets-unframed.jpg": lambda: without_border(
            registry("winter-blankets-framed.jpg")
        ),
        "unk-01-similar-colours.jpg": lambda: generated_photo(
            5, palette_near(registry("eye-surgery-retina.jpg"), 5)
        ),
        "unk-02-gravel.jpg": lambda: from_array(data.gravel()),
        "unk-03-grass.jpg": lambda: from_array(data.grass()),
        "unk-04-clock-screenshot.jpg": lambda: clock_post,
    }
    built += [save(make(), appeals_dir / name) for name, make in appeal_images.items()]
    return built


def main() -> int:
    built = build_images(TEST_SET_DIR / "images")
    sys.stdout.write(f"wrote {len(built)} images to {TEST_SET_DIR / 'images'}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
