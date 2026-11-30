package com.voiceagent.app.engine

import android.util.Log
import com.voiceagent.app.locale.LocaleConfig
import com.voiceagent.app.network.InstalledAppDto
import java.util.regex.Pattern

private const val TAG = "OnDevicePlanner"

data class PlannerResult(
    val steps: List<String>,
    val clarify: String?
)

/**
 * High-speed, zero-dependency offline intent planner implemented in pure Kotlin.
 * Maps natural voice commands across English, Hindi, and Indian dialects into
 * concrete, ordered subgoals for device execution.
 */
class OnDevicePlanner {

    companion object {
        private val DEFAULT_APPS = listOf(
            "WhatsApp", "YouTube", "Settings", "Camera", "Phone",
            "Messages", "Contacts", "Chrome", "Gallery", "Maps",
            "Gmail", "Clock", "Calculator", "Calendar", "Spotify"
        )

        private val CLAUSE_SPLIT = Pattern.compile(
            "\\b(?:and then|and|aur phir|aur|then|phir|tarpor|ebong|o|kintu)\\b|[,;]",
            Pattern.CASE_INSENSITIVE
        )

        private val NON_NAME_WORDS = setOf(
            "a", "an", "the", "and", "app", "attach", "back", "call", "dial",
            "photo", "pic", "image", "video", "message", "text", "hi", "hello",
            "to", "in", "on", "at", "via", "using", "with", "from", "pe", "par",
            "ko", "se", "me", "mein", "send", "share", "forward", "whatsapp"
        )

        private val CANONICAL_SETTINGS = mapOf(
            "wifi" to "Wi-Fi",
            "wi fi" to "Wi-Fi",
            "wi-fi" to "Wi-Fi",
            "bluetooth" to "Bluetooth",
            "hotspot" to "Hotspot",
            "airplane mode" to "Airplane mode",
            "flight mode" to "Airplane mode",
            "torch" to "Flashlight",
            "flashlight" to "Flashlight",
            "location" to "Location",
            "gps" to "Location",
            "mobile data" to "Mobile data",
            "data" to "Mobile data"
        )
    }

    fun plan(
        utterance: String,
        locale: LocaleConfig,
        installedApps: List<InstalledAppDto>,
        currentApp: String? = null
    ): PlannerResult {
        val clean = utterance.trim().replace(Regex("\\s+"), " ")
        if (clean.isBlank()) {
            return PlannerResult(
                steps = emptyList(),
                clarify = locale.string("no_speech_detected", "Didn't catch that. Please speak again.")
            )
        }

        val appLabels = buildAppPool(installedApps)
        val clauses = clean.split(CLAUSE_SPLIT).map { it.trim() }.filter { it.isNotBlank() }
        val targetClauses = if (clauses.isEmpty()) listOf(clean) else clauses
        Log.i(TAG, "Planning: \"$clean\" (clauses=$targetClauses, currentApp=$currentApp)")

        val allSteps = mutableListOf<String>()
        for (clause in targetClauses) {
            val (steps, clarify) = planSingleClause(clause, appLabels, locale, currentApp)
            if (clarify != null) {
                Log.i(TAG, "Clause \"$clause\" needs clarification: $clarify")
                return PlannerResult(steps = emptyList(), clarify = clarify)
            }
            for (step in steps) {
                if (allSteps.isEmpty() || !allSteps.last().equals(step, ignoreCase = true)) {
                    allSteps.add(step)
                }
            }
        }

        if (allSteps.isEmpty()) {
            return PlannerResult(
                steps = emptyList(),
                clarify = locale.string("clarify_generic", "Could you clarify what app or action you want?")
            )
        }

        Log.i(TAG, "Generated plan: $allSteps")
        return PlannerResult(steps = allSteps, clarify = null)
    }

