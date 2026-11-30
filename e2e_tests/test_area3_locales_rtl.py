"""Area 3: 23-Language Localization & RTL Parity E2E Tests.

Covers ORIGINAL_REQUEST.md §R2 and PROJECT.md Features #4 & #14.
Tier 1 (5 tests) + Tier 2 (5 tests) = 10 tests.
"""

from __future__ import annotations

import json
import re

import pytest

from conftest import (
    ALL_23_LOCALES,
    ANDROID_TRANSLATIONS_PATH,
    LOCALES_JSON_PATH,
    LTR_LOCALES,
    REQUIRED_37_STRING_KEYS,
    RTL_LOCALES,
    connect_ws,
    drain_messages,
    home_screen_snapshot,
    load_server_locales,
    register_android,
    send_json,
    whatsapp_chat_gallery_snapshot,
)


def _extract_messages_text(frames: list[dict]) -> str:
    parts: list[str] = []
    for f in frames:
        for k in ("message", "prompt", "status_text"):
            v = f.get(k)
            if isinstance(v, str):
                parts.append(v)
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# Tier 1 — Happy-Path Feature Coverage (5 tests)
# ---------------------------------------------------------------------------


@pytest.mark.tier1
def test_all_23_bcp47_locales_present(http_client) -> None:
    """T1-3.1: server/locales.json and GET /api/locales contain all 23 BCP-47 locales with en-IN default."""
    disk_data = load_server_locales()
    api_data = http_client.get("/api/locales").json()

    assert disk_data.get("default_locale") == "en-IN"
    assert api_data.get("default_locale") == "en-IN"

    disk_locales = disk_data.get("locales", {})
    api_locales = api_data.get("locales", {})
    assert set(disk_locales.keys()) == set(ALL_23_LOCALES)
    assert set(api_locales.keys()) == set(ALL_23_LOCALES)
    assert len(disk_locales) == 23


@pytest.mark.tier1
def test_server_locales_and_android_translations_1to1_parity() -> None:
    """T1-3.2: server/locales.json and android translations.json share exact 1:1 schema and keys."""
    assert LOCALES_JSON_PATH.is_file(), f"Missing {LOCALES_JSON_PATH}"
    assert ANDROID_TRANSLATIONS_PATH.is_file(), f"Missing {ANDROID_TRANSLATIONS_PATH}"

    srv = json.loads(LOCALES_JSON_PATH.read_text(encoding="utf-8"))
    and_tr = json.loads(ANDROID_TRANSLATIONS_PATH.read_text(encoding="utf-8"))

    assert srv.get("default_locale") == and_tr.get("default_locale") == "en-IN"
    srv_locs = srv.get("locales", {})
    and_locs = and_tr.get("locales", {})
    assert set(srv_locs.keys()) == set(and_locs.keys()) == set(ALL_23_LOCALES)

    for code in ALL_23_LOCALES:
        s_obj = srv_locs[code]
        a_obj = and_locs[code]
        assert set(s_obj.keys()) == set(a_obj.keys()), f"Top-level field mismatch for {code}"
        assert s_obj["rtl"] is a_obj["rtl"], f"RTL mismatch for {code}"
        assert set(s_obj["strings"].keys()) == set(a_obj["strings"].keys()), (
            f"strings key mismatch between server and Android for {code}"
        )


@pytest.mark.tier1
def test_rtl_flags_for_3_rtl_and_20_ltr_locales() -> None:
    """T1-3.3: Only ks-IN, sd-IN, ur-IN have rtl=true; all other 20 locales have rtl=false."""
    locales = load_server_locales()["locales"]
    for code in RTL_LOCALES:
        assert locales[code]["rtl"] is True, f"Expected rtl=True for {code}"
    for code in LTR_LOCALES:
        assert locales[code]["rtl"] is False, f"Expected rtl=False for {code}"


@pytest.mark.tier1
def test_all_37_required_string_keys_and_yes_no_words_populated() -> None:
    """T1-3.4: All 23 locales populate metadata, greeting, yes_words, no_words, and 37 strings keys."""
    locales = load_server_locales()["locales"]
    required_meta = ("code", "english_name", "native_name", "speech_locale", "tts_locale", "greeting")

    for code in ALL_23_LOCALES:
        loc = locales[code]
        assert loc.get("code") == code, f"Locale code mismatch for {code}"
        for field in required_meta:
            val = loc.get(field)
            assert isinstance(val, str) and val.strip(), f"{code}.{field} must be non-empty"
        assert isinstance(loc.get("rtl"), bool)

        for list_field in ("yes_words", "no_words"):
            words = loc.get(list_field)
            assert isinstance(words, list) and len(words) >= 1, (
                f"{code}.{list_field} must be a non-empty list"
            )
            assert all(isinstance(w, str) and w.strip() for w in words), (
                f"{code}.{list_field} contains invalid/empty entry: {words}"
            )

        strings = loc.get("strings")
        assert isinstance(strings, dict), f"{code}.strings must be a dict"
        missing_keys = set(REQUIRED_37_STRING_KEYS) - set(strings.keys())
        assert not missing_keys, f"{code}.strings missing required keys: {missing_keys}"
        empty_keys = [k for k in REQUIRED_37_STRING_KEYS if not isinstance(strings[k], str) or not strings[k].strip()]
        assert not empty_keys, f"{code}.strings has empty values for keys: {empty_keys}"


