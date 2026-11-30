package com.voiceagent.app.accessibility

import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.GestureDescription
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.graphics.Path
import android.graphics.Rect
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.util.DisplayMetrics
import android.view.WindowManager
import android.view.accessibility.AccessibilityNodeInfo
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.delay
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import kotlin.coroutines.resume

sealed class ExecutionResult {
    data object Success : ExecutionResult()
    data class InvalidNode(val nodeId: Int?) : ExecutionResult()
    data class Failed(val reason: String) : ExecutionResult()
}

class ActionExecutor(
    private val service: AccessibilityService,
    private val onGestureDispatchChanged: (Boolean) -> Unit
) {
    companion object {
        const val POST_ACTION_SETTLE_MS = 500L
        const val SWIPE_DURATION_MS = 300L
        const val TAP_DURATION_MS = 50L
        private const val FOCUS_SETTLE_MS = 160L
        private const val GESTURE_GRACE_MS = 160L
    }

    private val mainHandler = Handler(Looper.getMainLooper())

    suspend fun execute(
        action: String,
        id: Int?,
        text: String?,
        packageName: String?,
        nodeMap: Map<Int, CachedNode>
    ): ExecutionResult {
        return when (action) {
            "tap" -> executeTap(id, nodeMap)
            "type" -> executeType(id, text, nodeMap)
            "swipe_up", "swipe_down", "swipe_left", "swipe_right" -> executeSwipe(action)
            "home" -> {
                val ok = withContext(Dispatchers.Main) {
                    service.performGlobalAction(AccessibilityService.GLOBAL_ACTION_HOME)
                }
                if (ok) ExecutionResult.Success else ExecutionResult.Failed("GLOBAL_ACTION_HOME failed")
            }
            "back" -> {
                val ok = withContext(Dispatchers.Main) {
                    service.performGlobalAction(AccessibilityService.GLOBAL_ACTION_BACK)
                }
                if (ok) ExecutionResult.Success else ExecutionResult.Failed("GLOBAL_ACTION_BACK failed")
            }
            "launch_package" -> executeLaunchPackage(packageName)
            "snapshot" -> ExecutionResult.Success
            "done" -> ExecutionResult.Success
            else -> ExecutionResult.Failed("Unsupported action: $action")
        }
    }

    suspend fun settleAfterAction() {
        delay(POST_ACTION_SETTLE_MS)
    }

    private suspend fun executeTap(
        id: Int?,
        nodeMap: Map<Int, CachedNode>
    ): ExecutionResult {
        if (!UiTreeParser.isValidNodeId(nodeMap, id)) {
            return ExecutionResult.InvalidNode(id)
        }
        val cached = nodeMap.getValue(id!!)
        val path = Path().apply {
            moveTo(cached.centerX.toFloat(), cached.centerY.toFloat())
        }
        val stroke = GestureDescription.StrokeDescription(path, 0L, TAP_DURATION_MS)
        val gesture = GestureDescription.Builder().addStroke(stroke).build()
        val dispatched = dispatchGestureSuspended(gesture)
        return if (dispatched) ExecutionResult.Success else ExecutionResult.Failed("Tap gesture failed")
    }

    private suspend fun executeType(
        id: Int?,
        text: String?,
        nodeMap: Map<Int, CachedNode>
    ): ExecutionResult {
        if (!UiTreeParser.isValidNodeId(nodeMap, id)) {
            return ExecutionResult.InvalidNode(id)
        }
        val cached = nodeMap.getValue(id!!)
        val value = text ?: ""

        // Tap node first so keyboard / focus attaches cleanly.
        val tapResult = executeTap(id, nodeMap)
        if (tapResult !is ExecutionResult.Success) {
            return tapResult
        }
        delay(FOCUS_SETTLE_MS)

        return withContext(Dispatchers.Main) {
            val root = (service as? AgentAccessibilityService)?.getActiveWindowRoot() ?: service.rootInActiveWindow
                ?: return@withContext ExecutionResult.Failed("No active window for text input")

            val targetNode = findNodeMatchingBounds(root, cached.bounds)
                ?: root.findFocus(AccessibilityNodeInfo.FOCUS_INPUT)
                ?: return@withContext ExecutionResult.Failed("Target input node no longer present")

            targetNode.performAction(AccessibilityNodeInfo.ACTION_FOCUS)

            val args = Bundle().apply {
                putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, value)
            }
            val setOk = targetNode.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, args)
            if (setOk) {
                return@withContext ExecutionResult.Success
            }

            // Clipboard + ACTION_PASTE fallback for WebViews and custom hybrid editors.
            val clipboard = service.getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager
            if (clipboard != null) {
                clipboard.setPrimaryClip(ClipData.newPlainText("voice_agent_input", value))
                val pasteOk = targetNode.performAction(AccessibilityNodeInfo.ACTION_PASTE)
                if (pasteOk) {
                    return@withContext ExecutionResult.Success
                }
            }
            ExecutionResult.Failed("Both ACTION_SET_TEXT and ACTION_PASTE failed")
        }
    }

    private suspend fun executeSwipe(direction: String): ExecutionResult {
        val (w, h) = getScreenSize()
        val (startX, startY, endX, endY) = when (direction) {
            "swipe_up" -> Quad(w * 0.5f, h * 0.78f, w * 0.5f, h * 0.25f)
            "swipe_down" -> Quad(w * 0.5f, h * 0.28f, w * 0.5f, h * 0.78f)
            "swipe_left" -> Quad(w * 0.82f, h * 0.5f, w * 0.18f, h * 0.5f)
            "swipe_right" -> Quad(w * 0.18f, h * 0.5f, w * 0.82f, h * 0.5f)
            else -> return ExecutionResult.Failed("Unknown swipe direction: $direction")
        }

        val path = Path().apply {
            moveTo(startX, startY)
            lineTo(endX, endY)
        }
        val stroke = GestureDescription.StrokeDescription(path, 0L, SWIPE_DURATION_MS)
        val gesture = GestureDescription.Builder().addStroke(stroke).build()
        val dispatched = dispatchGestureSuspended(gesture)
        return if (dispatched) ExecutionResult.Success else ExecutionResult.Failed("Swipe gesture failed")
    }

    private suspend fun executeLaunchPackage(packageName: String?): ExecutionResult {
        if (packageName.isNullOrBlank()) {
            return ExecutionResult.Failed("Missing package_name for launch_package")
        }
        return withContext(Dispatchers.Main) {
            val launchIntent = service.packageManager.getLaunchIntentForPackage(packageName)
                ?: return@withContext ExecutionResult.Failed("App not found: $packageName")
            launchIntent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_RESET_TASK_IF_NEEDED)
            runCatching {
                service.startActivity(launchIntent)
                ExecutionResult.Success
            }.getOrElse { err ->
                ExecutionResult.Failed(err.message ?: "Failed to launch $packageName")
            }
        }
    }

    private suspend fun dispatchGestureSuspended(gesture: GestureDescription): Boolean {
        withContext(Dispatchers.Main) { onGestureDispatchChanged(true) }
        return try {
            withContext(Dispatchers.Main) {
                suspendCancellableCoroutine { cont ->
                    val accepted = service.dispatchGesture(
                        gesture,
                        object : AccessibilityService.GestureResultCallback() {
                            override fun onCompleted(gestureDescription: GestureDescription?) {
                                if (cont.isActive) cont.resume(true)
                            }

                            override fun onCancelled(gestureDescription: GestureDescription?) {
                                if (cont.isActive) cont.resume(false)
                            }
                        },
                        mainHandler
                    )
                    if (!accepted && cont.isActive) {
                        cont.resume(false)
                    }
                }
            }
        } finally {
            withContext(NonCancellable + Dispatchers.Main) {
                delay(GESTURE_GRACE_MS)
                onGestureDispatchChanged(false)
            }
        }
    }

    private fun getScreenSize(): Pair<Int, Int> {
        val wm = service.getSystemService(Context.WINDOW_SERVICE) as WindowManager
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            val bounds = wm.currentWindowMetrics.bounds
            bounds.width().coerceAtLeast(100) to bounds.height().coerceAtLeast(100)
        } else {
            val metrics = DisplayMetrics()
            @Suppress("DEPRECATION")
            wm.defaultDisplay.getRealMetrics(metrics)
            metrics.widthPixels.coerceAtLeast(100) to metrics.heightPixels.coerceAtLeast(100)
        }
    }

    private fun findNodeMatchingBounds(
        root: AccessibilityNodeInfo,
        target: NodeBounds
    ): AccessibilityNodeInfo? {
        val rect = Rect()
        var bestEditable: AccessibilityNodeInfo? = null

        fun search(node: AccessibilityNodeInfo, depth: Int): AccessibilityNodeInfo? {
            if (depth > UiTreeParser.MAX_DEPTH) return null
            node.getBoundsInScreen(rect)
            if (rect.left == target.left &&
                rect.top == target.top &&
                rect.right == target.right &&
                rect.bottom == target.bottom
            ) {
                if (node.isEditable) return node
                if (bestEditable == null) bestEditable = node
            }
            for (i in 0 until node.childCount) {
                val child = node.getChild(i) ?: continue
                val found = search(child, depth + 1)
                if (found != null) return found
            }
            return null
        }

        return search(root, 0) ?: bestEditable
    }

    private data class Quad(val x1: Float, val y1: Float, val x2: Float, val y2: Float)
}
