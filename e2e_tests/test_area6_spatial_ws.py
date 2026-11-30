"""Area 6: Spatial Memory Persistence & Dual-Client WebSocket Protocol E2E Tests.

Covers ORIGINAL_REQUEST.md §R4 and PROJECT.md Features #9 & #11 (WS).
Tier 1 (5 tests) + Tier 2 (5 tests) = 10 tests.
"""

from __future__ import annotations

import json
import re
import time

import pytest

from conftest import (
    ALLOWED_FSM_STATES,
    DEFAULT_INSTALLED_APPS,
    connect_ws,
    drain_messages,
    drive_android_command,
    extract_fsm_states,
    home_screen_snapshot,
    launcher_drawer_snapshot,
    load_server_locales,
    read_spatial_memory_data,
    recv_until,
    register_android,
    register_console,
    send_json,
    settings_screen_snapshot,
    whatsapp_chat_gallery_snapshot,
    youtube_home_snapshot,
)


# ---------------------------------------------------------------------------
# Tier 1 — Happy-Path Feature Coverage (5 tests)
# ---------------------------------------------------------------------------


@pytest.mark.tier1
def test_dual_client_registration_android_and_console(server_factory) -> None:
    """T1-6.1: Android and Console register simultaneously on /ws/agent and update /health."""
    with server_factory(clean_spatial_memory=True) as srv:
        with connect_ws(srv.ws_url) as ws_android, connect_ws(srv.ws_url) as ws_console:
            init_a = register_android(ws_android, locale="en-IN", installed_apps=list(DEFAULT_INSTALLED_APPS))
            init_c = register_console(ws_console, locale="en-IN")

            assert all(
                f.get("type") == "state_update" and f.get("state") in ALLOWED_FSM_STATES
                for f in init_a + init_c
            ), f"Unexpected registration frames: android={init_a}, console={init_c}"
            assert any(f.get("type") == "state_update" for f in init_a + init_c), (
                f"Expected initial state_update on client registration, got android={init_a}, console={init_c}"
            )
            with srv.client() as client:
                health = client.get("/health").json()
            assert health["connected_android"] is True
            assert health["connected_consoles"] == 1


@pytest.mark.tier1
def test_console_receives_live_android_telemetry(server_factory) -> None:
    """T1-6.2: Console receives real-time state_update telemetry while Android executes a command."""
    with server_factory(clean_spatial_memory=True) as srv:
        with connect_ws(srv.ws_url) as ws_console, connect_ws(srv.ws_url) as ws_android:
            register_console(ws_console)
            register_android(ws_android)
            drain_messages(ws_console, quiet_window=0.2)

            drive_android_command(
                ws_android,
                voice_text="Turn off Wi-Fi",
                confidence=0.95,
                duration_ms=1100,
                initial_snapshot=settings_screen_snapshot(wifi_on=True),
                screen_provider=lambda _act, _idx: settings_screen_snapshot(wifi_on=False),
            )

            console_frames = drain_messages(ws_console, quiet_window=0.45)
            state_updates = [f for f in console_frames if f.get("type") == "state_update"]
            assert state_updates, f"Console received no state_update frames: {console_frames}"

            merged = {}
            for su in state_updates:
                for key, val in su.items():
                    if val is not None:
                        merged[key] = val

            assert merged.get("android_connected") is True
            assert "fsm_history" in merged and isinstance(merged["fsm_history"], list)
            assert "ui_snapshot" in merged and isinstance(merged["ui_snapshot"], dict)
            assert "planner_log" in merged and isinstance(merged["planner_log"], list)
            assert "spatial_memory" in merged and isinstance(merged["spatial_memory"], dict)


