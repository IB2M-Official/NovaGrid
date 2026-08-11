package com.novagrid.sdk

import android.content.Context
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.os.BatteryManager
import android.content.Intent
import android.content.IntentFilter

/**
 * HardwareGuard
 * =============
 * Enforces the hardware pre-conditions required before the NovaGrid SDK
 * may request a task from the server.
 *
 * The gate logic (from the specification) is:
 *
 *   canWork() == TRUE  iff  ALL of the following:
 *     1. Device is connected to Wi-Fi  (zero exceptions — cellular is NEVER allowed)
 *     2. Device is charging            OR  battery level >= 70 %
 *
 * Thermal safety is handled at the WorkManager level (see [NovaWorker]) by running
 * the task thread at [android.os.Process.THREAD_PRIORITY_BACKGROUND].
 *
 * @param context  Application context (used to query system services).
 */
class HardwareGuard(private val context: Context) {

    // -----------------------------------------------------------------------
    // Public API
    // -----------------------------------------------------------------------

    /**
     * Master gate — returns `true` only when ALL hardware conditions are met.
     *
     * Call this before every task request.  If it returns `false`, the SDK
     * must NOT contact the server and should reschedule via WorkManager
     * constraints instead.
     */
    fun canWork(): Boolean {
        val wifi    = isConnectedToWifi()
        val energy  = isChargingOrSufficientBattery()

        return wifi && energy
    }

    /**
     * Returns a detailed snapshot of all hardware conditions.
     * Useful for debugging, telemetry, and unit tests.
     */
    fun snapshot(): HardwareSnapshot {
        val batteryLevel = getBatteryLevel()
        val charging     = isCharging()
        val wifi         = isConnectedToWifi()

        return HardwareSnapshot(
            isWifi              = wifi,
            isCharging          = charging,
            batteryLevelPercent = batteryLevel,
            energyConditionMet  = charging || batteryLevel >= MINIMUM_BATTERY_PERCENT,
            canWork             = wifi && (charging || batteryLevel >= MINIMUM_BATTERY_PERCENT),
        )
    }

    // -----------------------------------------------------------------------
    // Condition: Network
    // -----------------------------------------------------------------------

    /**
     * Returns `true` iff the active network has Wi-Fi transport capability.
     *
     * Note: [NetworkCapabilities.TRANSPORT_WIFI] covers both standard 802.11
     * Wi-Fi and Wi-Fi Aware connections.  It does NOT include cellular or
     * Ethernet, which are explicitly excluded from NovaGrid operation.
     */
    fun isConnectedToWifi(): Boolean {
        val cm = context.getSystemService(Context.CONNECTIVITY_SERVICE)
                as? ConnectivityManager
            ?: return false

        val network = cm.activeNetwork ?: return false
        val caps    = cm.getNetworkCapabilities(network) ?: return false

        return caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)
            && caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)
            && caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED)
    }

    // -----------------------------------------------------------------------
    // Condition: Energy
    // -----------------------------------------------------------------------

    /**
     * Returns `true` if the device is charging OR the battery is >= 70 %.
     *
     * Specification logic:
     *   isCharging() == TRUE
     *   OR  (!isCharging() AND batteryLevel() >= 70%)
     *
     * This simplifies to:  isCharging() || batteryLevel() >= 70
     */
    fun isChargingOrSufficientBattery(): Boolean =
        isCharging() || getBatteryLevel() >= MINIMUM_BATTERY_PERCENT

    /**
     * Returns `true` when the device is connected to an external power source
     * (AC charger, USB, or wireless charging pad).
     */
    fun isCharging(): Boolean {
        val intent = getBatteryIntent() ?: return false
        val status = intent.getIntExtra(BatteryManager.EXTRA_STATUS, -1)
        return status == BatteryManager.BATTERY_STATUS_CHARGING
            || status == BatteryManager.BATTERY_STATUS_FULL
    }

    /**
     * Returns the current battery level as a percentage (0–100).
     * Returns -1 if the battery information is unavailable.
     */
    fun getBatteryLevel(): Int {
        val intent = getBatteryIntent() ?: return -1
        val level  = intent.getIntExtra(BatteryManager.EXTRA_LEVEL, -1)
        val scale  = intent.getIntExtra(BatteryManager.EXTRA_SCALE, -1)
        if (level < 0 || scale <= 0) return -1
        return (level.toFloat() / scale.toFloat() * 100f).toInt()
    }

    // -----------------------------------------------------------------------
    // Private helpers
    // -----------------------------------------------------------------------

    /** Queries the sticky battery-changed broadcast for current battery state. */
    private fun getBatteryIntent(): Intent? =
        context.registerReceiver(
            null,
            IntentFilter(Intent.ACTION_BATTERY_CHANGED)
        )

    // -----------------------------------------------------------------------
    // Constants
    // -----------------------------------------------------------------------

    companion object {
        /**
         * Minimum battery level (%) required when the device is NOT charging.
         * Below this threshold, the SDK will not request work to protect the
         * user's day-to-day device experience.
         */
        const val MINIMUM_BATTERY_PERCENT: Int = 70
    }
}

// ---------------------------------------------------------------------------
// Data class: Hardware snapshot
// ---------------------------------------------------------------------------

/**
 * Immutable snapshot of all hardware guard conditions at a given moment.
 *
 * @property isWifi              True if connected to a validated Wi-Fi network.
 * @property isCharging          True if an external power source is connected.
 * @property batteryLevelPercent Current battery percentage (0–100, or -1 if unknown).
 * @property energyConditionMet  True if charging or battery >= 70 %.
 * @property canWork             True if ALL conditions are satisfied.
 */
data class HardwareSnapshot(
    val isWifi: Boolean,
    val isCharging: Boolean,
    val batteryLevelPercent: Int,
    val energyConditionMet: Boolean,
    val canWork: Boolean,
)
