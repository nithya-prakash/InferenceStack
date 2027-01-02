# Benchmarks (Phase 1)

Measured 2026-10-09 on one machine: Apple M4 (macOS 15.7, arm64), 16 GB. Docker Desktop VM: 10 CPUs, 7.75 GiB, Linux 6.12 aarch64.
Software: Python 3.12.14/3.12.15, torch 2.14.1, onnxruntime 1.31.0 (Python wheel and C++ release), engine built Release with g++ (Ubuntu 24.04).
Method: same input every call (`model/test_data/png/noise_seed7.png`), 30 warm-up calls, then 300 timed calls, 1 intra-op thread everywhere,
`time.perf_counter` in Python and `steady_clock` around `Session::Run` in C++. Single run per row (no repeats), so differences of a few percent are noise.

| Where | What | mean | median | p95 | p99 (ms) |
|---|---|---|---|---|---|
| macOS host | PyTorch (in-process, model call only) | 26.7 | 26.2 | 30.3 | 33.1 |
| macOS host | Python onnxruntime (in-process) | 28.5 | 28.4 | 29.3 | 29.7 |
| Linux container | Python onnxruntime (in-process) | 58.1 | 57.8 | 59.6 | 61.6 |
| Linux container | C++ engine, `inference_ms` (Run() only) | 58.8 | 58.5 | 60.5 | 66.1 |
| Linux container | C++ engine HTTP end-to-end (Python client, same network namespace) | 59.3 | 58.9 | 61.1 | 66.8 |

Throughput (C++ engine, 10 s, keep-alive clients, 1 intra-op thread per request): 1 client 16.9 req/s, 4 clients 51.5 req/s (client is Python threads, so the client may limit the high end).
Memory: engine process RSS 53.8 MB idle after startup, 97.4 MB after the benchmark (peak = current, `/proc/1/status`); Python ORT process RSS 103 MB after its run.

## What this does and doesn't show
- C++ and Python onnxruntime are the **same runtime** on the **same model**, so raw inference time is the same (58.8 vs 58.1 ms). C++ gives no speedup here; its value is a small, dependency-free server and low per-request overhead (PNG decode + HTTP + JSON cost about 0.5 ms).
- ORT was not faster than PyTorch on the macOS host with 1 thread (28.5 vs 26.7 ms). No speedup claim is made.
- Host vs container numbers are not comparable (the container runs inside a Linux VM, about 2x slower here). PyTorch was not run in the container.
- PyTorch timing refits the model from the dataset (same seed as `build_model.py`), so `data/mvtec/bottle` is required for `torch` mode.
- One input, one machine, a single run, CPU only, loopback networking.
- Bug found by this benchmark: before `set_tcp_nodelay(true)`, HTTP end-to-end was 99 ms vs 59 ms inference, a ~40 ms Nagle/delayed-ACK stall in the server. Fixed.

## Reproduce
```bash
.venv/bin/python benchmarks/bench.py torch        # host, needs data/
.venv/bin/python benchmarks/bench.py ort          # host
docker build -f engine/Dockerfile --target runtime -t is-engine . && docker run -d --name is-engine -p 8081:8081 is-engine
docker run --rm -v "$PWD":/w:ro --network container:is-engine python:3.12-slim sh -c \
  'pip install -q onnxruntime==1.31.0 numpy pillow && python -B /w/benchmarks/bench.py http && python -B /w/benchmarks/bench.py ort'
docker exec is-engine grep -E "VmRSS|VmHWM" /proc/1/status
```

## INT8 model

Float32 (`model/artifacts`) against INT8 (`model/artifacts_int8`, made by `model/quantize_int8.py`), same machine and method as above, 3 runs of
each. The engine was started with `ENGINE_MODEL_DIR` set to one model at a time. Other containers were running on the same Docker VM during all runs.

| Where | What | Float32 median, runs 1/2/3 (ms) | INT8 median, runs 1/2/3 (ms) |
|---|---|---|---|
| Linux container | C++ engine `Run()` only | 58.9 / 58.9 / 59.2 (p95 61.7 / 66.0 / 97.1) | 23.3 / 23.4 / 23.6 (p95 23.8 / 24.9 / 24.3) |
| Linux container | C++ engine HTTP end-to-end | 59.4 / 59.4 / 59.8 | 23.8 / 23.9 / 24.1 |
| Linux container | Python onnxruntime (in-process) | 58.5 / 58.5 / 59.5 | 23.6 / 23.7 / 23.6 |
| macOS host | Python onnxruntime (in-process) | 28.5 / 28.6 / 28.6 | 20.4 / 20.4 / 20.3 |

Throughput (req/s), 1 client: float32 16.9 / 16.3 / 16.5, INT8 42.0 / 40.6 / 40.7. 4 clients: float32 43.5 / 42.7 / 39.8, INT8 117.8 / 96.1 / 106.5.
Engine RSS after a run: float32 96 MB, INT8 84 MB. Model file: 24.2 MB vs 15.9 MB (the float32 statistics after the backbone stay float32).

