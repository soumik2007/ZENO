"""Area 7: Native Android Client & Gradle Build E2E Tests.

Covers ORIGINAL_REQUEST.md §R3 and PROJECT.md Features #13–#18.
Tier 1 (5 tests) + Tier 2 (6 tests) = 11 tests.
"""

from __future__ import annotations

import re
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from conftest import ANDROID_DIR, HIGH_STAKES_KEYWORDS, find_gradle_and_env

ANDROID_NS = "{http://schemas.android.com/apk/res/android}"
KOTLIN_SRC_ROOT = ANDROID_DIR / "app" / "src" / "main" / "java" / "com" / "voiceagent" / "app"
KOTLIN_TEST_FILE = ANDROID_DIR / "app" / "src" / "test" / "java" / "com" / "voiceagent" / "app" / "VoiceAgentUnitTest.kt"

REQUIRED_KOTLIN_FILES: tuple[Path, ...] = (
    KOTLIN_SRC_ROOT / "MainActivity.kt",
    KOTLIN_SRC_ROOT / "locale" / "LocaleManager.kt",
    KOTLIN_SRC_ROOT / "accessibility" / "AgentAccessibilityService.kt",
    KOTLIN_SRC_ROOT / "accessibility" / "UiTreeParser.kt",
    KOTLIN_SRC_ROOT / "accessibility" / "ActionExecutor.kt",
    KOTLIN_SRC_ROOT / "overlay" / "FloatingPillManager.kt",
    KOTLIN_SRC_ROOT / "voice" / "VoiceManager.kt",
    KOTLIN_SRC_ROOT / "network" / "AgentWebSocketClient.kt",
    KOTLIN_TEST_FILE,
)


def _read_all_kotlin_sources() -> dict[str, str]:
    return {p.name: p.read_text(encoding="utf-8") for p in REQUIRED_KOTLIN_FILES if p.is_file()}


# ---------------------------------------------------------------------------
# Tier 1 — Happy-Path Feature Coverage (5 tests)
# ---------------------------------------------------------------------------


@pytest.mark.tier1
def test_android_manifest_permissions_service_and_rtl() -> None:
    """T1-7.1: AndroidManifest.xml declares permissions, supportsRtl, MainActivity, and AccessibilityService."""
    manifest_path = ANDROID_DIR / "app" / "src" / "main" / "AndroidManifest.xml"
    assert manifest_path.is_file(), f"Missing {manifest_path}"
    root = ET.fromstring(manifest_path.read_text(encoding="utf-8"))

    perms = {el.attrib.get(f"{ANDROID_NS}name", "") for el in root.findall("uses-permission")}
    for req_perm in (
        "android.permission.INTERNET",
        "android.permission.RECORD_AUDIO",
        "android.permission.VIBRATE",
    ):
        assert req_perm in perms, f"AndroidManifest.xml missing permission {req_perm}"

    app_el = root.find("application")
    assert app_el is not None, "Missing <application> in AndroidManifest.xml"
    assert app_el.attrib.get(f"{ANDROID_NS}supportsRtl") == "true", (
        "AndroidManifest.xml must declare android:supportsRtl='true'"
    )

    activities = {el.attrib.get(f"{ANDROID_NS}name", "") for el in app_el.findall("activity")}
    assert any("MainActivity" in a for a in activities), f"MainActivity missing from {activities}"

    services = app_el.findall("service")
    acc_services = [
        s
        for s in services
        if "AgentAccessibilityService" in s.attrib.get(f"{ANDROID_NS}name", "")
    ]
    assert acc_services, "AgentAccessibilityService not declared in AndroidManifest.xml"
    svc = acc_services[0]
    assert svc.attrib.get(f"{ANDROID_NS}permission") == "android.permission.BIND_ACCESSIBILITY_SERVICE"

    intent_actions = {
        act.attrib.get(f"{ANDROID_NS}name", "")
        for act in svc.findall("./intent-filter/action")
    }
    assert "android.accessibilityservice.AccessibilityService" in intent_actions

    meta_els = svc.findall("meta-data")
    assert any(
        m.attrib.get(f"{ANDROID_NS}name") == "android.accessibilityservice"
        and "accessibility_service_config" in m.attrib.get(f"{ANDROID_NS}resource", "")
        for m in meta_els
    ), "Missing accessibility_service_config meta-data on AgentAccessibilityService"


