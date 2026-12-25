# Gateway (Spring Boot 3.5.16, Java 21 and Kotlin 1.9.25)

`POST /api/v1/predict` (header `X-API-Key`, `Content-Type: image/png`, body = 224x224 RGB PNG, max 1 MiB) -> `{request_id, anomaly_score, is_anomalous, threshold, model_version, cached, engine_inference_ms?}`.
`GET /health/live` (process up), `GET /health/ready` (engine `/health` + database `SELECT 1`; 503 if either is down). Every response to /api/** has `X-Request-Id`.
Errors are always `{"request_id", "error": {"code", "message"}}`:

| Status | code | When |
|---|---|---|
| 400 | `empty_body`, `not_png`, `invalid_parameter` | body empty / not a PNG / bad `hours` on `/api/v1/usage` |
| 401 | `unauthorized` | missing or unknown key |
| 413 | `payload_too_large` | over `gateway.max-image-bytes` |
| 415 | `unsupported_media_type` | Content-Type is not image/png |
| 422 | `wrong_dimensions`, `unsupported_channels`, `unsupported_bit_depth`, `engine_rejected` | image violates the model contract |
| 429 | `rate_limited` | key over its limit (`Retry-After` header) |
| 502 | `engine_unavailable`, `engine_error` | engine unreachable / 5xx / invalid response |
| 504 | `engine_timeout` | engine slower than `gateway.engine.read-timeout` |

Request path: logging filter (request id, timing, telemetry) -> API-key filter (auth, rate limit) -> controller (read bounded body, PNG header check, cache lookup, engine call).

## `GET /api/v1/usage` (Kotlin)
The calling key's own `/api/v1/predict` traffic over the last `hours` (whole hours, 1 to 168, default 24). It is written in Kotlin (`src/main/kotlin/com/inferencestack/gateway/usage/`, 3 files) next to the Java code, in the same Maven build: `kotlinc` compiles first (it reads the Java sources too), then `javac`.

Real output from the full Docker Compose stack with the real C++ engine, after 8 predictions: the 6 test PNGs, one of them again (a cache hit), and one file that is not a PNG. The `from`/`to` timestamps are shortened here; they are ISO-8601 UTC, `hours` apart.
```json
{
  "api_key_id": "local-client", "window_hours": 24, "from": "...", "to": "...",
  "requests": {"total": 8, "success": 7, "client_error": 1, "server_error": 0},
  "cache": {"hits": 1, "hit_rate": 0.1429},
  "errors": {"not_png": 1},
  "latency_ms": {"gateway_p50": 34.29, "gateway_p95": 222.21, "engine_p50": 30.95, "engine_p95": 43.8}
}
```
A bad `hours` value gets 400 `invalid_parameter` and a missing or unknown key gets 401, both in the usual error body. On the same stack, the dbt marts counted the same 8 predictions with the same cache hit rate (0.1429), and left out the 3 usage calls.

- **Isolation:** the key id comes from the Java `ApiKeyFilter`, which has already authenticated the key and applied its rate limit. There is no parameter for choosing a key, so a client only ever sees its own numbers (tested with two keys).
- **Definitions:** the same as the dbt marts. Cache hit rate = hits / successful requests. Gateway latency covers successful requests; engine latency covers requests the engine answered (`percentile_cont` skips the NULLs of cache hits and failures). Anything with nothing to measure is `null`, not 0.
- **Consistent numbers:** the two queries (totals, errors by code) run in one read-only REPEATABLE READ transaction, so both see the same rows.
- **Telemetry change:** `request_log` had no endpoint column because predict was the only endpoint. Usage calls are logged like every `/api/**` request, so `V2__request_log_endpoint.sql` adds `endpoint` (existing rows get `/api/v1/predict`) and dbt staging keeps only predictions. The analytics fixture has a usage row to prove it.
- **Kotlin in this feature:** data classes for the JSON body, nullable types (`Double?`) for values that can be missing, `toIntOrNull()` and ranges for input checks, extension functions on `ResultSet`, SAM conversion for Spring's `RowMapper`, and `companion object` + `@JvmStatic` for the test's `@DynamicPropertySource`. `-Xjsr305=strict` turns Spring's `@Nullable` annotations into real Kotlin nullability; the `spring` compiler plugin opens Spring-annotated classes so the `@Transactional` proxy works.
- **Limits:** the numbers come from best-effort telemetry, so a request whose log write failed is missing. The window uses the gateway's clock. There is no admin view across keys, by design. Each usage call counts against the key's rate limit, and results are not cached, so frequent polling queries the database each time (bounded by the rate limit and the `(api_key_id, received_at)` index).

## Run the tests (Docker only; no local JDK/Maven needed)
```bash
gateway/run-tests.sh      # PostgreSQL 16 + real C++ engine + Maven, on a temporary Docker network
```
`mvn test` runs the unit tests; `mvn verify` also runs `*IT` integration tests (need `TEST_DB_URL`, optional `REAL_ENGINE_URL`).
Result: **41/41 pass**: 18 unit (5 Java, 13 Kotlin in `UsageWindowTest`) and 23 integration (14 Java, 9 Kotlin in `UsageIT`).
Testcontainers was not used: the script starts PostgreSQL on a Docker network instead, which also works unchanged as a CI service container.

## Run locally
```bash
docker build -f engine/Dockerfile --target runtime -t is-engine . && docker build -t is-gateway gateway/
docker network create is-net
docker run -d --name pg --network is-net -e POSTGRES_PASSWORD=pw -e POSTGRES_DB=inferencestack postgres:16
docker run -d --name engine --network is-net is-engine
docker run -d --name gw --network is-net -p 8080:8080 -e SPRING_PROFILES_ACTIVE=dev -e DB_URL=jdbc:postgresql://pg:5432/inferencestack \
  -e DB_USER=postgres -e DB_PASSWORD=pw -e ENGINE_URL=http://engine:8081 is-gateway
curl -s -X POST -H 'X-API-Key: dev-local-key-not-a-secret' -H 'Content-Type: image/png' --data-binary @model/test_data/png/noise_seed7.png localhost:8080/api/v1/predict
```
The `dev` profile enables one public, throwaway key (`dev-local-key-not-a-secret`). Never use it outside local development.

## Configuration (environment)
`DB_URL`, `DB_USER`, `DB_PASSWORD`, `ENGINE_URL`, and API keys as `GATEWAY_API_KEYS_0_ID`, `GATEWAY_API_KEYS_0_SHA256` (hex SHA-256 of the key: `printf '%s' "$KEY" | shasum -a 256`), `GATEWAY_API_KEYS_0_REQUESTS_PER_MINUTE`, then `_1_...`. The app refuses to start with no keys or malformed key config.
Other settings are in `application.yml` (`gateway.engine.*-timeout`, `gateway.cache.ttl/max-size`, `gateway.max-image-bytes`).

## Design decisions and limitations
- **Auth:** only SHA-256 digests are configured; comparison is `MessageDigest.isEqual` over all keys with no early exit. Plain API keys are bearer secrets: anyone who captures one can use it, so production needs TLS (not provided here), key rotation and revocation, which this version lacks. SHA-256 (not bcrypt) is fine only because keys are long random strings.
- **Rate limiting:** Bucket4j token bucket per key id, **in memory, per gateway instance**: not shared across instances, reset on restart. Unauthenticated requests are not rate limited.
- **Cache:** Caffeine, **per instance**, key = model version + SHA-256 of the exact PNG bytes, TTL and max size configurable, only successful engine results are stored. The engine's reported model version (every response and every `/health/ready` probe) is compared with the current one; a change drops the whole cache. A model swap that the gateway never observes (cache hits only, no readiness probe) keeps serving old entries until TTL, so keep TTL short or probe readiness. The same image encoded differently is a different key.
- **Telemetry:** one `request_log` row per /api/** request (Flyway `V1__request_log.sql`; `V2__request_log_endpoint.sql` adds the `endpoint` column), parameterized insert, written synchronously after the response is produced. **Best effort:** if the insert fails, the client still gets its answer, the error is logged with the request id and counted, and that row is lost (no retry queue). No keys, headers or image bytes are stored; the key *id* is stored (NULL for unauthenticated requests).
- **Not done:** TLS, key rotation, distributed rate limit/cache, async or batched telemetry, metrics endpoint, retries to the engine (a failed call is reported, not retried).
