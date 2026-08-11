package com.novagrid.sdk

import android.annotation.SuppressLint
import android.content.Context
import android.graphics.Bitmap
import android.os.Handler
import android.os.Looper
import android.util.Base64
import android.util.Log
import android.webkit.*
import kotlinx.coroutines.*
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest
import kotlin.math.*
import kotlin.random.Random

private const val TAG = "TaskExecutor"

/**
 * TaskExecutor
 * ============
 * Routes incoming task payloads to the correct handler based on [taskType].
 *
 * Supported task types (from the specification):
 *
 *   PING_STRESS      — Repeated HTTP GET requests; returns latency stats.
 *   SCRAPE_LIGHT     — Native HTTP + CSS selector text extraction.
 *   SCRAPE_HEAVY     — Headless WebView JS execution + optional screenshot.
 *   MATH_HASH        — SHA-256 brute-force / proof-of-work.
 *   MATH_MONTECARLO  — Monte-Carlo numerical integration / π estimation.
 *
 * All methods run on the caller's coroutine context (expected to be
 * [Dispatchers.IO]) and use [android.os.Process.THREAD_PRIORITY_BACKGROUND].
 */
class TaskExecutor(private val context: Context) {

    /**
     * Main dispatch entry point.
     *
     * @param taskType  String matching a [com.novagrid.sdk.core.schemas.TaskType] value.
     * @param payload   JSONObject with task-specific parameters.
     * @return          JSONObject containing the task result.
     */
    suspend fun execute(taskType: String, payload: JSONObject): JSONObject =
        when (taskType) {
            "PING_STRESS"     -> executePingStress(payload)
            "SCRAPE_LIGHT"    -> executeScrapeLight(payload)
            "SCRAPE_HEAVY"    -> executeScrapeHeavy(payload)
            "MATH_HASH"       -> executeMathHash(payload)
            "MATH_MONTECARLO" -> executeMonteCarlo(payload)
            else -> throw IllegalArgumentException("Unknown task type: $taskType")
        }

    // =========================================================================
    // Task A — Ping & Stress Test
    // =========================================================================

    private suspend fun executePingStress(payload: JSONObject): JSONObject =
        withContext(Dispatchers.IO) {
            val targetUrl   = payload.getString("target_url")
            val repeatCount = payload.optInt("repeat_count", 10).coerceIn(1, 500)

            val latencies = mutableListOf<Long>()
            val statusCodes = mutableListOf<Int>()

            repeat(repeatCount) {
                val start = System.currentTimeMillis()
                try {
                    val conn = (URL(targetUrl).openConnection() as HttpURLConnection).apply {
                        requestMethod = "GET"
                        connectTimeout = 8_000
                        readTimeout    = 8_000
                        instanceFollowRedirects = true
                    }
                    val code = conn.responseCode
                    val elapsed = System.currentTimeMillis() - start
                    statusCodes.add(code)
                    latencies.add(elapsed)
                    conn.disconnect()
                } catch (e: Exception) {
                    statusCodes.add(-1)
                    latencies.add(System.currentTimeMillis() - start)
                }
                // Small yield to avoid monopolising the thread
                yield()
            }

            val avgLatency = if (latencies.isNotEmpty()) latencies.average() else 0.0
            val successCount = statusCodes.count { it in 200..299 }

            JSONObject().apply {
                put("target_url",        targetUrl)
                put("repeat_count",      repeatCount)
                put("success_count",     successCount)
                put("failure_count",     repeatCount - successCount)
                put("avg_latency_ms",    avgLatency.toLong())
                put("min_latency_ms",    latencies.minOrNull() ?: 0L)
                put("max_latency_ms",    latencies.maxOrNull() ?: 0L)
                put("status_codes",      JSONArray(statusCodes))
                put("latencies_ms",      JSONArray(latencies))
            }
        }

    // =========================================================================
    // Task B — Web Scraping (Light)
    // =========================================================================

    /**
     * Light scraping: native HTTP fetch → HTML string → rudimentary CSS selector
     * matching via regex (no full DOM parser dependency required).
     */
    private suspend fun executeScrapeLight(payload: JSONObject): JSONObject =
        withContext(Dispatchers.IO) {
            val targetUrl   = payload.getString("target_url")
            val cssSelector = payload.optString("css_selector", "body")

            val html = fetchHtml(targetUrl)

            // Simplified extraction: extract inner text from the first element
            // matching the CSS selector tag (e.g. "h1", "p", ".class", "#id").
            val extracted = extractByCssSelector(html, cssSelector)

            JSONObject().apply {
                put("target_url",    targetUrl)
                put("css_selector",  cssSelector)
                put("extracted",     extracted)
                put("html_length",   html.length)
            }
        }

