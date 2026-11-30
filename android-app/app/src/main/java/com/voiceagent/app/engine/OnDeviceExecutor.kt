package com.voiceagent.app.engine

import android.util.Log
import com.voiceagent.app.accessibility.UiNodeDto
import kotlin.math.max
import kotlin.math.min

private const val TAG = "OnDeviceExecutor"

data class ExecutorDecision(
    val action: String,
    val id: Int? = null,
    val text: String? = null,
    val packageName: String? = null,
    val statusText: String = "",
    val isHighStakes: Boolean = false,
    val confirmLabel: String = "",
    val confirmPrompt: String = ""
)

/**
 * On-device local action decider and node matcher.
 * Evaluates live accessibility nodes against the current subgoal and dispatches
 * concrete interactions with safety gates.
 */
class OnDeviceExecutor {

    companion object {
        const val FUZZY_THRESHOLD = 75.0

        private val HIGH_STAKES_REGEX = Regex(
            "\\b(?:pay|payment|upi|transfer|buy|purchase|delete|erase|clear\\s+all|uninstall|remove|format|reset)\\b",
            RegexOption.IGNORE_CASE
        )
    }

    fun isHighStakes(label: String, action: String = "tap"): Boolean {
        if (action != "tap" || label.isBlank()) return false
        return HIGH_STAKES_REGEX.containsMatchIn(label)
    }

    fun decide(
        goal: String,
        lastAction: String?,
        nodes: List<UiNodeDto>,
        packageName: String?,
        installedPkgMap: Map<String, String>
    ): ExecutorDecision {
        val cleanGoal = goal.trim()
        val lowGoal = cleanGoal.lowercase()
        Log.i(TAG, "Deciding action for goal: \"$cleanGoal\" (lastAction=$lastAction, nodes=${nodes.size}, pkg=$packageName)")

        // 1. "open <App>"
        if (lowGoal.startsWith("open ")) {
            val appTarget = cleanGoal.substring(5).trim()
            val matchedPkg = installedPkgMap[appTarget.lowercase()]
            if (matchedPkg != null) {
                return ExecutorDecision(
                    action = "launch_package",
                    packageName = matchedPkg,
                    statusText = "Opening $appTarget…"
                )
            }
            val node = bestNodeMatch(appTarget, nodes, clickableOnly = true)
                ?: bestNodeMatch(appTarget, nodes, clickableOnly = false)
            if (node != null) {
                if (lastAction?.equals("tapped:${node.label}", ignoreCase = true) == true) {
                    return ExecutorDecision(action = "done", statusText = "Done")
                }
                return ExecutorDecision(
                    action = "tap",
                    id = node.id,
                    statusText = "Tapping ${node.label}…"
                )
            }
            return ExecutorDecision(action = "home", statusText = "Finding $appTarget…")
        }

        // 2. "turn on/off <Setting>"
        val toggleMatch = Regex("^turn\\s+(on|off)\\s+(.+)$", RegexOption.IGNORE_CASE).find(cleanGoal)
        if (toggleMatch != null) {
            val desiredState = toggleMatch.groupValues[1].lowercase()
            val target = toggleMatch.groupValues[2].trim()
            val node = bestNodeMatch(target, nodes, clickableOnly = false)
            if (node != null) {
                if (node.state == desiredState) {
                    return ExecutorDecision(action = "done", statusText = "Done")
                }
                if (node.state == null && lastAction?.equals("tapped:${node.label}", ignoreCase = true) == true) {
                    return ExecutorDecision(action = "done", statusText = "Done")
                }
                return ExecutorDecision(
                    action = "tap",
                    id = node.id,
                    statusText = "Tapping ${node.label}…"
                )
            }
            return ExecutorDecision(action = "swipe_up", statusText = "Looking for $target…")
        }

        // 3. "type <payload>"
        val typeMatch = Regex("^(?:type|enter)\\s+(.+)$", RegexOption.IGNORE_CASE).find(cleanGoal)
        if (typeMatch != null) {
            val payload = typeMatch.groupValues[1].trim()
            if (lastAction == "typed:$payload" || lastAction?.startsWith("typed:") == true) {
                return ExecutorDecision(action = "done", statusText = "Done")
            }
            val editable = nodes.firstOrNull { it.editable }
                ?: nodes.firstOrNull { it.type == "input" || it.label.contains("search", ignoreCase = true) || it.label.contains("type", ignoreCase = true) }
            if (editable != null) {
                return ExecutorDecision(
                    action = "type",
                    id = editable.id,
                    text = payload,
                    statusText = "Typing into ${editable.label}…"
                )
            }
            return ExecutorDecision(action = "done", statusText = "Done")
        }

        // 4. Directional swipes & Back
        if (lowGoal in listOf("back", "go back")) {
            return ExecutorDecision(action = "back", statusText = "Going back…")
        }
        if (lowGoal in listOf("swipe_up", "swipe up", "scroll down")) {
            return ExecutorDecision(action = "swipe_up", statusText = "Swiping screen…")
        }
        if (lowGoal in listOf("swipe_down", "swipe down", "scroll up")) {
            return ExecutorDecision(action = "swipe_down", statusText = "Swiping screen…")
        }

        // 5. "tap <Target>"
        val target = if (lowGoal.startsWith("tap ")) cleanGoal.substring(4).trim() else cleanGoal

        // If tap was already performed on previous turn, advance step
        if (lastAction?.startsWith("tapped:", ignoreCase = true) == true) {
            val tappedLabel = lastAction.substring(7).trim()
            if (score(target, tappedLabel) >= FUZZY_THRESHOLD ||
                target.lowercase() in listOf("search", "find", "menu", "back", "done", "music", "you")
            ) {
                return ExecutorDecision(action = "done", statusText = "Done")
            }
        }

        var node = bestNodeMatch(target, nodes, clickableOnly = true)
            ?: bestNodeMatch(target, nodes, clickableOnly = false)

        // Fallbacks for Search targets
        if (node == null && listOf("search", "find", "query").any { target.contains(it, ignoreCase = true) }) {
            node = nodes.firstOrNull { it.label.contains("search", ignoreCase = true) || it.label.contains("find", ignoreCase = true) }
                ?: nodes.firstOrNull { it.editable || it.type == "input" }
        }

        if (node != null) {
            val highStakes = isHighStakes(node.label, "tap")
            Log.i(TAG, "Matched target \"$target\" -> node #${node.id} (\"${node.label}\") (highStakes=$highStakes)")
            return ExecutorDecision(
                action = "tap",
                id = node.id,
                statusText = "Tapping ${node.label}…",
                isHighStakes = highStakes,
                confirmLabel = node.label,
                confirmPrompt = "Are you sure you want to tap ${node.label}?"
            )
        }

        // If on search bar screen and target was not found, pick first suggestion below search bar
        if (lastAction?.startsWith("typed:", ignoreCase = true) == true) {
            val suggestion = nodes.firstOrNull { n ->
                !n.editable && n.type != "input" &&
                    !listOf("navigate up", "back", "clear query", "voice search", "search youtube", "search").any {
                        n.label.contains(it, ignoreCase = true)
                    }
            }
            if (suggestion != null) {
                return ExecutorDecision(
                    action = "tap",
                    id = suggestion.id,
                    statusText = "Selecting ${suggestion.label}…"
                )
            }
            return ExecutorDecision(action = "done", statusText = "Done")
        }

        // Don't scroll away from header buttons
        if (listOf("search", "menu", "profile", "account").any { target.contains(it, ignoreCase = true) }) {
            val editable = nodes.firstOrNull { it.editable || it.type == "input" }
            if (editable != null) {
                return ExecutorDecision(action = "tap", id = editable.id, statusText = "Selecting search…")
            }
            return ExecutorDecision(action = "done", statusText = "Done")
        }

        return ExecutorDecision(action = "swipe_up", statusText = "Looking for $target…")
    }

