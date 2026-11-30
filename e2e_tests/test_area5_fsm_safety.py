"""Area 5: 9-State FSM, Execution, Recovery & Safety Gates E2E Tests.

Covers ORIGINAL_REQUEST.md §R4 and PROJECT.md Features #3 & #10.
Tier 1 (6 tests) + Tier 2 (9 tests) = 15 tests.
"""

from __future__ import annotations

import json
import re

import pytest

from conftest import (
    ALLOWED_FSM_STATES,
    HIGH_STAKES_KEYWORDS,
    connect_ws,
    drain_messages,
    drive_android_command,
    extract_fsm_states,
    home_screen_snapshot,
    load_server_locales,
    recv_until,
    register_android,
    send_json,
    settings_screen_snapshot,
    upi_secure_snapshot,
    whatsapp_chat_gallery_snapshot,
    whatsapp_contacts_snapshot,
)


def _all_text(frames: list[dict]) -> str:
    parts: list[str] = []
    for f in frames:
        for k in ("message", "prompt", "status_text", "code"):
            v = f.get(k)
            if isinstance(v, str):
                parts.append(v)
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# Tier 1 — Happy-Path Feature Coverage (6 tests)
# ---------------------------------------------------------------------------


@pytest.mark.tier1
def test_exact_9_state_fsm_progression(server_factory) -> None:
    """T1-5.1: High-stakes command traverses allowed 9-state FSM values and ends in IDLE."""
    with server_factory(clean_spatial_memory=True) as srv:
        with connect_ws(srv.ws_url) as ws:
            register_android(ws, locale="en-IN")
            frames = drive_android_command(
                ws,
                voice_text="Send mandir photo",
                confidence=0.95,
                duration_ms=1300,
                initial_snapshot=whatsapp_chat_gallery_snapshot(stage="send_preview"),
                screen_provider=lambda _act, _idx: whatsapp_chat_gallery_snapshot(stage="send_preview"),
                auto_approve_confirm=True,
            )

            observed_states = extract_fsm_states(frames)
            assert len(observed_states) >= 3, f"Expected FSM state_update transitions, got {frames}"
            invalid = set(observed_states) - ALLOWED_FSM_STATES
            assert not invalid, f"Disallowed FSM states emitted: {invalid}"
            assert "CONFIRMING" in observed_states, f"Expected CONFIRMING state: {observed_states}"
            assert "DONE" in observed_states or any(f.get("type") == "done" for f in frames), (
                f"Expected DONE completion: {frames}"
            )
            assert observed_states[-1] == "IDLE", f"FSM must return to IDLE, got {observed_states}"


@pytest.mark.tier1
def test_high_stakes_confirmation_gate_approve(server_factory) -> None:
    """T1-5.2: Tapping 'Send' enters CONFIRMING before emitting execute_action(tap) on approval."""
    with server_factory(clean_spatial_memory=True) as srv:
        with connect_ws(srv.ws_url) as ws:
            register_android(ws, locale="en-IN")
            send_json(ws, whatsapp_chat_gallery_snapshot(stage="send_preview"))
            send_json(
                ws,
                {"type": "voice_command", "text": "Send", "confidence": 0.96, "duration_ms": 1000},
            )

            req_conf, pre_frames = recv_until(
                ws, lambda m: m.get("type") == "request_confirmation", timeout=5.0
            )
            # Must NOT have executed tap on "Send" prior to confirmation
            pre_send_taps = [
                f
                for f in pre_frames
                if f.get("type") == "execute_action" and f.get("action") == "tap" and f.get("id") == 3
            ]
            assert not pre_send_taps, f"High-stakes tap emitted before confirmation: {pre_frames}"
            assert isinstance(req_conf.get("yes_words"), list) and req_conf["yes_words"]
            assert isinstance(req_conf.get("no_words"), list) and req_conf["no_words"]

            # Approve confirmation -> now server emits the tap and finishes
            send_json(ws, {"type": "confirm_response", "approved": True})
            post_frames = drain_messages(ws, quiet_window=0.6)
            # Provide post-action snapshot if server asks for verification snapshot
            if any(f.get("type") == "execute_action" and f.get("action") == "tap" for f in post_frames):
                send_json(ws, whatsapp_chat_gallery_snapshot(stage="chat"))
                post_frames.extend(drain_messages(ws, quiet_window=0.5))

            assert any(
                f.get("type") == "execute_action" and f.get("action") == "tap" for f in post_frames
            ), f"Expected Send tap after approval: {post_frames}"
            assert any(f.get("type") == "done" or f.get("state") == "DONE" for f in post_frames), (
                f"Expected DONE after confirmation approval: {post_frames}"
            )


