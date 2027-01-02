"""The load test's image helpers: unique bytes, valid PNGs, unchanged pixels."""

import hashlib
import io
import random
import time
from types import SimpleNamespace

import pytest
from PIL import Image

from locustfile import REFERENCE_PNGS, SIZE, pacing, random_png, unique_png, with_text_chunk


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


def fresh_user():  # the two fields locust's User sets up for paced wait times
    return SimpleNamespace(_cp_last_run=time.perf_counter(), _cp_last_wait_time=0)


def test_pacing_is_a_closed_loop_by_default(monkeypatch):
    monkeypatch.delenv("LOAD_TEST_RPS_PER_USER", raising=False)
    assert pacing()(fresh_user()) == 0


def test_pacing_caps_each_user_at_the_given_rate(monkeypatch):
    monkeypatch.setenv("LOAD_TEST_RPS_PER_USER", "10")
    wait = pacing()
    assert 0.09 < wait(fresh_user()) <= 0.1  # a request that took no time waits out the rest of 1/10 s


@pytest.mark.parametrize("value", ["0", "-5", "ten"])
def test_pacing_rejects_bad_rates(monkeypatch, value):
    monkeypatch.setenv("LOAD_TEST_RPS_PER_USER", value)
    with pytest.raises(ValueError):
        pacing()