@pytest.mark.tier1
def test_accessibility_service_config_flags() -> None:
    """T1-7.2: accessibility_service_config.xml sets all required capabilities and flags."""
    cfg_path = ANDROID_DIR / "app" / "src" / "main" / "res" / "xml" / "accessibility_service_config.xml"
    assert cfg_path.is_file(), f"Missing {cfg_path}"
    root = ET.fromstring(cfg_path.read_text(encoding="utf-8"))

    assert root.attrib.get(f"{ANDROID_NS}canRetrieveWindowContent") == "true"
    assert root.attrib.get(f"{ANDROID_NS}canPerformGestures") == "true"
    assert root.attrib.get(f"{ANDROID_NS}canRequestFilterKeyEvents") == "true"
    flags = root.attrib.get(f"{ANDROID_NS}accessibilityFlags", "")
    assert "flagReportViewIds" in flags
    assert "flagRetrieveInteractiveWindows" in flags


@pytest.mark.tier1
def test_gradle_build_config_and_dependencies() -> None:
    """T1-7.3: Gradle scripts configure SDK bounds and Compose/Material3/AppCompat/OkHttp3/Coroutines/Gson."""
    settings = (ANDROID_DIR / "settings.gradle.kts").read_text(encoding="utf-8")
    root_build = (ANDROID_DIR / "build.gradle.kts").read_text(encoding="utf-8")
    props = (ANDROID_DIR / "gradle.properties").read_text(encoding="utf-8")
    app_build = (ANDROID_DIR / "app" / "build.gradle.kts").read_text(encoding="utf-8")

    assert settings.strip() and root_build.strip() and props.strip()
    assert re.search(r"minSdk\s*=\s*26", app_build), "app/build.gradle.kts must set minSdk = 26"
    assert re.search(r"targetSdk\s*=\s*34", app_build), "app/build.gradle.kts must set targetSdk = 34"

    lower_deps = (app_build + "\n" + root_build).lower()
    for dep in ("compose", "material3", "appcompat", "okhttp", "coroutines", "gson"):
        assert dep in lower_deps, f"Missing dependency/config {dep!r} in Gradle build scripts"


@pytest.mark.tier1
def test_all_8_kotlin_modules_and_unit_tests_zero_todos() -> None:
    """T1-7.4: All 8 Kotlin modules + VoiceAgentUnitTest.kt exist with clean package and zero TODOs."""
    missing = [str(p.relative_to(ANDROID_DIR)) for p in REQUIRED_KOTLIN_FILES if not p.is_file()]
    assert not missing, f"Missing Kotlin source/test files: {missing}"

    for path in REQUIRED_KOTLIN_FILES:
        text = path.read_text(encoding="utf-8")
        assert text.strip(), f"{path.name} is empty"
        assert "package com.voiceagent.app" in text, f"{path.name} missing com.voiceagent.app package"
        assert re.search(r"\b(TODO\s*\(|TODO:|FIXME|NotImplementedError)\b", text) is None, (
            f"Placeholder TODO/FIXME/NotImplementedError found in {path.name}"
        )


