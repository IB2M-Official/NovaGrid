package com.novagrid.sdk

import android.content.Context
import android.util.Log
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.WorkManager
import java.security.MessageDigest

/**
 * NovaGrid SDK Main Entry Point
 * Thread-safe singleton providing lifecycle control and initialization.
 */
object NovaGrid {
    private const val TAG = "NovaGridSDK"
    private const val WORK_TAG = "novagrid_worker_loop"

    @Volatile
    private var isInitialized = false

    lateinit var serverUrl: String
        private set

    lateinit var apiKey: String
        private set

    lateinit var workerId: String
        private set

    /**
     * Initializes the NovaGrid compute client and configures hardware monitoring.
     *
     * @param context Application context
     * @param serverUrl URL of the NovaGrid orchestrator backend
     * @param apiKey Optional developer key
     */
    @Synchronized
    fun initialize(context: Context, serverUrl: String, apiKey: String = "") {
        if (isInitialized) {
            Log.w(TAG, "NovaGrid SDK is already initialized. Skipping.")
            return
        }

        val appContext = context.applicationContext
        this.serverUrl = serverUrl.trimEnd('/')
        this.apiKey = apiKey
        this.workerId = generateHashedHardwareId(appContext)

        isInitialized = true
        Log.i(TAG, "NovaGrid SDK v1.5.0 initialized successfully. Worker ID: $workerId")
    }

    /**
     * Activates background compute tasks via Android WorkManager.
     */
    fun startCompute(context: Context) {
        checkInitialized()
        val appContext = context.applicationContext
        val workRequest = NovaWorker.buildPeriodicRequest(serverUrl)

        WorkManager.getInstance(appContext).enqueueUniquePeriodicWork(
            WORK_TAG,
            ExistingPeriodicWorkPolicy.UPDATE,
            workRequest
        )
        Log.i(TAG, "NovaGrid background compute worker enqueued.")
    }

    /**
     * Immediately suspends and revokes all compute operations.
     */
    fun stopCompute(context: Context) {
        checkInitialized()
        WorkManager.getInstance(context.applicationContext).cancelUniqueWork(WORK_TAG)
        Log.i(TAG, "NovaGrid background compute halted.")
    }

    private fun checkInitialized() {
        check(isInitialized) { "NovaGrid.initialize(context, serverUrl, apiKey) must be called first." }
    }

    private fun generateHashedHardwareId(context: Context): String {
        val rawId = android.provider.Settings.Secure.getString(
            context.contentResolver,
            android.provider.Settings.Secure.ANDROID_ID
        ) ?: "fallback_dev_id_${System.currentTimeMillis()}"

        val digest = MessageDigest.getInstance("SHA-256")
        return digest.digest(rawId.toByteArray(Charsets.UTF_8))
            .joinToString("") { "%02x".format(it) }
    }
}
