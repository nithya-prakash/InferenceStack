package com.inferencestack.gateway.usage

import com.fasterxml.jackson.annotation.JsonProperty
import com.inferencestack.gateway.web.ApiException
import java.math.BigDecimal
import java.math.RoundingMode
import java.time.Instant

/** Body of GET /api/v1/usage: the calling key's own /api/v1/predict traffic in one time window. */
data class UsageReport(
    @get:JsonProperty("api_key_id") val apiKeyId: String,
    @get:JsonProperty("window_hours") val windowHours: Int,
    val from: Instant,
    val to: Instant,
    val requests: Requests,
    val cache: Cache,
    /** Error code to count, most frequent first; empty when nothing failed. */
    val errors: Map<String, Long>,
    @get:JsonProperty("latency_ms") val latencyMs: Latency,
)

data class Requests(
    val total: Long,
    val success: Long,
    @get:JsonProperty("client_error") val clientError: Long,
    @get:JsonProperty("server_error") val serverError: Long,
)

/** Same definition as the dbt mart: hits / successful requests, because only successes can come from the cache. */
data class Cache(
    val hits: Long,
    @get:JsonProperty("hit_rate") val hitRate: Double?,
)

/** Milliseconds, rounded to 0.01. Gateway: successful requests. Engine: requests the engine answered. Null if none. */
data class Latency(
    @get:JsonProperty("gateway_p50") val gatewayP50: Double?,
    @get:JsonProperty("gateway_p95") val gatewayP95: Double?,
    @get:JsonProperty("engine_p50") val engineP50: Double?,
    @get:JsonProperty("engine_p95") val engineP95: Double?,
)

object UsageWindow {
    const val DEFAULT_HOURS = 24
    const val MAX_HOURS = 168

    /** The `hours` query parameter: a whole number from 1 to 168 (one week), 24 when it is absent. */
    fun parseHours(raw: String?): Int {
        if (raw == null) return DEFAULT_HOURS
        val hours = raw.toIntOrNull()
        if (hours == null || hours !in 1..MAX_HOURS) {
            throw ApiException(400, "invalid_parameter", "hours must be a whole number from 1 to $MAX_HOURS")
        }
        return hours
    }
}

/** Cache hits per successful request, rounded to 4 decimals; null when nothing succeeded (no division by zero). */
fun hitRate(hits: Long, successes: Long): Double? =
    if (successes == 0L) null else round(hits.toDouble() / successes, 4)

internal fun round(value: Double, decimals: Int): Double =
    BigDecimal.valueOf(value).setScale(decimals, RoundingMode.HALF_UP).toDouble()
