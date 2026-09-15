package com.novagrid.sdk

import android.content.Context
import android.os.Process
import android.util.Log
import androidx.work.*
import kotlinx.coroutines.*
import org.json.JSONObject
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL

private const val TAG = "NovaWorker"

/**
 * NovaWorker
 * ==========
 * WorkManager [CoroutineWorker] implementation for the NovaGrid SDK.
 *
 * Operational Lifecycle:
 * 1. WorkManager triggers execution when system constraints (Wi-Fi and power) are satisfied.
 * 2. HardwareGuard verifies battery health, temperature, and charging parameters.
 * 3. Worker claims next task from orchestrator (`GET /api/v1/workers/get-task`).
 * 4. Task is executed strictly at background thread priority ([Process.THREAD_PRIORITY_BACKGROUND]).
 * 5. Worker reports output back to orchestrator (`POST /api/v1/workers/submit-result`).
 */
class NovaWorker(
    private val appContext: Context,
    params: WorkerParameters,
) : CoroutineWorker(appContext, params) {

    private val guard     = HardwareGuard(appContext)
    private val executor  = TaskExecutor(appContext)
    private val serverUrl = inputData.getString(KEY_SERVER_URL)
        ?: "http://10.0.2.2:8000"

    override suspend fun doWork(): Result = withContext(Dispatchers.IO) {
        Log.i(TAG, "NovaWorker activated (attempt ${runAttemptCount + 1})")

        // Pre-flight hardware check
        if (!guard.isReadyForCompute()) {
            Log.w(TAG, "Hardware prerequisites not satisfied — rescheduling compute job.")
            return@withContext Result.retry()
        }

        // Pull task from backend
        val taskJson = try {
            requestTask()
        } catch (e: IOException) {
            Log.e(TAG, "Network error claiming task: ${e.message}")
            return@withContext Result.retry()
        }

        if (taskJson == null) {
            Log.i(TAG, "Queue currently empty — rescheduling next polling interval.")
            return@withContext Result.retry()
        }

        // Relegate thread priority to background to protect foreground responsiveness
        Process.setThreadPriority(Process.THREAD_PRIORITY_BACKGROUND)

        val taskId    = taskJson.getString("task_id")
        val taskType  = taskJson.getString("task_type")
        val payload   = taskJson.getJSONObject("payload")
        val timeoutMs = taskJson.getLong("timeout_seconds") * 1000L

        Log.i(TAG, "Starting task $taskId ($taskType) with deadline ${timeoutMs}ms")

        val startMs = System.currentTimeMillis()

        val resultJson: JSONObject = try {
            withTimeout(timeoutMs) {
                executor.execute(taskType = taskType, payload = payload)
            }
        } catch (e: TimeoutCancellationException) {
            Log.e(TAG, "Task $taskId exceeded dynamic timeout window.")
            submitResult(taskId, success = false, result = null,
                errorMessage = "TASK_EXECUTION_TIMEOUT", executionMs = timeoutMs)
            return@withContext Result.failure()
        } catch (e: Exception) {
            Log.e(TAG, "Execution failed for task $taskId: ${e.message}")
            submitResult(taskId, success = false, result = null,
                errorMessage = e.message ?: "INTERNAL_COMPUTE_ERROR",
                executionMs = System.currentTimeMillis() - startMs)
            return@withContext Result.failure()
        }

        val executionMs = System.currentTimeMillis() - startMs
        submitResult(taskId, success = true, result = resultJson,
            errorMessage = null, executionMs = executionMs)

        Log.i(TAG, "Task $taskId successfully completed in ${executionMs}ms.")
        Result.success()
    }

    // -----------------------------------------------------------------------
    // Orchestrator HTTP Communication
    // -----------------------------------------------------------------------

    private fun requestTask(): JSONObject? {
        val workerId = NovaGrid.workerId
        val batteryIntent = appContext.registerReceiver(
            null,
            android.content.IntentFilter(android.content.Intent.ACTION_BATTERY_CHANGED)
        )
        val level = batteryIntent?.getIntExtra(android.os.BatteryManager.EXTRA_LEVEL, -1) ?: -1
        val scale = batteryIntent?.getIntExtra(android.os.BatteryManager.EXTRA_SCALE, -1) ?: -1
        val batteryPct = if (level >= 0 && scale > 0) (level * 100) / scale else 0
        val status = batteryIntent?.getIntExtra(android.os.BatteryManager.EXTRA_STATUS, -1) ?: -1
        val isCharging = status == android.os.BatteryManager.BATTERY_STATUS_CHARGING ||
                status == android.os.BatteryManager.BATTERY_STATUS_FULL

        val query = "worker_id=$workerId&battery_level=$batteryPct&is_charging=$isCharging"
        val url = URL("$serverUrl/api/v1/workers/get-task?$query")

        val conn = (url.openConnection() as HttpURLConnection).apply {
            requestMethod = "GET"
            setRequestProperty("Accept", "application/json")
            connectTimeout = 10_000
            readTimeout = 15_000
        }

        return try {
            when (conn.responseCode) {
                HttpURLConnection.HTTP_OK -> {
                    val response = conn.inputStream.bufferedReader().readText()
                    JSONObject(response)
                }
                HttpURLConnection.HTTP_NO_CONTENT -> null
                else -> {
                    Log.w(TAG, "Orchestrator returned response code ${conn.responseCode}")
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
        val url = URL("$serverUrl/api/v1/workers/submit-result")
        val body = JSONObject().apply {
            put("task_id", taskId)
            put("device_id", NovaGrid.workerId)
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
            conn.responseCode
            conn.disconnect()
        } catch (e: IOException) {
            Log.e(TAG, "Failed to submit result for task $taskId: ${e.message}")
        }
    }

    // -----------------------------------------------------------------------
    // WorkRequest Builder
    // -----------------------------------------------------------------------

    companion object {
        const val KEY_SERVER_URL = "server_url"

        /**
         * Builds periodic work request requiring unmetered Wi-Fi and power.
         */
        fun buildPeriodicRequest(serverUrl: String? = null): PeriodicWorkRequest {
            val constraints = Constraints.Builder()
                .setRequiredNetworkType(NetworkType.UNMETERED)
                .setRequiresCharging(true)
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
                .addTag("novagrid_compute_worker")
                .build()
        }
    }
}