    private fun fetchHtml(targetUrl: String): String {
        val conn = (URL(targetUrl).openConnection() as HttpURLConnection).apply {
            requestMethod = "GET"
            setRequestProperty("User-Agent",
                "Mozilla/5.0 (Linux; Android 13; NovaGrid/1.0) AppleWebKit/537.36")
            connectTimeout = 15_000
            readTimeout    = 15_000
            instanceFollowRedirects = true
        }
        return try {
            conn.inputStream.bufferedReader().readText()
        } finally {
            conn.disconnect()
        }
    }

    /**
     * Minimal CSS selector extraction.
     * Supports: tag names ("h1", "p"), class (".highlight"), id ("#main").
     */
    private fun extractByCssSelector(html: String, selector: String): String {
        val tag = when {
            selector.startsWith("#") -> {
                val id = selector.removePrefix("#")
                val pattern = Regex("""<(\w+)[^>]*id=["']$id["'][^>]*>(.*?)</\1>""",
                    setOf(RegexOption.DOT_MATCHES_ALL, RegexOption.IGNORE_CASE))
                return pattern.find(html)?.groupValues?.getOrNull(2)
                    ?.replace(Regex("<[^>]+>"), "")?.trim() ?: ""
            }
            selector.startsWith(".") -> {
                val cls = selector.removePrefix(".")
                val pattern = Regex("""<(\w+)[^>]*class=["'][^"']*$cls[^"']*["'][^>]*>(.*?)</\1>""",
                    setOf(RegexOption.DOT_MATCHES_ALL, RegexOption.IGNORE_CASE))
                return pattern.find(html)?.groupValues?.getOrNull(2)
                    ?.replace(Regex("<[^>]+>"), "")?.trim() ?: ""
            }
            else -> selector  // Treat as plain tag name
        }

        val pattern = Regex(
            """<$tag[^>]*>(.*?)</$tag>""",
            setOf(RegexOption.DOT_MATCHES_ALL, RegexOption.IGNORE_CASE),
        )
        return pattern.find(html)?.groupValues?.getOrNull(1)
            ?.replace(Regex("<[^>]+>"), "")
            ?.trim()
            ?: ""
    }

    // =========================================================================
    // Task B — Web Scraping (Heavy / Headless WebView)
    // =========================================================================

    /**
     * Heavy scraping: loads URL in an invisible WebView, waits for JS to execute,
     * extracts the final rendered DOM, and optionally captures a screenshot.
     *
     * ⚠️  WebView must run on the main thread.  This method uses a coroutine
     *     continuation bridge to safely hop between IO and Main.
     */
    @SuppressLint("SetJavaScriptEnabled")
    private suspend fun executeScrapeHeavy(payload: JSONObject): JSONObject =
        withContext(Dispatchers.Main) {
            val targetUrl         = payload.getString("target_url")
            val captureScreenshot = payload.optBoolean("capture_screenshot", false)

            suspendCancellableCoroutine { continuation ->
                val webView = WebView(context).apply {
                    settings.javaScriptEnabled        = true
                    settings.domStorageEnabled         = true
                    settings.loadWithOverviewMode      = true
                    settings.useWideViewPort           = true
                    settings.blockNetworkLoads         = false
                    isVerticalScrollBarEnabled         = false
                    isHorizontalScrollBarEnabled       = false
                }

                webView.webViewClient = object : WebViewClient() {
                    override fun onPageFinished(view: WebView, url: String) {
                        // Allow JS frameworks a moment to hydrate
                        Handler(Looper.getMainLooper()).postDelayed({
                            // Extract full DOM via JS
                            view.evaluateJavascript(
                                "(function(){ return document.documentElement.outerHTML; })()"
                            ) { domJson ->
                                val dom = domJson?.removeSurrounding("\"")
                                    ?.replace("\\n", "\n")
                                    ?.replace("\\\"", "\"")
                                    ?: ""

                                val screenshotB64: String? = if (captureScreenshot) {
                                    captureWebViewScreenshot(view)
                                } else null

                                if (continuation.isActive) {
                                    continuation.resume(
                                        JSONObject().apply {
                                            put("target_url",      url)
                                            put("dom_length",      dom.length)
                                            put("dom_snippet",     dom.take(2_000))
                                            put("screenshot_b64",  screenshotB64)
                                        }
                                    ) { _, _, _ -> }
                                }

                                webView.destroy()
                            }
                        }, 2_000L)  // 2-second delay for JS hydration
                    }

                    override fun onReceivedError(
                        view: WebView,
                        request: WebResourceRequest,
                        error: WebResourceError,
                    ) {
                        if (continuation.isActive) {
                            continuation.resumeWith(
                                Result.failure(
                                    IOException("WebView error: ${error.description}")
                                )
                            )
                        }
                        webView.destroy()
                    }
                }

                webView.loadUrl(targetUrl)

                continuation.invokeOnCancellation {
                    webView.stopLoading()
                    webView.destroy()
                }
            }
        }

