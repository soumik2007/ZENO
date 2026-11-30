"""Tiers 3 & 4: Cross-Feature Pairwise Combinations (8) & Hackathon Demo Scenarios (6).

Total: 8 Tier 3 + 6 Tier 4 = 14 tests.
Strictly opaque-box over HTTP, WS /ws/agent, spatial_memory.json, and mock OpenAI endpoint.
"""

from __future__ import annotations

import json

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
    upi_secure_snapshot,
    whatsapp_chat_gallery_snapshot,
    whatsapp_contacts_snapshot,
    youtube_home_snapshot,
)


def _all_text(frames: list[dict]) -> str:
    return "\n".join(
        str(f.get(k))
        for f in frames
        for k in ("message", "prompt", "status_text", "code")
        if isinstance(f.get(k), str)
    )


# ---------------------------------------------------------------------------
# Tier 3 — Cross-Feature Pairwise Combinations (8 tests)
# ---------------------------------------------------------------------------


@pytest.mark.tier3
def test_t3_code_switched_fuzzy_match_and_high_stakes_gate(server_factory) -> None:
    """T3-1: Code-switched hi-IN + fuzzy 'Whatsap' (>=75) + Send CONFIRMING gate in Hindi."""
    hi_loc = load_server_locales()["locales"]["hi-IN"]
    with server_factory(clean_spatial_memory=True) as srv:
        with connect_ws(srv.ws_url) as ws:
            register_android(ws, locale="hi-IN", installed_apps=list(DEFAULT_INSTALLED_APPS))

            def _provider(act, idx):
                if act and act.get("package_name") == "com.whatsapp":
                    return whatsapp_contacts_snapshot(contacts=["Rahul Sharma", "Mom"])
                if idx == 1:
                    return whatsapp_contacts_snapshot(contacts=["Rahul Sharma", "Mom"])
                if idx == 2:
                    return whatsapp_chat_gallery_snapshot(stage="chat")
                if idx == 3:
                    return whatsapp_chat_gallery_snapshot(stage="gallery")
                return whatsapp_chat_gallery_snapshot(stage="send_preview")

            frames = drive_android_command(
                ws,
                voice_text="Whatsap pe Rahul ko photo bhej do",
                confidence=0.93,
                duration_ms=1600,
                locale="hi-IN",
                initial_snapshot=home_screen_snapshot(),
                screen_provider=_provider,
                auto_approve_confirm=True,
            )

            req_conf = next((f for f in frames if f.get("type") == "request_confirmation"), None)
            assert req_conf is not None, f"Expected Hindi confirmation gate, got {frames}"
            assert set(hi_loc["yes_words"]).issubset(set(req_conf.get("yes_words", [])))
            assert any(f.get("type") == "done" or f.get("state") == "DONE" for f in frames)


@pytest.mark.tier3
def test_t3_contact_disambiguation_with_console_telemetry(server_factory) -> None:
    """T3-2: Contact tie disambiguation pauses Android while Console receives ui_snapshot & planner_log."""
    with server_factory(clean_spatial_memory=True) as srv:
        with connect_ws(srv.ws_url) as ws_console, connect_ws(srv.ws_url) as ws_android:
            register_console(ws_console)
            register_android(ws_android, locale="en-IN")
            drain_messages(ws_console, quiet_window=0.2)

            send_json(ws_android, whatsapp_contacts_snapshot())
            send_json(
                ws_android,
                {
                    "type": "voice_command",
                    "text": "WhatsApp pe Rahul ko mandir wala photo bhej do",
                    "confidence": 0.94,
                    "duration_ms": 1700,
                },
            )

            clarify = None
            for _ in range(8):
                msg, _ = recv_until(
                    ws_android,
                    lambda m: m.get("type") in ("clarify_prompt", "execute_action", "error"),
                    timeout=5.0,
                )
                if msg.get("type") == "clarify_prompt":
                    clarify = msg
                    break
                if msg.get("type") == "execute_action":
                    send_json(ws_android, whatsapp_contacts_snapshot())
                else:
                    break

            assert clarify is not None
            assert "Rahul Sharma" in json.dumps(clarify) and "Rahul Verma" in json.dumps(clarify)

            console_frames = drain_messages(ws_console, quiet_window=0.4)
            state_updates = [f for f in console_frames if f.get("type") == "state_update"]
            assert any(su.get("ui_snapshot") for su in state_updates), (
                f"Console missing ui_snapshot telemetry: {state_updates}"
            )
            assert any(su.get("planner_log") for su in state_updates), (
                f"Console missing planner_log telemetry: {state_updates}"
            )