@pytest.mark.tier1
def test_spatial_memory_cache_miss_sends_home_and_persists(server_factory) -> None:
    """T1-6.3: Cache miss for YouTube sends 'home' before drawer search and writes spatial_memory.json."""
    with server_factory(clean_spatial_memory=True) as srv:
        assert read_spatial_memory_data() in (None, {"packages": {}, "drawer_routes": {}})

        with connect_ws(srv.ws_url) as ws:
            # Do not pre-seed spatial memory; provide HomeScreen -> AppDrawer -> YouTube
            register_android(ws, locale="en-IN", installed_apps=list(DEFAULT_INSTALLED_APPS))

            def _provider(act, idx):
                act_name = act.get("action") if act else None
                if act_name == "home":
                    return home_screen_snapshot()
                if act_name == "swipe_up":
                    return launcher_drawer_snapshot()
                if act_name == "tap" or act_name == "launch_package":
                    return youtube_home_snapshot()
                return launcher_drawer_snapshot() if idx >= 2 else home_screen_snapshot()

            frames = drive_android_command(
                ws,
                voice_text="Open YouTube",
                confidence=0.95,
                duration_ms=1100,
                initial_snapshot=settings_screen_snapshot(wifi_on=True),
                screen_provider=_provider,
            )

            actions = [f for f in frames if f.get("type") == "execute_action"]
            assert actions, f"Expected execute_action frames for Open YouTube: {frames}"
            assert actions[0].get("action") == "home" or any(
                a.get("action") == "home" for a in actions
            ), f"Cache miss should send 'home' before drawer search: {actions}"

            sm_data = read_spatial_memory_data()
            assert sm_data is not None, "spatial_memory.json was not written after cache-miss open"
            sm_str = json.dumps(sm_data).lower()
            assert "youtube" in sm_str, f"YouTube not persisted in spatial_memory.json: {sm_data}"


@pytest.mark.tier1
def test_spatial_memory_cache_hit_launches_directly(server_factory) -> None:
    """T1-6.4: Warm spatial_memory.json launches YouTube directly via launch_package with 0 swipes."""
    seed = {
        "packages": {"youtube": "com.google.android.youtube"},
        "drawer_routes": {"youtube": ["home", "swipe_up", "tap:YouTube"]},
    }
    with server_factory(clean_spatial_memory=True, seed_spatial_memory=seed) as srv:
        with connect_ws(srv.ws_url) as ws:
            register_android(ws, locale="en-IN", installed_apps=list(DEFAULT_INSTALLED_APPS))
            frames = drive_android_command(
                ws,
                voice_text="Open YouTube",
                confidence=0.95,
                duration_ms=1100,
                initial_snapshot=settings_screen_snapshot(wifi_on=True),
                screen_provider=lambda _act, _idx: youtube_home_snapshot(),
            )

            actions = [f for f in frames if f.get("type") == "execute_action"]
            assert any(
                a.get("action") == "launch_package" and a.get("package_name") == "com.google.android.youtube"
                for a in actions
            ), f"Cache hit must emit launch_package com.google.android.youtube: {actions}"
            assert not any(a.get("action") == "home" for a in actions), (
                f"Cache hit should NOT send 'home' for drawer search: {actions}"
            )
            assert not any(str(a.get("action", "")).startswith("swipe_") for a in actions), (
                f"Cache hit should emit 0 drawer swipes: {actions}"
            )


