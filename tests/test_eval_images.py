from pathlib import Path

import numpy as np
from PIL import Image

from eval.cases import TEST_SET_DIR
from eval.make_images import build_images

COMMITTED = TEST_SET_DIR / "images"


def pixels(path: Path) -> np.ndarray:
    with Image.open(path) as image:
        return np.asarray(image.convert("RGB"), dtype=np.int16)


def test_regenerated_images_match_the_committed_ones(tmp_path: Path) -> None:
    built = build_images(tmp_path)

    built_names = sorted(str(path.relative_to(tmp_path)) for path in built)
    committed_names = sorted(str(path.relative_to(COMMITTED)) for path in COMMITTED.rglob("*.jpg"))
    assert built_names == committed_names
    for path in built:
        fresh = pixels(path)
        kept = pixels(COMMITTED / path.relative_to(tmp_path))
        assert fresh.shape == kept.shape, path.name
        assert float(np.abs(fresh - kept).mean()) < 1.0, path.name
