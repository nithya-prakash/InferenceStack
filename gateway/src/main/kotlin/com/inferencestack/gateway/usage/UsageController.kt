package com.inferencestack.gateway.usage

import com.inferencestack.gateway.web.ApiException
import com.inferencestack.gateway.web.RequestInfo
import jakarta.servlet.http.HttpServletRequest
import org.springframework.web.bind.annotation.GetMapping
import org.springframework.web.bind.annotation.RequestParam
import org.springframework.web.bind.annotation.RestController

@RestController
class UsageController(private val usage: UsageRepository) {

    /**
     * The calling key's own prediction traffic. By the time this runs, the Java ApiKeyFilter has authenticated the key
     * and applied its rate limit. The key id comes from that filter, never from the request, so one client cannot read
     * another client's numbers. Errors use the gateway's usual body, via the Java ApiErrorHandler.
     */
    @GetMapping("/api/v1/usage")
    fun usage(request: HttpServletRequest, @RequestParam(name = "hours", required = false) hours: String?): UsageReport {
        val window = UsageWindow.parseHours(hours)
        val keyId = RequestInfo.of(request)?.apiKeyId
            ?: throw ApiException(401, "unauthorized", "missing or invalid API key")
        return usage.report(keyId, window)
    }
}
