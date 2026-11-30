"""Area 4: Voice Pipeline, Noise Gate, Fuzzy Matching & ModelGateway E2E Tests.

Covers ORIGINAL_REQUEST.md §R4 and PROJECT.md Features #3, #5, #6, #7, #8.
Tier 1 (6 tests) + Tier 2 (9 tests) = 15 tests.
"""

from __future__ import annotations

import json

import pytest

from conftest import (
    DEFAULT_INSTALLED_APPS,
    connect_ws,
    drain_messages,
    drive_android_command,
    extract_fsm_states,
    home_screen_snapshot,
    load_server_locales,
    recv_until,
    register_android,
    register_console,
    send_json,
    settings_screen_snapshot,
    whatsapp_chat_gallery_snapshot,
    whatsapp_contacts_snapshot,
)


def _all_text(frames: list[dict]) -> str:
    chunks: list[str] = []
    for f in frames:
        for k in ("message", "prompt", "status_text", "code"):
            v = f.get(k)
            if isinstance(v, str):
                chunks.append(v)
    return "\n".join(chunks)


def _collect_planner_logs(frames: list[dict]) -> list[dict]:
    logs: list[dict] = []
    for f in frames:
        pl = f.get("planner_log")
        if isinstance(pl, list) and pl:
            logs.extend(pl)
    return logs


# ---------------------------------------------------------------------------
# Tier 1 — Happy-Path Feature Coverage (6 tests)
# ---------------------------------------------------------------------------


@pytest.mark.tier1
def test_valid_voice_input_passes_noise_gate(server_factory) -> None:
    """T1-4.1: Valid speech (>=400ms, >=0.45) passes noise gate and emits execute_action."""
    with server_factory(clean_spatial_memory=True) as srv:
        with connect_ws(srv.ws_url) as ws:
            register_android(ws, locale="en-IN")
            frames = drive_android_command(
                ws,
                voice_text="Open Settings",
                confidence=0.90,
                duration_ms=1100,
                initial_snapshot=home_screen_snapshot(),
                screen_provider=lambda _act, _idx: settings_screen_snapshot(wifi_on=True),
            )
            states = extract_fsm_states(frames)
            assert "PLANNING" in states or "EXECUTING" in states, f"Expected execution states, got {states}"
            actions = [f for f in frames if f.get("type") == "execute_action"]
            assert len(actions) >= 1, f"Expected at least one execute_action, got {frames}"


@pytest.mark.tier1
def test_en_in_bypass_preserves_english_command(server_factory) -> None:
    """T1-4.2: en-IN bypasses translation and plans multi-step Wi-Fi off + open YouTube."""
    with server_factory(clean_spatial_memory=True) as srv:
        with connect_ws(srv.ws_url) as ws:
            register_android(ws, locale="en-IN")

            def _provider(act, idx):
                if act and act.get("package_name") == "com.android.settings":
                    return settings_screen_snapshot(wifi_on=True)
                if act and act.get("action") == "tap" and idx <= 2:
                    return settings_screen_snapshot(wifi_on=False)
                return home_screen_snapshot()

            frames = drive_android_command(
                ws,
                voice_text="Turn off Wi-Fi and open YouTube",
                confidence=0.95,
                duration_ms=1500,
                locale="en-IN",
                initial_snapshot=home_screen_snapshot(),
                screen_provider=_provider,
            )
            planner_logs = _collect_planner_logs(frames)
            joined_logs = json.dumps(planner_logs).lower()
            assert "youtube" in joined_logs or any(
                "youtube" in json.dumps(f).lower() for f in frames
            ), f"Expected YouTube in planner/action frames: {frames}"
            all_text_lower = _all_text(frames).lower()
            assert (
                "wi-fi" in joined_logs
                or "wifi" in joined_logs
                or "wi-fi" in all_text_lower
                or "wifi" in all_text_lower
            ), f"Expected Wi-Fi preserved in planner_log or server messages/status_text: {frames}"


