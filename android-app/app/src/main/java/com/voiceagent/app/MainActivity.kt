package com.voiceagent.app

import android.Manifest
import android.accessibilityservice.AccessibilityServiceInfo
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Bundle
import android.provider.Settings
import android.view.accessibility.AccessibilityManager
import android.widget.Toast
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalLayoutDirection
import androidx.compose.ui.platform.LocalLifecycleOwner
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.LayoutDirection
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.content.ContextCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import com.voiceagent.app.accessibility.AgentAccessibilityService
import com.voiceagent.app.locale.LocaleConfig
import com.voiceagent.app.locale.LocaleManager
import com.voiceagent.app.voice.VoiceManager

private val DarkPalette = darkColorScheme(
    primary = Color(0xFF38BDF8),
    onPrimary = Color(0xFF082F49),
    primaryContainer = Color(0xFF0C4A6E),
    onPrimaryContainer = Color(0xFFE0F2FE),
    secondaryContainer = Color(0xFF1E293B),
    onSecondaryContainer = Color(0xFFE2E8F0),
    background = Color(0xFF0B0F19),
    onBackground = Color(0xFFF8FAFC),
    surface = Color(0xFF111827),
    onSurface = Color(0xFFF8FAFC),
    surfaceVariant = Color(0xFF1E293B),
    onSurfaceVariant = Color(0xFFCBD5E1)
)

class MainActivity : AppCompatActivity() {

    private lateinit var previewVoiceManager: VoiceManager

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        LocaleManager.initialize(this)
        previewVoiceManager = VoiceManager(this).apply { warmup() }

        setContent {
            MaterialTheme(colorScheme = DarkPalette) {
                VoiceAgentHomeScreen(
                    previewVoiceManager = previewVoiceManager,
                    onOpenAccessibilitySettings = {
                        startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS))
                    }
                )
            }
        }
    }

    override fun onDestroy() {
        previewVoiceManager.release()
        super.onDestroy()
    }
}

