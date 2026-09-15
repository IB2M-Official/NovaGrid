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
 * Enforces all hardware pre-conditions before the NovaGrid SDK is permitted
 * to contact the server and request a task.
 *
 * Gate logic (specification §4):
 * ────────────────────────────────────────────────────────────────────────
 *   isReadyForCompute() == TRUE  iff  ALL of:
 *     1. Device is connected to Wi-Fi  (cellular / Ethernet NEVER allowed)
 *     2. Device is charging  OR  battery level >= 70 %
 *
 * Thermal safety is enforced at the worker level by setting
 * [android.os.Process.THREAD_PRIORITY_BACKGROUND] before any CPU-heavy loop.
 *
 * Usage
 * ─────
 *   val guard = HardwareGuard(applicationContext)
 *   if (guard.isReadyForCompute()) { /* request a task */ }
 *
 * @param context  Application context (used to query system services only).
 */
class HardwareGuard(private val context: Context) {

    // -----------------------------------------------------------------------
    // Primary gate
    // -----------------------------------------------------------------------

    /**
     * Master boolean gate.
     *
     * Returns `true` ONLY IF:
     *   • Device is connected to a validated Wi-Fi network, AND
     *   • Device is charging OR battery >= [MINIMUM_BATTERY_PERCENT].
     *
     * This is the single call the SDK makes before attempting /workers/get-task.
     */
    fun isReadyForCompute(): Boolean =
        isConnectedToWifi() && (isCharging() || getBatteryLevel() >= MINIMUM_BATTERY_PERCENT)

    /**
     * Returns a full diagnostic snapshot — useful for telemetry payloads and
     * unit testing without having to mock every individual method.
     */
    fun snapshot(): HardwareSnapshot {
        val charging     = isCharging()
        val battery      = getBatteryLevel()
        val wifi         = isConnectedToWifi()
        val energyOk     = charging || battery >= MINIMUM_BATTERY_PERCENT
        return HardwareSnapshot(
            isWifi              = wifi,
            isCharging          = charging,
            batteryLevelPercent = battery,
            energyConditionMet  = energyOk,
            isReadyForCompute   = wifi && energyOk,
        )
    }

    // -----------------------------------------------------------------------
    // Condition 1 — Network
    // -----------------------------------------------------------------------

    /**
     * Returns `true` iff the active network has Wi-Fi transport and has been
     * validated by the OS (i.e. it has real Internet connectivity).
     *
     * [NetworkCapabilities.TRANSPORT_WIFI] covers 802.11 and Wi-Fi Aware.
     * Cellular ([TRANSPORT_CELLULAR]) and Ethernet ([TRANSPORT_ETHERNET]) are
     * explicitly NOT accepted per the specification.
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
    // Condition 2 — Energy
    // -----------------------------------------------------------------------

    /**
     * Returns `true` when the device is connected to external power
     * (AC adapter, USB host, or a wireless charging pad).
     */
    fun isCharging(): Boolean {
        val status = getBatteryIntent()
            ?.getIntExtra(BatteryManager.EXTRA_STATUS, -1)
            ?: return false
        return status == BatteryManager.BATTERY_STATUS_CHARGING
            || status == BatteryManager.BATTERY_STATUS_FULL
    }

    /**
     * Returns the current battery level as an integer percentage (0–100).
     * Returns -1 if the sticky broadcast is unavailable (should not happen
     * on any real device running Android 5+).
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

    /**
     * Queries the sticky [Intent.ACTION_BATTERY_CHANGED] broadcast.
     * This broadcast is always available without a registered receiver.
     */
    private fun getBatteryIntent(): Intent? =
        context.registerReceiver(
            null,
            IntentFilter(Intent.ACTION_BATTERY_CHANGED),
        )

    // -----------------------------------------------------------------------
    // Constants
    // -----------------------------------------------------------------------

    companion object {
        /**
         * Minimum battery level required when the device is NOT charging.
         * Spec §4: battery() >= 70 %.
         */
        const val MINIMUM_BATTERY_PERCENT: Int = 70
    }
}

// ---------------------------------------------------------------------------
// Data class — Hardware snapshot
// ---------------------------------------------------------------------------

/**
 * Immutable snapshot of all hardware guard conditions at a given instant.
 *
 * @property isWifi              Device is on a validated Wi-Fi network.
 * @property isCharging          External power source is connected.
 * @property batteryLevelPercent Current battery % (0–100, or -1 if unknown).
 * @property energyConditionMet  Charging OR battery >= 70 %.
 * @property isReadyForCompute   Master gate result — true iff all conditions met.
 */
data class HardwareSnapshot(
    val isWifi: Boolean,
    val isCharging: Boolean,
    val batteryLevelPercent: Int,
    val energyConditionMet: Boolean,
    val isReadyForCompute: Boolean,
)