    fun bestNodeMatch(query: String, nodes: List<UiNodeDto>, clickableOnly: Boolean): UiNodeDto? {
        var bestNode: UiNodeDto? = null
        var bestScore = 0.0
        val qClean = query.trim()

        for (node in nodes) {
            if (clickableOnly && !node.clickable && !node.editable) continue
            val s = score(qClean, node.label)
            if (s >= FUZZY_THRESHOLD && s > bestScore) {
                bestScore = s
                bestNode = node
            }
        }
        return bestNode
    }

    fun score(s1: String, s2: String): Double {
        val a = s1.trim().lowercase()
        val b = s2.trim().lowercase()
        if (a.isEmpty() || b.isEmpty()) return 0.0
        if (a == b) return 100.0
        if (b.contains(a)) return 90.0
        if (a.contains(b)) return 85.0

        // Token intersection check
        val aTokens = a.split(Regex("\\s+")).filter { it.isNotBlank() }.toSet()
        val bTokens = b.split(Regex("\\s+")).filter { it.isNotBlank() }.toSet()
        if (aTokens.isNotEmpty() && bTokens.isNotEmpty()) {
            val inter = aTokens.intersect(bTokens)
            if (inter.size == aTokens.size) return 92.0
            if (inter.isNotEmpty()) {
                val ratio = inter.size.toDouble() / max(aTokens.size, bTokens.size)
                if (ratio >= 0.5) return 80.0 + (ratio * 15.0)
            }
        }

        // Levenshtein similarity
        val dist = levenshteinDistance(a, b)
        val maxLen = max(a.length, b.length)
        val sim = (1.0 - (dist.toDouble() / maxLen)) * 100.0
        return max(0.0, sim)
    }

    private fun levenshteinDistance(s1: String, s2: String): Int {
        val dp = Array(s1.length + 1) { IntArray(s2.length + 1) }
        for (i in 0..s1.length) dp[i][0] = i
        for (j in 0..s2.length) dp[0][j] = j

        for (i in 1..s1.length) {
            for (j in 1..s2.length) {
                val cost = if (s1[i - 1] == s2[j - 1]) 0 else 1
                dp[i][j] = min(
                    min(dp[i - 1][j] + 1, dp[i][j - 1] + 1),
                    dp[i - 1][j - 1] + cost
                )
            }
        }
        return dp[s1.length][s2.length]
    }
}