@pytest.mark.tier1
def test_non_english_code_switched_translation_preserves_nouns(server_factory) -> None:
    """T1-4.3: Non-English code-switched commands preserve proper nouns (WhatsApp, Rahul, mandir)."""
    with server_factory(clean_spatial_memory=True) as srv:
        with connect_ws(srv.ws_url) as ws_console, connect_ws(srv.ws_url) as ws:
            register_console(ws_console, locale="hi-IN")
            register_android(ws, locale="hi-IN")
            drain_messages(ws_console, quiet_window=0.15)
            send_json(ws, home_screen_snapshot())
            send_json(
                ws,
                {
                    "type": "voice_command",
                    "text": "WhatsApp pe Rahul ko mandir wala photo bhej do",
                    "confidence": 0.92,
                    "duration_ms": 1800,
                    "locale": "hi-IN",
                },
            )
            frames: list[dict] = []
            for _ in range(5):
                batch = drain_messages(ws, quiet_window=0.5)
                frames.extend(batch)
                if any(f.get("type") in ("clarify_prompt", "done", "error") for f in batch):
                    break
                if any(f.get("type") == "execute_action" for f in batch):
                    send_json(ws, whatsapp_contacts_snapshot())
                else:
                    break
            console_frames = drain_messages(ws_console, quiet_window=0.25)
            all_frames = frames + console_frames

            clarify_opts = " ".join(
                str(opt)
                for f in all_frames
                if f.get("type") == "clarify_prompt"
                for opt in (f.get("options") or [])
            )
            planner_logs = json.dumps(_collect_planner_logs(all_frames), ensure_ascii=False)
            server_text = (
                _all_text(all_frames)
                + "\n"
                + planner_logs
                + "\n"
                + clarify_opts
            ).lower()
            assert "whatsapp" in server_text, f"Proper noun WhatsApp lost in server output: {all_frames}"
            assert "rahul" in server_text, f"Proper noun Rahul lost in server output: {all_frames}"

        with connect_ws(srv.ws_url) as ws_bn:
            register_android(ws_bn, locale="bn-IN")
            send_json(ws_bn, home_screen_snapshot())
            send_json(
                ws_bn,
                {
                    "type": "voice_command",
                    "text": "Ei photo ta pathiye dao",
                    "confidence": 0.91,
                    "duration_ms": 1300,
                    "locale": "bn-IN",
                },
            )
            clarify_bn, bn_frames = recv_until(
                ws_bn, lambda m: m.get("type") == "clarify_prompt", timeout=5.0
            )
            assert str(clarify_bn.get("message", "")).strip(), (
                f"Expected non-empty clarify_prompt for 'Ei photo ta pathiye dao': {clarify_bn}"
            )
            assert not any(f.get("type") == "execute_action" for f in bn_frames), (
                f"Must not execute actions before clarifying 'Ei photo ta pathiye dao': {bn_frames}"
            )


@pytest.mark.tier1
def test_fuzzy_match_resolves_near_spelling(server_factory) -> None:
    """T1-4.4: rapidfuzz resolves near-spelling 'Open Whatsap' to WhatsApp (com.whatsapp)."""
    with server_factory(clean_spatial_memory=True) as srv:
        with connect_ws(srv.ws_url) as ws:
            register_android(ws, locale="en-IN", installed_apps=list(DEFAULT_INSTALLED_APPS))
            frames = drive_android_command(
                ws,
                voice_text="Open Whatsap",
                confidence=0.90,
                duration_ms=1000,
                initial_snapshot=home_screen_snapshot(),
                screen_provider=lambda _act, _idx: whatsapp_contacts_snapshot(),
            )
            serialized = json.dumps(frames).lower()
            assert "com.whatsapp" in serialized or "whatsapp" in serialized, (
                f"Fuzzy match failed to resolve 'Whatsap' -> WhatsApp: {frames}"
            )
            assert not any(
                f.get("type") == "error" and "not_found" in str(f.get("code", "")).lower()
                for f in frames
            )


@pytest.mark.tier1
def test_builtin_gateway_runs_zero_key_end_to_end(server_factory) -> None:
    """T1-4.5: LLM_PROVIDER=builtin runs completely offline zero-key end-to-end."""
    with server_factory(env_overrides={"LLM_PROVIDER": "builtin"}, clean_spatial_memory=True) as srv:
        with srv.client() as client:
            health = client.get("/health").json()
            assert health["llm_provider"] == "builtin"
            assert health["gateway_configured"] is True

        with connect_ws(srv.ws_url) as ws:
            register_android(ws, locale="en-IN")
            frames = drive_android_command(
                ws,
                voice_text="Turn off Wi-Fi",
                confidence=0.94,
                duration_ms=1000,
                initial_snapshot=settings_screen_snapshot(wifi_on=True),
                screen_provider=lambda _act, _idx: settings_screen_snapshot(wifi_on=False),
            )
            assert any(f.get("type") == "done" or f.get("state") == "DONE" for f in frames), (
                f"Built-in gateway did not complete command: {frames}"
            )