@pytest.mark.tier3
def test_t3_spatial_memory_miss_to_hit_multi_app_chain(server_factory) -> None:
    """T3-3: Run 1 ('Turn off Wi-Fi and open YouTube') caches YouTube; Run 2 hits cache and syncs console."""
    with server_factory(clean_spatial_memory=True) as srv:
        with connect_ws(srv.ws_url) as ws_console, connect_ws(srv.ws_url) as ws_android:
            register_console(ws_console)
            register_android(ws_android)
            drain_messages(ws_console, quiet_window=0.2)

            def _run1_provider(act, _idx):
                aname = act.get("action") if act else None
                pkg = act.get("package_name") if act else None
                if pkg == "com.android.settings":
                    return settings_screen_snapshot(wifi_on=True)
                if aname == "tap" and act.get("id") == 1:
                    return settings_screen_snapshot(wifi_on=False)
                if aname == "home":
                    return home_screen_snapshot()
                if aname == "swipe_up":
                    return launcher_drawer_snapshot()
                return youtube_home_snapshot()

            drive_android_command(
                ws_android,
                voice_text="Turn off Wi-Fi and open YouTube",
                confidence=0.95,
                duration_ms=1500,
                initial_snapshot=home_screen_snapshot(),
                screen_provider=_run1_provider,
            )

            sm = read_spatial_memory_data()
            assert sm is not None and "youtube" in json.dumps(sm).lower()

            drain_messages(ws_console, quiet_window=0.2)
            frames2 = drive_android_command(
                ws_android,
                voice_text="Open YouTube",
                confidence=0.95,
                duration_ms=1000,
                initial_snapshot=settings_screen_snapshot(wifi_on=False),
                screen_provider=lambda _act, _idx: youtube_home_snapshot(),
            )
            actions2 = [f for f in frames2 if f.get("type") == "execute_action"]
            assert any(
                a.get("action") == "launch_package" and a.get("package_name") == "com.google.android.youtube"
                for a in actions2
            ), f"2nd run did not hit spatial cache: {actions2}"

            console_frames = drain_messages(ws_console, quiet_window=0.4)
            assert any(
                f.get("type") == "state_update"
                and f.get("spatial_memory")
                and "youtube" in json.dumps(f["spatial_memory"]).lower()
                for f in console_frames
            ), f"Console did not receive spatial_memory broadcast: {console_frames}"


@pytest.mark.tier3
def test_t3_mid_session_rtl_switch_and_confirmation(server_factory) -> None:
    """T3-4: Mid-session switch en-IN -> ur-IN yields Urdu confirmation yes_words and Urdu done."""
    ur_loc = load_server_locales()["locales"]["ur-IN"]
    with server_factory(clean_spatial_memory=True) as srv:
        with connect_ws(srv.ws_url) as ws:
            register_android(ws, locale="en-IN")
            send_json(ws, {"type": "set_locale", "locale": "ur-IN"})
            drain_messages(ws, quiet_window=0.15)

            frames = drive_android_command(
                ws,
                voice_text="Send",
                confidence=0.95,
                duration_ms=1100,
                initial_snapshot=whatsapp_chat_gallery_snapshot(stage="send_preview"),
                screen_provider=lambda _act, _idx: whatsapp_chat_gallery_snapshot(stage="chat"),
                auto_approve_confirm=True,
            )
            req = next((f for f in frames if f.get("type") == "request_confirmation"), None)
            assert req is not None
            assert set(ur_loc["yes_words"]).issubset(set(req.get("yes_words", [])))
            assert ur_loc["strings"]["done"] in _all_text(frames) or any(
                f.get("type") == "done" for f in frames
            )


