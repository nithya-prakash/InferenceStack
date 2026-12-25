package com.inferencestack.gateway.usage

import com.inferencestack.gateway.web.ApiException
import org.assertj.core.api.Assertions.assertThat
import org.junit.jupiter.api.Test
import org.junit.jupiter.api.assertThrows
import org.junit.jupiter.params.ParameterizedTest
import org.junit.jupiter.params.provider.ValueSource

class UsageWindowTest {
    @Test
    fun `no hours parameter means the last 24 hours`() {
        assertThat(UsageWindow.parseHours(null)).isEqualTo(24)
    }

    @ParameterizedTest
    @ValueSource(strings = ["1", "24", "168"])
    fun `whole hours from 1 to 168 are accepted`(raw: String) {
        assertThat(UsageWindow.parseHours(raw)).isEqualTo(raw.toInt())
    }

    @ParameterizedTest
    @ValueSource(strings = ["0", "169", "-3", "1.5", "abc", "", " 5", "99999999999"])
    fun `anything else is a 400 invalid_parameter`(raw: String) {
        val e = assertThrows<ApiException> { UsageWindow.parseHours(raw) }
        assertThat(e.status()).isEqualTo(400)
        assertThat(e.code()).isEqualTo("invalid_parameter")
    }

    @Test
    fun `hit rate is null without successes and rounded to 4 decimals otherwise`() {
        assertThat(hitRate(0, 0)).isNull()
        assertThat(hitRate(1, 3)).isEqualTo(0.3333)
        assertThat(hitRate(2, 3)).isEqualTo(0.6667)
        assertThat(hitRate(3, 3)).isEqualTo(1.0)
    }
}
