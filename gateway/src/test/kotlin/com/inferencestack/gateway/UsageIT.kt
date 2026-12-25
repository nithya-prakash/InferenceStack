package com.inferencestack.gateway

import com.fasterxml.jackson.databind.JsonNode
import com.inferencestack.gateway.TestSupport.KEY_A
import com.inferencestack.gateway.TestSupport.KEY_B
import com.inferencestack.gateway.TestSupport.png
import org.assertj.core.api.Assertions.assertThat
import org.junit.jupiter.api.BeforeEach
import org.junit.jupiter.api.Test
import org.junit.jupiter.params.ParameterizedTest
import org.junit.jupiter.params.provider.ValueSource
import org.springframework.beans.factory.annotation.Autowired
import org.springframework.boot.test.context.SpringBootTest
import org.springframework.boot.test.web.server.LocalServerPort
import org.springframework.jdbc.core.JdbcTemplate
import org.springframework.test.context.DynamicPropertyRegistry
import org.springframework.test.context.DynamicPropertySource
import java.net.URI
import java.net.http.HttpRequest
import java.net.http.HttpResponse
import java.sql.Timestamp
import java.time.Duration
import java.time.Instant
import java.util.UUID

/** GET /api/v1/usage with the real Java filters, real PostgreSQL and a FakeEngine (same setup as the Java *IT tests). */
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)
class UsageIT {
    @LocalServerPort
    private var port = 0

    @Autowired
    private lateinit var jdbc: JdbcTemplate

    companion object {
        private val engine = FakeEngine()

        @JvmStatic
        @DynamicPropertySource
        fun props(r: DynamicPropertyRegistry) {
            TestSupport.databaseProps(r)
            TestSupport.keyProps(r, 1000, 1000)
            r.add("gateway.engine.url") { engine.url() }
        }
    }

    @BeforeEach
    fun cleanState() {
        engine.reset()
        jdbc.update("TRUNCATE request_log")
    }

    @Test
    fun `each key sees only its own prediction traffic`() {
        predict(KEY_A, png(201), expect = 200)
        predict(KEY_A, png(202), expect = 200)
        predict(KEY_A, png(201), expect = 200)                       // same bytes again: served from the cache
        predict(KEY_A, "not a png".toByteArray(), expect = 400)      // not_png
        engine.mode = FakeEngine.Mode.HTTP_500
        predict(KEY_A, png(203), expect = 502)                       // engine_error
        engine.mode = FakeEngine.Mode.OK
        predict(KEY_B, png(204), expect = 200)
        awaitRows(6)

        val a = usageJson(KEY_A)
        assertThat(a.at("/api_key_id").asText()).isEqualTo("client-a")
        assertThat(a.at("/window_hours").asInt()).isEqualTo(24)
        assertThat(counts(a.at("/requests")))
            .isEqualTo(mapOf("total" to 5L, "success" to 3L, "client_error" to 1L, "server_error" to 1L))
        assertThat(a.at("/cache/hits").asLong()).isEqualTo(1)
        assertThat(a.at("/cache/hit_rate").asDouble()).isEqualTo(0.3333)
        assertThat(counts(a.at("/errors")).toList()).containsExactly("engine_error" to 1L, "not_png" to 1L)
        assertThat(a.at("/latency_ms/engine_p50").asDouble()).isEqualTo(1.5)  // the FakeEngine always reports 1.5 ms
        assertThat(a.at("/latency_ms/engine_p95").asDouble()).isEqualTo(1.5)
        assertThat(a.at("/latency_ms/gateway_p95").asDouble()).isPositive()

        val b = usageJson(KEY_B)
        assertThat(b.at("/api_key_id").asText()).isEqualTo("client-b")
        assertThat(counts(b.at("/requests")))
            .isEqualTo(mapOf("total" to 1L, "success" to 1L, "client_error" to 0L, "server_error" to 0L))
        assertThat(b.at("/cache/hits").asLong()).isZero()
        assertThat(b.at("/errors").size()).isZero()
    }

