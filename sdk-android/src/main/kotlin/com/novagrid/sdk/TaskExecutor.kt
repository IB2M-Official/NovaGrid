package com.novagrid.sdk

import android.annotation.SuppressLint
import android.content.Context
import android.graphics.Bitmap
import android.graphics.Canvas
import android.os.Handler
import android.os.Looper
import android.os.Process
import android.util.Base64
import android.util.Log
import android.webkit.*
import kotlinx.coroutines.*
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest
import kotlin.math.abs
import kotlin.random.Random

private const val TAG = "TaskExecutor"

/**
 * TaskExecutor
 * ============
 * Interprets and executes the three task payload types dispatched by the
 * NovaGrid server, as defined in the specification §5.
 *
 * Supported task types
 * ─────────────────────
 *   TYPE_PING      — Repeated native HTTP GET requests; records latencies &
 *                    HTTP status codes for each attempt.
 *
 *   TYPE_SCRAPING  — Downloads the HTML source of a target URL and returns
 *                    the raw page content.
 *
 *   TYPE_MATH      — SHA-256 brute-force proof-of-work: finds an input whose
 *                    hash starts with the required prefix.
 *
 * Thermal safety
 * ──────────────
 * All CPU-intensive loops call [Process.setThreadPriority] with
 * [Process.THREAD_PRIORITY_BACKGROUND] before starting work, so the OS
 * scheduler will deprioritise the thread relative to foreground processes.
 *
 * @param context  Application context (required for WebView-based scraping).
 */
class TaskExecutor(private val context: Context) {

    /**
     * Main dispatch entry point.
     *
     * Reads [taskType] from the server payload and routes to the correct
     * handler. Throws [IllegalArgumentException] for unknown types.
     *
     * @param taskType  String from the server matching a supported type constant.
     * @param payload   JSONObject with task-specific parameters.
     * @return          JSONObject containing the task result.
     */
    suspend fun execute(taskType: String, payload: JSONObject): JSONObject =
        when (taskType) {
            TYPE_PING     -> executePing(payload)
            TYPE_SCRAPING -> executeScraping(payload)
            TYPE_MATH     -> executeMath(payload)
            else -> throw IllegalArgumentException("Unknown task type: $taskType")
        }

    // =========================================================================
    // TYPE_PING — HTTP Ping / Stress Test
    // =========================================================================

    /**
     * Makes [repeat_count] sequential GET requests to [target_url], recording
     * HTTP status code and round-trip latency for each attempt.
     *
     * Expected payload fields:
     *   target_url    — URL to ping (required)
     *   repeat_count  — Number of requests (default: 10, max: 500)
     *
     * Result keys:
     *   target_url, repeat_count, success_count, failure_count,
     *   avg_latency_ms, min_latency_ms, max_latency_ms,
     *   status_codes[], latencies_ms[]
     */
    private suspend fun executePing(payload: JSONObject): JSONObject =
        withContext(Dispatchers.IO) {
            // Thermal safety — deprioritise this thread
            Process.setThreadPriority(Process.THREAD_PRIORITY_BACKGROUND)

            val targetUrl   = payload.getString("target_url")
            val repeatCount = payload.optInt("repeat_count", 10).coerceIn(1, 500)

            val latencies   = mutableListOf<Long>()
            val statusCodes = mutableListOf<Int>()

            repeat(repeatCount) {
                val start = System.currentTimeMillis()
                try {
                    val conn = (URL(targetUrl).openConnection() as HttpURLConnection).apply {
                        requestMethod          = "GET"
                        connectTimeout         = 8_000
                        readTimeout            = 8_000
                        instanceFollowRedirects = true
                    }
                    val code    = conn.responseCode
                    val elapsed = System.currentTimeMillis() - start
                    statusCodes.add(code)
                    latencies.add(elapsed)
                    conn.disconnect()
                } catch (e: Exception) {
                    statusCodes.add(-1)
                    latencies.add(System.currentTimeMillis() - start)
                }
                yield()  // Stay coroutine-cancellable between iterations
            }

            val successCount = statusCodes.count { it in 200..299 }

            JSONObject().apply {
                put("target_url",    targetUrl)
                put("repeat_count",  repeatCount)
                put("success_count", successCount)
                put("failure_count", repeatCount - successCount)
                put("avg_latency_ms", if (latencies.isEmpty()) 0L
                                      else latencies.average().toLong())
                put("min_latency_ms", latencies.minOrNull() ?: 0L)
                put("max_latency_ms", latencies.maxOrNull() ?: 0L)
                put("status_codes",  org.json.JSONArray(statusCodes))
                put("latencies_ms",  org.json.JSONArray(latencies))
            }
        }

