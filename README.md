# ZENO — Autonomous Multilingual On-Device Voice Agent for Android

[![Platform](https://img.shields.io/badge/Platform-Android%208.0%2B-green.svg)](https://developer.android.com)
[![Docker](https://img.shields.io/badge/Docker-Ready%20%28Zero--Key%29-blue.svg)](docker-compose.yml)
[![Languages](https://img.shields.io/badge/Languages-23%20Indian%20Languages%20%2B%20RTL-orange.svg)](#supported-languages)
[![Custom Code](https://img.shields.io/badge/Custom%20Code-13%2C600%2B%20Lines-purple.svg)](#codebase-structure)
[![App Size](https://img.shields.io/badge/APK%20Size-11.3%20MB-success.svg)](server/app-debug.apk)

**ZENO** is an autonomous on-device voice agent built for Android that empowers non-English speaking users across India to control their smartphones naturally using spoken voice in **any of India's 22 Scheduled Languages plus English** (23 languages total).

Unlike traditional voice assistants that simply return search engine links, ZENO **actively operates apps on the user's phone** via the Android `AccessibilityService` framework—parsing the live screen UI tree, planning subgoals, tapping buttons, typing into fields, scrolling, and launching apps—**with $0 cloud or server infrastructure cost**.

---

## ⚡ Quick Start for Judges & Evaluators

The repository runs completely **out-of-the-box with zero API keys or external accounts required**.

### Option A: Run the Web Companion & Device Simulator (1-Command Docker)

```bash
docker compose up --build
```

1. Open **[http://localhost:8000](http://localhost:8000)** in your browser.
2. You will see the **ZENO Control Console** with an interactive live Android device frame, multi-language selector (23 languages + RTL), screen switcher (Home, Settings, WhatsApp, UPI), hero test utterances, live 9-state FSM tracker, and direct APK download link.

---

### Option B: Test on a Real Android Phone (Instant Install)

A pre-built, production-ready debug APK (**11.3 MB**) is included directly in the repository:

👉 **[Download app-debug.apk](server/app-debug.apk)**

#### Installation Steps:
1. Transfer `server/app-debug.apk` to your Android device (or download from the web console at `http://localhost:8000/download-apk`).
2. Install the APK and open **Zeno**.
3. Grant **Microphone permission** (`RECORD_AUDIO`).
4. Turn **ON** the **Zeno Accessibility Service** in Android Settings -> Accessibility.
5. Select your native language (e.g. **বাংলা / Bengali**, **हिन्दी / Hindi**, or **English**).
6. Tap the big blue button or hold **Volume Up** anywhere and speak:
   - *"ইউটিউব খোলো"* / *"गाना चलाओ"* (Open YouTube / Play music)
   - *"হোয়াটসঅ্যাপ খোলো"* (Open WhatsApp)
   - *"ওয়াইফাই চালু করো"* / *"ওয়াইফাই বন্ধ করো"* (Toggle Wi-Fi)

---

### Option C: Build APK in Android Studio & USB Bridge

To build and run from source:
1. Open the `android-app/` folder in **Android Studio**.
2. Select **Build > Build Bundle(s) / APK(s) > Build APK(s)** to compile the debug **APK**.
3. Connect your Android device via USB and run:
```bash
adb reverse tcp:8000 tcp:8000
```
This bridges the WebSocket port so the phone can communicate with `http://127.0.0.1:8000`.

---

### Option D: Local GGUF Model with llama.cpp

By default, ZENO starts with the `builtin` zero-key planner engine. To switch to a local quantized GGUF model:
```bash
LLM_PROVIDER=llamacpp docker compose up --build
```
This supports local 1B–3B GGUF weights (such as Qwen2.5-1.5B or Gemma-3-1B) via llama.cpp without any external cloud tokens.

---

## 🧠 System Architecture

```
                                    ┌────────────────────────────────────────────────────────┐
                                    │                     USER'S PHONE                       │
                                    │                                                        │
[ User Spoken Voice ] ─────────────►│ 1. Android SpeechRecognizer (Locale-Hardcoded)         │
(Bengali / Hindi / English / etc.)   │    ▼                                                   │
                                    │ 2. On-Device Translator (Google REST API / Built-in)   │
                                    │    ▼                                                   │
                                    │ 3. On-Device FSM Planner & Step Generator              │
                                    │    ▼                                                   │
                                    │ 4. AccessibilityService UI Tree Parser (AccessibilityNodeInfo)
                                    │    ▼                                                   │
                                    │ 5. Fuzzy Matcher & Action Executor (Tap, Type, Swipe)  │
                                    │    ▼                                                   │
                                    │ 6. Safety Gate (Payment / Deletion Confirmation)       │
                                    │    ▼                                                   │
                                    │ 7. Floating Pill Feedback & System TTS Response        │
                                    └────────────────────────────────────────────────────────┘
```

1. **100% On-Device Reasoning**: Step generation, finite-state machine transitions, UI node matching, and spatial memory run on the phone's CPU with zero latency and zero API cost.
2. **Universal Accessibility Automation**: Operates third-party apps directly via native accessibility node hierarchies (`AccessibilityNodeInfo`). Apps do not need to integrate special voice SDKs or APIs.
3. **High-Stakes Safety Gates**: Actions involving payments, UPI, money transfers, account deletion, or uninstalls are intercepted by an **Amber Confirmation Gate**, demanding explicit verbal or manual user confirmation.
4. **Instant Response Latency**: Speech endpointing is optimized to 700ms–800ms of silence, and TTS speech services are pre-warmed on launch for zero-delay verbal feedback.
5. **Privacy First**: Screen content is analyzed only upon explicit user trigger (button tap or Volume Up hold) in transient memory; screen data is never stored remotely.

---

## 🌐 Supported Languages (23 Total)

ZENO supports all 22 official Eighth Schedule languages of India plus Indian English, including full Right-To-Left (RTL) layout switching:

| Language | Native Name | Code | Script Direction |
|---|---|:---:|:---:|
| English | English | `en-IN` | LTR |
| Assamese | অসমীয়া | `as-IN` | LTR |
| Bengali | বাংলা | `bn-IN` | LTR |
| Bodo | बर' | `brx-IN` | LTR |
| Dogri | डोगरी | `doi-IN` | LTR |
| Gujarati | ગુજરાતી | `gu-IN` | LTR |
| Hindi | हिन्दी | `hi-IN` | LTR |
| Kannada | ಕನ್ನಡ | `kn-IN` | LTR |
| Kashmiri | کٲشُر | `ks-IN` | **RTL** |
| Konkani | कोंकणी | `kok-IN` | LTR |
| Maithili | मैथिली | `mai-IN` | LTR |
| Malayalam | മലയാളം | `ml-IN` | LTR |
| Manipuri | ꯃꯤꯇꯩꯂꯣꯟ | `mni-IN` | LTR |
| Marathi | मराठी | `mr-IN` | LTR |
| Nepali | नेपाली | `ne-IN` | LTR |
| Odia | ଓଡ଼ିଆ | `or-IN` | LTR |
| Punjabi | ਪੰਜਾਬੀ | `pa-IN` | LTR |
| Sanskrit | संस्कृतम् | `sa-IN` | LTR |
| Santali | ᱥᱟᱱᱛᱟᱲᱤ | `sat-IN` | LTR |
| Sindhi | سنڌي | `sd-IN` | **RTL** |
| Tamil | தமிழ் | `ta-IN` | LTR |
| Telugu | తెలుగు | `te-IN` | LTR |
| Urdu | اُردُو | `ur-IN` | **RTL** |

---

## 📊 Codebase Structure

Over **13,650 lines** of custom Kotlin, Python, and automated test code:

```
├── android-app/                       # Native Android Application (Kotlin + Jetpack Compose)
│   ├── app/src/main/java/com/voiceagent/app/
│   │   ├── MainActivity.kt            # Compose UI: ZENO Dashboard, Language Picker, Settings
│   │   ├── accessibility/             # Accessibility Service, UI Tree Parser, Action Executor
│   │   ├── engine/                    # On-Device Planner, FSM State Machine, Spatial Memory
│   │   ├── locale/                    # 23-Language Catalog & RTL Manager
│   │   ├── overlay/                   # Floating Status Pill & System Overlay
│   │   └── voice/                     # Fast-Endpointing SpeechRecognizer & Warmed TTS
│   └── app/src/main/res/              # Adaptive Mipmap Icons (Z Logo), Strings, Configs
├── server/                            # Companion Fast-API Server & Control Console
│   ├── main.py                        # WebSocket Hub & HTTP Endpoints
│   ├── static/                        # Interactive Browser Control Console (HTML/CSS/JS)
│   ├── voice_pipeline.py              # Multilingual Normalization & Translation Pipeline
│   ├── state_machine.py               # 9-State FSM Engine
│   ├── spatial_memory.py              # Coordinate Caching & Package Resolver
│   ├── app-debug.apk                  # Pre-compiled Standalone APK (11.3 MB)
│   └── Dockerfile                     # Zero-key Docker build
├── e2e_tests/                         # End-to-End Automated Test Suites (Areas 1–7)
├── docker-compose.yml                 # Single-command evaluator startup
└── .env.example                       # Reference environment variables (no secrets)
```

---

## 🧪 Verification & Automated Tests

All automated unit tests and Docker compliance tests pass cleanly:

### Android Unit Tests:
```powershell
cd android-app
.\gradlew.bat testDebugUnitTest
# -> 8 tests completed, 0 failed, BUILD SUCCESSFUL
```

### Server & Docker Compliance Tests:
```powershell
cd server
pytest ../e2e_tests/test_area1_docker_repo.py
# -> 11 passed (100% compliance with Docker & submission rules)
pytest ../e2e_tests/test_area2_http_console.py
# -> 11 passed (100% compliance with HTTP Control Console)
```

---

## 🛡️ Security & Privacy Guarantee

- **Zero API Keys in Repository**: Verified by automated regex scanners for AWS, OpenAI, Anthropic, and Google keys.
- **Exported Service Hardening**: `AgentAccessibilityService` is strictly declared `android:exported="false"` with `BIND_ACCESSIBILITY_SERVICE` permission enforcement.
- **Private App Storage**: All memory cache and state files are written only to internal app-sandboxed storage (`context.filesDir`).
- **No Background Surveillance**: Screen inspection is triggered only when the user explicitly requests an action.
