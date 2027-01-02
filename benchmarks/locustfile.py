"""Load test of the gateway's POST /api/v1/predict with locust. Two user classes, run one at a time:

  CachedUser    the six reference PNGs, so after the first round every call is a cache hit: this
                measures the gateway itself (key check, rate limit, cache lookup, telemetry write).
  UncachedUser  every request is unique, so every call goes through to the C++ engine.

Unique requests reuse 32 random 224x224 images and add a tEXt chunk with a counter. The gateway's
cache key is the SHA-256 of the exact bytes, so each request misses the cache, while the engine's
decoder (stb_image) skips the chunk and runs the model on the same pixels. That keeps the client
from spending its CPU on PNG encoding.

    GATEWAY_API_KEY=... locust -f benchmarks/locustfile.py --headless -H http://localhost:8080 \\
        -u 16 -r 16 -t 60s UncachedUser

Users run a closed loop by default. LOAD_TEST_RPS_PER_USER=N caps each user at N requests per second instead
(the CI smoke run uses it, so how many requests it sends does not depend on how fast the machine is).
"""

import io
import itertools
import os
import random
import struct
import zlib
from pathlib import Path

from locust import FastHttpUser, constant, constant_throughput, task

SIZE = 224
REFERENCE_PNGS = sorted((Path(__file__).resolve().parents[1] / "model/test_data/png").glob("*.png"))


def random_png(rng: random.Random) -> bytes:
    """A 224x224 8-bit RGB PNG of random noise (about 150 KB, under the 1 MiB limit)."""
    from PIL import Image

    image = Image.frombytes("RGB", (SIZE, SIZE), rng.randbytes(SIZE * SIZE * 3))
    out = io.BytesIO()
    image.save(out, format="PNG", compress_level=1)
    return out.getvalue()


def with_text_chunk(png: bytes, text: str) -> bytes:
    """The same PNG with a tEXt chunk inserted before IEND: different bytes, identical pixels."""
    assert png[-12:-8] == b"\x00\x00\x00\x00" and png[-8:-4] == b"IEND", "not a PNG ending in IEND"
    body = b"tEXt" + b"loadtest\x00" + text.encode("ascii")
    chunk = struct.pack(">I", len(body) - 4) + body + struct.pack(">I", zlib.crc32(body))
    return png[:-12] + chunk + png[-12:]


_counter = itertools.count()
_bases: list[bytes] = []


def unique_png() -> bytes:
    if not _bases:
        rng = random.Random(7)
        _bases.extend(random_png(rng) for _ in range(32))
    n = next(_counter)
    return with_text_chunk(_bases[n % len(_bases)], f"{os.getpid()}-{n}")


def pacing():
    """Closed loop (each user sends its next request as soon as one returns) unless LOAD_TEST_RPS_PER_USER is set."""
    value = os.environ.get("LOAD_TEST_RPS_PER_USER", "")
    if not value:
        return constant(0)
    rps = float(value)
    if not rps > 0:
        raise ValueError(f"LOAD_TEST_RPS_PER_USER must be a positive number, got {value!r}")
    return constant_throughput(rps)


class _PredictUser(FastHttpUser):
    abstract = True
    wait_time = pacing()

    def predict(self, body: bytes, name: str) -> None:
        headers = {"Content-Type": "image/png", "X-API-Key": os.environ["GATEWAY_API_KEY"]}
        with self.client.post("/api/v1/predict", data=body, headers=headers, name=name,
                              catch_response=True) as r:
            if r.status_code != 200:
                r.failure(f"HTTP {r.status_code}")


class CachedUser(_PredictUser):
    images = [p.read_bytes() for p in REFERENCE_PNGS]

    @task
    def cached(self) -> None:
        self.predict(random.choice(self.images), "predict (cached)")


class UncachedUser(_PredictUser):
    @task
    def uncached(self) -> None:
        self.predict(unique_png(), "predict (uncached)")