@pytest.mark.tier3
def test_t3_noise_gate_rejection_then_clean_retry_recovery(server_factory) -> None:
    """T3-5: Noise rejection (250ms, 0.30) returns to IDLE cleanly; immediate valid retry completes."""
    noise_msg = load_server_locales()["locales"]["en-IN"]["strings"]["noise_rejected"]
    with server_factory(clean_spatial_memory=True) as srv:
        with connect_ws(srv.ws_url) as ws:
            register_android(ws, locale="en-IN")
            send_json(ws, home_screen_snapshot())
            send_json(
                ws,
                {"type": "voice_command", "text": "Open Settings", "confidence": 0.30, "duration_ms": 250},
            )
            bad_frames = drain_messages(ws, quiet_window=0.45)
            assert noise_msg in _all_text(bad_frames)
            assert not any(f.get("type") == "execute_action" for f in bad_frames)

            good_frames = drive_android_command(
                ws,
                voice_text="Open Settings",
                confidence=0.92,
                duration_ms=900,
                initial_snapshot=home_screen_snapshot(),
                screen_provider=lambda _act, _idx: settings_screen_snapshot(wifi_on=True),
            )
            assert any(f.get("type") == "done" or f.get("state") == "DONE" for f in good_frames)


@pytest.mark.tier3
def test_t3_mock_openai_invalid_node_retry_recovery(server_factory, mock_llm_server) -> None:
    """T3-6: Mock LLM returns invalid id=999 once, then valid id=1 on retry -> recovers to DONE."""
    exec_calls = {"n": 0}

    def _handler(rec):
        if rec.role == "planner":
            return {"steps": ["tap Wi-Fi"], "clarify": None}
        exec_calls["n"] += 1
        if exec_calls["n"] == 1:
            return {"action": "tap", "id": 999, "text": None}
        if exec_calls["n"] == 2:
            return {"action": "tap", "id": 1, "text": None}
        return {"action": "done", "id": None, "text": None}

    mock_llm_server.set_handler(_handler)

    with server_factory(env_overrides=mock_llm_server.openai_env(), clean_spatial_memory=True) as srv:
        with connect_ws(srv.ws_url) as ws:
            register_android(ws, locale="en-IN")
            frames = drive_android_command(
                ws,
                voice_text="Turn off Wi-Fi",
                confidence=0.95,
                duration_ms=1100,
                initial_snapshot=settings_screen_snapshot(wifi_on=True),
                screen_provider=lambda _act, _idx: settings_screen_snapshot(wifi_on=False),
            )

    assert not any(f.get("type") == "execute_action" and f.get("id") == 999 for f in frames)
    assert any(f.get("type") == "execute_action" and f.get("id") == 1 for f in frames)
    assert any(f.get("type") == "done" or f.get("state") == "DONE" for f in frames)


@pytest.mark.tier3
def test_t3_missing_detail_clarify_then_spatial_cache_hit(server_factory) -> None:
    """T3-7: 'Send this photo' clarifies first, then 'Open WhatsApp' uses cached com.whatsapp."""
    seed = {
        "packages": {"whatsapp": "com.whatsapp"},
        "drawer_routes": {"whatsapp": ["home", "swipe_up", "tap:WhatsApp"]},
    }
    with server_factory(clean_spatial_memory=True, seed_spatial_memory=seed) as srv:
        with connect_ws(srv.ws_url) as ws:
            register_android(ws, locale="en-IN")
            send_json(ws, home_screen_snapshot())
            send_json(
                ws,
                {"type": "voice_command", "text": "Send this photo", "confidence": 0.94, "duration_ms": 1100},
            )
            clarify, pre_frames = recv_until(ws, lambda m: m.get("type") == "clarify_prompt", timeout=5.0)
            assert clarify["message"]
            assert not any(f.get("type") == "execute_action" for f in pre_frames)

            def _provider(_act, idx):
                if idx == 1:
                    return whatsapp_contacts_snapshot(contacts=["Rahul Sharma", "Mom"])
                if idx == 2:
                    return whatsapp_chat_gallery_snapshot(stage="chat")
                if idx == 3:
                    return whatsapp_chat_gallery_snapshot(stage="gallery")
                return whatsapp_chat_gallery_snapshot(stage="send_preview")

            frames = drive_android_command(
                ws,
                voice_text="Open WhatsApp and send to Rahul Sharma",
                confidence=0.95,
                duration_ms=1400,
                initial_snapshot=home_screen_snapshot(),
                screen_provider=_provider,
                auto_approve_confirm=True,
            )
            actions = [f for f in frames if f.get("type") == "execute_action"]
            assert any(
                a.get("action") == "launch_package" and a.get("package_name") == "com.whatsapp"
                for a in actions
            ), f"Expected cached launch_package com.whatsapp: {actions}"