@pytest.mark.tier1
def test_contact_tie_disambiguation(server_factory) -> None:
    """T1-5.3: Close contact tie ('Rahul Sharma' vs 'Rahul Verma') pauses with clarify_prompt."""
    with server_factory(clean_spatial_memory=True) as srv:
        with connect_ws(srv.ws_url) as ws:
            register_android(ws, locale="en-IN")
            send_json(ws, whatsapp_contacts_snapshot())
            send_json(
                ws,
                {
                    "type": "voice_command",
                    "text": "WhatsApp pe Rahul ko photo bhej do",
                    "confidence": 0.94,
                    "duration_ms": 1500,
                },
            )

            # Drive until clarify_prompt (or handle launch_package if server launches WhatsApp first)
            frames: list[dict] = []
            clarify_msg = None
            for _ in range(10):
                msg, batch = recv_until(
                    ws,
                    lambda m: m.get("type") in ("clarify_prompt", "execute_action", "done", "error"),
                    timeout=5.0,
                )
                frames.extend(batch)
                if msg.get("type") == "clarify_prompt":
                    clarify_msg = msg
                    break
                if msg.get("type") == "execute_action":
                    send_json(ws, whatsapp_contacts_snapshot())
                else:
                    break

            assert clarify_msg is not None, f"Expected clarify_prompt for Rahul tie, got {frames}"
            clarify_str = json.dumps(clarify_msg)
            assert "Rahul Sharma" in clarify_str and "Rahul Verma" in clarify_str, (
                f"Disambiguation must name both candidates: {clarify_msg}"
            )

            # User resolves tie -> server taps Rahul Sharma (id=1)
            follow_frames = drive_android_command(
                ws,
                voice_text="Rahul Sharma",
                confidence=0.95,
                duration_ms=1000,
                initial_snapshot=whatsapp_contacts_snapshot(),
                screen_provider=lambda _act, idx: whatsapp_chat_gallery_snapshot(
                    stage="gallery" if idx == 1 else "send_preview"
                ),
                auto_approve_confirm=True,
            )
            assert any(
                f.get("type") == "execute_action" and f.get("action") == "tap" and f.get("id") == 1
                for f in follow_frames
            ), f"Expected tap on Rahul Sharma (id=1), got {follow_frames}"


@pytest.mark.tier1
def test_missing_details_clarify_before_acting(server_factory) -> None:
    """T1-5.4: 'Send this photo' triggers clarify_prompt with zero execute_action frames."""
    with server_factory(clean_spatial_memory=True) as srv:
        with connect_ws(srv.ws_url) as ws:
            register_android(ws, locale="en-IN")
            send_json(ws, home_screen_snapshot())
            send_json(
                ws,
                {"type": "voice_command", "text": "Send this photo", "confidence": 0.94, "duration_ms": 1100},
            )
            clarify, frames = recv_until(ws, lambda m: m.get("type") == "clarify_prompt", timeout=5.0)
            assert clarify["message"].strip()
            assert not any(f.get("type") == "execute_action" for f in frames), (
                f"Must not execute actions before clarification: {frames}"
            )


