package com.inferencestack.gateway.usage

import org.springframework.jdbc.core.JdbcTemplate
import org.springframework.jdbc.core.RowMapper
import org.springframework.stereotype.Repository
import org.springframework.transaction.annotation.Isolation
import org.springframework.transaction.annotation.Transactional
import java.sql.ResultSet
import java.sql.Timestamp
import java.time.Duration
import java.time.Instant

/**
 * Reads one key's rows from request_log, the table the Java RequestLoggingFilter writes. Only /api/v1/predict rows
 * count, with the same definitions as the dbt marts. The existing (api_key_id, received_at) index serves the filter.
 */
@Repository
class UsageRepository(private val jdbc: JdbcTemplate) {

    /** Both queries run in one REPEATABLE READ transaction, so the totals and the error breakdown see the same rows. */
    @Transactional(readOnly = true, isolation = Isolation.REPEATABLE_READ)
    fun report(apiKeyId: String, hours: Int): UsageReport {
        val to = Instant.now()
        val from = to.minus(Duration.ofHours(hours.toLong()))
        val args = arrayOf<Any>(apiKeyId, Timestamp.from(from), Timestamp.from(to))
        val totals = jdbc.queryForObject(TOTALS, RowMapper { rs, _ -> rs.toTotals() }, *args)
            ?: error("an aggregate query without GROUP BY always returns one row")
        val errors = jdbc.query(ERRORS, RowMapper { rs, _ -> rs.getString("error_category") to rs.getLong("n") }, *args)
        return UsageReport(apiKeyId, hours, from, to, totals.requests, totals.cache, errors.toMap(), totals.latency)
    }

    private companion object {
        const val WINDOW = "api_key_id = ? AND received_at >= ? AND received_at <= ? AND endpoint = '/api/v1/predict'"

        // percentile_cont ignores NULLs, so the engine percentiles only use requests the engine actually answered
        // (cache hits and failures have no engine_latency_ms).
        const val TOTALS = """
            SELECT count(*)                                         AS total,
                   count(*) FILTER (WHERE outcome = 'success')      AS success,
                   count(*) FILTER (WHERE outcome = 'client_error') AS client_error,
                   count(*) FILTER (WHERE outcome = 'server_error') AS server_error,
                   count(*) FILTER (WHERE cache_hit)                AS cache_hits,
                   percentile_cont(0.50) WITHIN GROUP (ORDER BY gateway_latency_ms) FILTER (WHERE outcome = 'success') AS gateway_p50,
                   percentile_cont(0.95) WITHIN GROUP (ORDER BY gateway_latency_ms) FILTER (WHERE outcome = 'success') AS gateway_p95,
                   percentile_cont(0.50) WITHIN GROUP (ORDER BY engine_latency_ms)  AS engine_p50,
                   percentile_cont(0.95) WITHIN GROUP (ORDER BY engine_latency_ms)  AS engine_p95
            FROM request_log
            WHERE $WINDOW"""

        const val ERRORS = """
            SELECT error_category, count(*) AS n
            FROM request_log
            WHERE $WINDOW AND error_category IS NOT NULL
            GROUP BY error_category
            ORDER BY n DESC, error_category"""
    }
}

private class Totals(val requests: Requests, val cache: Cache, val latency: Latency)

private fun ResultSet.toTotals(): Totals {
    val success = getLong("success")
    val hits = getLong("cache_hits")
    return Totals(
        Requests(getLong("total"), success, getLong("client_error"), getLong("server_error")),
        Cache(hits, hitRate(hits, success)),
        Latency(millis("gateway_p50"), millis("gateway_p95"), millis("engine_p50"), millis("engine_p95")),
    )
}

/** A SQL NULL (no rows to take a percentile of) stays null instead of turning into 0.0. */
private fun ResultSet.millis(column: String): Double? =
    getDouble(column).takeUnless { wasNull() }?.let { round(it, 2) }