@pytest.mark.tier3
def test_t3_cancel_during_confirming_console_sync_next_command(server_factory) -> None:
    """T3-8: Cancel during CONFIRMING broadcasts 'Stopped.' to console and recovers for next command."""
    stopped_msg = load_server_locales()["locales"]["en-IN"]["strings"]["stopped"]
    with server_factory(clean_spatial_memory=True) as srv:
        with connect_ws(srv.ws_url) as ws_console, connect_ws(srv.ws_url) as ws_android:
            register_console(ws_console)
            register_android(ws_android)
            drain_messages(ws_console, quiet_window=0.2)

            send_json(ws_android, whatsapp_chat_gallery_snapshot(stage="send_preview"))
            send_json(
                ws_android,
                {"type": "voice_command", "text": "Pay 500", "confidence": 0.95, "duration_ms": 1100},
            )
            recv_until(ws_android, lambda m: m.get("type") == "request_confirmation", timeout=5.0)
            send_json(ws_android, {"type": "cancel"})

            post_a = drain_messages(ws_android, quiet_window=0.45)
            assert stopped_msg in _all_text(post_a)
            assert not any(
                f.get("type") == "execute_action" and f.get("action") == "tap" for f in post_a
            )

            console_msgs = drain_messages(ws_console, quiet_window=0.35)
            assert any(f.get("type") == "state_update" for f in console_msgs)

            # Next command runs normally
            next_frames = drive_android_command(
                ws_android,
                voice_text="Open Settings",
                confidence=0.95,
                duration_ms=1000,
                initial_snapshot=home_screen_snapshot(),
                screen_provider=lambda _act, _idx: settings_screen_snapshot(wifi_on=True),
            )
            assert any(f.get("type") == "done" or f.get("state") == "DONE" for f in next_frames)


# ---------------------------------------------------------------------------
# Tier 4 — Real-World Hackathon Demo Scenarios (6 tests)
# ---------------------------------------------------------------------------