    private fun planSingleClause(
        clause: String,
        appLabels: List<String>,
        locale: LocaleConfig,
        currentApp: String?
    ): Pair<List<String>, String?> {
        val low = clause.lowercase().trim()

        // 1. Direct UI navigation
        if (low in listOf("go back", "back", "peeche jao", "piche")) return listOf("back") to null
        if (low in listOf("go home", "home", "home screen")) return listOf("home") to null
        if (low in listOf("scroll down", "swipe up", "neeche jao", "niche")) return listOf("swipe_up") to null
        if (low in listOf("scroll up", "swipe down", "upar jao")) return listOf("swipe_down") to null

        val tapMatch = Regex("^(?:tap|click|select|press|dabao|chuno)\\s+(.+)$", RegexOption.IGNORE_CASE).find(clause)
        if (tapMatch != null) {
            return listOf("tap ${tapMatch.groupValues[1].trim()}") to null
        }

        val typeMatch = Regex("^(?:type|enter|likho)\\s+(.+)$", RegexOption.IGNORE_CASE).find(clause)
        if (typeMatch != null) {
            return listOf("type ${typeMatch.groupValues[1].trim()}") to null
        }

        // 2. Settings toggles ("turn off Wi-Fi", "Wi-Fi chalu karo", "enable Bluetooth")
        val togglePrefix = Regex("^(?:please\\s+)?(?:turn|switch)\\s+(on|off)\\s+(.+)$", RegexOption.IGNORE_CASE).find(clause)
            ?: Regex("^(?:please\\s+)?(enable|disable)\\s+(.+)$", RegexOption.IGNORE_CASE).find(clause)
        if (togglePrefix != null) {
            val rawAction = togglePrefix.groupValues[1].lowercase()
            val state = if (rawAction in listOf("on", "enable")) "on" else "off"
            val rawTarget = togglePrefix.groupValues[2].trim()
            val canonical = CANONICAL_SETTINGS[rawTarget.lowercase()] ?: rawTarget.replaceFirstChar { it.uppercase() }
            return listOf("open Settings", "turn $state $canonical") to null
        }

        val toggleSuffix = Regex("^(.+?)\\s+(?:turn\\s+(on|off)|band\\s+karo|chalu\\s+karo|on\\s+karo|off\\s+karo)$", RegexOption.IGNORE_CASE).find(clause)
        if (toggleSuffix != null) {
            val rawTarget = toggleSuffix.groupValues[1].trim()
            val rawAction = toggleSuffix.groupValues[2].lowercase()
            val state = if (rawAction == "off" || low.contains("band")) "off" else "on"
            val canonical = CANONICAL_SETTINGS[rawTarget.lowercase()] ?: rawTarget.replaceFirstChar { it.uppercase() }
            return listOf("open Settings", "turn $state $canonical") to null
        }

        // 3. Search & Play intents
        val searchIn = Regex("^(?:please\\s+)?(?:open\\s+)?(?:search|find|look)\\s+(?:for\\s+)?(.+?)\\s+(?:on|in|from|via|using|pe|par|me|mein)\\s+(.+)$", RegexOption.IGNORE_CASE).find(clause)
        if (searchIn != null) {
            val query = searchIn.groupValues[1].trim { it in " .?!'\"" }
            val targetAppRaw = searchIn.groupValues[2].trim { it in " .?!'\"" }
            val appName = findAppInText(targetAppRaw, appLabels) ?: targetAppRaw
            return listOf("open $appName", "tap Search", "type $query", "tap $query") to null
        }

        val appSearch = Regex("^(?:please\\s+)?open\\s+(.+?)\\s+(?:and\\s+)?(?:search|find|look)\\s+(?:for\\s+)?(.+)$", RegexOption.IGNORE_CASE).find(clause)
        if (appSearch != null) {
            val targetAppRaw = appSearch.groupValues[1].trim { it in " .?!'\"" }
            val query = appSearch.groupValues[2].trim { it in " .?!'\"" }
            val appName = findAppInText(targetAppRaw, appLabels) ?: targetAppRaw
            return listOf("open $appName", "tap Search", "type $query", "tap $query") to null
        }

        val playMatch = Regex("^(?:please\\s+)?(?:play|suno|sunao|shonao|chalao|bajao)\\s+(.+?)(?:\\s+(?:on|in|from|via|using|pe|par|me|mein)\\s+(.+))?$", RegexOption.IGNORE_CASE).find(clause)
        if (playMatch != null && !low.contains("store") && !low.contains("game")) {
            val query = playMatch.groupValues[1].trim { it in " .?!'\"" }
            val appRaw = playMatch.groupValues.getOrNull(2)
            val appName = (if (!appRaw.isNullOrBlank()) findAppInText(appRaw, appLabels) else null) ?: currentApp ?: "YouTube"
            return listOf("open $appName", "tap Search", "type $query", "tap $query") to null
        }

        val searchStandalone = Regex("^(?:please\\s+)?(?:search|find|look|dhoondho|khojo)\\s+(?:for\\s+)?(.+)$", RegexOption.IGNORE_CASE).find(clause)
        if (searchStandalone != null) {
            val queryRaw = searchStandalone.groupValues[1].trim { it in " .?!'\"" }
            val tailMatch = Regex("^(.*?)(?:\\s+(?:on|in|from|via|using|pe|par))?\\s+([A-Za-z0-9_.-]+)$", RegexOption.IGNORE_CASE).find(queryRaw)
            if (tailMatch != null) {
                val candQuery = tailMatch.groupValues[1].trim()
                val candApp = tailMatch.groupValues[2].trim()
                val matchedApp = findAppInText(candApp, appLabels)
                if (matchedApp != null && candQuery.isNotBlank()) {
                    return listOf("open $matchedApp", "tap Search", "type $candQuery", "tap $candQuery") to null
                }
            }
            val appName = currentApp ?: "YouTube"
            return listOf("open $appName", "tap Search", "type $queryRaw", "tap $queryRaw") to null
        }

        // 4. Messaging & Photo sharing intents
        if (Regex("\\b(?:send|share|forward|bhej|pathao|pathiye)\\b", RegexOption.IGNORE_CASE).containsMatchIn(clause)) {
            val isMedia = Regex("\\b(?:photo|pic|picture|image|video)\\b", RegexOption.IGNORE_CASE).containsMatchIn(clause)
            val appName = findAppInText(clause, appLabels) ?: currentApp ?: "WhatsApp"
            val recipient = extractRecipient(clause, appName)
            if (recipient == null) {
                return emptyList<String>() to "Who should I send this to?"
            }
            return if (isMedia) {
                val desc = extractMediaDescriptor(clause)
                val attachStep = if (desc.isNotBlank()) "attach $desc photo" else "attach photo"
                listOf("open $appName", "tap $recipient", attachStep, "tap Send") to null
            } else {
                val msgMatch = Regex("\\b(?:send|message|text)\\s+(?:the\\s+message\\s+)?[\"']?(.+?)[\"']?\\s+to\\b", RegexOption.IGNORE_CASE).find(clause)
                val msgText = msgMatch?.groupValues?.get(1)?.trim() ?: "Hi"
                listOf("open $appName", "tap $recipient", "type $msgText", "tap Send") to null
            }
        }

        // 5. Calling intents
        if (Regex("\\b(?:call|dial|phone|phone lagao)\\b", RegexOption.IGNORE_CASE).containsMatchIn(clause)) {
            val appName = findAppInText(clause, appLabels) ?: currentApp ?: "Phone"
            val recipient = extractRecipient(clause, appName)
            if (recipient == null) {
                return emptyList<String>() to "Who would you like me to call?"
            }
            return listOf("open $appName", "tap $recipient", "tap Call") to null
        }

        // 6. App launch ("open WhatsApp", "launch Settings", "YouTube kholo", "YouTube khulo")
        val openPrefix = Regex("^(?:please\\s+)?(?:open|launch|start|kholo|khol|khol\\s+do|open\\s+karo|khulo|khul|khule\\s+dao)\\s+(.+)$", RegexOption.IGNORE_CASE).find(clause)
        if (openPrefix != null) {
            val targetRaw = openPrefix.groupValues[1].trim { it in " .?!'\"" }
            val matched = findAppInText(targetRaw, appLabels) ?: targetRaw
            return listOf("open $matched") to null
        }

        val openSuffix = Regex("^(.+?)\\s+(?:open|kholo|khol|khol\\s+do|open\\s+karo|chalu\\s+karo|khulo|khul|khule\\s+dao)$", RegexOption.IGNORE_CASE).find(clause)
        if (openSuffix != null) {
            val targetRaw = openSuffix.groupValues[1].trim { it in " .?!'\"" }
            val matched = findAppInText(targetRaw, appLabels) ?: targetRaw
            return listOf("open $matched") to null
        }

        // Single word or phrase matching an installed app
        val directApp = findAppInText(clause, appLabels)
        if (directApp != null) {
            return listOf("open $directApp") to null
        }

        return emptyList<String>() to "Could you clarify what app or action you want?"
    }

