package com.voiceagent.app.network

import com.google.gson.Gson
import com.google.gson.JsonElement
import com.google.gson.JsonParser
import com.google.gson.annotations.SerializedName
import com.voiceagent.app.accessibility.UiNodeDto
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import java.util.concurrent.TimeUnit

enum class ConnectionState {
    DISCONNECTED,
    CONNECTING,
    CONNECTED
}

data class InstalledAppDto(
    @SerializedName("package") val packageName: String,
    @SerializedName("label") val label: String
)

data class RegisterClientPayload(
    @SerializedName("type") val type: String = "register_client",
    @SerializedName("client_type") val clientType: String = "android",
    @SerializedName("locale") val locale: String,
    @SerializedName("device_name") val deviceName: String? = null,
    @SerializedName("installed_apps") val installedApps: List<InstalledAppDto> = emptyList()
)

data class SetLocalePayload(
    @SerializedName("type") val type: String = "set_locale",
    @SerializedName("locale") val locale: String
)

data class VoiceCommandPayload(
    @SerializedName("type") val type: String = "voice_command",
    @SerializedName("text") val text: String,
    @SerializedName("confidence") val confidence: Float,
    @SerializedName("duration_ms") val durationMs: Long,
    @SerializedName("locale") val locale: String? = null
)

data class UiSnapshotPayload(
    @SerializedName("type") val type: String = "ui_snapshot",
    @SerializedName("package_name") val packageName: String? = null,
    @SerializedName("screen_name") val screenName: String? = null,
    @SerializedName("secure_screen") val secureScreen: Boolean = false,
    @SerializedName("nodes") val nodes: List<UiNodeDto> = emptyList(),
    @SerializedName("installed_apps") val installedApps: List<InstalledAppDto>? = null
)

data class ConfirmResponsePayload(
    @SerializedName("type") val type: String = "confirm_response",
    @SerializedName("approved") val approved: Boolean
)

data class CancelPayload(
    @SerializedName("type") val type: String = "cancel"
)

sealed class ServerMessage {
    data class StateUpdate(
        val state: String,
        val message: String? = null,
        val stepIndex: Int? = null,
        val totalSteps: Int? = null
    ) : ServerMessage()

    data class ClarifyPrompt(
        val message: String,
        val options: List<String>? = null
    ) : ServerMessage()

    data class ExecuteAction(
        val action: String,
        val id: Int? = null,
        val text: String? = null,
        val packageName: String? = null,
        val statusText: String
    ) : ServerMessage()

    data class RequestConfirmation(
        val action: String,
        val id: Int? = null,
        val label: String,
        val prompt: String,
        val yesWords: List<String>,
        val noWords: List<String>
    ) : ServerMessage()

    data class SpeakAndShow(
        val message: String,
        val state: String
    ) : ServerMessage()

    data class Done(
        val message: String
    ) : ServerMessage()

    data class Error(
        val code: String,
        val message: String
    ) : ServerMessage()
}

interface AgentWebSocketListener {
    fun onConnected()
    fun onDisconnected(reason: String?)
    fun onServerMessage(message: ServerMessage)
    fun onTurnTimeout()
}

object AgentWebSocketClient {
    const val DEFAULT_WS_URL = "ws://127.0.0.1:8000/ws/agent"
    const val TURN_TIMEOUT_MS = 3000L

    private val gson = Gson()
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

    private val okHttpClient = OkHttpClient.Builder()
        .pingInterval(15, TimeUnit.SECONDS)
        .connectTimeout(5, TimeUnit.SECONDS)
        .readTimeout(0, TimeUnit.MILLISECONDS)
        .build()

    private val _connectionState = MutableStateFlow(ConnectionState.DISCONNECTED)
    val connectionState: StateFlow<ConnectionState> = _connectionState.asStateFlow()

    private val _serverUrl = MutableStateFlow(DEFAULT_WS_URL)
    val serverUrl: StateFlow<String> = _serverUrl.asStateFlow()

    @Volatile
    private var webSocket: WebSocket? = null

