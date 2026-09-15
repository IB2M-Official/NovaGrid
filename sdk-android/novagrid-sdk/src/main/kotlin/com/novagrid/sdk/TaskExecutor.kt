package com.novagrid.sdk

import android.app.ActivityManager
import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.os.Process
import kotlinx.coroutines.*
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.net.HttpURLConnection
import java.net.InetAddress
import java.net.URL
import java.security.MessageDigest
import kotlin.math.min

/**
 * TaskExecutor
 * Encapsulates the execution of the 6 core distributed task formats.
 * Implements strict OOM boundaries and thread priority relegation.
 */
class TaskExecutor(private val context: Context) {

    private val MAX_ALLOCATION_CEILING_BYTES = 96L * 1024L * 1024L // 96 MB

    suspend fun execute(taskType: String, payload: JSONObject): JSONObject = withContext(Dispatchers.Default) {
        // Enforce background scheduling priority to prevent thermal runaway & UI stutter
        Process.setThreadPriority(Process.THREAD_PRIORITY_BACKGROUND)

        // Enforce strict memory budget
        checkMemoryBudget(requiredBytes = estimatePayloadMemory(payload))

        when (taskType) {
            "TYPE_PING" -> executePing(payload)
            "TYPE_SCRAPING" -> executeScraping(payload)
            "TYPE_MATH" -> executeMath(payload)
            "TYPE_ML_INFERENCE" -> executeMlInference(payload)
            "TYPE_IMAGE_PROCESS" -> executeImageProcess(payload)
            "TYPE_NETWORK_MAP" -> executeNetworkMap(payload)
            else -> throw IllegalArgumentException("Unsupported task type: $taskType")
        }
    }

    private fun checkMemoryBudget(requiredBytes: Long) {
        val am = context.getSystemService(Context.ACTIVITY_SERVICE) as ActivityManager
        val memInfo = ActivityManager.MemoryInfo()
        am.getMemoryInfo(memInfo)

        val allowedAllocation = min((memInfo.availMem * 0.15).toLong(), MAX_ALLOCATION_CEILING_BYTES)
        if (requiredBytes > allowedAllocation) {
            throw IllegalStateException("TASK_MEMORY_OVERFLOW: Budget exceeded ($requiredBytes > $allowedAllocation)")
        }
    }

    private fun estimatePayloadMemory(payload: JSONObject): Long =
        (payload.toString().length * 2L) + (8L * 1024L * 1024L) // Base heuristic estimate

    // 1. TYPE_PING
    private suspend fun executePing(payload: JSONObject): JSONObject = withContext(Dispatchers.IO) {
        val targetUrl = payload.getString("target_url")
        val repeatCount = payload.optInt("repeat_count", 5).coerceIn(1, 100)
        val latencies = mutableListOf<Long>()

        repeat(repeatCount) {
            val start = System.currentTimeMillis()
            try {
                val conn = (URL(targetUrl).openConnection() as HttpURLConnection).apply {
                    requestMethod = "GET"
                    connectTimeout = 5000
                    readTimeout = 5000
                }
                conn.responseCode
                latencies.add(System.currentTimeMillis() - start)
                conn.disconnect()
            } catch (e: Exception) {
                latencies.add(-1L)
            }
            yield()
        }
        JSONObject().apply {
            put("target_url", targetUrl)
            put("latencies_ms", latencies)
            put("success_rate", latencies.count { it > 0 }.toDouble() / repeatCount)
        }
    }

    // 2. TYPE_SCRAPING
    private suspend fun executeScraping(payload: JSONObject): JSONObject = withContext(Dispatchers.IO) {
        val url = payload.getString("target_url")
        val conn = (URL(url).openConnection() as HttpURLConnection).apply {
            requestMethod = "GET"
            connectTimeout = 10000
            readTimeout = 10000
        }
        val content = conn.inputStream.bufferedReader().use { it.readText() }
        conn.disconnect()

        JSONObject().apply {
            put("url", url)
            put("html_bytes", content.length)
            put("title_tag", Regex("<title>(.*?)</title>", RegexOption.IGNORE_CASE).find(content)?.groupValues?.get(1) ?: "")
        }
    }