@pytest.mark.tier1
@pytest.mark.android_gradle
def test_gradle_unit_tests_and_assemble_debug() -> None:
    """T1-7.5: Gradle testDebugUnitTest and assembleDebug succeed and produce non-empty debug APK."""
    gradle_cmd, env = find_gradle_and_env()
    proc = subprocess.run(
        [*gradle_cmd, "testDebugUnitTest", "assembleDebug", "--no-daemon"],
        cwd=str(ANDROID_DIR),
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert proc.returncode == 0, (
        f"Gradle testDebugUnitTest assembleDebug failed (exit {proc.returncode}).\n"
        f"STDOUT:\n{proc.stdout[-4000:]}\nSTDERR:\n{proc.stderr[-4000:]}"
    )

    apk_path = ANDROID_DIR / "app" / "build" / "outputs" / "apk" / "debug" / "app-debug.apk"
    assert apk_path.is_file() and apk_path.stat().st_size > 1024, (
        f"Expected non-empty debug APK at {apk_path}"
    )


# ---------------------------------------------------------------------------
# Tier 2 — Boundary, Negative & Corner Cases (6 tests)
# ---------------------------------------------------------------------------


@pytest.mark.tier2
def test_kotlin_locked_constants_parity() -> None:
    """T2-7.1: Kotlin sources mirror MAX_SWIPES=5, MAX_TOTAL_STEPS=12, 11 keywords, 3000ms WS timeout."""
    combined = "\n".join(_read_all_kotlin_sources().values())
    lower = combined.lower()

    assert re.search(r"MAX_SWIPES_PER_STEP\s*=\s*5\b", combined), "Missing MAX_SWIPES_PER_STEP = 5"
    assert re.search(r"MAX_TOTAL_STEPS_PER_COMMAND\s*=\s*12\b", combined), (
        "Missing MAX_TOTAL_STEPS_PER_COMMAND = 12"
    )
    assert "3000" in combined or "3_000" in combined, "Missing 3.0s (3000ms) server timeout"

    for kw in HIGH_STAKES_KEYWORDS:
        assert kw in lower, f"Kotlin HIGH_STAKES_KEYWORDS missing {kw!r}"


@pytest.mark.tier2
def test_ui_tree_parser_limits_local_coords_and_flag_secure() -> None:
    """T2-7.2: UiTreeParser enforces depth 30, max 40 nodes, local coord map, and 0-node FLAG_SECURE halt."""
    parser_kt = (KOTLIN_SRC_ROOT / "accessibility" / "UiTreeParser.kt").read_text(encoding="utf-8")
    service_kt = (KOTLIN_SRC_ROOT / "accessibility" / "AgentAccessibilityService.kt").read_text(
        encoding="utf-8"
    )
    combined = parser_kt + "\n" + service_kt

    assert "30" in parser_kt, "UiTreeParser must enforce max depth 30"
    assert "40" in parser_kt, "UiTreeParser must enforce max 40 interactive nodes"
    assert "contentDescription" in parser_kt and "viewIdResourceName" in parser_kt, (
        "UiTreeParser must implement text -> contentDescription -> viewIdResourceName priority"
    )
    assert "Point" in combined or "Rect" in combined, (
        "UiTreeParser must map node IDs to local coordinates in Kotlin memory"
    )
    assert "secure_screen" in combined, "Must handle 0-node FLAG_SECURE halt and emit secure_screen"


@pytest.mark.tier2
def test_action_executor_validation_paste_fallback_and_timings() -> None:
    """T2-7.3: ActionExecutor validates local node ID, supports Clipboard/PASTE fallback, 300ms swipe, 500ms wait."""
    exec_kt = (KOTLIN_SRC_ROOT / "accessibility" / "ActionExecutor.kt").read_text(encoding="utf-8")
    service_kt = (KOTLIN_SRC_ROOT / "accessibility" / "AgentAccessibilityService.kt").read_text(
        encoding="utf-8"
    )
    combined = exec_kt + "\n" + service_kt

    assert "dispatchGesture" in exec_kt, "ActionExecutor must tap/swipe via dispatchGesture"
    assert "ACTION_SET_TEXT" in exec_kt, "ActionExecutor must support ACTION_SET_TEXT"
    assert "ClipboardManager" in exec_kt and "ACTION_PASTE" in exec_kt, (
        "ActionExecutor must include ClipboardManager + ACTION_PASTE fallback"
    )
    assert "performGlobalAction" in exec_kt, "ActionExecutor must support global home/back actions"
    assert "getLaunchIntentForPackage" in combined, "Must support launch_package via PackageManager"
    assert "300" in exec_kt, "ActionExecutor must use 300ms smooth swipe duration"
    assert "500" in combined, "Must wait 500ms post-action before sending fresh UI snapshot"


@pytest.mark.tier2
def test_floating_pill_overlay_and_250ms_cancel() -> None:
    """T2-7.4: FloatingPillManager uses TYPE_ACCESSIBILITY_OVERLAY + watch-outside + <=250ms cancel."""
    pill_kt = (KOTLIN_SRC_ROOT / "overlay" / "FloatingPillManager.kt").read_text(encoding="utf-8")
    service_kt = (KOTLIN_SRC_ROOT / "accessibility" / "AgentAccessibilityService.kt").read_text(
        encoding="utf-8"
    )

    assert "TYPE_ACCESSIBILITY_OVERLAY" in pill_kt
    assert "FLAG_NOT_FOCUSABLE" in pill_kt and "FLAG_WATCH_OUTSIDE_TOUCH" in pill_kt
    assert "ACTION_OUTSIDE" in pill_kt, "FloatingPillManager must cancel on outside touch"
    assert "onKeyEvent" in service_kt and "KEYCODE_VOLUME_UP" in service_kt, (
        "AgentAccessibilityService must listen for Volume-Up trigger in onKeyEvent"
    )
    assert "120" in service_kt, "AgentAccessibilityService wake tone must be 120ms"
    assert "250" in pill_kt or "250" in service_kt, (
        "FloatingPillManager or AgentAccessibilityService must enforce/declare the 250ms cancel budget"
    )
    assert "cancel" in (pill_kt + service_kt).lower(), (
        "FloatingPillManager or AgentAccessibilityService must implement cancel handling"
    )


@pytest.mark.tier2
def test_locale_manager_and_voice_manager_no_autodetect() -> None:
    """T2-7.5: LocaleManager, VoiceManager, and MainActivity enforce explicit locale, RTL, and disclosure."""
    locale_kt = (KOTLIN_SRC_ROOT / "locale" / "LocaleManager.kt").read_text(encoding="utf-8")
    voice_kt = (KOTLIN_SRC_ROOT / "voice" / "VoiceManager.kt").read_text(encoding="utf-8")
    main_kt = (KOTLIN_SRC_ROOT / "MainActivity.kt").read_text(encoding="utf-8")

    assert "AppCompatDelegate.setApplicationLocales" in locale_kt
    assert "ContextCompat.getContextForLanguage" in locale_kt or "LayoutDirection.RTL" in locale_kt or "Rtl" in locale_kt
    for rtl_code in ("ks-IN", "sd-IN", "ur-IN"):
        assert rtl_code in locale_kt, (
            f"LocaleManager.kt must explicitly handle RTL locale {rtl_code!r} (no auto-detect)"
        )

    assert "SpeechRecognizer" in voice_kt and "TextToSpeech" in voice_kt
    assert "EXTRA_LANGUAGE" in voice_kt, "VoiceManager must hardcode SpeechRecognizer locale"
    assert "tts_unavailable_banner" in voice_kt or "tts_unavailable_banner" in main_kt or "banner" in voice_kt.lower()
    assert "accessibility_disclosure" in main_kt or "never stored" in main_kt.lower()


@pytest.mark.tier2
def test_strings_xml_fallback_present() -> None:
    """T2-7.6: strings.xml exists as valid XML defining app_name and accessibility description."""
    strings_xml = ANDROID_DIR / "app" / "src" / "main" / "res" / "values" / "strings.xml"
    assert strings_xml.is_file(), f"Missing {strings_xml}"
    root = ET.fromstring(strings_xml.read_text(encoding="utf-8"))
    names = {el.attrib.get("name") for el in root.findall("string") if el.text and el.text.strip()}
    assert "app_name" in names, f"strings.xml missing app_name (found {names})"
    assert any("accessibility" in (n or "").lower() for n in names), (
        f"strings.xml missing accessibility service description string (found {names})"
    )
