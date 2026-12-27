"""The load test's image helpers: unique bytes, valid PNGs, unchanged pixels."""

import hashlib
import io
import random

from PIL import Image

from locustfile import REFERENCE_PNGS, SIZE, random_png, unique_png, with_text_chunk


def pixels(png: bytes) -> tuple:
    image = Image.open(io.BytesIO(png))
    image.load()
    return image.size, image.mode, image.tobytes()


def test_random_png_is_a_224_rgb_image_under_the_size_limit():
    png = random_png(random.Random(1))
    assert pixels(png)[:2] == ((SIZE, SIZE), "RGB")
    assert len(png) < 1024 * 1024


def test_text_chunk_changes_the_bytes_but_not_the_pixels():
    png = REFERENCE_PNGS[0].read_bytes()
    tagged = with_text_chunk(png, "42")
    assert tagged != png and tagged.startswith(b"\x89PNG\r\n\x1a\n")
    assert pixels(tagged) == pixels(png)  # Pillow checks the chunk CRC while decoding


def test_every_unique_png_has_a_different_hash():
    hashes = {hashlib.sha256(unique_png()).hexdigest() for _ in range(100)}
    assert len(hashes) == 100