    private fun captureWebViewScreenshot(webView: WebView): String? = try {
        val bitmap = Bitmap.createBitmap(
            webView.width.coerceAtLeast(1),
            webView.height.coerceAtLeast(1),
            Bitmap.Config.ARGB_8888,
        )
        val canvas = android.graphics.Canvas(bitmap)
        webView.draw(canvas)
        val baos = ByteArrayOutputStream()
        bitmap.compress(Bitmap.CompressFormat.JPEG, 70, baos)
        Base64.encodeToString(baos.toByteArray(), Base64.NO_WRAP)
    } catch (e: Exception) {
        Log.w(TAG, "Screenshot capture failed: ${e.message}")
        null
    }

    // =========================================================================
    // Task C — Mathematical: SHA-256 Brute-Force / Proof-of-Work
    // =========================================================================

    /**
     * Searches for an input string whose SHA-256 hash starts with [targetPrefix].
     * This is analogous to a simplified Bitcoin proof-of-work.
     *
     * Payload fields:
     *   algorithm      — "SHA-256" (currently the only supported algorithm)
     *   input_data     — Base string to append the nonce to
     *   target_prefix  — Required hash prefix (e.g. "0000")
     *   iterations     — Maximum attempts before giving up
     */
    private suspend fun executeMathHash(payload: JSONObject): JSONObject =
        withContext(Dispatchers.Default) {
            val algorithm    = payload.optString("algorithm", "SHA-256")
            val inputData    = payload.optString("input_data", "novagrid")
            val targetPrefix = payload.optString("target_prefix", "0000")
            val maxIter      = payload.optInt("iterations", 1_000_000)

            val digest = MessageDigest.getInstance(algorithm)

            var nonce   = 0L
            var found   = false
            var resultHash = ""
            val startMs = System.currentTimeMillis()

            while (nonce < maxIter) {
                val candidate = "$inputData:$nonce"
                val hash = digest.digest(candidate.toByteArray())
                    .joinToString("") { "%02x".format(it) }

                if (hash.startsWith(targetPrefix)) {
                    found = true
                    resultHash = hash
                    break
                }

                nonce++
                // Yield every 10k iterations so the coroutine remains cancellable
                if (nonce % 10_000L == 0L) yield()
            }

            val elapsed = System.currentTimeMillis() - startMs

            JSONObject().apply {
                put("algorithm",      algorithm)
                put("input_data",     inputData)
                put("target_prefix",  targetPrefix)
                put("found",          found)
                put("nonce",          nonce)
                put("result_hash",    resultHash)
                put("attempts",       nonce)
                put("elapsed_ms",     elapsed)
                put("hashes_per_sec", if (elapsed > 0) (nonce * 1000 / elapsed) else 0)
            }
        }

    // =========================================================================
    // Task C — Mathematical: Monte-Carlo Simulation
    // =========================================================================

    /**
     * Monte-Carlo estimation of π.
     *
     * Strategy: Generate random (x, y) pairs in [0,1]²; count how many
     * fall inside the unit circle. Ratio × 4 ≈ π.
     *
     * Payload fields:
     *   iterations  — Number of random samples (default: 1_000_000)
     */
    private suspend fun executeMonteCarlo(payload: JSONObject): JSONObject =
        withContext(Dispatchers.Default) {
            val iterations = payload.optInt("iterations", 1_000_000)
                .coerceIn(1, 100_000_000)

            var insideCircle = 0L
            val startMs = System.currentTimeMillis()
            val rng = Random.Default

            for (i in 0 until iterations) {
                val x = rng.nextDouble()
                val y = rng.nextDouble()
                if (x * x + y * y <= 1.0) insideCircle++

                if (i % 100_000 == 0) yield()  // Stay cancellable
            }

            val piEstimate = 4.0 * insideCircle.toDouble() / iterations.toDouble()
            val elapsed    = System.currentTimeMillis() - startMs

            JSONObject().apply {
                put("iterations",    iterations)
                put("inside_circle", insideCircle)
                put("pi_estimate",   piEstimate)
                put("pi_actual",     Math.PI)
                put("error_percent", abs(piEstimate - Math.PI) / Math.PI * 100.0)
                put("elapsed_ms",    elapsed)
            }
        }
}