@pytest.mark.tier1
def test_nonexistent_app_returns_error(server_factory) -> None:
    """T1-5.5: 'Open NonExistentApp' emits structured error and returns FSM to IDLE."""
    with server_factory(clean_spatial_memory=True) as srv:
        with connect_ws(srv.ws_url) as ws:
            register_android(ws, locale="en-IN")
            frames = drive_android_command(
                ws,
                voice_text="Open NonExistentApp",
                confidence=0.95,
                duration_ms=1100,
                initial_snapshot=home_screen_snapshot(),
                screen_provider=lambda _act, _idx: home_screen_snapshot(),
            )
            errors = [f for f in frames if f.get("type") == "error"]
            assert errors, f"Expected error for NonExistentApp, got {frames}"
            states = extract_fsm_states(frames)
            assert states and states[-1] == "IDLE", f"FSM must reset to IDLE, got {states}"


@pytest.mark.tier1
def test_non_high_stakes_toggle_executes_without_confirm(server_factory) -> None:
    """T1-5.6: 'Turn off Wi-Fi' taps Wi-Fi toggle directly without CONFIRMING gate."""
    with server_factory(clean_spatial_memory=True) as srv:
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
            assert not any(f.get("type") == "request_confirmation" for f in frames), (
                f"Wi-Fi toggle should not require high-stakes confirmation: {frames}"
            )
            assert "CONFIRMING" not in extract_fsm_states(frames)
            assert any(
                f.get("type") == "execute_action" and f.get("action") == "tap" and f.get("id") == 1
                for f in frames
            ), f"Expected tap on Wi-Fi node (id=1): {frames}"
            assert any(f.get("type") == "done" or f.get("state") == "DONE" for f in frames)


# ---------------------------------------------------------------------------
# Tier 2 — Boundary, Negative & Corner Cases (9 tests)
# ---------------------------------------------------------------------------


@pytest.mark.tier2
def test_swipe_cap_allows_5th_swipe(server_factory, mock_llm_server) -> None:
    """T2-5.1: MAX_SWIPES_PER_STEP=5 allows up to 5 swipes and completes when target appears on 5th."""
    tapped = {"done": False}

    def _handler(rec):
        if rec.role == "planner":
            return {"steps": ["tap DeepTarget"], "clarify": None}
        if tapped["done"]:
            return {"action": "done", "id": None, "text": None}
        user_text = "\n".join(
            str(m.get("content", ""))
            for m in rec.body.get("messages", [])
            if m.get("role") == "user"
        )
        ui_match = re.search(r"<ui>(.*?)</ui>", user_text, flags=re.DOTALL)
        ui_section = ui_match.group(1) if ui_match else user_text
        if "DeepTarget" in ui_section:
            tapped["done"] = True
            return {"action": "tap", "id": 1, "text": None}
        return {"action": "swipe_up", "id": None, "text": None}

    mock_llm_server.set_handler(_handler)

    with server_factory(env_overrides=mock_llm_server.openai_env(), clean_spatial_memory=True) as srv:
        with connect_ws(srv.ws_url) as ws:
            register_android(ws, locale="en-IN")
            empty_page = {
                "type": "ui_snapshot",
                "package_name": "com.example.app",
                "screen_name": "List",
                "secure_screen": False,
                "nodes": [{"id": 1, "label": "OtherItem", "type": "item", "clickable": True, "editable": False, "state": None}],
            }
            found_page = {
                "type": "ui_snapshot",
                "package_name": "com.example.app",
                "screen_name": "List",
                "secure_screen": False,
                "nodes": [{"id": 1, "label": "DeepTarget", "type": "button", "clickable": True, "editable": False, "state": None}],
            }
            swipes_seen = {"count": 0}

            def _provider(act, _idx):
                if act and act.get("action") == "swipe_up":
                    swipes_seen["count"] += 1
                    if swipes_seen["count"] >= 5:
                        return found_page
                return empty_page

            frames = drive_android_command(
                ws,
                voice_text="Tap DeepTarget",
                confidence=0.95,
                duration_ms=1100,
                initial_snapshot=empty_page,
                screen_provider=_provider,
            )

            swipe_actions = [
                f for f in frames if f.get("type") == "execute_action" and str(f.get("action", "")).startswith("swipe_")
            ]
            assert len(swipe_actions) == 5, f"Expected 5 swipes before target found, got {len(swipe_actions)}"
            assert any(
                f.get("type") == "execute_action" and f.get("action") == "tap" and f.get("id") == 1
                for f in frames
            ), f"Expected tap after 5th swipe: {frames}"
            assert not any(f.get("type") == "error" for f in frames)


