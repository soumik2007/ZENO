package com.voiceagent.app.overlay

import android.accessibilityservice.AccessibilityService
import android.annotation.SuppressLint
import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.PixelFormat
import android.graphics.RectF
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.text.TextUtils
import android.util.TypedValue
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.WindowManager
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import com.voiceagent.app.accessibility.NodeBounds
import com.voiceagent.app.locale.LocaleConfig
import com.voiceagent.app.locale.LocaleManager

class FloatingPillManager(
    private val service: AccessibilityService,
    private val onStopRequested: () -> Unit,
    private val onConfirmDecision: (Boolean) -> Unit
) {
    companion object {
        private const val DONE_AUTO_HIDE_MS = 1500L
        private const val STOPPED_AUTO_HIDE_MS = 900L
        private const val ERROR_AUTO_HIDE_MS = 2600L
        private const val GESTURE_OUTSIDE_GRACE_MS = 180L
    }

    private val windowManager = service.getSystemService(Context.WINDOW_SERVICE) as WindowManager
    private val mainHandler = Handler(Looper.getMainLooper())

    private var pillContainer: LinearLayout? = null
    private var statusBadgeView: TextView? = null
    private var mainTextView: TextView? = null
    private var ttsBannerView: TextView? = null
    private var stopButton: Button? = null
    private var confirmRow: LinearLayout? = null
    private var confirmButton: Button? = null
    private var cancelButton: Button? = null

    private var highlightView: HighlightOverlayView? = null

    @Volatile
    private var isDispatchingGesture = false

    @Volatile
    private var lastGestureEndedAtMs = 0L

    private var activeTtsBanner: String? = null
    private var pendingAutoHide: Runnable? = null

    fun setGestureDispatching(active: Boolean) {
        if (!active && isDispatchingGesture) {
            lastGestureEndedAtMs = SystemClock.elapsedRealtime()
        }
        isDispatchingGesture = active
    }

    fun showListening(locale: LocaleConfig, transcript: String = "") {
        runOnMain {
            cancelPendingAutoHide()
            ensurePillAttached(locale)
            clearHighlight()

            val title = locale.string("listening_label", "Listening...")
            applyCardChrome(
                bgColor = Color.parseColor("#0F172A"),
                strokeColor = Color.parseColor("#38BDF8")
            )
            statusBadgeView?.apply {
                text = "● $title"
                setTextColor(Color.parseColor("#38BDF8"))
            }
            mainTextView?.apply {
                text = if (transcript.isNotBlank()) transcript else title
                setTextColor(Color.WHITE)
            }
            stopButton?.apply {
                visibility = View.VISIBLE
                text = locale.string("stop_btn", "Stop")
            }
            confirmRow?.visibility = View.GONE
            refreshTtsBanner()
        }
    }

    fun showWorking(
        locale: LocaleConfig,
        statusText: String,
        targetBounds: NodeBounds? = null
    ) {
        runOnMain {
            cancelPendingAutoHide()
            ensurePillAttached(locale)
            if (targetBounds != null) {
                showHighlight(targetBounds, Color.parseColor("#38BDF8"))
            } else {
                clearHighlight()
            }

            val chip = locale.string("working_label", "Working...")
            applyCardChrome(
                bgColor = Color.parseColor("#0F172A"),
                strokeColor = Color.parseColor("#22D3EE")
            )
            statusBadgeView?.apply {
                text = chip
                setTextColor(Color.parseColor("#22D3EE"))
            }
            mainTextView?.apply {
                text = statusText.ifBlank { chip }
                setTextColor(Color.WHITE)
            }
            stopButton?.apply {
                visibility = View.VISIBLE
                text = locale.string("stop_btn", "Stop")
            }
            confirmRow?.visibility = View.GONE
            refreshTtsBanner()
        }
    }

    fun showConfirming(
        locale: LocaleConfig,
        prompt: String,
        targetBounds: NodeBounds? = null
    ) {
        runOnMain {
            cancelPendingAutoHide()
            ensurePillAttached(locale)
            if (targetBounds != null) {
                showHighlight(targetBounds, Color.parseColor("#F59E0B"))
            } else {
                clearHighlight()
            }

            val label = locale.string("confirming_label", "Confirm Action")
            applyCardChrome(
                bgColor = Color.parseColor("#1C1406"),
                strokeColor = Color.parseColor("#F59E0B")
            )
            statusBadgeView?.apply {
                text = "▲ $label"
                setTextColor(Color.parseColor("#FBBF24"))
            }
            mainTextView?.apply {
                text = prompt.ifBlank { label }
                setTextColor(Color.parseColor("#FEF3C7"))
            }
            stopButton?.visibility = View.GONE
            confirmRow?.visibility = View.VISIBLE
            confirmButton?.text = locale.string("confirm_btn", "Confirm")
            cancelButton?.text = locale.string("cancel_btn", "Cancel")
            refreshTtsBanner()
        }
    }

    fun showDone(locale: LocaleConfig, message: String? = null) {
        runOnMain {
            cancelPendingAutoHide()
            ensurePillAttached(locale)
            clearHighlight()

            val doneText = message?.takeIf { it.isNotBlank() } ?: locale.string("done", "Done")
            applyCardChrome(
                bgColor = Color.parseColor("#064E3B"),
                strokeColor = Color.parseColor("#10B981")
            )
            statusBadgeView?.apply {
                text = "✓ ${locale.string("done", "Done")}"
                setTextColor(Color.parseColor("#6EE7B7"))
            }
            mainTextView?.apply {
                text = doneText
                setTextColor(Color.WHITE)
            }
            stopButton?.visibility = View.GONE
            confirmRow?.visibility = View.GONE
            refreshTtsBanner()

            scheduleAutoHide(DONE_AUTO_HIDE_MS)
        }
    }

    fun showStopped(locale: LocaleConfig) {
        runOnMain {
            cancelPendingAutoHide()
            clearHighlight()
            activeTtsBanner = null

            val container = pillContainer
            if (container == null) {
                return@runOnMain
            }

            applyCardChrome(
                bgColor = Color.parseColor("#1E293B"),
                strokeColor = Color.parseColor("#94A3B8")
            )
            statusBadgeView?.apply {
                text = locale.string("stopped", "Stopped.")
                setTextColor(Color.parseColor("#CBD5E1"))
            }
            mainTextView?.apply {
                text = locale.string("stopped", "Stopped.")
                setTextColor(Color.WHITE)
            }
            stopButton?.visibility = View.GONE
            confirmRow?.visibility = View.GONE
            refreshTtsBanner()

            scheduleAutoHide(STOPPED_AUTO_HIDE_MS)
        }
    }

    fun showError(locale: LocaleConfig, message: String) {
        runOnMain {
            cancelPendingAutoHide()
            ensurePillAttached(locale)
            clearHighlight()

            applyCardChrome(
                bgColor = Color.parseColor("#450A0A"),
                strokeColor = Color.parseColor("#EF4444")
            )
            statusBadgeView?.apply {
                text = "!"
                setTextColor(Color.parseColor("#FCA5A5"))
            }
            mainTextView?.apply {
                text = message.ifBlank { locale.string("error_generic", "Something went wrong. Please try again.") }
                setTextColor(Color.WHITE)
            }
            stopButton?.apply {
                visibility = View.VISIBLE
                text = locale.string("stop_btn", "Stop")
            }
            confirmRow?.visibility = View.GONE
            refreshTtsBanner()

            scheduleAutoHide(ERROR_AUTO_HIDE_MS)
        }
    }

    fun showTtsUnavailableBanner(bannerText: String) {
        runOnMain {
            activeTtsBanner = bannerText
            refreshTtsBanner()
        }
    }

    fun clearTtsUnavailableBanner() {
        runOnMain {
            activeTtsBanner = null
            refreshTtsBanner()
        }
    }

    fun hideImmediately() {
        runOnMain {
            cancelPendingAutoHide()
            clearHighlight()
            pillContainer?.let { view ->
                runCatching { windowManager.removeViewImmediate(view) }
            }
            pillContainer = null
            statusBadgeView = null
            mainTextView = null
            ttsBannerView = null
            stopButton = null
            confirmRow = null
            confirmButton = null
            cancelButton = null
        }
    }

    fun destroy() {
        hideImmediately()
    }

    @SuppressLint("ClickableViewAccessibility")
    private fun ensurePillAttached(locale: LocaleConfig) {
        val localizedCtx = LocaleManager.localizedContext(service, locale)
        val desiredDirection = if (locale.isRtl) View.LAYOUT_DIRECTION_RTL else View.LAYOUT_DIRECTION_LTR

        val existing = pillContainer
        if (existing != null) {
            existing.layoutDirection = desiredDirection
            return
        }

        val density = localizedCtx.resources.displayMetrics.density
        fun dp(value: Int): Int = (value * density).toInt()

        val root = LinearLayout(localizedCtx).apply {
            orientation = LinearLayout.VERTICAL
            layoutDirection = desiredDirection
            setPadding(dp(16), dp(12), dp(16), dp(12))
            elevation = dp(10).toFloat()
        }

        val headerRow = LinearLayout(localizedCtx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            layoutDirection = desiredDirection
        }

        val badge = TextView(localizedCtx).apply {
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f)
            typeface = Typeface.DEFAULT_BOLD
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
        }

        val stopBtn = Button(localizedCtx).apply {
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f)
            setTextColor(Color.WHITE)
            background = roundedDrawable(Color.parseColor("#DC2626"), Color.parseColor("#FCA5A5"), dp(16), dp(1))
            setPadding(dp(14), dp(4), dp(14), dp(4))
            minHeight = dp(34)
            minimumHeight = dp(34)
            setOnClickListener { onStopRequested() }
        }

        headerRow.addView(badge)
        headerRow.addView(stopBtn)

        val messageView = TextView(localizedCtx).apply {
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 16f)
            setTextColor(Color.WHITE)
            maxLines = 4
            ellipsize = TextUtils.TruncateAt.END
            setPadding(0, dp(6), 0, dp(4))
        }

        val bannerView = TextView(localizedCtx).apply {
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 14f)
            typeface = Typeface.DEFAULT_BOLD
            setTextColor(Color.BLACK)
            background = roundedDrawable(Color.parseColor("#FACC15"), Color.parseColor("#FEF08A"), dp(10), dp(2))
            setPadding(dp(12), dp(8), dp(12), dp(8))
            visibility = View.GONE
            val lp = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            )
            lp.topMargin = dp(8)
            layoutParams = lp
        }

        val confirmLayout = LinearLayout(localizedCtx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.END
            layoutDirection = desiredDirection
            visibility = View.GONE
            val lp = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            )
            lp.topMargin = dp(10)
            layoutParams = lp
        }

        val cancelBtn = Button(localizedCtx).apply {
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f)
            setTextColor(Color.WHITE)
            background = roundedDrawable(Color.parseColor("#334155"), Color.parseColor("#94A3B8"), dp(12), dp(1))
            setPadding(dp(14), dp(6), dp(14), dp(6))
            setOnClickListener { onConfirmDecision(false) }
        }

        val confirmBtn = Button(localizedCtx).apply {
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f)
            setTextColor(Color.BLACK)
            typeface = Typeface.DEFAULT_BOLD
            background = roundedDrawable(Color.parseColor("#F59E0B"), Color.parseColor("#FDE68A"), dp(12), dp(1))
            setPadding(dp(16), dp(6), dp(16), dp(6))
            val lp = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            )
            lp.marginStart = dp(10)
            layoutParams = lp
            setOnClickListener { onConfirmDecision(true) }
        }

        confirmLayout.addView(cancelBtn)
        confirmLayout.addView(confirmBtn)

        root.addView(headerRow)
        root.addView(messageView)
        root.addView(bannerView)
        root.addView(confirmLayout)

        val params = WindowManager.LayoutParams(
            (localizedCtx.resources.displayMetrics.widthPixels * 0.92f).toInt(),
            WindowManager.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.TYPE_ACCESSIBILITY_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or
                WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
            PixelFormat.TRANSLUCENT
        ).apply {
            gravity = Gravity.TOP or Gravity.CENTER_HORIZONTAL
            y = dp(42)
        }

        windowManager.addView(root, params)

        pillContainer = root
        statusBadgeView = badge
        mainTextView = messageView
        ttsBannerView = bannerView
        stopButton = stopBtn
        confirmRow = confirmLayout
        confirmButton = confirmBtn
        cancelButton = cancelBtn
    }

    private fun showHighlight(bounds: NodeBounds, strokeColor: Int) {
        if (!bounds.isNonEmpty()) {
            clearHighlight()
            return
        }
        val existing = highlightView
        if (existing != null) {
            existing.updateBounds(bounds, strokeColor)
            return
        }
        val view = HighlightOverlayView(service).apply {
            updateBounds(bounds, strokeColor)
        }
        val params = WindowManager.LayoutParams(
            WindowManager.LayoutParams.MATCH_PARENT,
            WindowManager.LayoutParams.MATCH_PARENT,
            WindowManager.LayoutParams.TYPE_ACCESSIBILITY_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or
                WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE or
                WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
            PixelFormat.TRANSLUCENT
        )
        runCatching {
            windowManager.addView(view, params)
            highlightView = view
        }
    }

    private fun clearHighlight() {
        highlightView?.let { view ->
            runCatching { windowManager.removeViewImmediate(view) }
        }
        highlightView = null
    }

    private fun applyCardChrome(bgColor: Int, strokeColor: Int) {
        val density = service.resources.displayMetrics.density
        pillContainer?.background = roundedDrawable(
            fillColor = bgColor,
            strokeColor = strokeColor,
            radiusPx = (18 * density).toInt(),
            strokePx = (2 * density).toInt()
        )
    }

    private fun refreshTtsBanner() {
        val banner = activeTtsBanner
        val view = ttsBannerView ?: return
        if (banner.isNullOrBlank()) {
            view.visibility = View.GONE
        } else {
            view.text = banner
            view.visibility = View.VISIBLE
        }
    }

    private fun roundedDrawable(
        fillColor: Int,
        strokeColor: Int,
        radiusPx: Int,
        strokePx: Int
    ): GradientDrawable = GradientDrawable().apply {
        shape = GradientDrawable.RECTANGLE
        cornerRadius = radiusPx.toFloat()
        setColor(fillColor)
        setStroke(strokePx, strokeColor)
    }

    private fun scheduleAutoHide(delayMs: Long) {
        cancelPendingAutoHide()
        val task = Runnable { hideImmediately() }
        pendingAutoHide = task
        mainHandler.postDelayed(task, delayMs)
    }

    private fun cancelPendingAutoHide() {
        pendingAutoHide?.let { mainHandler.removeCallbacks(it) }
        pendingAutoHide = null
    }

    private fun runOnMain(block: () -> Unit) {
        if (Looper.myLooper() == Looper.getMainLooper()) {
            block()
        } else {
            mainHandler.post(block)
        }
    }

    private class HighlightOverlayView(context: Context) : View(context) {
        private val strokePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.STROKE
            strokeWidth = 6f * context.resources.displayMetrics.density
        }
        private val fillPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.FILL
        }
        private var targetRect: RectF? = null

        fun updateBounds(bounds: NodeBounds, strokeColor: Int) {
            strokePaint.color = strokeColor
            fillPaint.color = Color.argb(
                45,
                Color.red(strokeColor),
                Color.green(strokeColor),
                Color.blue(strokeColor)
            )
            targetRect = RectF(
                bounds.left.toFloat(),
                bounds.top.toFloat(),
                bounds.right.toFloat(),
                bounds.bottom.toFloat()
            )
            invalidate()
        }

        override fun onDraw(canvas: Canvas) {
            super.onDraw(canvas)
            val rect = targetRect ?: return
            val radius = 12f * resources.displayMetrics.density
            canvas.drawRoundRect(rect, radius, radius, fillPaint)
            canvas.drawRoundRect(rect, radius, radius, strokePaint)
        }
    }
}
