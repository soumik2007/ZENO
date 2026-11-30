package com.voiceagent.app.engine

import android.util.Log
import com.google.gson.JsonParser
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.OkHttpClient
import okhttp3.Request
import java.net.URLEncoder
import java.util.concurrent.TimeUnit

private const val TAG = "OnDeviceTranslator"

/**
 * High-accuracy translation engine for Indian regional languages.
 * Translates regional input (Bengali, Hindi, Tamil, Telugu, Marathi, Gujarati, etc.)
 * into English using the Google Translate API with an instant zero-network built-in rule fallback.
 */
object OnDeviceTranslator {

    private val httpClient by lazy {
        OkHttpClient.Builder()
            .connectTimeout(2, TimeUnit.SECONDS)
            .readTimeout(2, TimeUnit.SECONDS)
            .build()
    }

    // ------------------------------------------------------------------ Built-in Offline Fallback Dictionary

    private val BUILTIN_REPLACEMENTS = listOf(
        // Bengali
        Regex("এই\\s*ছবিটা\\s*পাঠিয়ে\\s*দাও", RegexOption.IGNORE_CASE) to "send this photo",
        Regex("ছবি\\s*পাঠিয়ে\\s*দাও|ছবি\\s*পাঠাও", RegexOption.IGNORE_CASE) to "send photo",
        Regex("গান\\s*শোনাও|গান\\s*চালাও|গান\\s*বাজাও", RegexOption.IGNORE_CASE) to "play music",
        Regex("ইউটিউব\\s*খুলো|ইউটিউব\\s*খোলো", RegexOption.IGNORE_CASE) to "open YouTube",
        Regex("হোয়াটসঅ্যাপ\\s*খোলো|হোয়াটসঅ্যাপ\\s*খুলো", RegexOption.IGNORE_CASE) to "open WhatsApp",
        Regex("ফোন\\s*করো|ফোন\\s*লাগান", RegexOption.IGNORE_CASE) to "call",
        Regex("ওয়াইফাই\\s*চালু\\s*করো", RegexOption.IGNORE_CASE) to "turn on Wi-Fi",
        Regex("ওয়াইফাই\\s*বন্ধ\\s*করো", RegexOption.IGNORE_CASE) to "turn off Wi-Fi",
        Regex("\\bkhulo|kholo\\b", RegexOption.IGNORE_CASE) to "open",
        Regex("\\bpathiye\\s+dao|pathao\\b", RegexOption.IGNORE_CASE) to "send",
        Regex("\\bchobi\\b", RegexOption.IGNORE_CASE) to "photo",
        Regex("\\bgaan\\b", RegexOption.IGNORE_CASE) to "music",

        // Hindi
        Regex("यह\\s*फोटो\\s*भेज\\s*दो|ये\\s*फोटो\\s*भेज\\s*दो", RegexOption.IGNORE_CASE) to "send this photo",
        Regex("फोटो\\s*भेज\\s*दो|तस्वीर\\s*भेज\\s*दो", RegexOption.IGNORE_CASE) to "send photo",
        Regex("गाना\\s*चलाओ|गाना\\s*सुनाओ|गाना\\s*बजाओ", RegexOption.IGNORE_CASE) to "play music",
        Regex("यूट्यूब\\s*खोलो", RegexOption.IGNORE_CASE) to "open YouTube",
        Regex("व्हाट्सएप\\s*खोलो|वॉट्सऐप\\s*खोलो", RegexOption.IGNORE_CASE) to "open WhatsApp",
        Regex("फोन\\s*लगाओ|कॉल\\s*करो", RegexOption.IGNORE_CASE) to "call",
        Regex("वाईफाई\\s*चालू\\s*करो", RegexOption.IGNORE_CASE) to "turn on Wi-Fi",
        Regex("वाईफाई\\s*बंद\\s*करो", RegexOption.IGNORE_CASE) to "turn off Wi-Fi",
        Regex("\\bbhej\\s+do|bhejo\\b", RegexOption.IGNORE_CASE) to "send",
        Regex("\\bkholo|khol\\s+do|chalu\\s+karo\\b", RegexOption.IGNORE_CASE) to "open",
        Regex("\\bband\\s+karo\\b", RegexOption.IGNORE_CASE) to "turn off",
        Regex("\\bgaana|gana\\b", RegexOption.IGNORE_CASE) to "music",
        Regex("\\bchalao|bajao|sunao\\b", RegexOption.IGNORE_CASE) to "play",
        Regex("\\bko\\s+message\\s+karo\\b", RegexOption.IGNORE_CASE) to "message",
        Regex("\\bko\\s+call\\s+karo\\b", RegexOption.IGNORE_CASE) to "call"
    )

    /**
     * Translates input text from the given source language code into English.
     * Uses Google Translate API, and falls back to deterministic built-in rules if offline/unreachable.
     */
    suspend fun translateToEnglish(
        text: String,
        sourceLocaleCode: String
    ): String {
        if (text.isBlank()) return text
        val clean = text.trim()

        val srcLang = sourceLocaleCode.split("-").first().lowercase()
        if (srcLang == "en") {
            return clean
        }

        // 1. Google Translate API
        try {
            val translated = withContext(Dispatchers.IO) {
                queryGoogleTranslate(clean, srcLang)
            }
            if (!translated.isNullOrBlank()) {
                Log.i(TAG, "[Google Translate] \"$clean\" ($srcLang) -> \"$translated\"")
                return translated.trim()
            }
        } catch (exc: Exception) {
            Log.w(TAG, "Google Translate API request failed (${exc.message}); using fallback rules")
        }

        // 2. Built-in deterministic rules fallback
        return fallbackRuleTranslation(clean)
    }

    private fun queryGoogleTranslate(text: String, srcLang: String): String? {
        val encoded = URLEncoder.encode(text, "UTF-8")
        val url = "https://translate.googleapis.com/translate_a/single?client=gtx&sl=$srcLang&tl=en&dt=t&q=$encoded"
        val request = Request.Builder()
            .url(url)
            .header("User-Agent", "Mozilla/5.0")
            .build()

        httpClient.newCall(request).execute().use { response ->
            if (!response.isSuccessful) return null
            val body = response.body?.string() ?: return null
            val root = JsonParser.parseString(body)
            if (!root.isJsonArray) return null
            val rootArray = root.asJsonArray
            if (rootArray.size() == 0 || !rootArray.get(0).isJsonArray) return null
            val sentences = rootArray.get(0).asJsonArray
            val sb = StringBuilder()
            for (i in 0 until sentences.size()) {
                val sentence = sentences.get(i)
                if (sentence.isJsonArray && sentence.asJsonArray.size() > 0) {
                    val piece = sentence.asJsonArray.get(0).asString
                    sb.append(piece)
                }
            }
            return sb.toString().trim()
        }
    }

    fun fallbackRuleTranslation(input: String): String {
        var current = input
        for ((regex, replacement) in BUILTIN_REPLACEMENTS) {
            current = regex.replace(current, replacement)
        }
        return current.trim()
    }
}