What it shows:
- **2.5x faster in the Linux container, 1.4x on the macOS host,** for the same runtime and input. The host was already about 2x faster than the container for float32, so INT8 gains less there.
- C++ and Python onnxruntime are still equal per call (23.4 vs 23.6 ms): the gain comes from the model, not from the language.
- The engine's scores for the INT8 model equal the Python reference exactly on these 6 images (Linux arm64 vs macOS arm64).
- Not shown: x86_64 (8-bit speed depends on the CPU's instructions), batch sizes above 1, more than one input image, accuracy on other categories.

Reproduce (after the steps above, with `is-engine` built from this commit):
```bash
docker run -d --name is-engine-int8 -e ENGINE_MODEL_DIR=/app/model/artifacts_int8 is-engine
docker run --rm -v "$PWD":/w:ro --network container:is-engine-int8 python:3.12-slim sh -c \
  'pip install -q onnxruntime==1.31.0 numpy pillow && python -B /w/benchmarks/bench.py http && python -B /w/benchmarks/bench.py ort --model /w/model/artifacts_int8/padim_bottle.onnx'
```

## Load test (gateway)

`locustfile.py` sends `POST /api/v1/predict` through the whole stack: API-key check, rate limit, cache, engine call, one `request_log` row per request. Two scenarios, run one at a time:
- **Cached:** the six reference PNGs, so after the first round every request is a cache hit. This measures the gateway's own cost.
- **Uncached:** every request has new bytes, so every request reaches the C++ engine. To keep the client fast, it reuses 32 random 224x224 images and adds a PNG `tEXt` chunk with a counter: the gateway's cache key (SHA-256 of the bytes) changes, while the engine's decoder ignores the chunk. Checked: a tagged image gets `cached: false` and the same score as the plain one.

Method: Apple M4 (10 cores, 16 GB), Docker VM with 10 CPUs and 7.75 GiB, engine with 2 intra-op threads. Locust 2.48 runs on the same laptop as one process, closed loop (no wait between requests). Each scenario gets a 10 s warm-up, then 60 s per user count. The key's rate limit is raised for the run (`compose.load.yml`), and that file's own project name keeps the test away from the normal stack's database. Before and after each run, `request_log` rows are counted.

| Scenario | Users | Requests/s | p50 / p95 / p99 (ms) | Failed | Logged |
|---|---|---|---|---|---|
| Cached | 1 | 1,082 | 1 / 1 / 2 | 0 | 64,355 / 64,355 |
| Cached | 4 | 1,995 | 2 / 3 / 4 | 0 | 118,547 / 118,547 |
| Cached | 16 | 2,736 | 4 / 9 / 22 | 0 | 162,594 / 162,594 |
| Cached | 32 | 1,991 | 9 / 38 / 99 | 0 | 117,756 / 117,756 |
| Uncached | 1 | 19.3 | 45 / 82 / 150 | 0 | 1,147 / 1,147 |
| Uncached | 4 | 38.9 | 99 / 130 / 160 | 0 | 2,315 / 2,315 |
| Uncached | 16 | 38.2 | 200 / 480 / 5,000 | 71 × 504 | 2,447 / 2,447 |
| Uncached | 32 | 41.0 | 210 / 5,000 / 5,100 | 298 × 504 | 2,561 / 2,561 |

What it shows:
- **The engine is the bottleneck,** at about 40 requests/s through the gateway. More users only add queueing: at 16 and 32 users some requests wait past the gateway's 5 s engine read timeout and fail with 504 `engine_timeout`. There is no queue limit or early 503, so overload shows up as slow failures.
- **Telemetry kept up:** every request, failed ones included, has its `request_log` row, up to 2,736 requests/s.
- **The client limits the cached numbers at 16 to 32 users.** A 30 s check at 32 users gave 2,784 requests/s with one locust process and 3,380 with four. The 32-user row above (1,991) is lower than that same setting later, so run-to-run spread at this level is large.
- **Cache misses are not coalesced.** That 30 s check ran right after the uncached runs, which had pushed about 8,000 new images through the 1,000-entry cache. Its first 4 seconds had 23 × 504 on the six "cached" images: they were no longer cached, and concurrent misses for the same image each call the engine.

Limits: one run per row, one laptop running both client and server, loopback networking, one model. Not a capacity figure for any real deployment.

```bash
python3 -m venv .venv-load && .venv-load/bin/pip install -r benchmarks/requirements-load.txt
./scripts/init-env.sh
docker compose -f docker-compose.yml -f benchmarks/compose.load.yml up -d --build --wait postgres engine gateway
set -a; . ./.env; set +a
.venv-load/bin/python benchmarks/run_load.py --users 1 4 16 32 --seconds 60
docker compose -f docker-compose.yml -f benchmarks/compose.load.yml down -v
```
CI runs the image-helper tests (`benchmarks/test_locustfile.py`) and, inside `scripts/e2e.sh`, a 10 s smoke run with 2 uncached users, each paced to at most 10 requests/s (`LOAD_TEST_RPS_PER_USER`, so it stays under the key's rate limit on any machine), that fails on any error.
