package com.voiceagent.app.voice

import android.content.Context
import android.content.Intent
import android.media.AudioManager
import android.media.ToneGenerator
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.os.VibrationEffect
import android.os.Vibrator
import android.os.VibratorManager
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import com.voiceagent.app.locale.LocaleConfig
import java.util.Locale
import java.util.UUID

data class VoiceResult(
    val text: String,
    val confidence: Float,
    val durationMs: Long
)

class VoiceManager(context: Context) {

    private val appContext = context.applicationContext
    private val mainHandler = Handler(Looper.getMainLooper())

    private var speechRecognizer: SpeechRecognizer? = null
    private var textToSpeech: TextToSpeech? = null
    private var ttsReady = false
    private var ttsFailed = false
    private var pendingSpeech: PendingSpeech? = null
    private var activeUtteranceCallback: (() -> Unit)? = null

    private var listenStartMs: Long = 0L
    private var speechBeginMs: Long? = null

    private data class PendingSpeech(
        val text: String,
        val locale: LocaleConfig,
        val onTtsUnavailable: (String) -> Unit,
        val onDone: (() -> Unit)?
    )

    fun playWakeFeedback() {
        runCatching {
            val vibrator = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                val manager = appContext.getSystemService(Context.VIBRATOR_MANAGER_SERVICE) as? VibratorManager
                manager?.defaultVibrator
            } else {
                @Suppress("DEPRECATION")
                appContext.getSystemService(Context.VIBRATOR_SERVICE) as? Vibrator
            }
            vibrator?.vibrate(
                VibrationEffect.createOneShot(50L, VibrationEffect.DEFAULT_AMPLITUDE)
            )
        }
        playTone(ToneGenerator.TONE_PROP_BEEP, 120)
    }

    fun playDoneChime() {
        playTone(ToneGenerator.TONE_PROP_ACK, 150)
    }

    fun playWarningChime() {
        playTone(ToneGenerator.TONE_PROP_NACK, 180)
    }

    fun startListening(
        locale: LocaleConfig,
        onPartial: (String) -> Unit,
        onResult: (VoiceResult) -> Unit,
        onError: (errorCode: Int, durationMs: Long) -> Unit
    ) {
        runOnMain {
            destroyRecognizerInternal()
            if (!SpeechRecognizer.isRecognitionAvailable(appContext)) {
                onError(SpeechRecognizer.ERROR_RECOGNIZER_BUSY, 0L)
                return@runOnMain
            }

            listenStartMs = SystemClock.elapsedRealtime()
            speechBeginMs = null

            val recognizer = SpeechRecognizer.createSpeechRecognizer(appContext)
            speechRecognizer = recognizer

            recognizer.setRecognitionListener(object : RecognitionListener {
                override fun onReadyForSpeech(params: Bundle?) = Unit

                override fun onBeginningOfSpeech() {
                    speechBeginMs = SystemClock.elapsedRealtime()
                }

                override fun onRmsChanged(rmsdB: Float) = Unit
                override fun onBufferReceived(buffer: ByteArray?) = Unit
                override fun onEndOfSpeech() = Unit

                override fun onError(error: Int) {
                    val elapsed = (SystemClock.elapsedRealtime() - (speechBeginMs ?: listenStartMs))
                        .coerceAtLeast(0L)
                    destroyRecognizerInternal()
                    onError(error, elapsed)
                }

                override fun onResults(results: Bundle?) {
                    val elapsed = (SystemClock.elapsedRealtime() - (speechBeginMs ?: listenStartMs))
                        .coerceAtLeast(0L)
                    val matches = results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)
                    val text = matches?.firstOrNull()?.trim().orEmpty()
                    val scores = results?.getFloatArray(SpeechRecognizer.CONFIDENCE_SCORES)
                    val confidence = when {
                        scores != null && scores.isNotEmpty() && scores[0] >= 0f -> scores[0]
                        text.isNotEmpty() -> 0.85f
                        else -> 0.0f
                    }
                    destroyRecognizerInternal()
                    onResult(VoiceResult(text = text, confidence = confidence, durationMs = elapsed))
                }

                override fun onPartialResults(partialResults: Bundle?) {
                    val partial = partialResults
                        ?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)
                        ?.firstOrNull()
                        ?.trim()
                        .orEmpty()
                    if (partial.isNotEmpty()) {
                        onPartial(partial)
                    }
                }

                override fun onEvent(eventType: Int, params: Bundle?) = Unit
            })

            val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
                putExtra(
                    RecognizerIntent.EXTRA_LANGUAGE_MODEL,
                    RecognizerIntent.LANGUAGE_MODEL_FREE_FORM
                )
                // Hardcoded active locale — never auto-detect language.
                putExtra(RecognizerIntent.EXTRA_LANGUAGE, locale.speechLocale)
                putExtra(RecognizerIntent.EXTRA_LANGUAGE_PREFERENCE, locale.speechLocale)
                putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
                putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 1)
                // Fast, responsive speech endpoints
                putExtra(RecognizerIntent.EXTRA_SPEECH_INPUT_COMPLETE_SILENCE_LENGTH_MILLIS, 800L)
                putExtra(RecognizerIntent.EXTRA_SPEECH_INPUT_POSSIBLY_COMPLETE_SILENCE_LENGTH_MILLIS, 700L)
                putExtra(RecognizerIntent.EXTRA_SPEECH_INPUT_MINIMUM_LENGTH_MILLIS, 800L)
            }
            recognizer.startListening(intent)
        }
    }

    fun warmup() {
        runOnMain {
            if (textToSpeech == null && !ttsFailed) {
                textToSpeech = TextToSpeech(appContext) { status ->
                    runOnMain {
                        if (status == TextToSpeech.SUCCESS) {
                            ttsReady = true
                            attachUtteranceListener()
                            val queued = pendingSpeech
                            pendingSpeech = null
                            if (queued != null) {
                                speakInternal(
                                    queued.text,
                                    queued.locale,
                                    queued.onTtsUnavailable,
                                    queued.onDone
                                )
                            }
                        } else {
                            ttsFailed = true
                        }
                    }
                }
            }
        }
    }

    fun stopListening() {
        runOnMain {
            runCatching { speechRecognizer?.cancel() }
            destroyRecognizerInternal()
        }
    }

    fun speak(
        text: String,
        locale: LocaleConfig,
        onTtsUnavailable: (String) -> Unit,
        onDone: (() -> Unit)? = null
    ) {
        if (text.isBlank()) {
            onDone?.invoke()
            return
        }
        runOnMain {
            if (ttsFailed) {
                notifyTtsUnavailable(locale, onTtsUnavailable, onDone)
                return@runOnMain
            }

            if (textToSpeech == null) {
                pendingSpeech = PendingSpeech(text, locale, onTtsUnavailable, onDone)
                textToSpeech = TextToSpeech(appContext) { status ->
                    runOnMain {
                        if (status == TextToSpeech.SUCCESS) {
                            ttsReady = true
                            attachUtteranceListener()
                            val queued = pendingSpeech
                            pendingSpeech = null
                            if (queued != null) {
                                speakInternal(
                                    queued.text,
                                    queued.locale,
                                    queued.onTtsUnavailable,
                                    queued.onDone
                                )
                            }
                        } else {
                            ttsFailed = true
                            val queued = pendingSpeech
                            pendingSpeech = null
                            if (queued != null) {
                                notifyTtsUnavailable(
                                    queued.locale,
                                    queued.onTtsUnavailable,
                                    queued.onDone
                                )
                            }
                        }
                    }
                }
                return@runOnMain
            }

            if (!ttsReady) {
                pendingSpeech = PendingSpeech(text, locale, onTtsUnavailable, onDone)
                return@runOnMain
            }

            speakInternal(text, locale, onTtsUnavailable, onDone)
        }
    }

    fun stopSpeaking() {
        runOnMain {
            pendingSpeech = null
            activeUtteranceCallback = null
            runCatching { textToSpeech?.stop() }
        }
    }

    fun release() {
        runOnMain {
            pendingSpeech = null
            activeUtteranceCallback = null
            destroyRecognizerInternal()
            runCatching {
                textToSpeech?.stop()
                textToSpeech?.shutdown()
            }
            textToSpeech = null
            ttsReady = false
        }
    }

    private fun speakInternal(
        text: String,
        locale: LocaleConfig,
        onTtsUnavailable: (String) -> Unit,
        onDone: (() -> Unit)?
    ) {
        val tts = textToSpeech
        if (tts == null || !ttsReady) {
            notifyTtsUnavailable(locale, onTtsUnavailable, onDone)
            return
        }

        val targetLocale = Locale.forLanguageTag(locale.ttsLocale)
        val availability = runCatching { tts.setLanguage(targetLocale) }
            .getOrDefault(TextToSpeech.LANG_NOT_SUPPORTED)
        if (availability == TextToSpeech.LANG_MISSING_DATA ||
            availability == TextToSpeech.LANG_NOT_SUPPORTED
        ) {
            notifyTtsUnavailable(locale, onTtsUnavailable, onDone)
            return
        }

        val utteranceId = UUID.randomUUID().toString()
        activeUtteranceCallback = onDone
        val result = tts.speak(text, TextToSpeech.QUEUE_FLUSH, null, utteranceId)
        if (result == TextToSpeech.ERROR) {
            activeUtteranceCallback = null
            notifyTtsUnavailable(locale, onTtsUnavailable, onDone)
        }
    }

    private fun attachUtteranceListener() {
        textToSpeech?.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
            override fun onStart(utteranceId: String?) = Unit

            override fun onDone(utteranceId: String?) {
                runOnMain {
                    val cb = activeUtteranceCallback
                    activeUtteranceCallback = null
                    cb?.invoke()
                }
            }

            @Deprecated("Deprecated in Java")
            override fun onError(utteranceId: String?) {
                runOnMain {
                    val cb = activeUtteranceCallback
                    activeUtteranceCallback = null
                    cb?.invoke()
                }
            }

            override fun onError(utteranceId: String?, errorCode: Int) {
                runOnMain {
                    val cb = activeUtteranceCallback
                    activeUtteranceCallback = null
                    cb?.invoke()
                }
            }
        })
    }

    private fun notifyTtsUnavailable(
        locale: LocaleConfig,
        onTtsUnavailable: (String) -> Unit,
        onDone: (() -> Unit)?
    ) {
        playWarningChime()
        val banner = locale.string(
            "tts_unavailable_banner",
            "Offline voice output is unavailable for this language. Please follow the on-screen text."
        )
        onTtsUnavailable(banner)
        onDone?.invoke()
    }

    private fun destroyRecognizerInternal() {
        runCatching { speechRecognizer?.destroy() }
        speechRecognizer = null
    }

    private fun playTone(toneType: Int, durationMs: Int) {
        runCatching {
            val generator = ToneGenerator(AudioManager.STREAM_NOTIFICATION, 85)
            generator.startTone(toneType, durationMs)
            mainHandler.postDelayed({ runCatching { generator.release() } }, durationMs + 100L)
        }
    }

    private fun runOnMain(block: () -> Unit) {
        if (Looper.myLooper() == Looper.getMainLooper()) {
            block()
        } else {
            mainHandler.post(block)
        }
    }
}