    @Volatile
    private var listener: AgentWebSocketListener? = null

    @Volatile
    private var turnTimeoutJob: Job? = null

    @Volatile
    private var awaitingTurnReply: Boolean = false

    fun setListener(agentListener: AgentWebSocketListener?) {
        listener = agentListener
    }

    fun isConnected(): Boolean = _connectionState.value == ConnectionState.CONNECTED && webSocket != null

    @Synchronized
    fun connect(url: String = _serverUrl.value) {
        val normalizedUrl = url.trim().ifEmpty { DEFAULT_WS_URL }
        _serverUrl.value = normalizedUrl

        webSocket?.cancel()
        webSocket = null
        cancelTurnWatchdog()

        _connectionState.value = ConnectionState.CONNECTING
        val request = try {
            Request.Builder().url(normalizedUrl).build()
        } catch (ex: IllegalArgumentException) {
            _connectionState.value = ConnectionState.DISCONNECTED
            listener?.onDisconnected(ex.message ?: "Invalid WebSocket URL")
            return
        }

        webSocket = okHttpClient.newWebSocket(request, object : WebSocketListener() {
            override fun onOpen(webSocket: WebSocket, response: Response) {
                if (this@AgentWebSocketClient.webSocket !== webSocket) return
                _connectionState.value = ConnectionState.CONNECTED
                listener?.onConnected()
            }

            override fun onMessage(webSocket: WebSocket, text: String) {
                if (this@AgentWebSocketClient.webSocket !== webSocket) return
                cancelTurnWatchdog()
                val parsed = parseServerMessage(text) ?: return
                listener?.onServerMessage(parsed)
            }

            override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
                if (this@AgentWebSocketClient.webSocket !== webSocket) return
                webSocket.close(1000, null)
            }

            override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                if (this@AgentWebSocketClient.webSocket !== webSocket) return
                handleDrop(reason.ifBlank { "Closed ($code)" })
            }

            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                if (this@AgentWebSocketClient.webSocket !== webSocket) return
                handleDrop(t.message ?: "WebSocket failure")
            }
        })
    }

    @Synchronized
    fun disconnect() {
        cancelTurnWatchdog()
        val socket = webSocket
        webSocket = null
        _connectionState.value = ConnectionState.DISCONNECTED
        socket?.close(1000, "Client disconnect")
        listener?.onDisconnected("Disconnected")
    }

    fun sendRegisterClient(
        locale: String,
        deviceName: String?,
        installedApps: List<InstalledAppDto>
    ): Boolean {
        return sendRaw(
            serializeClientEvent(
                RegisterClientPayload(
                    locale = locale,
                    deviceName = deviceName,
                    installedApps = installedApps
                )
            ),
            expectTurnReply = false
        )
    }

    fun sendSetLocale(locale: String): Boolean {
        return sendRaw(serializeClientEvent(SetLocalePayload(locale = locale)), expectTurnReply = false)
    }

    fun sendVoiceCommand(
        text: String,
        confidence: Float,
        durationMs: Long,
        locale: String?
    ): Boolean {
        return sendRaw(
            serializeClientEvent(
                VoiceCommandPayload(
                    text = text,
                    confidence = confidence,
                    durationMs = durationMs,
                    locale = locale
                )
            ),
            expectTurnReply = true
        )
    }

    fun sendUiSnapshot(
        packageName: String?,
        screenName: String?,
        secureScreen: Boolean,
        nodes: List<UiNodeDto>,
        installedApps: List<InstalledAppDto>? = null,
        expectReply: Boolean = !secureScreen
    ): Boolean {
        return sendRaw(
            serializeClientEvent(
                UiSnapshotPayload(
                    packageName = packageName,
                    screenName = screenName,
                    secureScreen = secureScreen,
                    nodes = nodes,
                    installedApps = installedApps
                )
            ),
            expectTurnReply = expectReply
        )
    }

    fun sendConfirmResponse(approved: Boolean): Boolean {
        return sendRaw(
            serializeClientEvent(ConfirmResponsePayload(approved = approved)),
            expectTurnReply = true
        )
    }

    fun sendCancel(): Boolean {
        cancelTurnWatchdog()
        return sendRaw(serializeClientEvent(CancelPayload()), expectTurnReply = false)
    }

    fun cancelTurnWatchdog() {
        awaitingTurnReply = false
        turnTimeoutJob?.cancel()
        turnTimeoutJob = null
    }

    private fun startTurnWatchdog() {
        turnTimeoutJob?.cancel()
        awaitingTurnReply = true
        turnTimeoutJob = scope.launch {
            delay(TURN_TIMEOUT_MS)
            if (awaitingTurnReply) {
                awaitingTurnReply = false
                listener?.onTurnTimeout()
            }
        }
    }

    private fun handleDrop(reason: String?) {
        val wasWaiting = awaitingTurnReply
        cancelTurnWatchdog()
        webSocket = null
        _connectionState.value = ConnectionState.DISCONNECTED
        if (wasWaiting) {
            listener?.onTurnTimeout()
        }
        listener?.onDisconnected(reason)
    }

    private fun sendRaw(json: String, expectTurnReply: Boolean): Boolean {
        val socket = webSocket
        if (socket == null || _connectionState.value != ConnectionState.CONNECTED) {
            if (expectTurnReply) {
                listener?.onTurnTimeout()
            }
            return false
        }
        val sent = socket.send(json)
        if (!sent) {
            if (expectTurnReply) {
                listener?.onTurnTimeout()
            }
            return false
        }
        if (expectTurnReply) {
            startTurnWatchdog()
        }
        return true
    }

    fun serializeClientEvent(payload: Any): String = gson.toJson(payload)

    fun parseServerMessage(json: String): ServerMessage? {
        return try {
            val root = JsonParser.parseString(json)
            if (!root.isJsonObject) return null
            val obj = root.asJsonObject
            val type = obj.get("type")?.asString ?: return null

            fun optStr(key: String): String? {
                val el: JsonElement = obj.get(key) ?: return null
                return if (el.isJsonNull) null else el.asString
            }

            fun optInt(key: String): Int? {
                val el: JsonElement = obj.get(key) ?: return null
                return if (el.isJsonNull) null else el.asInt
            }

            fun strList(key: String): List<String> {
                val el = obj.get(key) ?: return emptyList()
                if (!el.isJsonArray) return emptyList()
                return el.asJsonArray.mapNotNull { item ->
                    if (item.isJsonNull) null else item.asString
                }
            }

            when (type) {
                "state_update" -> ServerMessage.StateUpdate(
                    state = optStr("state") ?: "IDLE",
                    message = optStr("message"),
                    stepIndex = optInt("step_index"),
                    totalSteps = optInt("total_steps")
                )
                "clarify_prompt" -> ServerMessage.ClarifyPrompt(
                    message = optStr("message").orEmpty(),
                    options = if (obj.has("options") && !obj.get("options").isJsonNull) strList("options") else null
                )
                "execute_action" -> ServerMessage.ExecuteAction(
                    action = optStr("action") ?: "done",
                    id = optInt("id"),
                    text = optStr("text"),
                    packageName = optStr("package_name"),
                    statusText = optStr("status_text").orEmpty()
                )
                "request_confirmation" -> ServerMessage.RequestConfirmation(
                    action = optStr("action") ?: "tap",
                    id = optInt("id"),
                    label = optStr("label").orEmpty(),
                    prompt = optStr("prompt").orEmpty(),
                    yesWords = strList("yes_words"),
                    noWords = strList("no_words")
                )
                "speak_and_show" -> ServerMessage.SpeakAndShow(
                    message = optStr("message").orEmpty(),
                    state = optStr("state") ?: "WORKING"
                )
                "done" -> ServerMessage.Done(
                    message = optStr("message").orEmpty()
                )
                "error" -> ServerMessage.Error(
                    code = optStr("code") ?: "error",
                    message = optStr("message").orEmpty()
                )
                else -> null
            }
        } catch (_: Exception) {
            null
        }
    }
}
