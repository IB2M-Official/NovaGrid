package com.novagrid.sdk

import android.content.Context
import android.os.Process
import android.util.Base64
import android.util.Log
import android.webkit.*
import androidx.work.*
import kotlinx.coroutines.*
import org.json.JSONObject
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest
import kotlin.math.*
import kotlin.random.Random

private const val TAG = "NovaWorker"

/**
 * NovaWorker
 * ==========
 * WorkManager [CoroutineWorker] implementation for the NovaGrid SDK.
 *
 * Lifecycle
 * ─────────
 * 1. WorkManager schedules this worker with hardware constraints (Wi-Fi + charging).
 * 2. On execution, [HardwareGuard.canWork()] is re-validated as a final check.
 * 3. The worker calls the server to claim a task, executes it at background
 *    thread priority, and submits the result back.
 * 4. On failure / task unavailability, it returns [Result.retry()] so WorkManager
 *    reschedules automatically with exponential back-off.
 *
 * Thread safety
 * ─────────────
 * The worker runs in a background dispatcher.  CPU-intensive loops call
 * [Process.setThreadPriority(Process.THREAD_PRIORITY_BACKGROUND)] to yield
 * to foreground processes and avoid thermal throttling.
 */
class NovaWorker(
    private val appContext: Context,
    params: WorkerParameters,
) : CoroutineWorker(appContext, params) {

    private val guard      = HardwareGuard(appContext)
    private val executor   = TaskExecutor(appContext)
    private val serverUrl  = inputData.getString(KEY_SERVER_URL)
        ?: BuildConfig.NOVAGRID_API_URL

    override suspend fun doWork(): Result = withContext(Dispatchers.IO) {
        Log.i(TAG, "NovaWorker started (attempt ${runAttemptCount + 1})")

        // ── Hardware re-check (belt-and-suspenders beyond WorkManager constraints)
        val snapshot = guard.snapshot()
        if (!snapshot.canWork) {
            Log.w(TAG, "Hardware conditions not met: $snapshot — retrying later.")
            return@withContext Result.retry()
        }

        // ── Pull a task from the server
        val taskJson = try {
            requestTask()
        } catch (e: IOException) {
            Log.e(TAG, "Network error while requesting task: ${e.message}")
            return@withContext Result.retry()
        }

        if (taskJson == null) {
            Log.i(TAG, "No tasks available — will retry later.")
            return@withContext Result.retry()
        }

        // ── Execute the task at background priority
        Process.setThreadPriority(Process.THREAD_PRIORITY_BACKGROUND)

        val taskId   = taskJson.getString("task_id")
        val taskType = taskJson.getString("task_type")
        val payload  = taskJson.getJSONObject("payload")
        val timeoutMs = taskJson.getLong("timeout_seconds") * 1000L

        Log.i(TAG, "Executing task $taskId of type $taskType (timeout=${timeoutMs}ms)")

        val startMs = System.currentTimeMillis()

        val resultJson: JSONObject = try {
            withTimeout(timeoutMs) {
                executor.execute(taskType = taskType, payload = payload)
            }
        } catch (e: TimeoutCancellationException) {
            Log.e(TAG, "Task $taskId timed out locally.")
            submitResult(taskId, success = false, result = null,
                errorMessage = "LOCAL_TIMEOUT", executionMs = timeoutMs)
            return@withContext Result.failure()
        } catch (e: Exception) {
            Log.e(TAG, "Task $taskId failed: ${e.message}")
            submitResult(taskId, success = false, result = null,
                errorMessage = e.message ?: "UNKNOWN_ERROR",
                executionMs = System.currentTimeMillis() - startMs)
            return@withContext Result.failure()
        }

        val executionMs = System.currentTimeMillis() - startMs
        submitResult(taskId, success = true, result = resultJson,
            errorMessage = null, executionMs = executionMs)

        Log.i(TAG, "Task $taskId completed in ${executionMs}ms.")
        Result.success()
    }

    // -----------------------------------------------------------------------
    // Server communication
    // -----------------------------------------------------------------------

    private fun requestTask(): JSONObject? {
        val url = URL("$serverUrl/api/v1/tasks/request")
        val body = JSONObject().apply {
            put("device_id", getDeviceId())
            put("sdk_version", BuildConfig.NOVAGRID_SDK_VERSION)
            put("battery_level", guard.getBatteryLevel())
            put("is_charging", guard.isCharging())
            put("network_type", "WIFI")
        }.toString()

        val conn = (url.openConnection() as HttpURLConnection).apply {
            requestMethod = "POST"
            setRequestProperty("Content-Type", "application/json")
            setRequestProperty("Accept", "application/json")
            doOutput = true
            connectTimeout = 10_000
            readTimeout = 15_000
        }

        return try {
            conn.outputStream.use { it.write(body.toByteArray()) }
            when (conn.responseCode) {
                HttpURLConnection.HTTP_OK -> {
                    val response = conn.inputStream.bufferedReader().readText()
                    JSONObject(response)
                }
                204 -> null  // No tasks available
                else -> {
                    Log.w(TAG, "Server returned ${conn.responseCode} on task request.")
                    null
                }
            }
        } finally {
            conn.disconnect()
        }
    }

    private fun submitResult(
        taskId: String,
        success: Boolean,
        result: JSONObject?,
        errorMessage: String?,
        executionMs: Long,
    ) {
        val url = URL("$serverUrl/api/v1/tasks/submit")
        val body = JSONObject().apply {
            put("task_id", taskId)
            put("device_id", getDeviceId())
            put("success", success)
            put("result", result)
            put("error_message", errorMessage)
            put("execution_time_ms", executionMs)
        }.toString()

        try {
            val conn = (url.openConnection() as HttpURLConnection).apply {
                requestMethod = "POST"
                setRequestProperty("Content-Type", "application/json")
                doOutput = true
                connectTimeout = 10_000
                readTimeout = 15_000
            }
            conn.outputStream.use { it.write(body.toByteArray()) }
            conn.responseCode  // trigger the request
            conn.disconnect()
        } catch (e: IOException) {
            Log.e(TAG, "Failed to submit result for task $taskId: ${e.message}")
        }
    }

    private fun getDeviceId(): String =
        android.provider.Settings.Secure.getString(
            appContext.contentResolver,
            android.provider.Settings.Secure.ANDROID_ID,
        ) ?: "unknown"

    // -----------------------------------------------------------------------
    // Companion: WorkRequest factory
    // -----------------------------------------------------------------------

    companion object {
        const val KEY_SERVER_URL = "server_url"

        /**
         * Builds a [PeriodicWorkRequest] with hardware-enforced constraints:
         *  • Requires Wi-Fi
         *  • Requires device charging
         * Runs every 15 minutes (WorkManager minimum interval).
         */
        fun buildPeriodicRequest(serverUrl: String? = null): PeriodicWorkRequest {
            val constraints = Constraints.Builder()
                .setRequiredNetworkType(NetworkType.UNMETERED) // Wi-Fi only
                .setRequiresCharging(true)                     // Charging
                .build()

            val data = Data.Builder().apply {
                serverUrl?.let { putString(KEY_SERVER_URL, it) }
            }.build()

            return PeriodicWorkRequestBuilder<NovaWorker>(
                repeatInterval = 15,
                repeatIntervalTimeUnit = java.util.concurrent.TimeUnit.MINUTES,
            )
                .setConstraints(constraints)
                .setInputData(data)
                .setBackoffCriteria(
                    BackoffPolicy.EXPONENTIAL,
                    WorkRequest.MIN_BACKOFF_MILLIS,
                    java.util.concurrent.TimeUnit.MILLISECONDS,
                )
                .addTag("novagrid-worker")
                .build()
        }
    }
}