@pytest.mark.tier1
def test_spatial_memory_never_stores_raw_pixels(server_factory) -> None:
    """T1-6.5: spatial_memory.json stores only packages & drawer_routes, never raw pixel coordinates."""
    with server_factory(clean_spatial_memory=True) as srv:
        with connect_ws(srv.ws_url) as ws:
            register_android(ws, locale="en-IN", installed_apps=list(DEFAULT_INSTALLED_APPS))
            drive_android_command(
                ws,
                voice_text="Open YouTube",
                confidence=0.95,
                duration_ms=1100,
                initial_snapshot=home_screen_snapshot(),
                screen_provider=lambda act, _idx: (
                    launcher_drawer_snapshot()
                    if act and act.get("action") in ("home", "swipe_up")
                    else youtube_home_snapshot()
                ),
            )
            drive_android_command(
                ws,
                voice_text="Open Settings",
                confidence=0.95,
                duration_ms=1100,
                initial_snapshot=home_screen_snapshot(),
                screen_provider=lambda _act, _idx: settings_screen_snapshot(wifi_on=True),
            )

        sm_data = read_spatial_memory_data()
        assert sm_data is not None
        assert set(sm_data.keys()).issubset({"packages", "drawer_routes"})
        raw_text = json.dumps(sm_data)
        for forbidden in ('"cx"', '"cy"', '"x"', '"y"', '"bounds"', '"pixels"'):
            assert forbidden not in raw_text.lower(), (
                f"Raw coordinate field {forbidden} leaked into spatial_memory.json: {raw_text}"
            )
        assert re.search(r"\[\s*\d+\s*,\s*\d+\s*\]", raw_text) is None, (
            f"Numeric coordinate tuple leaked into spatial_memory.json: {raw_text}"
        )


# ---------------------------------------------------------------------------
# Tier 2 — Boundary, Negative & Corner Cases (5 tests)
# ---------------------------------------------------------------------------


@pytest.mark.tier2
def test_cancel_mid_execution_aborts_within_cycle(server_factory) -> None:
    """T2-6.1: Sending cancel during EXECUTING stops loop, emits 'Stopped.', and resets to IDLE."""
    stopped_msg = load_server_locales()["locales"]["en-IN"]["strings"]["stopped"]
    with server_factory(clean_spatial_memory=True) as srv:
        with connect_ws(srv.ws_url) as ws_console, connect_ws(srv.ws_url) as ws_android:
            register_console(ws_console)
            register_android(ws_android)
            drain_messages(ws_console, quiet_window=0.2)

            send_json(ws_android, home_screen_snapshot())
            send_json(
                ws_android,
                {
                    "type": "voice_command",
                    "text": "Turn off Wi-Fi and open YouTube",
                    "confidence": 0.95,
                    "duration_ms": 1300,
                },
            )
            # Wait for first execute_action, then immediately cancel instead of completing
            _, pre_frames = recv_until(ws_android, lambda m: m.get("type") == "execute_action", timeout=5.0)
            assert pre_frames
            send_json(ws_android, {"type": "cancel"})

            post_frames = drain_messages(ws_android, quiet_window=0.5)
            post_text = "\n".join(
                str(f.get("message", "")) for f in post_frames
            )
            assert stopped_msg in post_text, f"Expected {stopped_msg!r} after cancel, got {post_frames}"
            states = extract_fsm_states(post_frames)
            assert states and states[-1] == "IDLE"

            console_frames = drain_messages(ws_console, quiet_window=0.4)
            assert any(f.get("type") == "state_update" for f in console_frames)


@pytest.mark.tier2
def test_cancel_mid_confirming_aborts_without_executing(server_factory) -> None:
    """T2-6.2: Sending cancel during CONFIRMING never emits high-stakes tap and resets to IDLE."""
    stopped_msg = load_server_locales()["locales"]["en-IN"]["strings"]["stopped"]
    with server_factory(clean_spatial_memory=True) as srv:
        with connect_ws(srv.ws_url) as ws:
            register_android(ws, locale="en-IN")
            send_json(ws, whatsapp_chat_gallery_snapshot(stage="send_preview"))
            send_json(
                ws,
                {"type": "voice_command", "text": "Send", "confidence": 0.95, "duration_ms": 1100},
            )
            recv_until(ws, lambda m: m.get("type") == "request_confirmation", timeout=5.0)

            send_json(ws, {"type": "cancel"})
            post_frames = drain_messages(ws, quiet_window=0.5)
            assert not any(
                f.get("type") == "execute_action" and f.get("action") == "tap" for f in post_frames
            ), f"Canceled CONFIRMING must never execute tap: {post_frames}"
            post_text = "\n".join(str(f.get("message", "")) for f in post_frames)
            assert stopped_msg in post_text
            states = extract_fsm_states(post_frames)
            assert states and states[-1] == "IDLE"


