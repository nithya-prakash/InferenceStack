# InferenceStack

**Why it exists:** A trained model only helps a factory once it answers quickly and reliably behind a secured API, and its results can be analysed later. InferenceStack builds that whole path for a visual defect check.

**Serve an industrial anomaly-detection model through a C++17 ONNX Runtime engine, a Java 21 Spring Boot gateway and PostgreSQL/dbt analytics, runnable with one Docker Compose command.** Model parity is tested against the PyTorch reference, with integration tests covering the serving stack end to end.

[![CI](https://github.com/nithya-prakash/InferenceStack/actions/workflows/ci.yml/badge.svg)](https://github.com/nithya-prakash/InferenceStack/actions/workflows/ci.yml) ![Python 3.12](https://img.shields.io/badge/Python-3.12-blue) ![Code: MIT](https://img.shields.io/badge/code-MIT-green) ![Model: non-commercial](https://img.shields.io/badge/model-non--commercial-orange)

![Demo](docs/demo.gif)

*Shows: real requests through gateway and engine (defective image, cache hit, good image, 401) and the Streamlit dashboard after 223 requests that replay MVTec `bottle` test images on a laptop. Does not show: a hosted deployment, real users, or time series (all requests landed in one hour).*

## Engineering Highlights

- **One owner per transformation:** resize in a Python utility; the engine only validates and decodes a 224x224 PNG; normalization and scoring live in the ONNX graph.
- **Engine:** fail-fast startup (a failed model load never reports ready), header-level PNG validation, 1 MiB limit, thread-safe shared session.
- **Gateway:** hashed API keys (constant-time compare), per-key rate limit, cache keyed on model version + image hash, timeouts mapped to 502/504, best-effort telemetry without keys or image bytes, and a per-key usage endpoint written in Kotlin.
- **Measured:** the benchmark exposed a ~40 ms server stall (fixed) and showed C++ is not faster than Python ORT for the model itself.
- **INT8:** an 8-bit version of the model makes the engine 2.5x faster in the Linux container (58.9 to 23.4 ms median) with the same AUROC; 1 of 83 test decisions changes.

## Results

Produced on 2026-10-09 by the scripts in the last column. The test split is MVTec AD's official `bottle` split (written by MVTec, not by me). Hardware: Apple M4, Docker VM with 10 CPUs.

| What was measured | Result | Size | Script |
|---|---|---|---|
| Image AUROC, `bottle` | **0.9873** | 83 images (63 defective, 20 good) | `model/build_model.py` |
| Recall / false-positive rate at threshold 18.30 | **0.889** (56/63) / **0.000** (0/20) | same | same |
| AUROC over all 15 categories (Python only) | mean **0.886**, lowest 0.724 (pill) | 1,725 images | `model/evaluate_all.py`, [per-category table](docs/CATEGORY_RESULTS.md) |
| ONNX vs PyTorch, max abs difference | 5.15e-05 (tolerance rtol 1e-4, atol 1e-3) | 6 synthetic images | `model/test_parity.py` |
| INT8 model: AUROC / recall / false-positive rate (threshold 18.26) | **0.9897** / **0.873** (55/63) / **0.000** (0/20) | 83 images | `model/quantize_int8.py` |
| INT8 vs float32 | 1 of 83 decisions changed; scores differ by 1.2% (median), 5.8% (largest) | same | same |
| INT8 on x86_64 (emulated) vs arm64 | same 83 decisions; scores up to 1.2% apart (float32: within 1e-6) | 83 + 42 images | `MODEL_VARIANT=int8 python model/test_parity.py` |
| C++ engine tests | 29/29 pass | 29 cases (4 for INT8) | `engine/Dockerfile --target test` |
| Gateway tests (real engine + PostgreSQL) | 41/41 pass | 18 unit (13 Kotlin) + 23 integration (9 Kotlin) | `gateway/run-tests.sh` |
| dbt build/tests; marts vs hand-computed values | 44/44 pass; 6/6 marts match | 16-row fixture | `analytics/scripts/verify.sh` |
| Compose end-to-end | passed | full stack | `scripts/e2e.sh` |
| Static analysis (CodeQL, default code-scanning queries) | 0 alerts | Java/Kotlin (26 + 5 files, real Maven build, 76 queries), C++ (58), Python (43), workflows (17) | `.github/workflows/security.yml` |
| Dependency, Dockerfile and secret scan (Trivy 0.77, HIGH/CRITICAL) | 50 findings before, 6 after; the 6 left need Spring Boot 4 | gateway `pom.xml`, `model/requirements.txt`, 4 Dockerfiles | same |

Latency in ms (mean / median / p95 / p99), 300 timed calls after 30 warm-up, 1 thread, single run ([method](benchmarks/README.md), `benchmarks/bench.py`):

| Where | What | Latency |
|---|---|---|
| Linux container | Python ORT, in-process | 58.1 / 57.8 / 59.6 / 61.6 |
| Linux container | C++ engine `Run()` only | 58.8 / 58.5 / 60.5 / 66.1 |
| Linux container | C++ engine HTTP end-to-end | 59.3 / 58.9 / 61.1 / 66.8 |
| macOS host | PyTorch / Python ORT, in-process | 26.7 / 26.2 / 30.3 / 33.1 and 28.5 / 28.4 / 29.3 / 29.7 |

Engine throughput 16.9 req/s (1 client), 51.5 req/s (4 clients); RSS about 54 MB idle, 97 MB after load.

Float32 vs INT8, same method, 3 runs each (ranges over the runs; [details](benchmarks/README.md#int8-model)):

| What | Float32 | INT8 |
|---|---|---|
| C++ engine `Run()` median, Linux container (ms) | 58.9 to 59.2 | **23.3 to 23.6** |
| C++ engine `Run()` p95 (ms) | 61.7 to 97.1 | 23.8 to 24.9 |
| Engine throughput, 1 / 4 clients (req/s) | 16.3 to 16.9 / 39.8 to 43.5 | 40.6 to 42.0 / 96.1 to 117.8 |
| Python ORT median, macOS host (ms) | 28.5 to 28.6 | 20.3 to 20.4 |
| ONNX file / engine RSS after load | 24.2 MB / 96 MB | 15.9 MB / 84 MB |

Gateway under load (locust, 60 s per row, closed loop, engine + gateway + PostgreSQL in Docker, single run; [method and limits](benchmarks/README.md#load-test-gateway)):

| Scenario | Users | Requests/s | p50 / p95 / p99 (ms) | Failed | Logged to PostgreSQL |
|---|---|---|---|---|---|
| Cached (6 repeated images) | 1 / 4 / 16 / 32 | 1,082 / 1,995 / 2,736 / 1,991 | 1/1/2, 2/3/4, 4/9/22, 9/38/99 | 0 | every request |
| Uncached (each request new) | 1 / 4 | 19.3 / 38.9 | 45/82/150, 99/130/160 | 0 | every request |
| Uncached | 16 / 32 | 38.2 / 41.0 | 200/480/5000, 210/5000/5100 | 71 / 298 (504 engine timeout) | every request |

The engine is the limit at about 40 requests/s. Past that, requests queue until the gateway's 5 s engine timeout and fail as 504: there is no queue limit that would reject early with 503.

**Honest reading**
- **Strong:** the full path is tested end to end and every number is reproducible with the listed commands. `bottle` is one of the better categories.
- **Weak:** accuracy varies a lot by category (pill 0.724, screw 0.757, hazelnut 0.777); the conservative threshold rule gives low recall on many (cable 0.000, pill 0.064); the `bottle` threshold comes from 42 images.
- **Cannot prove:** 83 images with 20 good ones do not show a true false-positive rate of 0. Parity tests show ONNX equals PyTorch, not that either is accurate. C++ is **not** faster than Python ORT for inference (58.8 vs 58.1 ms). INT8's AUROC of 0.9897 is not better than 0.9873: that gap is 3 of the 1,260 defective-good pairs ranked differently.
- **Not measured:** benchmarks on x86_64 hardware (INT8 speed depends on the CPU's 8-bit instructions); a load test from a separate client machine.

## Quickstart

Requires Docker with Compose v2 (about 8 GB for the Docker VM) and `python3`. No API key to obtain: the setup script generates a random local one. The first build takes several minutes.
```bash
./scripts/init-env.sh                 # writes a local, gitignored .env with random secrets
docker compose up -d --build --wait   # engine, gateway, postgres, dbt (one-shot), dashboard
set -a; . ./.env; set +a
curl -s -X POST -H "X-API-Key: $GATEWAY_API_KEY" -H 'Content-Type: image/png' \
     --data-binary @model/test_data/png/gradient.png localhost:8080/api/v1/predict
docker compose run --rm dbt build     # refresh the marts after new traffic
open http://localhost:8501            # dashboard; gateway is on :8080
docker compose down                   # add -v to delete the database volume
```
| Variable (`.env`, see `.env.example`) | Purpose |
|---|---|
| `POSTGRES_PASSWORD` | database password, used by gateway, dbt and dashboard |
| `GATEWAY_API_KEY` | the client key you send in `X-API-Key` (used by scripts and examples) |
| `GATEWAY_API_KEY_SHA256` | the only form the gateway sees (digest of the key) |
Other settings (timeouts, cache size/TTL, image size limit, rate limits) are environment variables listed in [gateway/README.md](gateway/README.md) and [engine/README.md](engine/README.md).

## How it works

![Architecture](docs/architecture.png)

<details><summary>Mermaid source</summary>

```mermaid
flowchart LR
    C["Client"] -->|"PNG + X-API-Key"| G["Java gateway :8080<br/>auth, rate limit, cache, validation"]
    G -->|"PNG"| E["C++ engine :8081<br/>ONNX Runtime"]
    E -->|"anomaly score"| G
    G -->|"telemetry rows"| P[("PostgreSQL 16")]
    P --> D["dbt: staging views and marts"]
    D --> S["Streamlit dashboard :8501"]
```
</details>

Stack: Python 3.12 / PyTorch 2.14.1 / ONNX 1.23.2; C++17 / ONNX Runtime 1.31.0 / cpp-httplib 0.18.3 / GoogleTest 1.15.2; Java 21 / Kotlin 1.9.25 / Spring Boot 3.5.16 / Bucket4j 8.17.0 / Caffeine / Flyway; PostgreSQL 16 / dbt-postgres 1.11.0 / Streamlit 1.65.0; Docker Compose, GitHub Actions. Model: PaDiM-style detector (frozen ResNet18 features + per-position Gaussian statistics), details in [model/MODEL_CARD.md](model/MODEL_CARD.md).

## Usage

| Flow | Command / endpoint |
|---|---|
| Predict | `POST /api/v1/predict`, header `X-API-Key`, `Content-Type: image/png`, body = 224x224 8-bit RGB PNG (max 1 MiB) -> `{request_id, anomaly_score, is_anomalous, threshold, model_version, cached, engine_inference_ms}` |
| Own usage | `GET /api/v1/usage?hours=24` (1 to 168), header `X-API-Key` -> the calling key's request counts, cache hit rate, errors by code, p50/p95 latency; written in Kotlin, details in [gateway/README.md](gateway/README.md) |
| Prepare your own image | `python model/prepare_image.py in.jpg out.png` (needs Pillow) |
| Serve the INT8 model | `ENGINE_MODEL_DIR=/app/model/artifacts_int8 docker compose up -d --wait`; responses then say `"model_version": "padim-bottle-v1-int8"`, so the gateway cache keeps the two apart |
| Health | gateway `GET /health/live`, `GET /health/ready` (engine + database); engine `GET /health` |
| Errors | `{"request_id","error":{"code","message"}}` with 400, 401, 413, 415, 422, 429, 502, 504 (table in [gateway/README.md](gateway/README.md)) |
| Fill the dashboard | `python3 analytics/scripts/generate_traffic.py --requests 150 --mix success=60,cache_hit=30,invalid=10 --key "$GATEWAY_API_KEY"`, then `docker compose run --rm dbt build`. To replay real images: `python analytics/scripts/prepare_replay_images.py` (needs `data/mvtec/bottle`), then add `--image-dir data/replay` (each real image is sent once; once all are used, repeats are served from the cache) |
| Metrics | six dbt marts: volume, latency percentiles, error rate, per-key daily requests, cache hit rate, outcomes; definitions in [analytics/README.md](analytics/README.md) |
| Database | table `request_log` (Flyway `V1__request_log.sql`, `V2__request_log_endpoint.sql`); no keys, headers or image bytes stored |

## Evaluation method

| Step | Detail |
|---|---|
| Data | MVTec AD (not committed): `bottle` has 209 good training images and an official test split of 83 (20 good, 63 defective). |
| Splits | seed 42: 167 images fit, 42 other good images calibrate the threshold (max score), the official test split is scored once. Other categories: calibration = 20% of training images. |
| Reproduce | `python model/build_model.py` (`bottle`), `python model/evaluate_all.py` (all 15), `python model/quantize_int8.py` (INT8, needs `data/mvtec/bottle`), `python model/test_parity.py` (needs only committed files) |
| Discarded | an earlier predictive-maintenance model (replaced before any serving code existed; in git history only); a first benchmark inflated by a missing TCP_NODELAY (fixed, re-measured); a first traffic run whose outage requests were served from cache (generator bug, fixed) |

## Feature status

| Feature | Status |
|---|---|
| ONNX export with in-graph normalization, parity tests | implemented, tested |
| INT8 model (ONNX Runtime static quantization), served by the same engine | implemented, tested, benchmarked on arm64 |
| C++ `/health` and `/predict`, PNG validation, fail-fast load | implemented, tested |
| Hashed API keys, per-key rate limit, cache with model-version invalidation | implemented, tested |
| Timeouts, error mapping, request ids, PostgreSQL telemetry | implemented, tested |
| Per-key usage endpoint in Kotlin (`GET /api/v1/usage`) | implemented, tested, run on the Compose stack |
| dbt staging + 6 marts, traffic generator, Streamlit dashboard | implemented, tested (fixture), run on simulated traffic |
| 15-category evaluation | implemented (Python only; only `bottle` is served) |
| Docker Compose stack, end-to-end script | implemented, run locally |
| Security workflow: CodeQL and Trivy on every push, pull request and weekly | implemented, both run locally with the same versions; first GitHub run pending |
| GitHub Actions | implemented; all 5 jobs passed on GitHub's x86_64 runners (run 37943194993, commit c0468aa) |

## Security scanning

`.github/workflows/security.yml` runs on every push, pull request and weekly, because new CVEs are published without any code change.

- **CodeQL** analyses Java and Kotlin (compiled with Maven, which Kotlin needs), C++, Python and the workflows, and uploads alerts to GitHub's Security tab.
- **Trivy** checks the gateway's Maven dependencies, `model/requirements.txt`, the Dockerfiles and the files for secrets. Its full report goes to the Security tab. A second run fails the job on any HIGH or CRITICAL finding that is not in `.trivyignore.yaml`, where each entry has a reason and an expiry date.

The first scan found 50 HIGH or CRITICAL findings and no CodeQL alerts. Fixed: Tomcat 10.1.55 → 10.1.63, Jackson 2.21.4 → 2.21.10 and pgjdbc 42.7.11 → 42.7.15 (pinned in `gateway/pom.xml`, all 41 gateway tests pass); Pillow 12.3.0 → 13.0.0 (parity test unchanged, 5.15e-05); the dbt and dashboard images now run as a non-root user (dbt 44/44, dashboard test passes). The 6 left are listed under Limitations.

## Limitations

- Served model covers one category; its test set is 83 images and its threshold uses 42 calibration images. Other categories are weaker (see Results); clean lab images only.
- INT8: the calibration settings and the threshold both come from the same 42 good images; recall drops from 0.889 to 0.873 (one defective image now passes). Its results differ slightly between CPUs (up to 1.2% between emulated x86_64 and arm64), so its tests allow 5%.
- Single-run benchmarks on one arm64 laptop (the INT8 comparison: 3 runs each, with other containers running on the same VM); no x86_64 benchmarks. The load test runs client and server on the same laptop. No decoder fuzzing. Trivy scans dependency files and Dockerfiles, not the built images.
- Gateway: API keys are bearer secrets and there is no TLS; rate limit and cache are per instance and reset on restart; a cache can serve old results after a model swap the gateway has not seen (until TTL); a failed telemetry insert loses that row.
- Analytics: marts are full-refresh; traffic is simulated (real MVTec images replayed, no real users); the dashboard has no auth and Compose uses one database user.
- Six known Spring CVEs remain (Spring Boot 3.5.16 and Spring 6.2.19 are the last open-source releases of their lines; fixes exist only in Spring Boot 4 / Spring 7). They show in GitHub's Security tab; the CI gate skips them via `.trivyignore.yaml` until 2027-03-31, then fails again.
- No hosted demo. Running in containers does not make this production-ready.

## Repository layout

```
model/       scorer (padim.py), build_model.py, quantize_int8.py, prepare_image.py, test_parity.py, MODEL_CARD.md, artifacts/ (ONNX + metadata),
             artifacts_int8/ (INT8 ONNX + metadata), test_data/ (synthetic PNGs, reference.json, reference_int8.json)
engine/      C++17 engine: src/, include/, tests/ (GoogleTest), third_party/ (stb), CMakeLists.txt, Dockerfile
gateway/     Spring Boot gateway: auth, ratelimit, cache, engine client, telemetry, web (Java); usage endpoint (Kotlin); tests; Flyway migrations; run-tests.sh
analytics/   dbt_project/ (staging, marts, tests), dashboard/ (Streamlit), scripts/ (verify.sh, generate_traffic.py), tests/ (fixture, expected values)
benchmarks/  bench.py, the locust load test and measured results
scripts/     init-env.sh, e2e.sh
docs/        demo.gif, INTERVIEW_GUIDE.md
.github/workflows/ci.yml   docker-compose.yml   .env.example   LICENSE
```

## Checks

| Check | Command |
|---|---|
| Model parity | `python model/test_parity.py`, INT8: `MODEL_VARIANT=int8 python model/test_parity.py` |
| C++ engine | `docker build -f engine/Dockerfile --target test -t t . && docker run --rm t` |
| Gateway | `gateway/run-tests.sh` |
| Analytics | `analytics/scripts/verify.sh` |
| Whole stack | `scripts/e2e.sh` |
No formatter, linter or type checker is configured. CI (`.github/workflows/ci.yml`) runs model parity, engine tests, gateway tests, analytics verify, then Compose end-to-end.

## Roadmap

Serve more MVTec categories with per-category thresholds, add a shared rate limit/cache, TLS and key rotation.

## License

Code: [MIT](LICENSE). The trained models in `model/artifacts/` and `model/artifacts_int8/` are derived from MVTec AD (CC BY-NC-SA 4.0): **non-commercial use only**. The ResNet18 ImageNet weights (torchvision `IMAGENET1K_V1`) are embedded in that file; torchvision's code is BSD-licensed, but its metadata states no license for the weights and the ImageNet data has its own terms. I have not verified those terms, so review them before any use beyond personal or portfolio purposes. See [model/MODEL_CARD.md](model/MODEL_CARD.md).
