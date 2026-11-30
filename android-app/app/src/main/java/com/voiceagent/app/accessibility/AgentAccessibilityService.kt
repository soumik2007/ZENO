package com.voiceagent.app.accessibility

import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.AccessibilityServiceInfo
import android.content.Context
import android.content.Intent
import android.media.AudioManager
import android.os.Build
import android.util.Log
import android.view.KeyEvent
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo
import android.view.accessibility.AccessibilityWindowInfo
import com.voiceagent.app.engine.OnDeviceAgentEngine
import com.voiceagent.app.locale.LocaleConfig
import com.voiceagent.app.locale.LocaleManager
import com.voiceagent.app.network.AgentWebSocketClient
import com.voiceagent.app.network.AgentWebSocketListener
import com.voiceagent.app.network.ConnectionState
import com.voiceagent.app.network.InstalledAppDto
import com.voiceagent.app.network.ServerMessage
import com.voiceagent.app.overlay.FloatingPillManager
import com.voiceagent.app.voice.VoiceManager
import kotlinx.coroutines.*
import kotlinx.coroutines.flow.StateFlow

private const val TAG = "AgentA11yService"

class AgentAccessibilityService : AccessibilityService() {

    companion object {
        const val MAX_SWIPES_PER_STEP = 5
        const val MAX_TOTAL_STEPS_PER_COMMAND = 12
        const val VOLUME_HOLD_MS = 450L
        const val INTERRUPT_CANCEL_MAX_MS = 250L
        const val WAKE_TONE_MS = 120
        const val SERVER_TIMEOUT_MS = 3000L

        val HIGH_STAKES_KEYWORDS = listOf(
            "send", "pay", "delete", "remove", "call", "dial",
            "buy", "order", "transfer", "confirm payment", "uninstall"
        )

        @Volatile
        var instance: AgentAccessibilityService? = null
            private set
    }

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)

    private lateinit var pillManager: FloatingPillManager
    private lateinit var voiceManager: VoiceManager
    private var localEngine: OnDeviceAgentEngine? = null

    @Volatile
    var currentWsUrl: String = AgentWebSocketClient.DEFAULT_WS_URL
        private set

    val connectionState: StateFlow<ConnectionState>
        get() = AgentWebSocketClient.connectionState

    private var volumeHoldJob: Job? = null
    @Volatile
    private var volumeTriggerFired = false
    private var reconnectJob: Job? = null

    // ------------------------------------------------------------------ lifecycle

    override fun onServiceConnected() {
        super.onServiceConnected()
        instance = this
        Log.i(TAG, "AccessibilityService connected")
        LocaleManager.initialize(this)

        localEngine = OnDeviceAgentEngine(
            context = this,
            onEmitMessage = { message ->
                scope.launch { handleServerMessage(message) }
            }
        )

        val prefs = getSharedPreferences("voice_agent_prefs", Context.MODE_PRIVATE)
        val savedUrl = prefs.getString("ws_url", null)
        if (!savedUrl.isNullOrBlank()) {
            currentWsUrl = savedUrl
        }

        voiceManager = VoiceManager(this).apply { warmup() }

        pillManager = FloatingPillManager(
            service = this,
            onStopRequested = { cancelCurrentCommand() },
            onConfirmDecision = { approved ->
                if (isOfflineMode() || AgentWebSocketClient.connectionState.value != ConnectionState.CONNECTED) {
                    localEngine?.onConfirmResponse(approved, LocaleManager.currentLocale.value)
                } else {
                    AgentWebSocketClient.sendConfirmResponse(approved)
                }
            }
        )

        AgentWebSocketClient.setListener(object : AgentWebSocketListener {
            override fun onConnected() {
                Log.i(TAG, "WebSocket connected — registering client")
                reconnectJob?.cancel()
                AgentWebSocketClient.sendRegisterClient(
                    locale = LocaleManager.currentLocale.value.code,
                    deviceName = Build.MODEL,
                    installedApps = buildInstalledAppsList()
                )
            }

            override fun onDisconnected(reason: String?) {
                Log.w(TAG, "WebSocket disconnected: $reason")
                scheduleReconnect()
            }

            override fun onServerMessage(message: ServerMessage) {
                scope.launch { handleServerMessage(message) }
            }

            override fun onTurnTimeout() {
                val locale = LocaleManager.currentLocale.value
                val msg = locale.string("connection_lost", "Connection lost. Try again.")
                pillManager.showError(locale, msg)
                speakText(msg, locale)
            }
        })

        if (!isOfflineMode()) {
            AgentWebSocketClient.connect(currentWsUrl)
        }

        // Ensure key-event filtering is enabled.
        serviceInfo = serviceInfo?.apply {
            feedbackType = AccessibilityServiceInfo.FEEDBACK_GENERIC
            flags = flags or
                    AccessibilityServiceInfo.FLAG_REPORT_VIEW_IDS or
                    AccessibilityServiceInfo.FLAG_RETRIEVE_INTERACTIVE_WINDOWS or
                    AccessibilityServiceInfo.FLAG_REQUEST_FILTER_KEY_EVENTS
            notificationTimeout = 100
        }
    }

    override fun onDestroy() {
        instance = null
        scope.cancel()
        AgentWebSocketClient.setListener(null)
        AgentWebSocketClient.disconnect()
        pillManager.destroy()
        voiceManager.release()
        super.onDestroy()
        Log.i(TAG, "AccessibilityService destroyed")
    }

    override fun onInterrupt() {
        Log.w(TAG, "AccessibilityService interrupted")
    }

    // ------------------------------------------------------------------ events (reactive-only)

    override fun onAccessibilityEvent(event: AccessibilityEvent?) {
        // Reactive only: we do NOT traverse the UI tree on every event.
    }

    override fun onKeyEvent(event: KeyEvent?): Boolean {
        if (event == null || event.keyCode != KeyEvent.KEYCODE_VOLUME_UP) return false
        return when (event.action) {
            KeyEvent.ACTION_DOWN -> {
                if (event.repeatCount == 0) {
                    volumeTriggerFired = false
                    volumeHoldJob?.cancel()
                    volumeHoldJob = scope.launch {
                        delay(VOLUME_HOLD_MS)
                        volumeTriggerFired = true
                        triggerFromUi()
                    }
                }
                true // Intercept while holding
            }
            KeyEvent.ACTION_UP -> {
                volumeHoldJob?.cancel()
                volumeHoldJob = null
                if (!volumeTriggerFired) {
                    // Normal short press: adjust volume up with system UI feedback!
                    val audioManager = getSystemService(Context.AUDIO_SERVICE) as? AudioManager
                    audioManager?.adjustSuggestedStreamVolume(
                        AudioManager.ADJUST_RAISE,
                        AudioManager.USE_DEFAULT_STREAM_TYPE,
                        AudioManager.FLAG_SHOW_UI
                    )
                }
                volumeTriggerFired = false
                true
            }
            else -> false
        }
    }

    // ------------------------------------------------------------------ public API

    fun triggerFromUi() {
        scope.launch { startListeningSession() }
    }

    fun speakGreeting(locale: LocaleConfig, onTtsUnavailable: ((String) -> Unit)? = null) {
        voiceManager.speak(
            text = locale.greeting,
            locale = locale,
            onTtsUnavailable = { banner ->
                pillManager.showTtsUnavailableBanner(banner)
                onTtsUnavailable?.invoke(banner)
            }
        )
    }

    fun isOfflineMode(): Boolean {
        val prefs = getSharedPreferences("voice_agent_prefs", Context.MODE_PRIVATE)
        return prefs.getBoolean("offline_mode", true)
    }

    fun setOfflineMode(enabled: Boolean) {
        getSharedPreferences("voice_agent_prefs", Context.MODE_PRIVATE)
            .edit()
            .putBoolean("offline_mode", enabled)
            .apply()
        if (!enabled && AgentWebSocketClient.connectionState.value != ConnectionState.CONNECTED) {
            AgentWebSocketClient.connect(currentWsUrl)
        } else if (enabled && AgentWebSocketClient.connectionState.value == ConnectionState.CONNECTED) {
            AgentWebSocketClient.disconnect()
        }
    }

    fun connectToServer(url: String) {
        setOfflineMode(false)
        updateWsUrl(url)
    }

    fun updateWsUrl(url: String) {
        currentWsUrl = url.trim().ifEmpty { AgentWebSocketClient.DEFAULT_WS_URL }
        getSharedPreferences("voice_agent_prefs", Context.MODE_PRIVATE)
            .edit()
            .putString("ws_url", currentWsUrl)
            .apply()
        if (!isOfflineMode()) {
            AgentWebSocketClient.connect(currentWsUrl)
        }
    }

    private fun scheduleReconnect() {
        if (isOfflineMode()) return
        reconnectJob?.cancel()
        reconnectJob = scope.launch {
            delay(3000L)
            if (!isOfflineMode() && AgentWebSocketClient.connectionState.value != ConnectionState.CONNECTED) {
                Log.i(TAG, "Attempting background reconnect to $currentWsUrl")
                AgentWebSocketClient.connect(currentWsUrl)
            }
        }
    }

    fun cancelCurrentCommand() {
        scope.launch {
            if (isOfflineMode() || AgentWebSocketClient.connectionState.value != ConnectionState.CONNECTED) {
                localEngine?.onCancel(LocaleManager.currentLocale.value)
            } else {
                AgentWebSocketClient.sendCancel()
            }
            voiceManager.stopListening()
            voiceManager.stopSpeaking()
            val locale = LocaleManager.currentLocale.value
            pillManager.showStopped(locale)
        }
    }

    // ------------------------------------------------------------------ session flow

    private suspend fun startListeningSession() {
        val useLocal = isOfflineMode() || AgentWebSocketClient.connectionState.value != ConnectionState.CONNECTED
        if (!useLocal && AgentWebSocketClient.connectionState.value != ConnectionState.CONNECTED) {
            AgentWebSocketClient.connect(currentWsUrl)
        }
        voiceManager.playWakeFeedback()
        val locale = LocaleManager.currentLocale.value
        pillManager.showListening(locale)
        withContext(Dispatchers.Main) {
            voiceManager.startListening(
                locale = locale,
                onPartial = { partial ->
                    pillManager.showListening(locale, partial)
                },
                onResult = { result ->
                    scope.launch {
                        val displayText = if (result.text.isNotBlank()) "\"${result.text}\"" else locale.string("transcribing_label", "Transcribing…")
                        pillManager.showWorking(locale, displayText)
                        val snapshot = captureUiSnapshot()
                        val apps = buildInstalledAppsList()
                        val offline = isOfflineMode() || AgentWebSocketClient.connectionState.value != ConnectionState.CONNECTED
                        if (offline) {
                            localEngine?.onUiSnapshot(snapshot, apps, locale)
                            localEngine?.onVoiceCommand(
                                text = result.text,
                                confidence = result.confidence,
                                durationMs = result.durationMs,
                                locale = locale,
                                currentPkg = snapshot.packageName
                            )
                        } else {
                            AgentWebSocketClient.sendUiSnapshot(
                                packageName = snapshot.packageName,
                                screenName = snapshot.screenName,
                                secureScreen = snapshot.secureScreen,
                                nodes = snapshot.nodes,
                                installedApps = apps
                            )
                            AgentWebSocketClient.sendVoiceCommand(
                                text = result.text,
                                confidence = result.confidence,
                                durationMs = result.durationMs,
                                locale = locale.code
                            )
                        }
                    }
                },
                onError = { errorCode, _ ->
                    val msg = when (errorCode) {
                        1, 2 -> locale.string("network_needed_for_voice", "Internet required for voice input in ${locale.nativeName}.")
                        6, 7 -> locale.string("no_speech_detected", "Didn't catch that. Please speak again.")
                        8 -> locale.string("recognizer_busy", "Microphone busy. Please try again.")
                        9 -> locale.string("mic_permission_missing", "Microphone permission required.")
                        12, 13 -> locale.string("voice_language_unavailable", "${locale.nativeName} voice input unavailable offline. Turn on internet to speak.")
                        else -> locale.string("voice_error", "Voice error ($errorCode). Please try again.")
                    }
                    pillManager.showError(locale, msg)
                }
            )
        }
    }

    private suspend fun handleServerMessage(message: ServerMessage) {
        val locale = LocaleManager.currentLocale.value
        when (message) {
            is ServerMessage.StateUpdate -> {
                val text = stateDisplayText(message.state, locale)
                if (text.isNotEmpty()) pillManager.showWorking(locale, text)
            }

            is ServerMessage.SpeakAndShow -> {
                pillManager.showWorking(locale, message.message)
                speakText(message.message, locale)
            }

            is ServerMessage.ClarifyPrompt -> {
                pillManager.showWorking(locale, message.message)
                speakText(message.message, locale) {
                    scope.launch {
                        startListeningSession()
                    }
                }
            }

            is ServerMessage.ExecuteAction -> {
                val statusText = message.statusText.ifBlank {
                    locale.string("executing_label", "Executing…")
                }
                pillManager.showWorking(locale, statusText)
                executeActionFromServer(message, locale)
            }

            is ServerMessage.RequestConfirmation -> {
                pillManager.showConfirming(locale, message.prompt)
                speakText(message.prompt, locale) {
                    scope.launch {
                        startListeningSession()
                    }
                }
            }

            is ServerMessage.Done -> {
                val doneText = message.message.ifBlank { locale.string("done", "Done") }
                pillManager.showDone(locale, doneText)
                voiceManager.playDoneChime()
                speakText(doneText, locale)
            }

            is ServerMessage.Error -> {
                val errText = message.message.ifBlank {
                    locale.string("error_generic", "Something went wrong. Please try again.")
                }
                pillManager.showError(locale, errText)
                speakText(errText, locale)
            }
        }
    }

    internal fun getActiveWindowRoot(): AccessibilityNodeInfo? {
        val direct = rootInActiveWindow
        if (direct != null && direct.packageName != packageName) {
            return direct
        }
        val appWindow = try {
            windows?.firstOrNull {
                it.type == AccessibilityWindowInfo.TYPE_APPLICATION && it.root != null
            }?.root
        } catch (_: Exception) {
            null
        }
        if (appWindow != null) return appWindow
        return direct ?: try {
            windows?.firstOrNull { it.root != null && it.root?.packageName != packageName }?.root
        } catch (_: Exception) {
            null
        }
    }

    private suspend fun captureUiSnapshot(retries: Int = 3): ParsedUiSnapshot {
        return withContext(Dispatchers.Main) {
            var snapshot = UiTreeParser.parseAccessibilityTree(getActiveWindowRoot())
            if (snapshot.nodes.isNotEmpty() || snapshot.secureScreen) {
                return@withContext snapshot
            }
            for (i in 1 until retries) {
                delay(200L * i)
                val node = getActiveWindowRoot()
                snapshot = UiTreeParser.parseAccessibilityTree(node)
                if (snapshot.nodes.isNotEmpty() || snapshot.secureScreen) {
                    break
                }
            }
            snapshot
        }
    }

    private suspend fun sendSnapshotToEngine(fresh: ParsedUiSnapshot) {
        val apps = buildInstalledAppsList()
        val locale = LocaleManager.currentLocale.value
        if (isOfflineMode() || AgentWebSocketClient.connectionState.value != ConnectionState.CONNECTED) {
            localEngine?.onUiSnapshot(fresh, apps, locale)
        } else {
            AgentWebSocketClient.sendUiSnapshot(
                packageName = fresh.packageName,
                screenName = fresh.screenName,
                secureScreen = fresh.secureScreen,
                nodes = fresh.nodes,
                installedApps = apps
            )
        }
    }

    private suspend fun executeActionFromServer(msg: ServerMessage.ExecuteAction, locale: LocaleConfig) {
        if (msg.action == "snapshot") {
            val fresh = captureUiSnapshot()
            sendSnapshotToEngine(fresh)
            return
        }

        val snapshot = captureUiSnapshot()

        val isScreenInteraction = msg.action in listOf("tap", "type")
        if (isScreenInteraction && snapshot.secureScreen) {
            val secureMsg = locale.string("secure_screen", "This screen is protected. Please tap manually.")
            sendSnapshotToEngine(snapshot.copy(secureScreen = true, nodes = emptyList()))
            pillManager.showError(locale, secureMsg)
            speakText(secureMsg, locale)
            return
        }

        val actionExecutor = ActionExecutor(this) { dispatching ->
            pillManager.setGestureDispatching(dispatching)
        }

        val result = actionExecutor.execute(
            action = msg.action,
            id = msg.id,
            text = msg.text,
            packageName = msg.packageName,
            nodeMap = snapshot.nodeMap
        )

        when (result) {
            is ExecutionResult.Success -> {
                actionExecutor.settleAfterAction()
                if (msg.action == "launch_package") {
                    delay(400)
                }
                val fresh = captureUiSnapshot()
                sendSnapshotToEngine(fresh)
            }

            is ExecutionResult.InvalidNode -> {
                val fresh = captureUiSnapshot()
                sendSnapshotToEngine(fresh)
            }

            is ExecutionResult.Failed -> {
                sendSnapshotToEngine(snapshot)
                pillManager.showError(
                    locale,
                    locale.string("action_failed", "Action failed: ") + result.reason
                )
            }
        }
    }

    // ------------------------------------------------------------------ helpers

    private fun speakText(text: String, locale: LocaleConfig, onDone: (() -> Unit)? = null) {
        voiceManager.speak(
            text = text,
            locale = locale,
            onTtsUnavailable = { banner ->
                pillManager.showTtsUnavailableBanner(banner)
            },
            onDone = onDone
        )
    }

    private fun stateDisplayText(state: String, locale: LocaleConfig): String =
        when (state.uppercase()) {
            "LISTENING"    -> locale.string("listening_label",    "Listening…")
            "TRANSCRIBING" -> locale.string("transcribing_label", "Transcribing…")
            "PLANNING"     -> locale.string("planning_label",     "Planning…")
            "EXECUTING"    -> locale.string("executing_label",    "Executing…")
            "CONFIRMING"   -> locale.string("confirming_label",   "Confirm Action")
            "VERIFYING"    -> locale.string("verifying_label",    "Verifying…")
            "DONE"         -> locale.string("done",               "Done")
            "ERROR"        -> locale.string("error_label",        "Error")
            "IDLE"         -> ""
            else           -> state
        }

    private fun buildInstalledAppsList(): List<InstalledAppDto> {
        return try {
            val intent = Intent(Intent.ACTION_MAIN).apply { addCategory(Intent.CATEGORY_LAUNCHER) }
            @Suppress("DEPRECATION")
            packageManager.queryIntentActivities(intent, 0)
                .map { ri ->
                    InstalledAppDto(
                        packageName = ri.activityInfo.packageName,
                        label = ri.loadLabel(packageManager).toString()
                    )
                }
                .distinctBy { it.packageName }
                .sortedBy { it.label }
        } catch (e: Exception) {
            Log.w(TAG, "Failed to list installed apps: ${e.message}")
            emptyList()
        }
    }
}