@Composable
private fun VoiceAgentHomeScreen(
    previewVoiceManager: VoiceManager,
    onOpenAccessibilitySettings: () -> Unit
) {
    val context = LocalContext.current
    @Suppress("DEPRECATION")
    val lifecycleOwner = LocalLifecycleOwner.current

    val currentLocale by LocaleManager.currentLocale.collectAsState()

    val prefs = remember { context.getSharedPreferences("voice_agent_prefs", Context.MODE_PRIVATE) }
    var showOnboardingDialog by remember {
        mutableStateOf(!prefs.getBoolean("has_completed_onboarding", false))
    }
    var showSettingsDialog by remember { mutableStateOf(false) }

    var serviceEnabled by remember { mutableStateOf(isAccessibilityServiceEnabled(context)) }
    var ttsUnavailableBanner by remember { mutableStateOf<String?>(null) }
    var hasMicPermission by remember {
        mutableStateOf(
            ContextCompat.checkSelfPermission(
                context,
                Manifest.permission.RECORD_AUDIO
            ) == PackageManager.PERMISSION_GRANTED
        )
    }

    val micPermissionLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.RequestPermission()
    ) { granted ->
        hasMicPermission = granted
        if (granted) {
            triggerAgentFromMain(context, currentLocale)
        } else {
            Toast.makeText(
                context,
                "Microphone permission is required for voice commands.",
                Toast.LENGTH_SHORT
            ).show()
        }
    }

    DisposableEffect(lifecycleOwner) {
        val observer = LifecycleEventObserver { _, event ->
            if (event == Lifecycle.Event.ON_RESUME) {
                serviceEnabled = isAccessibilityServiceEnabled(context)
                hasMicPermission = ContextCompat.checkSelfPermission(
                    context,
                    Manifest.permission.RECORD_AUDIO
                ) == PackageManager.PERMISSION_GRANTED
            }
        }
        lifecycleOwner.lifecycle.addObserver(observer)
        onDispose {
            lifecycleOwner.lifecycle.removeObserver(observer)
        }
    }

    val layoutDirection = if (currentLocale.isRtl) LayoutDirection.Rtl else LayoutDirection.Ltr

    CompositionLocalProvider(LocalLayoutDirection provides layoutDirection) {
        Surface(
            modifier = Modifier.fillMaxSize(),
            color = MaterialTheme.colorScheme.background
        ) {
            Column(
                modifier = Modifier
                    .fillMaxSize()
                    .verticalScroll(rememberScrollState())
                    .padding(16.dp),
                verticalArrangement = Arrangement.spacedBy(14.dp)
            ) {
                HeaderBanner(
                    locale = currentLocale,
                    onOpenSettings = { showSettingsDialog = true }
                )

                if (!ttsUnavailableBanner.isNullOrBlank()) {
                    TtsUnavailableBannerCard(
                        bannerText = ttsUnavailableBanner.orEmpty(),
                        onDismiss = { ttsUnavailableBanner = null }
                    )
                }

                AccessibilityDisclosureCard(
                    locale = currentLocale,
                    serviceEnabled = serviceEnabled,
                    onOpenSettings = onOpenAccessibilitySettings
                )

                VoiceLanguageCard(
                    locale = currentLocale,
                    onOpenSettings = { showSettingsDialog = true }
                )

                TriggerActionCard(
                    locale = currentLocale,
                    hasMicPermission = hasMicPermission,
                    onTrigger = {
                        if (hasMicPermission) {
                            triggerAgentFromMain(context, currentLocale)
                        } else {
                            micPermissionLauncher.launch(Manifest.permission.RECORD_AUDIO)
                        }
                    },
                    onRequestMicPermission = {
                        micPermissionLauncher.launch(Manifest.permission.RECORD_AUDIO)
                    }
                )

                if (showOnboardingDialog) {
                    OnboardingLanguageDialog(
                        currentCode = currentLocale.code,
                        locales = LocaleManager.allLocales,
                        onSelectLanguage = { code ->
                            val updated = LocaleManager.setLocale(context, code)
                            val service = AgentAccessibilityService.instance
                            if (service != null) {
                                service.speakGreeting(updated) { banner ->
                                    ttsUnavailableBanner = banner
                                }
                            } else {
                                previewVoiceManager.speak(
                                    text = updated.greeting,
                                    locale = updated,
                                    onTtsUnavailable = { banner ->
                                        ttsUnavailableBanner = banner
                                    }
                                )
                            }
                        },
                        onCompleteOnboarding = {
                            showOnboardingDialog = false
                            prefs.edit().putBoolean("has_completed_onboarding", true).apply()
                        }
                    )
                }

                if (showSettingsDialog) {
                    SettingsDialog(
                        currentLocale = currentLocale,
                        locales = LocaleManager.allLocales,
                        onDismiss = { showSettingsDialog = false },
                        onSelectLanguage = { code ->
                            val updated = LocaleManager.setLocale(context, code)
                            val service = AgentAccessibilityService.instance
                            if (service != null) {
                                service.speakGreeting(updated) { banner ->
                                    ttsUnavailableBanner = banner
                                }
                            } else {
                                previewVoiceManager.speak(
                                    text = updated.greeting,
                                    locale = updated,
                                    onTtsUnavailable = { banner ->
                                        ttsUnavailableBanner = banner
                                    }
                                )
                            }
                        }
                    )
                }

                Spacer(modifier = Modifier.height(24.dp))
            }
        }
    }
}

@Composable
private fun HeaderBanner(
    locale: LocaleConfig,
    onOpenSettings: () -> Unit
) {
    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.SpaceBetween,
        verticalAlignment = Alignment.CenterVertically
    ) {
        Column(modifier = Modifier.weight(1f)) {
            Text(
                text = locale.string("app_title", "ZENO"),
                style = MaterialTheme.typography.headlineMedium,
                fontWeight = FontWeight.ExtraBold,
                color = Color.White
            )
            val headerLang = if (locale.nativeName.equals(locale.englishName, ignoreCase = true)) {
                locale.englishName
            } else {
                "${locale.nativeName} · ${locale.englishName}"
            }
            Text(
                text = headerLang,
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.primary
            )
        }
        OutlinedButton(
            onClick = onOpenSettings,
            shape = RoundedCornerShape(12.dp)
        ) {
            Text("Settings")
        }
    }
}