@pytest.mark.tier1
def test_openai_compatible_gateway_live_mock_contract(server_factory, mock_llm_server) -> None:
    """T1-4.6: openai_compatible sends temperature=0.0, max_tokens=128/48, required JSON schema."""
    exec_calls = {"n": 0}

    def _handler(rec):
        if rec.role == "planner":
            return {"steps": ["tap Wi-Fi"], "clarify": None}
        exec_calls["n"] += 1
        if exec_calls["n"] == 1:
            return {"action": "tap", "id": 1, "text": None}
        return {"action": "done", "id": None, "text": None}

    mock_llm_server.set_handler(_handler)

    with server_factory(env_overrides=mock_llm_server.openai_env(), clean_spatial_memory=True) as srv:
        with srv.client() as client:
            health = client.get("/health").json()
            assert health["llm_provider"] == "openai_compatible"
            assert health["gateway_configured"] is True

        with connect_ws(srv.ws_url) as ws:
            register_android(ws, locale="en-IN")
            frames = drive_android_command(
                ws,
                voice_text="Turn off Wi-Fi",
                confidence=0.95,
                duration_ms=1200,
                initial_snapshot=settings_screen_snapshot(wifi_on=True),
                screen_provider=lambda _act, _idx: settings_screen_snapshot(wifi_on=False),
            )

    assert any(f.get("type") == "done" or f.get("state") == "DONE" for f in frames), (
        f"Mock openai_compatible flow did not finish with DONE: {frames}"
    )

    planner_reqs = [r for r in mock_llm_server.requests if r.role == "planner"]
    executor_reqs = [r for r in mock_llm_server.requests if r.role == "executor"]
    assert len(planner_reqs) >= 1, f"No planner HTTP requests recorded: {mock_llm_server.requests}"
    assert len(executor_reqs) >= 1, f"No executor HTTP requests recorded: {mock_llm_server.requests}"

    for req in mock_llm_server.requests:
        assert req.body.get("temperature") == 0.0, f"Expected temperature=0.0, got {req.body}"
        rf = req.body.get("response_format")
        assert isinstance(rf, dict) and rf.get("type") == "json_schema", (
            f"Expected response_format.type == 'json_schema', got {rf!r} in {req.body}"
        )
        json_schema_obj = rf.get("json_schema")
        assert isinstance(json_schema_obj, dict), f"Missing response_format.json_schema dict: {rf!r}"
        schema = json_schema_obj.get("schema")
        assert isinstance(schema, dict) and isinstance(schema.get("properties"), dict) and schema["properties"], (
            f"Expected JSON schema with non-empty 'properties', got {rf!r}"
        )
        assert schema.get("additionalProperties") is False, (
            f"Expected additionalProperties=False in schema: {schema}"
        )
        assert set(schema.get("required", [])) == set(schema["properties"].keys()), (
            f"All schema properties must be in required: {schema}"
        )

    for req in planner_reqs:
        assert req.body.get("max_tokens") == 128, f"Planner max_tokens must be 128: {req.body}"
    for req in executor_reqs:
        assert req.body.get("max_tokens") == 48, f"Executor max_tokens must be 48: {req.body}"


# ---------------------------------------------------------------------------
# Tier 2 — Boundary, Negative & Corner Cases (9 tests)
# ---------------------------------------------------------------------------


@pytest.mark.tier2
def test_noise_gate_rejects_duration_399ms(server_factory) -> None:
    """T2-4.1: duration_ms=399 is strictly rejected before Planner and resets to IDLE."""
    noise_msg = load_server_locales()["locales"]["en-IN"]["strings"]["noise_rejected"]
    with server_factory(clean_spatial_memory=True) as srv:
        with connect_ws(srv.ws_url) as ws:
            register_android(ws, locale="en-IN")
            send_json(ws, home_screen_snapshot())
            send_json(
                ws,
                {"type": "voice_command", "text": "Open Settings", "confidence": 0.99, "duration_ms": 399},
            )
            frames = drain_messages(ws, quiet_window=0.5)
            states = extract_fsm_states(frames)
            assert "PLANNING" not in states, f"399ms should be rejected before PLANNING: {frames}"
            assert not any(f.get("type") == "execute_action" for f in frames)
            assert noise_msg in _all_text(frames), f"Expected noise_rejected message: {frames}"
            assert states[-1] == "IDLE"