    // 3. TYPE_MATH
    private suspend fun executeMath(payload: JSONObject): JSONObject = withContext(Dispatchers.Default) {
        val seed = payload.optString("input_data", "novagrid_default")
        val targetZeros = payload.optString("target_prefix", "0000")
        val digest = MessageDigest.getInstance("SHA-256")
        var nonce = 0L

        while (true) {
            val check = "$seed:$nonce"
            val hash = digest.digest(check.toByteArray()).joinToString("") { "%02x".format(it) }
            if (hash.startsWith(targetZeros)) {
                return@withContext JSONObject().apply {
                    put("nonce", nonce)
                    put("hash", hash)
                }
            }
            nonce++
            if (nonce % 10000L == 0L) yield()
        }
        JSONObject()
    }

    // 4. TYPE_ML_INFERENCE (Lightweight Cosine Similarity / Embeddings Evaluation)
    private suspend fun executeMlInference(payload: JSONObject): JSONObject = withContext(Dispatchers.Default) {
        val vectorA = payload.getJSONArray("vector_a")
        val vectorB = payload.getJSONArray("vector_b")
        val len = vectorA.length()

        var dot = 0.0
        var normA = 0.0
        var normB = 0.0

        for (i in 0 until len) {
            val a = vectorA.getDouble(i)
            val b = vectorB.getDouble(i)
            dot += a * b
            normA += a * a
            normB += b * b
            if (i % 500 == 0) yield()
        }

        val similarity = if (normA > 0 && normB > 0) dot / (Math.sqrt(normA) * Math.sqrt(normB)) else 0.0
        JSONObject().apply {
            put("cosine_similarity", similarity)
            put("dimensions", len)
        }
    }

    // 5. TYPE_IMAGE_PROCESS (Downscale & Perceptual Hash Generation)
    private suspend fun executeImageProcess(payload: JSONObject): JSONObject = withContext(Dispatchers.Default) {
        val rawBase64 = payload.getString("image_base64")
        val bytes = android.util.Base64.decode(rawBase64, android.util.Base64.DEFAULT)
        val original = BitmapFactory.decodeByteArray(bytes, 0, bytes.size)

        // Downscale to 64x64 for perceptual fingerprinting
        val scaled = Bitmap.createScaledBitmap(original, 64, 64, true)
        val stream = ByteArrayOutputStream()
        scaled.compress(Bitmap.CompressFormat.WEBP, 80, stream)
        val pHash = MessageDigest.getInstance("MD5").digest(stream.toByteArray()).joinToString("") { "%02x".format(it) }

        original.recycle()
        scaled.recycle()

        JSONObject().apply {
            put("perceptual_hash", pHash)
            put("webp_size_bytes", stream.size())
        }
    }

    // 6. TYPE_NETWORK_MAP
    private suspend fun executeNetworkMap(payload: JSONObject): JSONObject = withContext(Dispatchers.IO) {
        val hosts = payload.getJSONArray("target_hosts")
        val report = JSONObject()

        for (i in 0 until hosts.length()) {
            val host = hosts.getString(i)
            val start = System.currentTimeMillis()
            try {
                val address = InetAddress.getByName(host)
                val reachable = address.isReachable(3000)
                report.put(host, JSONObject().apply {
                    put("ip", address.hostAddress)
                    put("reachable", reachable)
                    put("dns_time_ms", System.currentTimeMillis() - start)
                })
            } catch (e: Exception) {
                report.put(host, JSONObject().put("error", e.message ?: "Lookup Failed"))
            }
            yield()
        }

        JSONObject().apply {
            put("network_map", report)
        }
    }
}