@Composable
private fun TtsUnavailableBannerCard(
    bannerText: String,
    onDismiss: () -> Unit
) {
    Card(
        modifier = Modifier
            .fillMaxWidth()
            .border(2.dp, Color(0xFFFEF08A), RoundedCornerShape(12.dp))
            .clickable { onDismiss() },
        colors = CardDefaults.cardColors(containerColor = Color(0xFFFACC15)),
        shape = RoundedCornerShape(12.dp)
    ) {
        Text(
            text = bannerText,
            modifier = Modifier.padding(14.dp),
            color = Color.Black,
            style = MaterialTheme.typography.bodyMedium,
            fontWeight = FontWeight.Bold
        )
    }
}

@Composable
private fun AccessibilityDisclosureCard(
    locale: LocaleConfig,
    serviceEnabled: Boolean,
    onOpenSettings: () -> Unit
) {
    Card(
        modifier = Modifier.fillMaxWidth(),
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
        shape = RoundedCornerShape(16.dp)
    ) {
        Column(
            modifier = Modifier.padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp)
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(8.dp)
                ) {
                    Box(
                        modifier = Modifier
                            .size(10.dp)
                            .clip(CircleShape)
                            .background(if (serviceEnabled) Color(0xFF10B981) else Color(0xFFF59E0B))
                    )
                    Text(
                        text = if (serviceEnabled) "Accessibility Service Active" else "Accessibility Permission Needed",
                        style = MaterialTheme.typography.titleSmall,
                        fontWeight = FontWeight.Bold,
                        color = if (serviceEnabled) Color(0xFF6EE7B7) else Color(0xFFFCD34D)
                    )
                }
                if (serviceEnabled) {
                    Box(
                        modifier = Modifier
                            .clip(RoundedCornerShape(8.dp))
                            .background(Color(0xFF065F46))
                            .padding(horizontal = 10.dp, vertical = 4.dp)
                    ) {
                        Text(
                            text = "Active",
                            style = MaterialTheme.typography.labelSmall,
                            fontWeight = FontWeight.Bold,
                            color = Color(0xFF34D399)
                        )
                    }
                }
            }

            Text(
                text = "Zeno interacts with on-screen elements only when you press the trigger and never stores your screen data.",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant
            )

            if (!serviceEnabled) {
                Button(
                    onClick = onOpenSettings,
                    modifier = Modifier.fillMaxWidth(),
                    shape = RoundedCornerShape(10.dp),
                    colors = ButtonDefaults.buttonColors(containerColor = Color(0xFFD97706))
                ) {
                    Text("Enable Accessibility Service", fontWeight = FontWeight.Bold)
                }
            }
        }
    }
}