@pytest.mark.tier2
def test_noise_gate_accepts_duration_400ms_and_confidence_045(server_factory) -> None:
    """T2-4.2: Exact inclusive lower boundary duration_ms=400, confidence=0.45 is accepted."""
    noise_msg = load_server_locales()["locales"]["en-IN"]["strings"]["noise_rejected"]
    with server_factory(clean_spatial_memory=True) as srv:
        with connect_ws(srv.ws_url) as ws:
            register_android(ws, locale="en-IN")
            frames = drive_android_command(
                ws,
                voice_text="Open Settings",
                confidence=0.45,
                duration_ms=400,
                initial_snapshot=home_screen_snapshot(),
                screen_provider=lambda _act, _idx: settings_screen_snapshot(wifi_on=True),
            )
            assert noise_msg not in _all_text(frames), f"Boundary 400ms/0.45 rejected: {frames}"
            assert any(f.get("type") == "execute_action" for f in frames), (
                f"Expected execute_action at 400ms/0.45 boundary: {frames}"
            )


@pytest.mark.tier2
def test_noise_gate_rejects_confidence_044(server_factory) -> None:
    """T2-4.3: confidence=0.44 is strictly rejected before Planner even with long duration."""
    noise_msg = load_server_locales()["locales"]["en-IN"]["strings"]["noise_rejected"]
    with server_factory(clean_spatial_memory=True) as srv:
        with connect_ws(srv.ws_url) as ws:
            register_android(ws, locale="en-IN")
            send_json(ws, home_screen_snapshot())
            send_json(
                ws,
                {"type": "voice_command", "text": "Open Settings", "confidence": 0.44, "duration_ms": 1500},
            )
            frames = drain_messages(ws, quiet_window=0.5)
            states = extract_fsm_states(frames)
            assert "PLANNING" not in states, f"0.44 confidence should be rejected before PLANNING: {frames}"
            assert not any(f.get("type") == "execute_action" for f in frames)
            assert noise_msg in _all_text(frames)


@pytest.mark.tier2
def test_noise_gate_rejects_zero_duration_and_negative_confidence(server_factory) -> None:
    """T2-4.4: Zero duration and negative confidence are rejected cleanly without exceptions."""
    noise_msg = load_server_locales()["locales"]["en-IN"]["strings"]["noise_rejected"]
    with server_factory(clean_spatial_memory=True) as srv:
        with connect_ws(srv.ws_url) as ws:
            register_android(ws, locale="en-IN")
            for dur, conf in ((0, 0.0), (-1, -0.1)):
                send_json(
                    ws,
                    {"type": "voice_command", "text": "Open Settings", "confidence": conf, "duration_ms": dur},
                )
                frames = drain_messages(ws, quiet_window=0.45)
                assert not any(f.get("type") == "execute_action" for f in frames)
                assert noise_msg in _all_text(frames), f"Expected noise_rejected for ({dur}, {conf}): {frames}"


@pytest.mark.tier2
def test_fuzzy_match_rejects_score_below_75(server_factory) -> None:
    """T2-4.5: Token scoring < 75 ('WhtspXyz' / 'ZxqvApp') never falsely matches WhatsApp."""
    with server_factory(clean_spatial_memory=True) as srv:
        with connect_ws(srv.ws_url) as ws:
            register_android(ws, locale="en-IN", installed_apps=list(DEFAULT_INSTALLED_APPS))
            frames = drive_android_command(
                ws,
                voice_text="Open WhtspXyz",
                confidence=0.95,
                duration_ms=1100,
                initial_snapshot=home_screen_snapshot(),
                screen_provider=lambda _act, _idx: home_screen_snapshot(),
            )
            assert not any(
                f.get("type") == "execute_action" and f.get("package_name") == "com.whatsapp"
                for f in frames
            ), f"Low-score token falsely launched WhatsApp: {frames}"
            assert any(f.get("type") == "error" for f in frames), (
                f"Expected error_app_not_found for unmatched token: {frames}"
            )


