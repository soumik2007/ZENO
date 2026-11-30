package com.voiceagent.app.engine

import android.content.Context
import android.content.SharedPreferences

/**
 * On-device spatial memory for caching learned app packages and navigation shortcuts.
 * Stored locally in Android SharedPreferences for zero-latency offline access.
 */
class OnDeviceSpatialMemory(context: Context) {
    private val prefs: SharedPreferences = context.getSharedPreferences(
        "voice_agent_spatial_memory",
        Context.MODE_PRIVATE
    )

    fun getPackage(appName: String): String? {
        val key = "pkg_${appName.trim().lowercase()}"
        return prefs.getString(key, null)
    }

    fun recordPackage(appName: String, packageName: String) {
        val key = "pkg_${appName.trim().lowercase()}"
        prefs.edit().putString(key, packageName.trim()).apply()
    }

    fun getAllKnownPackages(): Map<String, String> {
        val all = prefs.all
        val result = mutableMapOf<String, String>()
        for ((k, v) in all) {
            if (k.startsWith("pkg_") && v is String) {
                result[k.removePrefix("pkg_")] = v
            }
        }
        return result
    }

    fun clear() {
        prefs.edit().clear().apply()
    }
}