    // =========================================================================
    // TYPE_SCRAPING — HTML Source Download
    // =========================================================================

    /**
     * Downloads the raw HTML source of [target_url] using a native
     * [HttpURLConnection] and returns the page content as a string.
     *
     * Expected payload fields:
     *   target_url  — URL to scrape (required)
     *
     * Result keys:
     *   target_url, html_length, html_snippet (first 4 KB), elapsed_ms
     */
    private suspend fun executeScraping(payload: JSONObject): JSONObject =
        withContext(Dispatchers.IO) {
            Process.setThreadPriority(Process.THREAD_PRIORITY_BACKGROUND)

            val targetUrl = payload.getString("target_url")
            val startMs   = System.currentTimeMillis()

            val html = fetchHtml(targetUrl)
            val elapsed = System.currentTimeMillis() - startMs

            JSONObject().apply {
                put("target_url",  targetUrl)
                put("html_length", html.length)
                put("html_snippet", html.take(4_096))  // Cap at 4 KB for the result payload
                put("elapsed_ms",  elapsed)
            }
        }

    /**
     * Executes a native HTTP GET and returns the response body as a String.
     * Sends a desktop-style User-Agent to reduce bot-blocking.
     */
    private fun fetchHtml(targetUrl: String): String {
        val conn = (URL(targetUrl).openConnection() as HttpURLConnection).apply {
            requestMethod = "GET"
            setRequestProperty(
                "User-Agent",
                "Mozilla/5.0 (Linux; Android 13; NovaGrid/1.0) AppleWebKit/537.36"
            )
            connectTimeout         = 15_000
            readTimeout            = 15_000
            instanceFollowRedirects = true
        }
        return try {
            conn.inputStream.bufferedReader(Charsets.UTF_8).readText()
        } finally {
            conn.disconnect()
        }
    }

    // =========================================================================
    // TYPE_MATH — SHA-256 Brute-Force / Proof-of-Work
    // =========================================================================

    /**
     * Performs a SHA-256 brute-force search.  For each attempt, appends an
     * incrementing nonce to [input_data] and checks whether the resulting hash
     * starts with [target_prefix].  Stops when a match is found or [iterations]
     * are exhausted.
     *
     * This is structurally identical to Bitcoin's proof-of-work mechanism.
     *
     * Expected payload fields:
     *   algorithm      — Digest algorithm (default: "SHA-256")
     *   input_data     — Base string to concatenate with the nonce
     *   target_prefix  — Required hash prefix (e.g. "0000")
     *   iterations     — Maximum attempts before giving up (default: 1 000 000)
     *
     * Result keys:
     *   algorithm, input_data, target_prefix, found, nonce,
     *   result_hash, attempts, elapsed_ms, hashes_per_sec
     */
    private suspend fun executeMath(payload: JSONObject): JSONObject =
        withContext(Dispatchers.Default) {
            // Thermal safety — explicit background priority for CPU loop
            Process.setThreadPriority(Process.THREAD_PRIORITY_BACKGROUND)

            val algorithm    = payload.optString("algorithm", "SHA-256")
            val inputData    = payload.optString("input_data", "novagrid")
            val targetPrefix = payload.optString("target_prefix", "0000")
            val maxIter      = payload.optInt("iterations", 1_000_000).coerceIn(1, 50_000_000)

            val digest  = MessageDigest.getInstance(algorithm)
            var nonce   = 0L
            var found   = false
            var resultHash = ""
            val startMs = System.currentTimeMillis()

            while (nonce < maxIter) {
                val candidate = "$inputData:$nonce"
                val hashBytes = digest.digest(candidate.toByteArray(Charsets.UTF_8))
                val hashHex   = hashBytes.joinToString("") { "%02x".format(it) }

                if (hashHex.startsWith(targetPrefix)) {
                    found      = true
                    resultHash = hashHex
                    break
                }

                nonce++

                // Yield every 10 000 iterations — keeps the coroutine cancellable
                // and allows WorkManager to honour cancellation signals promptly.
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
                put("hashes_per_sec", if (elapsed > 0) nonce * 1_000L / elapsed else 0L)
            }
        }

    // -----------------------------------------------------------------------
    // Constants
    // -----------------------------------------------------------------------

    companion object {
        const val TYPE_PING     = "TYPE_PING"
        const val TYPE_SCRAPING = "TYPE_SCRAPING"
        const val TYPE_MATH     = "TYPE_MATH"
    }
}