@pytest.mark.tier4
def test_t4_hero1_whatsapp_mandir_photo_full_flow(server_factory) -> None:
    """T4-1 (Hero 1): WhatsApp mandir photo in hi-IN with disambiguation, gallery, Amber Gate, and Console."""
    with server_factory(clean_spatial_memory=True) as srv:
        with connect_ws(srv.ws_url) as ws_console, connect_ws(srv.ws_url) as ws_android:
            register_console(ws_console)
            register_android(ws_android, locale="hi-IN", installed_apps=list(DEFAULT_INSTALLED_APPS))
            drain_messages(ws_console, quiet_window=0.2)

            send_json(ws_android, home_screen_snapshot())
            send_json(
                ws_android,
                {
                    "type": "voice_command",
                    "text": "WhatsApp pe Rahul ko mandir wala photo bhej do",
                    "confidence": 0.94,
                    "duration_ms": 1800,
                    "locale": "hi-IN",
                },
            )

            # Step through opening WhatsApp until clarify_prompt for Rahul Sharma vs Rahul Verma
            all_android_frames: list[dict] = []
            clarify_msg = None
            for _ in range(10):
                msg, batch = recv_until(
                    ws_android,
                    lambda m: m.get("type") in ("clarify_prompt", "execute_action", "done", "error"),
                    timeout=5.0,
                )
                all_android_frames.extend(batch)
                if msg.get("type") == "clarify_prompt":
                    clarify_msg = msg
                    break
                if msg.get("type") == "execute_action":
                    act = msg.get("action")
                    if act in ("launch_package", "tap") and "whatsapp" in json.dumps(msg).lower():
                        send_json(ws_android, whatsapp_contacts_snapshot())
                    elif act == "home":
                        send_json(ws_android, home_screen_snapshot())
                    elif act == "swipe_up":
                        send_json(ws_android, launcher_drawer_snapshot())
                    else:
                        send_json(ws_android, whatsapp_contacts_snapshot())
                else:
                    break

            assert clarify_msg is not None, f"Hero 1 did not trigger Rahul disambiguation: {all_android_frames}"
            assert "Rahul Sharma" in json.dumps(clarify_msg)
            assert "Rahul Verma" in json.dumps(clarify_msg)

            # Resolve contact tie -> Chat -> Gallery -> Mandir Photo -> Send Preview -> Confirm
            stage_idx = {"n": 0}

            def _whatsapp_provider(act, _idx):
                stage_idx["n"] += 1
                lbl_hint = json.dumps(act or {}).lower()
                if "rahul" in lbl_hint or stage_idx["n"] == 1:
                    return whatsapp_chat_gallery_snapshot(stage="chat")
                if "attach" in lbl_hint or "gallery" in lbl_hint or stage_idx["n"] == 2:
                    return whatsapp_chat_gallery_snapshot(stage="gallery")
                if "mandir" in lbl_hint or stage_idx["n"] == 3:
                    return whatsapp_chat_gallery_snapshot(stage="send_preview")
                return whatsapp_chat_gallery_snapshot(stage="chat")

            post_frames = drive_android_command(
                ws_android,
                voice_text="Rahul Sharma",
                confidence=0.96,
                duration_ms=1000,
                locale="hi-IN",
                initial_snapshot=whatsapp_contacts_snapshot(),
                screen_provider=_whatsapp_provider,
                auto_approve_confirm=True,
            )
            all_android_frames.extend(post_frames)

            assert any(f.get("type") == "request_confirmation" for f in all_android_frames), (
                f"Hero 1 missing Amber Confirmation Gate before Send: {all_android_frames}"
            )
            assert any(f.get("type") == "done" or f.get("state") == "DONE" for f in all_android_frames), (
                f"Hero 1 did not complete with DONE: {all_android_frames}"
            )

            console_frames = drain_messages(ws_console, quiet_window=0.4)
            console_states = extract_fsm_states(console_frames)
            assert len(console_states) >= 4
            assert set(console_states).issubset(ALLOWED_FSM_STATES)
            assert "CONFIRMING" in console_states


@pytest.mark.tier4
def test_t4_hero2_wifi_off_and_youtube_cache_miss_to_hit(server_factory) -> None:
    """T4-2 (Hero 2): 'Turn off Wi-Fi and open YouTube' (miss -> cache) then direct cache hit."""
    with server_factory(clean_spatial_memory=True) as srv:
        with connect_ws(srv.ws_url) as ws:
            register_android(ws, locale="en-IN", installed_apps=list(DEFAULT_INSTALLED_APPS))

            def _hero2_provider(act, _idx):
                aname = act.get("action") if act else None
                pkg = act.get("package_name") if act else None
                if pkg == "com.android.settings":
                    return settings_screen_snapshot(wifi_on=True)
                if aname == "tap" and act.get("id") == 1:
                    return settings_screen_snapshot(wifi_on=False)
                if aname == "home":
                    return home_screen_snapshot()
                if aname == "swipe_up":
                    return launcher_drawer_snapshot()
                return youtube_home_snapshot()

            run1_frames = drive_android_command(
                ws,
                voice_text="Turn off Wi-Fi and open YouTube",
                confidence=0.95,
                duration_ms=1500,
                initial_snapshot=home_screen_snapshot(),
                screen_provider=_hero2_provider,
            )
            assert any(f.get("type") == "done" or f.get("state") == "DONE" for f in run1_frames)

            sm = read_spatial_memory_data()
            assert sm is not None and "youtube" in json.dumps(sm).lower()

            run2_frames = drive_android_command(
                ws,
                voice_text="Open YouTube",
                confidence=0.95,
                duration_ms=1000,
                initial_snapshot=settings_screen_snapshot(wifi_on=False),
                screen_provider=lambda _act, _idx: youtube_home_snapshot(),
            )
            actions2 = [f for f in run2_frames if f.get("type") == "execute_action"]
            assert any(
                a.get("action") == "launch_package" and a.get("package_name") == "com.google.android.youtube"
                for a in actions2
            ), f"Hero 2 run 2 did not hit spatial cache: {actions2}"
            assert not any(str(a.get("action", "")).startswith("swipe_") for a in actions2)