@pytest.mark.tier1
def test_set_locale_propagates_localized_server_prompts(server_factory) -> None:
    """T1-3.5: set_locale updates noise_rejected and request_confirmation strings/yes_words/no_words."""
    locales = load_server_locales()["locales"]
    sample_locales = ("hi-IN", "bn-IN", "ta-IN", "ur-IN", "ks-IN", "sd-IN")

    with server_factory(clean_spatial_memory=True) as srv:
        with connect_ws(srv.ws_url) as ws:
            register_android(ws, locale="en-IN")
            for code in sample_locales:
                loc = locales[code]
                send_json(ws, {"type": "set_locale", "locale": code})
                drain_messages(ws, quiet_window=0.15)

                # Trigger noise gate -> expect localized noise_rejected
                send_json(
                    ws,
                    {"type": "voice_command", "text": "Open Settings", "confidence": 0.2, "duration_ms": 200},
                )
                noise_frames = drain_messages(ws, quiet_window=0.5)
                noise_text = _extract_messages_text(noise_frames)
                assert loc["strings"]["noise_rejected"] in noise_text, (
                    f"[{code}] Expected noise_rejected={loc['strings']['noise_rejected']!r}, got frames={noise_frames}"
                )

                # Trigger high-stakes confirmation -> expect localized yes_words / no_words
                send_json(ws, whatsapp_chat_gallery_snapshot(stage="send_preview"))
                send_json(
                    ws,
                    {"type": "voice_command", "text": "Send", "confidence": 0.95, "duration_ms": 1100},
                )
                confirm_frames = drain_messages(ws, quiet_window=0.6)
                req_conf = next((f for f in confirm_frames if f.get("type") == "request_confirmation"), None)
                assert req_conf is not None, f"[{code}] Expected request_confirmation, got {confirm_frames}"
                assert set(loc["yes_words"]).issubset(set(req_conf.get("yes_words", []))), (
                    f"[{code}] Missing localized yes_words in {req_conf}"
                )
                assert set(loc["no_words"]).issubset(set(req_conf.get("no_words", []))), (
                    f"[{code}] Missing localized no_words in {req_conf}"
                )
                # Cleanly reject to return FSM to IDLE before next locale
                send_json(ws, {"type": "confirm_response", "approved": False})
                drain_messages(ws, quiet_window=0.25)


# ---------------------------------------------------------------------------
# Tier 2 — Boundary, Negative & Corner Cases (5 tests)
# ---------------------------------------------------------------------------


@pytest.mark.tier2
def test_zero_auto_detect_never_switches_locale_implicitly(server_factory) -> None:
    """T2-3.1: Server never auto-detects language; responses always match explicit set_locale."""
    locales = load_server_locales()["locales"]
    en_noise = locales["en-IN"]["strings"]["noise_rejected"]
    hi_noise = locales["hi-IN"]["strings"]["noise_rejected"]
    assert en_noise != hi_noise

    with server_factory(clean_spatial_memory=True) as srv:
        with connect_ws(srv.ws_url) as ws:
            register_android(ws, locale="en-IN")
            send_json(ws, home_screen_snapshot())

            # Utterance in Hinglish while locale is explicitly en-IN -> noise response must be English
            send_json(
                ws,
                {"type": "voice_command", "text": "Kya haal hai bhai", "confidence": 0.25, "duration_ms": 200},
            )
            frames_en = drain_messages(ws, quiet_window=0.5)
            assert en_noise in _extract_messages_text(frames_en), (
                f"Expected en-IN prompt without auto-detect, got {frames_en}"
            )

            # Explicitly switch to hi-IN, send English noisy input -> must reply in Hindi
            send_json(ws, {"type": "set_locale", "locale": "hi-IN"})
            drain_messages(ws, quiet_window=0.15)
            send_json(
                ws,
                {"type": "voice_command", "text": "Open Settings", "confidence": 0.25, "duration_ms": 200},
            )
            frames_hi = drain_messages(ws, quiet_window=0.5)
            assert hi_noise in _extract_messages_text(frames_hi), (
                f"Expected hi-IN prompt without auto-detect, got {frames_hi}"
            )