@Composable
private fun VoiceLanguageCard(
    locale: LocaleConfig,
    onOpenSettings: () -> Unit
) {
    Card(
        modifier = Modifier.fillMaxWidth(),
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
        shape = RoundedCornerShape(16.dp)
    ) {
        Column(
            modifier = Modifier.padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp)
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(8.dp)
                ) {
                    Box(
                        modifier = Modifier
                            .size(10.dp)
                            .clip(CircleShape)
                            .background(Color(0xFF10B981))
                    )
                    Text(
                        text = "On-Device Agent Engine",
                        style = MaterialTheme.typography.titleSmall,
                        fontWeight = FontWeight.Bold,
                        color = Color.White
                    )
                }
                Box(
                    modifier = Modifier
                        .clip(RoundedCornerShape(8.dp))
                        .background(Color(0xFF065F46))
                        .padding(horizontal = 10.dp, vertical = 4.dp)
                ) {
                    Text(
                        text = "Active",
                        style = MaterialTheme.typography.labelSmall,
                        fontWeight = FontWeight.Bold,
                        color = Color(0xFF34D399)
                    )
                }
            }

            Text(
                text = "Multilingual voice understanding, task planning, and app automation run directly on your device with 0 server cost.",
                style = MaterialTheme.typography.bodySmall,
                color = Color(0xFF94A3B8)
            )

            Surface(
                modifier = Modifier.fillMaxWidth(),
                shape = RoundedCornerShape(12.dp),
                color = Color(0xFF1E293B)
            ) {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 14.dp, vertical = 10.dp),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Column(modifier = Modifier.weight(1f)) {
                        Text(
                            text = "Voice Language",
                            style = MaterialTheme.typography.labelSmall,
                            color = Color(0xFF94A3B8)
                        )
                        val cardLang = if (locale.nativeName.equals(locale.englishName, ignoreCase = true)) {
                            locale.englishName
                        } else {
                            "${locale.nativeName} (${locale.englishName})"
                        }
                        Text(
                            text = cardLang,
                            style = MaterialTheme.typography.bodyMedium,
                            fontWeight = FontWeight.Bold,
                            color = Color(0xFF38BDF8)
                        )
                    }
                    OutlinedButton(
                        onClick = onOpenSettings,
                        shape = RoundedCornerShape(10.dp)
                    ) {
                        Text("Change", fontWeight = FontWeight.SemiBold)
                    }
                }
            }
        }
    }
}

@Composable
private fun SettingsDialog(
    currentLocale: LocaleConfig,
    locales: List<LocaleConfig>,
    onDismiss: () -> Unit,
    onSelectLanguage: (String) -> Unit
) {
    AlertDialog(
        onDismissRequest = onDismiss,
        title = {
            Text(
                text = "Settings",
                style = MaterialTheme.typography.titleLarge,
                fontWeight = FontWeight.Bold
            )
        },
        text = {
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(14.dp)
            ) {
                Text(
                    text = "Choose Local Language",
                    style = MaterialTheme.typography.titleSmall,
                    fontWeight = FontWeight.Bold,
                    color = Color.White
                )

                LazyVerticalGrid(
                    columns = GridCells.Fixed(2),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                    modifier = Modifier.heightIn(max = 280.dp)
                ) {
                    items(locales, key = { it.code }) { loc ->
                        val isSelected = loc.code == currentLocale.code
                        Button(
                            onClick = { onSelectLanguage(loc.code) },
                            colors = ButtonDefaults.buttonColors(
                                containerColor = if (isSelected) MaterialTheme.colorScheme.primaryContainer else MaterialTheme.colorScheme.surfaceVariant
                            ),
                            shape = RoundedCornerShape(10.dp)
                        ) {
                            Column(horizontalAlignment = Alignment.CenterHorizontally) {
                                Text(
                                    text = loc.nativeName,
                                    fontWeight = FontWeight.Bold,
                                    color = Color.White
                                )
                                if (!loc.nativeName.equals(loc.englishName, ignoreCase = true)) {
                                    Text(
                                        text = loc.englishName,
                                        style = MaterialTheme.typography.labelSmall,
                                        color = Color(0xFFCBD5E1)
                                    )
                                }
                            }
                        }
                    }
                }
            }
        },
        confirmButton = {
            Button(onClick = onDismiss) {
                Text("Done")
            }
        }
    )
}