    @Test
    fun `hours picks the window and an empty window reports null instead of zero`() {
        val now = Instant.now()
        insertPrediction("client-a", now.minus(Duration.ofHours(2)))
        insertPrediction("client-a", now.minus(Duration.ofHours(30)))
        insertPrediction("client-a", now.minus(Duration.ofHours(200)))  // older than the 168 h maximum

        assertThat(usageJson(KEY_A).at("/requests/total").asLong()).isEqualTo(1)  // default: 24 h
        assertThat(usageJson(KEY_A, "?hours=48").at("/requests/total").asLong()).isEqualTo(2)
        val week = usageJson(KEY_A, "?hours=168")
        assertThat(week.at("/requests/total").asLong()).isEqualTo(2)
        assertThat(Duration.between(Instant.parse(week.at("/from").asText()), Instant.parse(week.at("/to").asText())))
            .isEqualTo(Duration.ofHours(168))

        val empty = usageJson(KEY_A, "?hours=1")
        assertThat(empty.at("/requests/total").asLong()).isZero()
        assertThat(empty.at("/cache/hit_rate").isNull).isTrue()
        assertThat(empty.at("/latency_ms/gateway_p50").isNull).isTrue()
        assertThat(empty.at("/latency_ms/engine_p95").isNull).isTrue()
    }

    @Test
    fun `usage calls are logged under their own endpoint and never counted as predictions`() {
        predict(KEY_A, png(205), expect = 200)
        awaitRows(1)
        assertThat(usageJson(KEY_A).at("/requests/total").asLong()).isEqualTo(1)
        awaitRows(2)
        assertThat(usageJson(KEY_A).at("/requests/total").asLong()).isEqualTo(1)
        awaitRows(3)
        assertThat(jdbc.queryForList("SELECT endpoint FROM request_log ORDER BY id", String::class.java))
            .containsExactly("/api/v1/predict", "/api/v1/usage", "/api/v1/usage")
    }

    @ParameterizedTest
    @ValueSource(strings = ["?hours=0", "?hours=169", "?hours=abc", "?hours=", "?hours=1.5"])
    fun `a bad hours value gets the gateway's usual 400 body`(query: String) {
        val r = usage(KEY_A, query)
        assertThat(r.statusCode()).isEqualTo(400)
        val body = TestSupport.json(r)
        assertThat(body.at("/error/code").asText()).isEqualTo("invalid_parameter")
        assertThat(body.at("/request_id").asText()).isEqualTo(r.headers().firstValue("X-Request-Id").orElseThrow())
    }

    @Test
    fun `no key or an unknown key gets 401`() {
        for (key in listOf(null, "not-a-real-key")) {
            val r = usage(key)
            assertThat(r.statusCode()).isEqualTo(401)
            assertThat(TestSupport.json(r).at("/error/code").asText()).isEqualTo("unauthorized")
        }
    }

    private fun predict(key: String, body: ByteArray, expect: Int) {
        assertThat(TestSupport.post(port, key, "image/png", body).statusCode()).isEqualTo(expect)
    }

    private fun usage(key: String?, query: String = ""): HttpResponse<String> {
        val request = HttpRequest.newBuilder(URI.create("http://localhost:$port/api/v1/usage$query")).GET()
        key?.let { request.header("X-API-Key", it) }
        return TestSupport.HTTP.send(request.build(), HttpResponse.BodyHandlers.ofString())
    }

    private fun usageJson(key: String, query: String = ""): JsonNode {
        val r = usage(key, query)
        assertThat(r.statusCode()).isEqualTo(200)
        return TestSupport.json(r)
    }

    private fun counts(node: JsonNode): Map<String, Long> =
        node.properties().associate { (name, value) -> name to value.asLong() }

    private fun rowCount(): Long =
        jdbc.queryForObject("SELECT count(*) FROM request_log", Long::class.javaObjectType) ?: 0

    /** Telemetry is written just before the response is released, so wait briefly for each row. */
    private fun awaitRows(expected: Int) {
        repeat(40) {
            if (rowCount() >= expected) return
            Thread.sleep(50)
        }
        assertThat(rowCount()).isEqualTo(expected.toLong())
    }

    private fun insertPrediction(keyId: String, at: Instant) {
        jdbc.update(
            """INSERT INTO request_log (request_id, received_at, api_key_id, http_status, outcome, cache_hit,
                                        gateway_latency_ms, engine_latency_ms, model_version, image_bytes, endpoint)
               VALUES (?, ?, ?, 200, 'success', FALSE, 5.0, 1.5, 'fake-v1', 1000, '/api/v1/predict')""",
            UUID.randomUUID(), Timestamp.from(at), keyId,
        )
    }
}