    private fun buildAppPool(installedApps: List<InstalledAppDto>): List<String> {
        val pool = linkedSetOf<String>()
        installedApps.forEach { pool.add(it.label) }
        DEFAULT_APPS.forEach { pool.add(it) }
        return pool.sortedByDescending { it.length }
    }

    private fun findAppInText(text: String, appLabels: List<String>): String? {
        val clean = text.trim()
        for (app in appLabels) {
            val pattern = Pattern.compile("(?<!\\w)" + Pattern.quote(app) + "(?!\\w)", Pattern.CASE_INSENSITIVE)
            if (pattern.matcher(clean).find()) {
                return app
            }
        }
        return null
    }

    private fun extractRecipient(clause: String, appName: String?): String? {
        val appLow = appName?.lowercase() ?: ""

        val toMatch = Regex("\\bto\\s+([A-Za-z0-9'-]+(?:\\s+[A-Za-z0-9'-]+)?)", RegexOption.IGNORE_CASE).find(clause)
        if (toMatch != null) {
            val cand = cleanRecipient(toMatch.groupValues[1])
            if (cand.isNotBlank() && cand.lowercase() != appLow && cand.lowercase() !in NON_NAME_WORDS) {
                return cand.replaceFirstChar { it.uppercase() }
            }
        }

        val koMatch = Regex("\\b([A-Za-z0-9'-]+(?:\\s+[A-Za-z0-9'-]+)?)\\s+ko\\b", RegexOption.IGNORE_CASE).find(clause)
        if (koMatch != null) {
            val cand = cleanRecipient(koMatch.groupValues[1])
            if (cand.isNotBlank() && cand.lowercase() != appLow && cand.lowercase() !in NON_NAME_WORDS) {
                return cand.replaceFirstChar { it.uppercase() }
            }
        }

        val verbMatch = Regex("\\b(?:call|dial|message|text)\\s+([A-Za-z0-9'-]+(?:\\s+[A-Za-z0-9'-]+)?)", RegexOption.IGNORE_CASE).find(clause)
        if (verbMatch != null) {
            val cand = cleanRecipient(verbMatch.groupValues[1])
            if (cand.isNotBlank() && cand.lowercase() != appLow && cand.lowercase() !in NON_NAME_WORDS) {
                return cand.replaceFirstChar { it.uppercase() }
            }
        }

        return null
    }

    private fun cleanRecipient(raw: String): String {
        var c = raw.trim().replace(Regex("^(?:pe|par|ko|se|mein|me|to|in|on|at)\\s+", RegexOption.IGNORE_CASE), "")
        c = c.replace(Regex("\\s+(?:via|on|in|from|using|through|with|pe|par|se|ko)\\b.*$", RegexOption.IGNORE_CASE), "")
        return c.trim()
    }

    private fun extractMediaDescriptor(clause: String): String {
        val m = Regex("([A-Za-z0-9'-]+)\\s+(?:wala|wali|wale)\\s+photo", RegexOption.IGNORE_CASE).find(clause)
            ?: Regex("photo\\s+(?:of\\s+)?([A-Za-z0-9'-]+)", RegexOption.IGNORE_CASE).find(clause)
        return m?.groupValues?.get(1)?.trim().orEmpty()
    }
}