@Composable
private fun OnboardingLanguageDialog(
    currentCode: String,
    locales: List<LocaleConfig>,
    onSelectLanguage: (String) -> Unit,
    onCompleteOnboarding: () -> Unit
) {
    AlertDialog(
        onDismissRequest = { /* force selection */ },
        title = {
            Text(
                text = "Choose Your Voice Language",
                style = MaterialTheme.typography.titleLarge,
                fontWeight = FontWeight.ExtraBold,
                color = Color.White
            )
        },
        text = {
            Column(
                modifier = Modifier.fillMaxWidth(),
                verticalArrangement = Arrangement.spacedBy(12.dp)
            ) {
                Text(
                    text = "Select your native language. Speak voice commands naturally, and the assistant will translate and perform tasks directly on your device with 0 server cost.",
                    style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant
                )
                Spacer(modifier = Modifier.height(4.dp))
                LazyVerticalGrid(
                    columns = GridCells.Fixed(2),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                    modifier = Modifier.heightIn(max = 280.dp)
                ) {
                    items(locales, key = { it.code }) { loc ->
                        val isSelected = loc.code == currentCode
                        Button(
                            onClick = { onSelectLanguage(loc.code) },
                            colors = ButtonDefaults.buttonColors(
                                containerColor = if (isSelected) MaterialTheme.colorScheme.primaryContainer else MaterialTheme.colorScheme.surfaceVariant
                            ),
                            shape = RoundedCornerShape(10.dp)
                        ) {
                            Column(horizontalAlignment = Alignment.CenterHorizontally) {
                                Text(
                                    text = loc.nativeName,
                                    fontWeight = FontWeight.Bold,
                                    color = Color.White
                                )
                                if (!loc.nativeName.equals(loc.englishName, ignoreCase = true)) {
                                    Text(
                                        text = loc.englishName,
                                        style = MaterialTheme.typography.labelSmall,
                                        color = Color(0xFFCBD5E1)
                                    )
                                }
                            }
                        }
                    }
                }
            }
        },
        confirmButton = {
            Button(
                onClick = onCompleteOnboarding,
                modifier = Modifier.fillMaxWidth(),
                shape = RoundedCornerShape(10.dp)
            ) {
                Text("Get Started", fontWeight = FontWeight.Bold)
            }
        }
    )
}

@Composable
private fun TriggerActionCard(
    locale: LocaleConfig,
    hasMicPermission: Boolean,
    onTrigger: () -> Unit,
    onRequestMicPermission: () -> Unit
) {
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Button(
            onClick = onTrigger,
            modifier = Modifier
                .fillMaxWidth()
                .height(54.dp),
            shape = RoundedCornerShape(14.dp),
            colors = ButtonDefaults.buttonColors(containerColor = Color(0xFF0284C7))
        ) {
            Text(
                text = locale.string("trigger_btn", "Speak Command"),
                fontSize = 17.sp,
                fontWeight = FontWeight.Bold,
                color = Color.White
            )
        }

        if (!hasMicPermission) {
            OutlinedButton(
                onClick = onRequestMicPermission,
                modifier = Modifier.fillMaxWidth()
            ) {
                Text("Grant Microphone Permission (RECORD_AUDIO)")
            }
        }

        Text(
            text = locale.string("volume_up_hint", "Hold Volume Up anywhere to speak"),
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            textAlign = TextAlign.Center,
            modifier = Modifier.fillMaxWidth()
        )
    }
}

private fun triggerAgentFromMain(context: Context, locale: LocaleConfig) {
    val service = AgentAccessibilityService.instance
    if (service != null) {
        service.triggerFromUi()
    } else {
        Toast.makeText(
            context,
            locale.string("accessibility_disabled", "Accessibility Service Disabled"),
            Toast.LENGTH_SHORT
        ).show()
    }
}

private fun isAccessibilityServiceEnabled(context: Context): Boolean {
    return try {
        val am = context.getSystemService(Context.ACCESSIBILITY_SERVICE) as? AccessibilityManager
        val expectedComponent = "${context.packageName}/${AgentAccessibilityService::class.java.name}"
        val expectedShort = "${context.packageName}/.${AgentAccessibilityService::class.java.simpleName}"
        val enabledByManager = am
            ?.getEnabledAccessibilityServiceList(AccessibilityServiceInfo.FEEDBACK_ALL_MASK)
            ?.any { info ->
                val id = info.id
                id.equals(expectedComponent, ignoreCase = true) ||
                    id.equals(expectedShort, ignoreCase = true) ||
                    id.endsWith("/${AgentAccessibilityService::class.java.name}", ignoreCase = true)
            } == true
        if (enabledByManager) return true

        val enabledServices = Settings.Secure.getString(
            context.contentResolver,
            Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES
        ) ?: return false
        enabledServices.split(':').any {
            it.equals(expectedComponent, ignoreCase = true) ||
                it.equals(expectedShort, ignoreCase = true)
        }
    } catch (_: Exception) {
        false
    }
}