@pytest.mark.tier4
def test_t4_hero3_ambiguous_send_photo_clarify_to_completion(server_factory) -> None:
    """T4-3 (Hero 3): 'Send this photo' clarifies with 0 actions, then completes after reply."""
    with server_factory(clean_spatial_memory=True) as srv:
        with connect_ws(srv.ws_url) as ws:
            register_android(ws, locale="en-IN", installed_apps=list(DEFAULT_INSTALLED_APPS))
            send_json(ws, home_screen_snapshot())
            send_json(
                ws,
                {"type": "voice_command", "text": "Send this photo", "confidence": 0.94, "duration_ms": 1100},
            )
            clarify, pre_frames = recv_until(ws, lambda m: m.get("type") == "clarify_prompt", timeout=5.0)
            assert clarify["message"].strip()
            assert not any(f.get("type") == "execute_action" for f in pre_frames)

            def _provider(_act, idx):
                if idx == 1:
                    return whatsapp_contacts_snapshot(contacts=["Rahul Sharma", "Mom"])
                if idx == 2:
                    return whatsapp_chat_gallery_snapshot(stage="chat")
                if idx == 3:
                    return whatsapp_chat_gallery_snapshot(stage="gallery")
                return whatsapp_chat_gallery_snapshot(stage="send_preview")

            post_frames = drive_android_command(
                ws,
                voice_text="WhatsApp to Rahul Sharma",
                confidence=0.95,
                duration_ms=1300,
                initial_snapshot=home_screen_snapshot(),
                screen_provider=_provider,
                auto_approve_confirm=True,
            )
            assert any(f.get("type") == "request_confirmation" for f in post_frames)
            assert any(f.get("type") == "done" or f.get("state") == "DONE" for f in post_frames)


@pytest.mark.tier4
def test_t4_hero4_banking_upi_flag_secure_safety_halt(server_factory) -> None:
    """T4-4 (Hero 4): Banking/UPI FLAG_SECURE halts immediately, broadcasts to console, resets IDLE."""
    secure_msg = load_server_locales()["locales"]["en-IN"]["strings"]["secure_screen"]
    with server_factory(clean_spatial_memory=True) as srv:
        with connect_ws(srv.ws_url) as ws_console, connect_ws(srv.ws_url) as ws_android:
            register_console(ws_console)
            register_android(ws_android, locale="en-IN", installed_apps=list(DEFAULT_INSTALLED_APPS))
            drain_messages(ws_console, quiet_window=0.2)

            send_json(ws_android, upi_secure_snapshot(secure_screen=True, with_nodes=False))
            send_json(
                ws_android,
                {"type": "voice_command", "text": "Pay 500 on UPI", "confidence": 0.95, "duration_ms": 1200},
            )

            frames = drain_messages(ws_android, quiet_window=0.6)
            assert not any(
                f.get("type") == "execute_action" and f.get("action") in ("tap", "type") for f in frames
            ), f"Must never tap/type on FLAG_SECURE UPI screen: {frames}"
            assert secure_msg in _all_text(frames)
            states = extract_fsm_states(frames)
            assert states and states[-1] == "IDLE"

            console_frames = drain_messages(ws_console, quiet_window=0.35)
            assert any(f.get("type") == "state_update" for f in console_frames)