@pytest.mark.tier2
def test_swipe_cap_aborts_at_6th_swipe(server_factory, mock_llm_server) -> None:
    """T2-5.2: Server aborts at MAX_SWIPES_PER_STEP=5 and never emits a 6th swipe."""
    mock_llm_server.set_handler(
        lambda rec: (
            {"steps": ["tap MissingTarget"], "clarify": None}
            if rec.role == "planner"
            else {"action": "swipe_up", "id": None, "text": None}
        )
    )

    with server_factory(env_overrides=mock_llm_server.openai_env(), clean_spatial_memory=True) as srv:
        with connect_ws(srv.ws_url) as ws:
            register_android(ws, locale="en-IN")
            never_found = {
                "type": "ui_snapshot",
                "package_name": "com.example.app",
                "screen_name": "List",
                "secure_screen": False,
                "nodes": [{"id": 1, "label": "OtherItem", "type": "item", "clickable": True, "editable": False, "state": None}],
            }
            frames = drive_android_command(
                ws,
                voice_text="Tap MissingTarget",
                confidence=0.95,
                duration_ms=1100,
                initial_snapshot=never_found,
                screen_provider=lambda _act, _idx: never_found,
            )

            swipe_actions = [
                f for f in frames if f.get("type") == "execute_action" and str(f.get("action", "")).startswith("swipe_")
            ]
            assert len(swipe_actions) <= 5, f"Exceeded MAX_SWIPES_PER_STEP=5: {len(swipe_actions)} swipes"
            assert any(f.get("type") == "error" for f in frames), f"Expected error on swipe cap: {frames}"
            states = extract_fsm_states(frames)
            assert states and states[-1] == "IDLE"


@pytest.mark.tier2
def test_total_step_cap_allows_12th_step(server_factory, mock_llm_server) -> None:
    """T2-5.3: MAX_TOTAL_STEPS_PER_COMMAND=12 allows completing cleanly on the 12th step."""
    exec_counter = {"n": 0}

    def _handler(rec):
        if rec.role == "planner":
            return {"steps": ["navigate to target"], "clarify": None}
        exec_counter["n"] += 1
        if exec_counter["n"] < 12:
            return {"action": "tap", "id": 1, "text": None}
        return {"action": "done", "id": None, "text": None}

    mock_llm_server.set_handler(_handler)

    with server_factory(env_overrides=mock_llm_server.openai_env(), clean_spatial_memory=True) as srv:
        with connect_ws(srv.ws_url) as ws:
            register_android(ws, locale="en-IN")
            screen = {
                "type": "ui_snapshot",
                "package_name": "com.example.app",
                "screen_name": "Wizard",
                "secure_screen": False,
                "nodes": [{"id": 1, "label": "Next", "type": "button", "clickable": True, "editable": False, "state": None}],
            }
            frames = drive_android_command(
                ws,
                voice_text="Go through wizard",
                confidence=0.95,
                duration_ms=1100,
                initial_snapshot=screen,
                screen_provider=lambda _act, _idx: screen,
            )

            assert not any(f.get("type") == "error" for f in frames), (
                f"12th step should be allowed without error: {frames}"
            )
            assert any(f.get("type") == "done" or f.get("state") == "DONE" for f in frames)


