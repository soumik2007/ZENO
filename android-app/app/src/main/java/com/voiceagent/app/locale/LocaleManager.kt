package com.voiceagent.app.locale

import android.content.Context
import android.content.res.Configuration
import android.os.Handler
import android.os.Looper
import androidx.appcompat.app.AppCompatDelegate
import androidx.core.content.ContextCompat
import androidx.core.os.LocaleListCompat
import com.google.gson.Gson
import com.google.gson.annotations.SerializedName
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import java.util.Locale

data class LocaleConfig(
    @SerializedName("code") val code: String,
    @SerializedName("english_name") val englishName: String,
    @SerializedName("native_name") val nativeName: String,
    @SerializedName("rtl") val rtl: Boolean,
    @SerializedName("speech_locale") val speechLocale: String,
    @SerializedName("tts_locale") val ttsLocale: String,
    @SerializedName("greeting") val greeting: String,
    @SerializedName("yes_words") val yesWords: List<String>,
    @SerializedName("no_words") val noWords: List<String>,
    @SerializedName("strings") val strings: Map<String, String>
) {
    val isRtl: Boolean
        get() = rtl || code in LocaleManager.RTL_LOCALES

    fun string(key: String, fallback: String = ""): String = strings[key] ?: fallback

    fun format(key: String, vararg args: Pair<String, String>): String {
        var template = strings[key] ?: return ""
        for ((placeholder, value) in args) {
            template = template.replace("{$placeholder}", value)
        }
        return template
    }
}

data class TranslationsPayload(
    @SerializedName("default_locale") val defaultLocale: String = LocaleManager.DEFAULT_LOCALE,
    @SerializedName("locales") val locales: LinkedHashMap<String, LocaleConfig> = linkedMapOf()
)

class LocaleCatalog(
    val defaultLocale: String,
    val locales: LinkedHashMap<String, LocaleConfig>
) {
    val allLocales: List<LocaleConfig>
        get() = locales.values.toList()

    fun getOrDefault(code: String?): LocaleConfig {
        if (!code.isNullOrBlank()) {
            locales[code]?.let { return it }
        }
        return locales[defaultLocale]
            ?: locales[LocaleManager.DEFAULT_LOCALE]
            ?: locales.values.first()
    }

    fun isRtl(code: String?): Boolean = getOrDefault(code).isRtl

    companion object {
        private val gson = Gson()

        fun fromJson(json: String): LocaleCatalog {
            val payload = gson.fromJson(json, TranslationsPayload::class.java)
            require(payload != null && payload.locales.isNotEmpty()) {
                "translations.json must contain a non-empty locales map"
            }
            val defaultCode = payload.defaultLocale.ifBlank { LocaleManager.DEFAULT_LOCALE }
            return LocaleCatalog(defaultCode, payload.locales)
        }
    }
}

object LocaleManager {
    const val DEFAULT_LOCALE = "en-IN"
    val RTL_LOCALES: Set<String> = setOf("ks-IN", "sd-IN", "ur-IN")

    private const val PREFS_NAME = "voice_agent_prefs"
    private const val KEY_SELECTED_LOCALE = "selected_locale"
    private const val ASSETS_FILE = "translations.json"

    private val mainHandler = Handler(Looper.getMainLooper())

    @Volatile
    private var catalog: LocaleCatalog? = null

    private val _currentLocale = MutableStateFlow(fallbackEnglishConfig())
    val currentLocale: StateFlow<LocaleConfig> = _currentLocale.asStateFlow()

    val allLocales: List<LocaleConfig>
        get() = catalog?.allLocales ?: listOf(_currentLocale.value)

    @Synchronized
    fun initialize(context: Context): LocaleConfig {
        val appContext = context.applicationContext
        if (catalog == null) {
            val json = appContext.assets.open(ASSETS_FILE).bufferedReader(Charsets.UTF_8).use {
                it.readText()
            }
            catalog = LocaleCatalog.fromJson(json)
        }
        val activeCatalog = catalog!!
        val prefs = appContext.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
        // Zero auto-detect: strictly honor saved selection or default en-IN.
        val savedCode = prefs.getString(KEY_SELECTED_LOCALE, activeCatalog.defaultLocale)
        val resolved = activeCatalog.getOrDefault(savedCode)
        _currentLocale.value = resolved
        applyAppCompatLocales(resolved.code)
        return resolved
    }

    fun setLocale(context: Context, code: String): LocaleConfig {
        val appContext = context.applicationContext
        if (catalog == null) {
            initialize(appContext)
        }
        val target = catalog?.getOrDefault(code) ?: _currentLocale.value
        appContext.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            .edit()
            .putString(KEY_SELECTED_LOCALE, target.code)
            .apply()
        _currentLocale.value = target
        applyAppCompatLocales(target.code)
        return target
    }

    fun getLocale(code: String?): LocaleConfig {
        return catalog?.getOrDefault(code) ?: _currentLocale.value
    }

    fun string(key: String, fallback: String = ""): String {
        return _currentLocale.value.string(key, fallback)
    }

    fun format(key: String, vararg args: Pair<String, String>): String {
        return _currentLocale.value.format(key, *args)
    }

    fun isRtl(locale: LocaleConfig = _currentLocale.value): Boolean = locale.isRtl

    fun localizedContext(
        base: Context,
        locale: LocaleConfig = _currentLocale.value
    ): Context {
        val compatContext = ContextCompat.getContextForLanguage(base)
        val config = Configuration(compatContext.resources.configuration)
        val javaLocale = Locale.forLanguageTag(locale.code)
        config.setLocale(javaLocale)
        val directionLocale = if (locale.isRtl) Locale.forLanguageTag("ur-IN") else javaLocale
        config.setLayoutDirection(directionLocale)
        return compatContext.createConfigurationContext(config)
    }

    private fun applyAppCompatLocales(code: String) {
        val localeList = LocaleListCompat.forLanguageTags(code)
        if (Looper.myLooper() == Looper.getMainLooper()) {
            AppCompatDelegate.setApplicationLocales(localeList)
        } else {
            mainHandler.post {
                AppCompatDelegate.setApplicationLocales(localeList)
            }
        }
    }

    private fun fallbackEnglishConfig(): LocaleConfig = LocaleConfig(
        code = DEFAULT_LOCALE,
        englishName = "English",
        nativeName = "English",
        rtl = false,
        speechLocale = DEFAULT_LOCALE,
        ttsLocale = DEFAULT_LOCALE,
        greeting = "Hello! I am ready to help you.",
        yesWords = listOf("yes", "yeah", "ok", "okay", "confirm"),
        noWords = listOf("no", "nope", "cancel", "stop"),
        strings = mapOf(
            "app_title" to "ZENO",
            "listening_label" to "Listening...",
            "working_label" to "Working...",
            "confirming_label" to "Confirm Action",
            "done" to "Done",
            "stopped" to "Stopped.",
            "confirm_btn" to "Confirm",
            "cancel_btn" to "Cancel",
            "stop_btn" to "Stop",
            "secure_screen" to "This screen is protected. Please tap manually.",
            "connection_lost" to "Connection lost. Try again.",
            "tts_unavailable_banner" to "Offline voice output is unavailable for this language. Please follow the on-screen text."
        )
    )
}