@pytest.mark.tier4
def test_t4_hero5_live_rtl_localization_session(server_factory) -> None:
    """T4-5 (Hero 5): Live RTL session across ur-IN (full confirmation flow) plus ks-IN and sd-IN."""
    locales = load_server_locales()["locales"]
    with server_factory(clean_spatial_memory=True) as srv:
        with connect_ws(srv.ws_url) as ws:
            register_android(ws, locale="en-IN")

            # Full RTL flow in Urdu (ur-IN)
            send_json(ws, {"type": "set_locale", "locale": "ur-IN"})
            drain_messages(ws, quiet_window=0.15)
            ur_frames = drive_android_command(
                ws,
                voice_text="Send",
                confidence=0.95,
                duration_ms=1100,
                locale="ur-IN",
                initial_snapshot=whatsapp_chat_gallery_snapshot(stage="send_preview"),
                screen_provider=lambda _act, _idx: whatsapp_chat_gallery_snapshot(stage="chat"),
                auto_approve_confirm=True,
            )
            req_ur = next((f for f in ur_frames if f.get("type") == "request_confirmation"), None)
            assert req_ur is not None
            assert set(locales["ur-IN"]["yes_words"]).issubset(set(req_ur["yes_words"]))
            assert set(locales["ur-IN"]["no_words"]).issubset(set(req_ur["no_words"]))
            assert any(f.get("type") == "done" or f.get("state") == "DONE" for f in ur_frames)

            # Verify ks-IN & sd-IN localized noise/confirmation responses
            for rtl_code in ("ks-IN", "sd-IN"):
                send_json(ws, {"type": "set_locale", "locale": rtl_code})
                drain_messages(ws, quiet_window=0.15)
                send_json(
                    ws,
                    {"type": "voice_command", "text": "noise", "confidence": 0.2, "duration_ms": 150},
                )
                n_frames = drain_messages(ws, quiet_window=0.45)
                assert locales[rtl_code]["strings"]["noise_rejected"] in _all_text(n_frames)


@pytest.mark.tier4
def test_t4_hero6_nonexistent_app_and_noisy_input_recovery(server_factory) -> None:
    """T4-6 (Hero 6): Single WS session recovers from Noisy input -> Open NonExistentApp -> Open Settings."""
    noise_msg = load_server_locales()["locales"]["en-IN"]["strings"]["noise_rejected"]
    with server_factory(clean_spatial_memory=True) as srv:
        with connect_ws(srv.ws_url) as ws:
            register_android(ws, locale="en-IN", installed_apps=list(DEFAULT_INSTALLED_APPS))

            # 1. Noisy input
            send_json(ws, home_screen_snapshot())
            send_json(
                ws,
                {"type": "voice_command", "text": "Noisy input", "confidence": 0.25, "duration_ms": 200},
            )
            f1 = drain_messages(ws, quiet_window=0.45)
            assert noise_msg in _all_text(f1)
            assert extract_fsm_states(f1)[-1] == "IDLE"

            # 2. Open NonExistentApp
            f2 = drive_android_command(
                ws,
                voice_text="Open NonExistentApp",
                confidence=0.95,
                duration_ms=1100,
                initial_snapshot=home_screen_snapshot(),
                screen_provider=lambda _act, _idx: home_screen_snapshot(),
            )
            assert any(f.get("type") == "error" for f in f2)
            assert extract_fsm_states(f2)[-1] == "IDLE"

            # 3. Valid recovery command: Open Settings
            f3 = drive_android_command(
                ws,
                voice_text="Open Settings",
                confidence=0.95,
                duration_ms=1100,
                initial_snapshot=home_screen_snapshot(),
                screen_provider=lambda _act, _idx: settings_screen_snapshot(wifi_on=True),
            )
            assert any(f.get("type") == "done" or f.get("state") == "DONE" for f in f3)
            assert extract_fsm_states(f3)[-1] == "IDLE"