@pytest.mark.tier2
def test_utf8_native_scripts_preserved_over_http_and_ws(http_client, server_factory) -> None:
    """T2-3.2: Non-ASCII Indic/RTL Unicode scripts round-trip cleanly without mojibake or '?'."""
    api_locales = http_client.get("/api/locales").json()["locales"]
    # Verify non-ASCII native_name for Indic/RTL locales (all except en-IN)
    for code in ALL_23_LOCALES:
        native = api_locales[code]["native_name"]
        assert "\ufffd" not in native, f"Replacement character U+FFFD in {code} native_name"
        if code != "en-IN":
            assert any(ord(ch) > 127 for ch in native), (
                f"Expected native script characters for {code}, got {native!r}"
            )
            assert "?" not in native, f"Possible encoding corruption '?' in {code}: {native!r}"

    # Verify WS round-trip for Devanagari, Bengali, Tamil, Urdu, Santali, Manipuri
    with server_factory(clean_spatial_memory=True) as srv:
        with connect_ws(srv.ws_url) as ws:
            register_android(ws, locale="en-IN")
            for code in ("hi-IN", "bn-IN", "ta-IN", "ur-IN", "sat-IN", "mni-IN"):
                send_json(ws, {"type": "set_locale", "locale": code})
                drain_messages(ws, quiet_window=0.15)
                send_json(
                    ws,
                    {"type": "voice_command", "text": "test", "confidence": 0.1, "duration_ms": 100},
                )
                frames = drain_messages(ws, quiet_window=0.45)
                text_out = _extract_messages_text(frames)
                expected = api_locales[code]["strings"]["noise_rejected"]
                assert expected in text_out, f"UTF-8 round-trip failed for {code}"
                assert "\ufffd" not in text_out


@pytest.mark.tier2
def test_yes_no_words_disjoint_per_locale() -> None:
    """T2-3.3: yes_words and no_words have zero overlap (casefolded) across all 23 locales."""
    locales = load_server_locales()["locales"]
    for code in ALL_23_LOCALES:
        yes_set = {w.strip().casefold() for w in locales[code]["yes_words"]}
        no_set = {w.strip().casefold() for w in locales[code]["no_words"]}
        overlap = yes_set & no_set
        assert not overlap, f"Locale {code} has overlapping yes/no words: {overlap}"


@pytest.mark.tier2
def test_invalid_set_locale_handled_safely(server_factory) -> None:
    """T2-3.4: Invalid or empty set_locale never crashes WS; subsequent valid command succeeds."""
    with server_factory(clean_spatial_memory=True) as srv:
        with connect_ws(srv.ws_url) as ws:
            register_android(ws, locale="en-IN")
            for bad_locale in ("xx-INVALID", ""):
                send_json(ws, {"type": "set_locale", "locale": bad_locale})
                _ = drain_messages(ws, quiet_window=0.3)

            # Session must still work normally afterwards
            send_json(ws, home_screen_snapshot())
            send_json(
                ws,
                {"type": "voice_command", "text": "Open Settings", "confidence": 0.95, "duration_ms": 1000},
            )
            frames = drain_messages(ws, quiet_window=0.6)
            assert any(f.get("type") in ("execute_action", "state_update", "done") for f in frames), (
                f"WS session broken after invalid set_locale: {frames}"
            )


@pytest.mark.tier2
def test_template_strings_safe_interpolation() -> None:
    """T2-3.5: Template strings across all 23 locales have balanced braces and valid placeholders."""
    locales = load_server_locales()["locales"]
    template_keys = (
        "confirm_prompt_template",
        "disambiguate_template",
        "working_opening",
        "working_tapping",
        "working_typing",
        "working_swiping",
    )

    # Check placeholder names match en-IN baseline (or balanced formatting placeholders)
    en_placeholders = {
        key: set(re.findall(r"\{([a-zA-Z0-9_]+)\}", locales["en-IN"]["strings"][key]))
        for key in template_keys
    }

    for code in ALL_23_LOCALES:
        strings = locales[code]["strings"]
        for key in template_keys:
            tmpl = strings[key]
            assert tmpl.count("{") == tmpl.count("}"), f"Unbalanced braces in {code}.{key}: {tmpl!r}"
            # Verify str.format() works with dummy kwargs for any placeholders present
            found_ph = set(re.findall(r"\{([a-zA-Z0-9_]+)\}", tmpl))
            assert found_ph == en_placeholders[key], (
                f"Placeholder mismatch in {code}.{key}: expected {en_placeholders[key]}, got {found_ph}"
            )
            formatted = tmpl.format(**{ph: "TEST_VAL" for ph in found_ph})
            assert isinstance(formatted, str) and len(formatted) > 0