@pytest.mark.tier2
def test_malformed_ws_json_and_unknown_event_type(server_factory) -> None:
    """T2-6.3: Malformed JSON and unknown event types return structured error without crashing."""
    with server_factory(clean_spatial_memory=True) as srv:
        with connect_ws(srv.ws_url) as ws:
            register_android(ws, locale="en-IN")

            ws.send("not{valid_json")
            err1, _ = recv_until(ws, lambda m: m.get("type") == "error", timeout=4.0)
            assert err1["message"]

            send_json(ws, {"type": "bogus_event_xyz", "foo": 123})
            err2, _ = recv_until(ws, lambda m: m.get("type") == "error", timeout=4.0)
            assert err2["message"]

            # Subsequent valid command still succeeds on the server
            frames = drive_android_command(
                ws,
                voice_text="Turn off Wi-Fi",
                confidence=0.95,
                duration_ms=1100,
                initial_snapshot=settings_screen_snapshot(wifi_on=True),
                screen_provider=lambda _act, _idx: settings_screen_snapshot(wifi_on=False),
            )
            assert any(f.get("type") == "done" or f.get("state") == "DONE" for f in frames)


@pytest.mark.tier2
def test_android_disconnect_mid_command_clean_recovery(server_factory) -> None:
    """T2-6.4: Abrupt Android disconnect updates console & /health; new Android recovers cleanly."""
    with server_factory(clean_spatial_memory=True) as srv:
        with connect_ws(srv.ws_url) as ws_console:
            register_console(ws_console)

            with connect_ws(srv.ws_url) as ws_a1:
                register_android(ws_a1)
                send_json(ws_a1, whatsapp_chat_gallery_snapshot(stage="send_preview"))
                send_json(
                    ws_a1,
                    {"type": "voice_command", "text": "Send", "confidence": 0.95, "duration_ms": 1000},
                )
                recv_until(ws_a1, lambda m: m.get("type") == "request_confirmation", timeout=5.0)
            # ws_a1 closed abruptly mid-CONFIRMING

            with srv.client() as client:
                deadline = time.monotonic() + 3.0
                h = client.get("/health").json()
                while h["connected_android"] and time.monotonic() < deadline:
                    time.sleep(0.1)
                    h = client.get("/health").json()
                assert h["connected_android"] is False

            console_msgs = drain_messages(ws_console, quiet_window=0.35)
            assert any(
                f.get("type") == "state_update" and f.get("android_connected") is False
                for f in console_msgs
            ), f"Console not notified of Android disconnect: {console_msgs}"

            # New Android client connects and completes command cleanly
            with connect_ws(srv.ws_url) as ws_a2:
                register_android(ws_a2)
                frames = drive_android_command(
                    ws_a2,
                    voice_text="Turn off Wi-Fi",
                    confidence=0.95,
                    duration_ms=1100,
                    initial_snapshot=settings_screen_snapshot(wifi_on=True),
                    screen_provider=lambda _act, _idx: settings_screen_snapshot(wifi_on=False),
                )
                assert any(f.get("type") == "done" or f.get("state") == "DONE" for f in frames)


@pytest.mark.tier2
def test_spurious_confirm_response_while_idle_safe(server_factory) -> None:
    """T2-6.5: Spurious confirm_response while IDLE executes zero actions and keeps FSM IDLE."""
    with server_factory(clean_spatial_memory=True) as srv:
        with connect_ws(srv.ws_url) as ws:
            register_android(ws, locale="en-IN")
            send_json(ws, {"type": "confirm_response", "approved": True})
            frames = drain_messages(ws, quiet_window=0.4)
            assert not any(f.get("type") == "execute_action" for f in frames), (
                f"Spurious confirm_response triggered action: {frames}"
            )
            states = extract_fsm_states(frames)
            if states:
                assert states[-1] == "IDLE"