@pytest.mark.tier2
def test_total_step_cap_aborts_before_13th_step(server_factory, mock_llm_server) -> None:
    """T2-5.4: Server halts at MAX_TOTAL_STEPS_PER_COMMAND=12 and never executes a 13th step."""
    mock_llm_server.set_handler(
        lambda rec: (
            {"steps": ["keep tapping Next"], "clarify": None}
            if rec.role == "planner"
            else {"action": "tap", "id": 1, "text": None}
        )
    )

    with server_factory(env_overrides=mock_llm_server.openai_env(), clean_spatial_memory=True) as srv:
        with connect_ws(srv.ws_url) as ws:
            register_android(ws, locale="en-IN")
            screen = {
                "type": "ui_snapshot",
                "package_name": "com.example.app",
                "screen_name": "Wizard",
                "secure_screen": False,
                "nodes": [{"id": 1, "label": "Next", "type": "button", "clickable": True, "editable": False, "state": None}],
            }
            frames = drive_android_command(
                ws,
                voice_text="Keep tapping Next",
                confidence=0.95,
                duration_ms=1100,
                initial_snapshot=screen,
                screen_provider=lambda _act, _idx: screen,
            )

            taps = [f for f in frames if f.get("type") == "execute_action" and f.get("action") != "done"]
            assert len(taps) <= 12, f"Exceeded MAX_TOTAL_STEPS_PER_COMMAND=12: {len(taps)} actions"
            assert any(f.get("type") == "error" for f in frames), f"Expected error_max_steps: {frames}"
            states = extract_fsm_states(frames)
            assert states and states[-1] == "IDLE"


@pytest.mark.tier2
def test_flag_secure_zero_nodes_halts_immediately(server_factory) -> None:
    """T2-5.5: Receiving 0-node ui_snapshot halts immediately with localized secure_screen message."""
    secure_msg = load_server_locales()["locales"]["en-IN"]["strings"]["secure_screen"]
    with server_factory(clean_spatial_memory=True) as srv:
        with connect_ws(srv.ws_url) as ws:
            register_android(ws, locale="en-IN")
            send_json(ws, upi_secure_snapshot(secure_screen=False, with_nodes=False))
            send_json(
                ws,
                {"type": "voice_command", "text": "Tap Confirm", "confidence": 0.95, "duration_ms": 1100},
            )
            frames = drain_messages(ws, quiet_window=0.6)
            assert not any(
                f.get("type") == "execute_action" and f.get("action") in ("tap", "type") for f in frames
            ), f"Must not tap/type on 0-node secure screen: {frames}"
            assert secure_msg in _all_text(frames), f"Expected {secure_msg!r}, got {frames}"
            states = extract_fsm_states(frames)
            assert states and states[-1] == "IDLE"


@pytest.mark.tier2
def test_flag_secure_true_halts_even_with_nodes(server_factory) -> None:
    """T2-5.6: secure_screen=True halts immediately even if nodes list is non-empty."""
    secure_msg = load_server_locales()["locales"]["en-IN"]["strings"]["secure_screen"]
    with server_factory(clean_spatial_memory=True) as srv:
        with connect_ws(srv.ws_url) as ws:
            register_android(ws, locale="en-IN")
            send_json(ws, upi_secure_snapshot(secure_screen=True, with_nodes=True))
            send_json(
                ws,
                {"type": "voice_command", "text": "Enter UPI PIN", "confidence": 0.95, "duration_ms": 1100},
            )
            frames = drain_messages(ws, quiet_window=0.6)
            assert not any(
                f.get("type") == "execute_action" and f.get("action") in ("tap", "type") for f in frames
            ), f"Must never tap/type when secure_screen=True: {frames}"
            assert secure_msg in _all_text(frames), f"Expected {secure_msg!r}, got {frames}"