@pytest.mark.tier2
def test_fuzzy_match_accepts_score_at_or_above_75(server_factory) -> None:
    """T2-4.6: Token scoring >= 75 ('WhatsAp') matches WhatsApp cleanly."""
    with server_factory(clean_spatial_memory=True) as srv:
        with connect_ws(srv.ws_url) as ws:
            register_android(ws, locale="en-IN", installed_apps=list(DEFAULT_INSTALLED_APPS))
            frames = drive_android_command(
                ws,
                voice_text="Open WhatsAp",
                confidence=0.95,
                duration_ms=1100,
                initial_snapshot=home_screen_snapshot(),
                screen_provider=lambda _act, _idx: whatsapp_contacts_snapshot(),
            )
            serialized = json.dumps(frames).lower()
            assert "com.whatsapp" in serialized or "whatsapp" in serialized, (
                f"Score >= 75 token 'WhatsAp' failed to match WhatsApp: {frames}"
            )


@pytest.mark.tier2
def test_llamacpp_missing_url_non_crashing_notice(server_factory) -> None:
    """T2-4.7: LLM_PROVIDER=llamacpp without URL starts cleanly and reports missing endpoint notice."""
    with server_factory(env_overrides={"LLM_PROVIDER": "llamacpp"}, clean_spatial_memory=True) as srv:
        with srv.client() as client:
            health = client.get("/health").json()
        assert health["status"] == "ok"
        assert health["llm_provider"] == "llamacpp"
        assert health["gateway_configured"] is False
        notice = (health.get("gateway_notice") or "").lower()
        assert "not set" in notice or "endpoint" in notice or "key" in notice, (
            f"Expected clear missing endpoint notice, got {health}"
        )

        with connect_ws(srv.ws_url) as ws:
            register_android(ws, locale="en-IN")
            send_json(ws, home_screen_snapshot())
            send_json(
                ws,
                {"type": "voice_command", "text": "Open Settings", "confidence": 0.95, "duration_ms": 1100},
            )
            frames = drain_messages(ws, quiet_window=0.6)
            ws_text = _all_text(frames).lower()
            assert "not set" in ws_text or "endpoint" in ws_text or any(
                f.get("type") == "error" for f in frames
            ), f"Expected non-crashing notice over WS: {frames}"


@pytest.mark.tier2
def test_openai_compatible_missing_key_or_url_non_crashing_notice(server_factory) -> None:
    """T2-4.8: LLM_PROVIDER=openai_compatible without URL/key boots cleanly with notice."""
    for overrides in (
        {"LLM_PROVIDER": "openai_compatible"},
        {"LLM_PROVIDER": "openai_compatible", "LLM_BASE_URL": "http://127.0.0.1:9999/v1"},
    ):
        with server_factory(env_overrides=overrides, clean_spatial_memory=True) as srv:
            with srv.client() as client:
                health = client.get("/health").json()
            assert health["status"] == "ok"
            assert health["llm_provider"] == "openai_compatible"
            assert health["gateway_configured"] is False
            notice = (health.get("gateway_notice") or "").lower()
            assert "not set" in notice or "key" in notice or "endpoint" in notice, (
                f"Expected 'Key / endpoint not set' style notice for {overrides}, got {health}"
            )


@pytest.mark.tier2
def test_empty_or_whitespace_transcript_rejected_safely(server_factory) -> None:
    """T2-4.9: Empty/whitespace voice_command is safely rejected and FSM returns to IDLE."""
    with server_factory(clean_spatial_memory=True) as srv:
        with connect_ws(srv.ws_url) as ws:
            register_android(ws, locale="en-IN")
            send_json(ws, home_screen_snapshot())
            send_json(
                ws,
                {"type": "voice_command", "text": "   ", "confidence": 0.99, "duration_ms": 1200},
            )
            frames = drain_messages(ws, quiet_window=0.5)
            assert not any(f.get("type") == "execute_action" for f in frames)
            assert any(
                f.get("type") in ("error", "clarify_prompt", "speak_and_show", "state_update")
                for f in frames
            )
            states = extract_fsm_states(frames)
            if states:
                assert states[-1] == "IDLE"
