package com.voiceagent.app.engine

import android.content.Context
import android.util.Log
import com.voiceagent.app.accessibility.ParsedUiSnapshot
import com.voiceagent.app.locale.LocaleConfig
import com.voiceagent.app.network.InstalledAppDto
import com.voiceagent.app.network.ServerMessage
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch

private const val TAG = "OnDeviceEngine"

/**
 * 100% on-device local agent engine. Runs directly on the phone with zero network reliance,
 * maintaining the FSM state machine, step execution pipeline, spatial memory, and safety gates.
 */
class OnDeviceAgentEngine(
    context: Context,
    private val onEmitMessage: (ServerMessage) -> Unit
) {
    companion object {
        const val MAX_SWIPES_PER_STEP = 5
        const val MAX_TOTAL_ACTIONS = 12
        const val MIN_CONFIDENCE = 0.40f
    }

    val spatialMemory = OnDeviceSpatialMemory(context)
    val planner = OnDevicePlanner()
    val executor = OnDeviceExecutor()

    var state: String = "IDLE"
        private set

    private var steps: MutableList<String> = mutableListOf()
    private var stepIndex: Int = 0
    private var swipesInStep: Int = 0
    private var totalActions: Int = 0
    private var lastAction: String? = null
    private var pendingConfirmation: ExecutorDecision? = null
    private var pendingClarificationContext: String? = null
    private var awaitingLaunchApp: String? = null

    private val installedPkgMap = mutableMapOf<String, String>()
    private val installedAppLabels = mutableListOf<InstalledAppDto>()

    fun setInstalledApps(apps: List<InstalledAppDto>) {
        installedAppLabels.clear()
        installedAppLabels.addAll(apps)
        for (app in apps) {
            installedPkgMap[app.label.lowercase()] = app.packageName
            spatialMemory.recordPackage(app.label, app.packageName)
        }
    }

    private val engineScope = CoroutineScope(SupervisorJob() + Dispatchers.Default)

    fun onVoiceCommand(
        text: String,
        confidence: Float,
        durationMs: Long,
        locale: LocaleConfig,
        currentPkg: String?
    ) {
        val clean = text.trim()
        Log.i(TAG, "=== [VOICE COMMAND RECEIVED] ===")
        Log.i(TAG, "Text: \"$clean\" (confidence=$confidence, duration=${durationMs}ms, locale=${locale.code}, app=$currentPkg)")
        if (clean.isBlank()) {
            emitError("no_speech", locale.string("no_speech_detected", "Didn't catch that. Please speak again."))
            return
        }

        // Handle verbal confirmation inside CONFIRMING
        if (state == "CONFIRMING" && pendingConfirmation != null) {
            val low = clean.lowercase()
            val isYes = listOf("yes", "haan", "ha", "sure", "ok", "confirm", "proceed", "chalu", "thik").any { low.contains(it) }
            val isNo = listOf("no", "nahin", "nahi", "mat", "cancel", "stop", "rok", "roko", "na").any { low.contains(it) }
            if (isYes) {
                Log.i(TAG, "Verbal confirmation accepted: YES")
                onConfirmResponse(approved = true, locale = locale)
                return
            } else if (isNo) {
                Log.i(TAG, "Verbal confirmation rejected: NO")
                onConfirmResponse(approved = false, locale = locale)
                return
            }
        }

        transition("PLANNING")
        onEmitMessage(ServerMessage.StateUpdate(state = "PLANNING", stepIndex = 0, totalSteps = 0))

        engineScope.launch {
            val translatedText = if (locale.code.startsWith("en", ignoreCase = true)) {
                clean
            } else {
                OnDeviceTranslator.translateToEnglish(clean, locale.code)
            }
            Log.i(TAG, "On-device translation: \"$clean\" -> \"$translatedText\"")

            val currentAppName = resolveCurrentAppName(currentPkg)
            val combinedText = if (pendingClarificationContext != null) {
                "${pendingClarificationContext} $translatedText".trim()
            } else {
                translatedText
            }

            var planResult = planner.plan(combinedText, locale, installedAppLabels, currentAppName)
            // If combined clarification fails, fallback to translated text alone
            if (pendingClarificationContext != null && (planResult.clarify != null || planResult.steps.isEmpty())) {
                val singleResult = planner.plan(translatedText, locale, installedAppLabels, currentAppName)
                if (singleResult.steps.isNotEmpty() && singleResult.clarify == null) {
                    planResult = singleResult
                }
            }
            pendingClarificationContext = null

            if (planResult.clarify != null || planResult.steps.isEmpty()) {
                val clarifyMsg = planResult.clarify ?: locale.string("clarify_generic", "Could you clarify what app or action you want?")
                pendingClarificationContext = translatedText
                Log.i(TAG, "[Clarification Required] $clarifyMsg")
                transition("IDLE")
                onEmitMessage(ServerMessage.ClarifyPrompt(message = clarifyMsg))
                return@launch
            }

            resetExecutionState()
            steps = planResult.steps.toMutableList()
            stepIndex = 0
            Log.i(TAG, "[Plan Created] ${steps.size} steps: $steps")
            transition("EXECUTING")
            advanceExecution(currentPkg, locale)
        }
    }

    fun onUiSnapshot(
        snapshot: ParsedUiSnapshot,
        installedApps: List<InstalledAppDto>?,
        locale: LocaleConfig
    ) {
        if (!installedApps.isNullOrEmpty()) {
            setInstalledApps(installedApps)
        }

        if (snapshot.secureScreen) {
            emitError("secure_screen", locale.string("secure_screen", "This screen is protected. Please tap manually."))
            return
        }

        if (state != "VERIFYING") return

        // Check if awaiting an app launch
        val targetApp = awaitingLaunchApp
        if (targetApp != null) {
            val pkg = snapshot.packageName.orEmpty().lowercase()
            val expectedPkg = installedPkgMap[targetApp.lowercase()] ?: targetApp.lowercase()
            if (pkg.contains(expectedPkg) || !isLauncherScreen(snapshot)) {
                stepIndex++
                swipesInStep = 0
                lastAction = null
                awaitingLaunchApp = null
            }
        }

        if (stepIndex >= steps.size) {
            emitDone(locale.string("done", "Done"))
            return
        }

        transition("EXECUTING")
        advanceExecution(snapshot.packageName, locale, snapshot)
    }

    fun onConfirmResponse(approved: Boolean, locale: LocaleConfig) {
        if (state != "CONFIRMING" || pendingConfirmation == null) {
            onEmitMessage(ServerMessage.StateUpdate(state = state))
            return
        }

        val decision = pendingConfirmation!!
        pendingConfirmation = null

        if (!approved) {
            emitDone(locale.string("stopped", "Stopped."))
            return
        }

        totalActions++
        lastAction = "tapped:${decision.confirmLabel}"
        transition("VERIFYING")
        onEmitMessage(
            ServerMessage.ExecuteAction(
                action = decision.action,
                id = decision.id,
                text = decision.text,
                packageName = decision.packageName,
                statusText = decision.statusText
            )
        )
    }

    fun onCancel(locale: LocaleConfig) {
        emitDone(locale.string("stopped", "Stopped."))
    }

    private fun advanceExecution(
        currentPkg: String?,
        locale: LocaleConfig,
        snapshot: ParsedUiSnapshot? = null
    ) {
        while (stepIndex < steps.size) {
            val currentStep = steps[stepIndex]
            Log.i(TAG, "-> [STEP ${stepIndex + 1}/${steps.size}] Goal: \"$currentStep\" (currentPkg=$currentPkg, nodes=${snapshot?.nodes?.size ?: 0})")

            // App launch step
            if (currentStep.startsWith("open ", ignoreCase = true)) {
                val appTarget = currentStep.substring(5).trim()
                val pkg = installedPkgMap[appTarget.lowercase()]
                    ?: spatialMemory.getPackage(appTarget)
                if (pkg != null) {
                    awaitingLaunchApp = appTarget
                    totalActions++
                    transition("VERIFYING")
                    Log.i(TAG, "Action: launch_package -> $pkg ($appTarget)")
                    onEmitMessage(
                        ServerMessage.ExecuteAction(
                            action = "launch_package",
                            packageName = pkg,
                            statusText = locale.string("opening_app", "Opening $appTarget…")
                        )
                    )
                    return
                }
            }

            val nodes = snapshot?.nodes.orEmpty()
            if (nodes.isEmpty()) {
                // Request snapshot to let screen settle
                transition("VERIFYING")
                Log.i(TAG, "No nodes visible yet, requesting snapshot inspection...")
                onEmitMessage(
                    ServerMessage.ExecuteAction(
                        action = "snapshot",
                        statusText = locale.string("inspecting", "Inspecting…")
                    )
                )
                return
            }

            val decision = executor.decide(
                goal = currentStep,
                lastAction = lastAction,
                nodes = nodes,
                packageName = currentPkg,
                installedPkgMap = installedPkgMap
            )

            Log.i(TAG, "Executor Decision: action=${decision.action}, id=${decision.id}, text='${decision.text.orEmpty()}', status='${decision.statusText}'")

            if (decision.action == "done") {
                Log.i(TAG, "Step ${stepIndex + 1} completed!")
                stepIndex++
                swipesInStep = 0
                lastAction = null
                awaitingLaunchApp = null
                continue
            }

            if (totalActions >= MAX_TOTAL_ACTIONS) {
                Log.w(TAG, "Max action limit reached: $totalActions")
                emitError("max_steps", locale.string("error_max_steps", "Maximum action limit reached."))
                return
            }

            if (decision.action.startsWith("swipe_")) {
                if (swipesInStep >= MAX_SWIPES_PER_STEP) {
                    Log.w(TAG, "Max swipes reached for step $stepIndex")
                    emitError("max_swipes", locale.string("error_max_swipes", "Could not find the item after scrolling. Stopping safely."))
                    return
                }
                swipesInStep++
            }

            // High-stakes confirmation gate
            if (decision.isHighStakes && decision.action == "tap") {
                pendingConfirmation = decision
                transition("CONFIRMING")
                Log.i(TAG, "Safety Confirmation Prompt: \"${decision.confirmPrompt}\"")
                onEmitMessage(
                    ServerMessage.RequestConfirmation(
                        action = "tap",
                        id = decision.id,
                        label = decision.confirmLabel,
                        prompt = decision.confirmPrompt,
                        yesWords = listOf("yes", "haan", "ok", "confirm"),
                        noWords = listOf("no", "nahi", "cancel", "stop")
                    )
                )
                return
            }

            totalActions++
            lastAction = when (decision.action) {
                "tap" -> "tapped:${decision.confirmLabel.ifBlank { "button" }}"
                "type" -> "typed:${decision.text ?: ""}"
                else -> decision.action
            }

            transition("VERIFYING")
            onEmitMessage(
                ServerMessage.ExecuteAction(
                    action = decision.action,
                    id = decision.id,
                    text = decision.text,
                    packageName = decision.packageName,
                    statusText = decision.statusText
                )
            )
            return
        }

        Log.i(TAG, "All steps finished successfully!")
        emitDone(locale.string("done", "Done"))
    }

    private fun resolveCurrentAppName(pkg: String?): String? {
        val p = pkg?.lowercase() ?: return null
        return when {
            p.contains("whatsapp") -> "WhatsApp"
            p.contains("youtube") -> "YouTube"
            p.contains("settings") -> "Settings"
            p.contains("camera") -> "Camera"
            p.contains("dialer") || p.contains("phone") -> "Phone"
            else -> null
        }
    }

    private fun isLauncherScreen(snapshot: ParsedUiSnapshot): Boolean {
        val pkg = snapshot.packageName.orEmpty().lowercase()
        return pkg.contains("launcher") || pkg.contains("systemui")
    }

    private fun transition(newState: String) {
        state = newState
    }

    private fun resetExecutionState() {
        stepIndex = 0
        swipesInStep = 0
        totalActions = 0
        lastAction = null
        pendingConfirmation = null
        awaitingLaunchApp = null
    }

    private fun emitDone(message: String) {
        transition("IDLE")
        resetExecutionState()
        onEmitMessage(ServerMessage.Done(message = message))
        onEmitMessage(ServerMessage.StateUpdate(state = "IDLE", message = message))
    }

    private fun emitError(code: String, message: String) {
        transition("IDLE")
        resetExecutionState()
        onEmitMessage(ServerMessage.Error(code = code, message = message))
        onEmitMessage(ServerMessage.StateUpdate(state = "IDLE", message = message))
    }
}