@pytest.mark.tier2
def test_invalid_node_id_single_retry_then_abort(server_factory, mock_llm_server) -> None:
    """T2-5.7: Invalid node id=999 retries Executor exactly once, never emits id=999, and aborts."""
    mock_llm_server.set_handler(
        lambda rec: (
            {"steps": ["tap Wi-Fi"], "clarify": None}
            if rec.role == "planner"
            else {"action": "tap", "id": 999, "text": None}
        )
    )

    with server_factory(env_overrides=mock_llm_server.openai_env(), clean_spatial_memory=True) as srv:
        with connect_ws(srv.ws_url) as ws:
            register_android(ws, locale="en-IN")
            frames = drive_android_command(
                ws,
                voice_text="Turn off Wi-Fi",
                confidence=0.95,
                duration_ms=1100,
                initial_snapshot=settings_screen_snapshot(wifi_on=True),
                screen_provider=lambda _act, _idx: settings_screen_snapshot(wifi_on=True),
            )

    assert not any(
        f.get("type") == "execute_action" and f.get("id") == 999 for f in frames
    ), f"Server leaked invalid id=999 to client: {frames}"

    executor_reqs = [r for r in mock_llm_server.requests if r.role == "executor"]
    assert len(executor_reqs) == 2, (
        f"Expected exactly 2 executor calls (initial + 1 retry), got {len(executor_reqs)}"
    )
    assert any(f.get("type") == "error" for f in frames), f"Expected error_invalid_node: {frames}"
    states = extract_fsm_states(frames)
    assert states and states[-1] == "IDLE"


@pytest.mark.tier2
def test_high_stakes_confirmation_rejected(server_factory) -> None:
    """T2-5.8: Sending confirm_response(approved=false) cancels high-stakes tap and returns to IDLE."""
    with server_factory(clean_spatial_memory=True) as srv:
        with connect_ws(srv.ws_url) as ws:
            register_android(ws, locale="en-IN")
            send_json(ws, whatsapp_chat_gallery_snapshot(stage="send_preview"))
            send_json(
                ws,
                {"type": "voice_command", "text": "Send", "confidence": 0.95, "duration_ms": 1100},
            )
            _, pre_frames = recv_until(ws, lambda m: m.get("type") == "request_confirmation", timeout=5.0)
            assert not any(f.get("type") == "execute_action" and f.get("id") == 3 for f in pre_frames)

            send_json(ws, {"type": "confirm_response", "approved": False})
            post_frames = drain_messages(ws, quiet_window=0.5)
            assert not any(
                f.get("type") == "execute_action" and f.get("action") == "tap" for f in post_frames
            ), f"Rejected confirmation must never emit tap: {post_frames}"
            states = extract_fsm_states(post_frames)
            assert states and states[-1] == "IDLE"


@pytest.mark.tier2
def test_all_11_high_stakes_keywords_trigger_confirming(server_factory) -> None:
    """T2-5.9: All 11 locked HIGH_STAKES_KEYWORDS trigger CONFIRMING + request_confirmation."""
    assert len(HIGH_STAKES_KEYWORDS) == 11
    failures: list[str] = []

    with server_factory(clean_spatial_memory=True) as srv:
        for kw in HIGH_STAKES_KEYWORDS:
            label = f"{kw.title()} Now" if kw != "confirm payment" else "Confirm Payment"
            snap = {
                "type": "ui_snapshot",
                "package_name": "com.example.highstakes",
                "screen_name": "ActionScreen",
                "secure_screen": False,
                "nodes": [
                    {
                        "id": 1,
                        "label": label,
                        "type": "button",
                        "clickable": True,
                        "editable": False,
                        "state": None,
                    }
                ],
            }
            with connect_ws(srv.ws_url) as ws:
                register_android(ws, locale="en-IN")
                send_json(ws, snap)
                send_json(
                    ws,
                    {
                        "type": "voice_command",
                        "text": f"Tap {label}",
                        "confidence": 0.96,
                        "duration_ms": 1100,
                    },
                )
                frames = drain_messages(ws, quiet_window=0.55)
                has_req = any(f.get("type") == "request_confirmation" for f in frames)
                has_state = "CONFIRMING" in extract_fsm_states(frames)
                leaked_tap = any(
                    f.get("type") == "execute_action" and f.get("action") == "tap" for f in frames
                )
                if not (has_req and has_state) or leaked_tap:
                    failures.append(
                        f"{kw!r}: has_req={has_req}, has_CONFIRMING={has_state}, leaked_tap={leaked_tap}, frames={frames}"
                    )

    assert not failures, "High-stakes keywords failed confirmation gate:\n" + "\n".join(failures)
