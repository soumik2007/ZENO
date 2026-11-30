from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest
from starlette.testclient import TestClient

SERVER_DIR = Path(__file__).resolve().parents[1]
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

import config
import prompts
from config import Settings
from main import create_app
from model_gateway import GatewayConfigurationError, ModelGateway, normalize_installed_apps
from schemas import ExecutorOutput, InstalledApp, PlannerOutput, UiNode, strict_json_schema
from spatial_memory import SpatialMemory
from voice_pipeline import VoicePipeline


def _make_settings(
    tmp_path: Path,
    *,
    llm_provider: str = "builtin",
    llamacpp_base_url: str = "",
    llamacpp_model: str = "qwen2.5-1.5b-instruct",
    openai_base_url: str = "",
    openai_api_key: str = "",
    openai_model: str = "",
    default_locale: str = "en-IN",
) -> Settings:
    return Settings(
        llm_provider=llm_provider,
        llamacpp_base_url=llamacpp_base_url,
        llamacpp_model=llamacpp_model,
        openai_base_url=openai_base_url,
        openai_api_key=openai_api_key,
        openai_model=openai_model,
        default_locale=default_locale,
        host="127.0.0.1",
        port=8000,
        spatial_memory_path=tmp_path / "spatial_memory.json",
        locales_path=SERVER_DIR / "locales.json",
        llm_timeout_seconds=5.0,
    )


def _drain_ws_until(ws: Any, predicate: Any, max_messages: int = 20) -> list[dict[str, Any]]:
    collected: list[dict[str, Any]] = []
    for _ in range(max_messages):
        msg = ws.receive_json()
        collected.append(msg)
        if predicate(msg):
            return collected
    raise AssertionError(f"Condition not met within {max_messages} WS messages: {collected}")


# ---------------------------------------------------------------------------
# 1. HTTP /health, /api/locales, GET / & Config Bounds
# ---------------------------------------------------------------------------


def test_http_health_locales_root_and_config_bounds(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PORT", "-5")
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "nan")
    s_bad_low = Settings.from_env()
    assert s_bad_low.port == 8000
    assert s_bad_low.llm_timeout_seconds == 10.0

    monkeypatch.setenv("PORT", "70000")
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "-2.5")
    s_bad_high = Settings.from_env()
    assert s_bad_high.port == 8000
    assert s_bad_high.llm_timeout_seconds == 10.0

    monkeypatch.setenv("PORT", "9000")
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "12.5")
    s_good = Settings.from_env()
    assert s_good.port == 9000
    assert s_good.llm_timeout_seconds == 12.5

    app = create_app(_make_settings(tmp_path))
    with TestClient(app) as client:
        health_resp = client.get("/health")
        assert health_resp.status_code == 200
        health = health_resp.json()
        assert set(health.keys()) == {
            "status",
            "llm_provider",
            "gateway_configured",
            "gateway_notice",
            "default_locale",
            "connected_android",
            "connected_consoles",
        }
        assert health["status"] == "ok"
        assert health["llm_provider"] == "builtin"
        assert health["gateway_configured"] is True
        assert health["gateway_notice"] is None
        assert health["default_locale"] == "en-IN"
        assert health["connected_android"] is False
        assert health["connected_consoles"] == 0

        locales_resp = client.get("/api/locales")
        assert locales_resp.status_code == 200
        loc_data = locales_resp.json()
        assert loc_data["default_locale"] == "en-IN"
        assert len(loc_data["locales"]) == 23
        rtl_codes = {
            code for code, entry in loc_data["locales"].items() if entry["rtl"] is True
        }
        assert rtl_codes == {"ks-IN", "sd-IN", "ur-IN"}

        root_resp = client.get("/")
        assert root_resp.status_code == 200
        assert "text/html" in root_resp.headers["content-type"]
        assert "Voice Agent" in root_resp.text


# ---------------------------------------------------------------------------
# 2. Strict 1B LLM Schemas, InstalledApp Normalization & MockTransport Payloads
# ---------------------------------------------------------------------------


def test_strict_llm_schemas_and_remote_gateway_payloads(tmp_path: Path) -> None:
    p_schema = strict_json_schema(PlannerOutput)
    assert p_schema["additionalProperties"] is False
    assert set(p_schema["required"]) == {"steps", "clarify"}
    assert p_schema["properties"]["clarify"]["type"] == ["string", "null"]
    assert "anyOf" not in json.dumps(p_schema)

    e_schema = strict_json_schema(ExecutorOutput)
    assert e_schema["additionalProperties"] is False
    assert set(e_schema["required"]) == {"action", "id", "text"}
    assert e_schema["properties"]["id"]["type"] == ["integer", "null"]
    assert e_schema["properties"]["text"]["type"] == ["string", "null"]
    assert "anyOf" not in json.dumps(e_schema)

    apps_mixed = [
        InstalledApp(package="com.whatsapp", label="WhatsApp"),
        {"package": "com.google.android.youtube", "label": "YouTube"},
        "Settings",
    ]
    normalized = normalize_installed_apps(apps_mixed)
    assert normalized == ["WhatsApp", "YouTube", "Settings"]
    msgs = prompts.build_planner_messages(
        raw_text="WhatsApp pe Rahul ko mandir wala photo bhej do",
        english_text="Send mandir photo to Rahul on WhatsApp",
        locale="hi-IN",
        installed_apps=normalized,
    )
    assert "WhatsApp, YouTube, Settings" in msgs[1]["content"]

    captured_requests: list[tuple[str, dict[str, Any], dict[str, str]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured_requests.append((str(request.url), body, dict(request.headers)))
        if body["max_tokens"] == config.PLANNER_MAX_TOKENS:
            content = json.dumps({"steps": ["open YouTube"], "clarify": None})
        else:
            content = json.dumps({"action": "tap", "id": 1, "text": None})
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": content}}]},
        )

    transport = httpx.MockTransport(handler)
    llama_settings = _make_settings(
        tmp_path,
        llm_provider="llamacpp",
        llamacpp_base_url="http://127.0.0.1:8081",
    )
    gw = ModelGateway(llama_settings, transport=transport)
    plan_res = asyncio.run(gw.plan("Open YouTube", "Open YouTube", "en-IN", apps_mixed))
    assert plan_res == PlannerOutput(steps=["open YouTube"], clarify=None)

    exec_res = asyncio.run(
        gw.decide_action(
            "open YouTube",
            None,
            [UiNode(id=1, label="YouTube")],
            screen_name="Home",
        )
    )
    assert exec_res == ExecutorOutput(action="tap", id=1, text=None)
    assert len(captured_requests) == 2

    url1, body1, _ = captured_requests[0]
    assert url1 == "http://127.0.0.1:8081/v1/chat/completions"
    assert body1["temperature"] == 0.0
    assert body1["max_tokens"] == 128
    assert body1["response_format"]["json_schema"]["schema"] == p_schema

    url2, body2, _ = captured_requests[1]
    assert url2 == "http://127.0.0.1:8081/v1/chat/completions"
    assert body2["temperature"] == 0.0
    assert body2["max_tokens"] == 48
    assert body2["response_format"]["json_schema"]["schema"] == e_schema

    # Verify openai_compatible Authorization bearer header
    oai_settings = _make_settings(
        tmp_path,
        llm_provider="openai_compatible",
        openai_base_url="https://api.example.com/v1",
        openai_api_key="sk-test-token",
        openai_model="gpt-4o-mini",
    )
    oai_gw = ModelGateway(oai_settings, transport=transport)
    oai_plan = asyncio.run(oai_gw.plan("Open YouTube", "Open YouTube"))
    assert oai_plan.steps == ["open YouTube"]
    url3, _, headers3 = captured_requests[2]
    assert url3 == "https://api.example.com/v1/chat/completions"
    assert headers3.get("authorization") == "Bearer sk-test-token"


# ---------------------------------------------------------------------------
# 3. Noise Rejection (<400ms / <0.45 confidence) Before Planner
# ---------------------------------------------------------------------------


def test_noise_rejection_duration_and_confidence(tmp_path: Path) -> None:
    planner_called = False

    class SpyGateway(ModelGateway):
        async def plan(self, *args: Any, **kwargs: Any) -> PlannerOutput:
            nonlocal planner_called
            planner_called = True
            return await super().plan(*args, **kwargs)

    settings = _make_settings(tmp_path)
    app = create_app(settings, gateway=SpyGateway(settings))
    voice = VoicePipeline(settings=settings)

    with TestClient(app) as client:
        with client.websocket_connect("/ws/agent") as ws:
            ws.receive_json()  # initial state_update

            # Short duration < 400 ms in en-IN
            ws.send_json(
                {
                    "type": "voice_command",
                    "text": "open WhatsApp",
                    "confidence": 0.92,
                    "duration_ms": 250,
                }
            )
            msgs = _drain_ws_until(ws, lambda m: m["type"] == "state_update" and m["state"] == "IDLE")
            errors = [m for m in msgs if m["type"] == "error"]
            assert len(errors) == 1
            assert errors[0]["code"] == "noise_rejected"
            assert errors[0]["message"] == voice.get_string("en-IN", "noise_rejected")

            # Low confidence < 0.45 in hi-IN
            ws.send_json({"type": "set_locale", "locale": "hi-IN"})
            ws.receive_json()

            ws.send_json(
                {
                    "type": "voice_command",
                    "text": "WhatsApp kholo",
                    "confidence": 0.30,
                    "duration_ms": 900,
                }
            )
            msgs_hi = _drain_ws_until(ws, lambda m: m["type"] == "state_update" and m["state"] == "IDLE")
            errors_hi = [m for m in msgs_hi if m["type"] == "error"]
            assert len(errors_hi) == 1
            assert errors_hi[0]["code"] == "noise_rejected"
            assert errors_hi[0]["message"] == voice.get_string("hi-IN", "noise_rejected")

    assert planner_called is False


# ---------------------------------------------------------------------------
# 4. en-IN Bypass + Code-Switched WhatsApp + Disambiguation + Amber Gate
# ---------------------------------------------------------------------------


def test_en_in_bypass_and_code_switched_whatsapp_disambiguation_and_confirm_gate(
    tmp_path: Path,
) -> None:
    settings = _make_settings(tmp_path)
    voice = VoicePipeline(settings=settings)

    en_norm = voice.normalize_transcript(
        "WhatsApp pe Rahul ko mandir wala photo bhej do",
        locale="en-IN",
    )
    assert en_norm.translation_bypassed is True
    assert en_norm.english_text == "WhatsApp pe Rahul ko mandir wala photo bhej do"

    hi_norm = voice.normalize_transcript(
        "WhatsApp pe Rahul ko mandir wala photo bhej do",
        locale="hi-IN",
    )
    assert hi_norm.translation_bypassed is False
    assert "Rahul" in hi_norm.english_text
    assert "mandir" in hi_norm.english_text
    assert "WhatsApp" in hi_norm.english_text

    # Pre-seed spatial memory so we focus on WhatsApp internal disambiguation & Amber Gate
    mem = SpatialMemory(path=settings.spatial_memory_path, settings=settings)
    mem.record_package("WhatsApp", "com.whatsapp")

    app = create_app(settings)
    with TestClient(app) as client:
        with client.websocket_connect("/ws/agent") as ws:
            ws.receive_json()

            ws.send_json(
                {
                    "type": "register_client",
                    "client_type": "android",
                    "locale": "en-IN",
                    "installed_apps": [{"package": "com.whatsapp", "label": "WhatsApp"}],
                }
            )
            ws.receive_json()

            ws.send_json(
                {
                    "type": "voice_command",
                    "text": "WhatsApp pe Rahul ko mandir wala photo bhej do",
                    "confidence": 0.95,
                    "duration_ms": 1400,
                }
            )
            msgs = _drain_ws_until(ws, lambda m: m["type"] == "execute_action")
            launch_ev = next(m for m in msgs if m["type"] == "execute_action")
            assert launch_ev["action"] == "launch_package"
            assert launch_ev["package_name"] == "com.whatsapp"

            # WhatsApp opens with contact tie: Rahul Sharma vs Rahul Verma
            ws.send_json(
                {
                    "type": "ui_snapshot",
                    "package_name": "com.whatsapp",
                    "screen_name": "WhatsApp",
                    "secure_screen": False,
                    "nodes": [
                        {"id": 1, "label": "Rahul Sharma", "clickable": True},
                        {"id": 2, "label": "Rahul Verma", "clickable": True},
                        {"id": 3, "label": "Search", "clickable": True},
                    ],
                }
            )
            msgs = _drain_ws_until(ws, lambda m: m["type"] == "clarify_prompt")
            clarify_ev = next(m for m in msgs if m["type"] == "clarify_prompt")
            assert clarify_ev["options"] == ["Rahul Sharma", "Rahul Verma"]
            assert "Rahul Sharma or Rahul Verma" in clarify_ev["message"]

            # User resolves disambiguation
            ws.send_json(
                {
                    "type": "voice_command",
                    "text": "Rahul Verma",
                    "confidence": 0.96,
                    "duration_ms": 800,
                }
            )
            msgs = _drain_ws_until(ws, lambda m: m["type"] == "execute_action")
            tap_rahul = next(m for m in msgs if m["type"] == "execute_action")
            assert tap_rahul["action"] == "tap"
            assert tap_rahul["id"] == 2

            # Chat screen opens with Attach & Send
            ws.send_json(
                {
                    "type": "ui_snapshot",
                    "package_name": "com.whatsapp",
                    "screen_name": "Rahul Verma",
                    "secure_screen": False,
                    "nodes": [
                        {"id": 10, "label": "Gallery", "clickable": True},
                        {"id": 11, "label": "Message", "type": "input", "clickable": True, "editable": True},
                        {"id": 12, "label": "Send", "clickable": True},
                    ],
                }
            )
            msgs = _drain_ws_until(ws, lambda m: m["type"] == "execute_action")
            tap_gallery = next(m for m in msgs if m["type"] == "execute_action")
            assert tap_gallery["action"] == "tap"
            assert tap_gallery["id"] == 10

            # Gallery opens with Mandir Photo
            ws.send_json(
                {
                    "type": "ui_snapshot",
                    "package_name": "com.whatsapp",
                    "screen_name": "Gallery",
                    "secure_screen": False,
                    "nodes": [
                        {"id": 20, "label": "Mandir Photo", "clickable": True},
                        {"id": 21, "label": "Selfie Photo", "clickable": True},
                    ],
                }
            )
            msgs = _drain_ws_until(ws, lambda m: m["type"] == "execute_action")
            tap_photo = next(m for m in msgs if m["type"] == "execute_action")
            assert tap_photo["action"] == "tap"
            assert tap_photo["id"] == 20

            # Back in chat preview with Send button -> MUST enter CONFIRMING (Amber Gate)
            ws.send_json(
                {
                    "type": "ui_snapshot",
                    "package_name": "com.whatsapp",
                    "screen_name": "Rahul Verma",
                    "secure_screen": False,
                    "nodes": [
                        {"id": 30, "label": "Send", "clickable": True},
                        {"id": 31, "label": "Cancel", "clickable": True},
                    ],
                }
            )
            msgs = _drain_ws_until(ws, lambda m: m["type"] == "request_confirmation")
            assert not any(m["type"] == "execute_action" for m in msgs)
            confirm_req = next(m for m in msgs if m["type"] == "request_confirmation")
            assert confirm_req["label"] == "Send"
            assert confirm_req["id"] == 30
            assert "Send" in confirm_req["prompt"]
            state_confirm = next(m for m in msgs if m["type"] == "state_update" and m["state"] == "CONFIRMING")
            assert state_confirm["state"] == "CONFIRMING"

            # Approve via verbal yes_word ("haan")
            ws.send_json(
                {
                    "type": "voice_command",
                    "text": "haan",
                    "confidence": 0.90,
                    "duration_ms": 500,
                }
            )
            msgs = _drain_ws_until(ws, lambda m: m["type"] == "execute_action")
            send_ev = next(m for m in msgs if m["type"] == "execute_action")
            assert send_ev["action"] == "tap"
            assert send_ev["id"] == 30

            # Final post-send snapshot completes the flow
            ws.send_json(
                {
                    "type": "ui_snapshot",
                    "package_name": "com.whatsapp",
                    "screen_name": "Rahul Verma",
                    "secure_screen": False,
                    "nodes": [
                        {"id": 30, "label": "Send", "clickable": True},
                    ],
                }
            )
            msgs = _drain_ws_until(ws, lambda m: m["type"] == "state_update" and m["state"] == "IDLE")
            assert any(m["type"] == "done" for m in msgs)

            # Also verify confirm_response(approved=False) cancels safely without tapping Send
            ws.send_json(
                {
                    "type": "voice_command",
                    "text": "WhatsApp pe Rahul Verma ko hello bhej do",
                    "confidence": 0.95,
                    "duration_ms": 1100,
                }
            )
            _drain_ws_until(ws, lambda m: m["type"] == "execute_action")  # launch_package
            ws.send_json(
                {
                    "type": "ui_snapshot",
                    "package_name": "com.whatsapp",
                    "screen_name": "WhatsApp",
                    "secure_screen": False,
                    "nodes": [{"id": 1, "label": "Rahul Verma", "clickable": True}],
                }
            )
            _drain_ws_until(ws, lambda m: m["type"] == "execute_action")  # tap Rahul Verma
            ws.send_json(
                {
                    "type": "ui_snapshot",
                    "package_name": "com.whatsapp",
                    "screen_name": "Rahul Verma",
                    "secure_screen": False,
                    "nodes": [{"id": 2, "label": "Message", "clickable": True, "editable": True}],
                }
            )
            type_msgs = _drain_ws_until(ws, lambda m: m["type"] == "execute_action")
            assert type_msgs[-1]["action"] == "type"
            assert type_msgs[-1]["text"].lower() == "hello"
            ws.send_json(
                {
                    "type": "ui_snapshot",
                    "package_name": "com.whatsapp",
                    "screen_name": "Rahul Verma",
                    "secure_screen": False,
                    "nodes": [{"id": 3, "label": "Send", "clickable": True}],
                }
            )
            _drain_ws_until(ws, lambda m: m["type"] == "request_confirmation")
            ws.send_json({"type": "confirm_response", "approved": False})
            cancel_msgs = _drain_ws_until(ws, lambda m: m["type"] == "state_update" and m["state"] == "IDLE")
            assert not any(m["type"] == "execute_action" for m in cancel_msgs)
            assert any(m["type"] == "done" and m["message"] == "Stopped." for m in cancel_msgs)


# ---------------------------------------------------------------------------
# 5. SpatialMemory Cache Miss -> Home -> Cache Hit (Zero Raw Pixels)
# ---------------------------------------------------------------------------


def test_spatial_memory_cache_miss_then_cache_hit(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)

    # Verify raw pixel coordinate rejection directly on SpatialMemory
    mem_unit = SpatialMemory(path=settings.spatial_memory_path, settings=settings)
    mem_unit.record_drawer_route(
        "WhatsApp",
        ["home", "x=120, y=450", "(100, 200)", "swipe_up", "tap:WhatsApp"],
    )
    assert mem_unit.get_drawer_route("WhatsApp") == ["home", "swipe_up", "tap:WhatsApp"]
    mem_unit.clear()

    app = create_app(settings)
    with TestClient(app) as client:
        with client.websocket_connect("/ws/agent") as ws:
            ws.receive_json()
            ws.send_json(
                {
                    "type": "register_client",
                    "client_type": "android",
                    "locale": "en-IN",
                    "installed_apps": [
                        {"package": "com.whatsapp", "label": "WhatsApp"},
                        {"package": "com.android.settings", "label": "Settings"},
                        {"package": "com.google.android.youtube", "label": "YouTube"},
                    ],
                }
            )
            ws.receive_json()

            # 1st command: Cache miss -> must emit "home" BEFORE searching drawer
            ws.send_json(
                {
                    "type": "voice_command",
                    "text": "Open WhatsApp",
                    "confidence": 0.95,
                    "duration_ms": 900,
                }
            )
            msgs1 = _drain_ws_until(ws, lambda m: m["type"] == "execute_action")
            assert msgs1[-1]["action"] == "home"

            ws.send_json(
                {
                    "type": "ui_snapshot",
                    "package_name": "com.android.launcher",
                    "screen_name": "Home",
                    "secure_screen": False,
                    "nodes": [
                        {"id": 1, "label": "WhatsApp", "clickable": True},
                        {"id": 2, "label": "Settings", "clickable": True},
                    ],
                }
            )
            msgs2 = _drain_ws_until(ws, lambda m: m["type"] == "execute_action")
            assert msgs2[-1]["action"] == "tap"
            assert msgs2[-1]["id"] == 1

            ws.send_json(
                {
                    "type": "ui_snapshot",
                    "package_name": "com.whatsapp",
                    "screen_name": "WhatsApp",
                    "secure_screen": False,
                    "nodes": [{"id": 1, "label": "Chats", "clickable": True}],
                }
            )
            _drain_ws_until(ws, lambda m: m["type"] == "state_update" and m["state"] == "IDLE")

            # Verify spatial_memory.json persisted package & symbolic route without pixels
            persisted = json.loads(settings.spatial_memory_path.read_text(encoding="utf-8"))
            assert persisted["packages"]["whatsapp"] == "com.whatsapp"
            assert persisted["drawer_routes"]["whatsapp"] == ["home", "tap:WhatsApp"]
            serialized_lower = json.dumps(persisted).lower()
            for forbidden in ("cx=", "cy=", "x=", "y=", "bounds", "pixel"):
                assert forbidden not in serialized_lower

            # 2nd command: Cache hit -> must emit "launch_package" immediately without "home"
            ws.send_json(
                {
                    "type": "voice_command",
                    "text": "Open WhatsApp",
                    "confidence": 0.95,
                    "duration_ms": 900,
                }
            )
            msgs3 = _drain_ws_until(ws, lambda m: m["type"] == "execute_action")
            assert msgs3[-1]["action"] == "launch_package"
            assert msgs3[-1]["package_name"] == "com.whatsapp"


# ---------------------------------------------------------------------------
# 6. Compound Clause ("Turn off Wi-Fi and open YouTube") & Clarify Follow-Up
# ---------------------------------------------------------------------------


def test_compound_command_and_planner_clarify_followup(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    gw = ModelGateway(settings)

    compound = asyncio.run(
        gw.plan(
            "Turn off Wi-Fi and open YouTube",
            "Turn off Wi-Fi and open YouTube",
            "en-IN",
            ["Settings", "YouTube"],
        )
    )
    assert compound.clarify is None
    assert compound.steps == ["open Settings", "turn off Wi-Fi", "open YouTube"]

    app = create_app(settings)
    with TestClient(app) as client:
        with client.websocket_connect("/ws/agent") as ws:
            ws.receive_json()
            ws.send_json(
                {
                    "type": "register_client",
                    "client_type": "android",
                    "locale": "bn-IN",
                    "installed_apps": [{"package": "com.whatsapp", "label": "WhatsApp"}],
                }
            )
            ws.receive_json()

            # Ambiguous Bengali command -> clarify_prompt
            ws.send_json(
                {
                    "type": "voice_command",
                    "text": "Ei photo ta pathiye dao",
                    "confidence": 0.91,
                    "duration_ms": 1100,
                    "locale": "bn-IN",
                }
            )
            msgs = _drain_ws_until(ws, lambda m: m["type"] == "clarify_prompt")
            assert "Which app and person" in msgs[-1]["message"]

            # Follow-up supplies missing details
            ws.send_json(
                {
                    "type": "voice_command",
                    "text": "Send to Priya on WhatsApp",
                    "confidence": 0.94,
                    "duration_ms": 1200,
                    "locale": "en-IN",
                }
            )
            msgs2 = _drain_ws_until(ws, lambda m: m["type"] == "execute_action")
            assert msgs2[-1]["action"] == "home"


# ---------------------------------------------------------------------------
# 7. FLAG_SECURE Zero-Node Halt
# ---------------------------------------------------------------------------


def test_flag_secure_zero_node_halt(tmp_path: Path) -> None:
    planner_calls = 0

    class SpyGateway(ModelGateway):
        async def plan(self, *args: Any, **kwargs: Any) -> PlannerOutput:
            nonlocal planner_calls
            planner_calls += 1
            return await super().plan(*args, **kwargs)

    settings = _make_settings(tmp_path)
    voice = VoicePipeline(settings=settings)
    app = create_app(settings, gateway=SpyGateway(settings))

    with TestClient(app) as client:
        with client.websocket_connect("/ws/agent") as ws:
            ws.receive_json()

            # secure_screen=True in IDLE halts immediately
            ws.send_json(
                {
                    "type": "ui_snapshot",
                    "package_name": "com.bank.upi",
                    "screen_name": "UPI PIN",
                    "secure_screen": True,
                    "nodes": [],
                }
            )
            msgs = _drain_ws_until(ws, lambda m: m["type"] == "state_update" and m["state"] == "IDLE")
            err = next(m for m in msgs if m["type"] == "error")
            assert err["code"] == "secure_screen"
            assert err["message"] == voice.get_string("en-IN", "secure_screen")

            # Also test 0 nodes received mid-execution (VERIFYING) halts immediately
            mem = app.state.spatial_memory
            mem.record_package("BankApp", "com.bank.app")
            ws.send_json(
                {
                    "type": "voice_command",
                    "text": "Open BankApp",
                    "confidence": 0.95,
                    "duration_ms": 900,
                }
            )
            _drain_ws_until(ws, lambda m: m["type"] == "execute_action")
            ws.send_json(
                {
                    "type": "ui_snapshot",
                    "package_name": "com.bank.app",
                    "screen_name": "Protected",
                    "secure_screen": False,
                    "nodes": [],
                }
            )
            msgs2 = _drain_ws_until(ws, lambda m: m["type"] == "state_update" and m["state"] == "IDLE")
            err2 = next(m for m in msgs2 if m["type"] == "error")
            assert err2["code"] == "secure_screen"

    assert planner_calls == 1  # Only called for Open BankApp, never for FLAG_SECURE snapshot


# ---------------------------------------------------------------------------
# 8. Executor Invalid Node ID: Single Retry & Safe Abort
# ---------------------------------------------------------------------------


def test_executor_invalid_node_id_retry_and_abort(tmp_path: Path) -> None:
    class FlakyGateway(ModelGateway):
        def __init__(self, settings: Settings) -> None:
            super().__init__(settings)
            self.mode = "recover"
            self.calls = 0

        async def plan(self, *args: Any, **kwargs: Any) -> PlannerOutput:
            return PlannerOutput(steps=["tap Profile"], clarify=None)

        async def decide_action(self, goal: str, last_action: str | None, ui_nodes: Any, screen_name: Any = None) -> ExecutorOutput:
            self.calls += 1
            if self.mode == "recover":
                if self.calls == 1:
                    return ExecutorOutput(action="tap", id=999, text=None)
                if self.calls == 2:
                    return ExecutorOutput(action="tap", id=1, text=None)
                return ExecutorOutput(action="done", id=None, text=None)
            return ExecutorOutput(action="tap", id=999, text=None)

    settings = _make_settings(tmp_path)
    gw = FlakyGateway(settings)
    app = create_app(settings, gateway=gw)
    voice = VoicePipeline(settings=settings)

    with TestClient(app) as client:
        with client.websocket_connect("/ws/agent") as ws:
            ws.receive_json()
            ws.send_json(
                {
                    "type": "ui_snapshot",
                    "package_name": "com.demo",
                    "screen_name": "Demo",
                    "secure_screen": False,
                    "nodes": [{"id": 1, "label": "Profile", "clickable": True}],
                }
            )
            ws.receive_json()

            # Case A: invalid once -> retries once and succeeds
            ws.send_json(
                {
                    "type": "voice_command",
                    "text": "Tap Profile",
                    "confidence": 0.95,
                    "duration_ms": 900,
                }
            )
            msgs = _drain_ws_until(ws, lambda m: m["type"] == "execute_action")
            assert msgs[-1]["id"] == 1
            assert gw.calls == 2

            ws.send_json(
                {
                    "type": "ui_snapshot",
                    "package_name": "com.demo",
                    "screen_name": "Demo",
                    "secure_screen": False,
                    "nodes": [{"id": 1, "label": "Profile", "clickable": True}],
                }
            )
            _drain_ws_until(ws, lambda m: m["type"] == "state_update" and m["state"] == "IDLE")

            # Case B: invalid twice -> aborts safely with error_invalid_node
            gw.mode = "always_bad"
            gw.calls = 0
            ws.send_json(
                {
                    "type": "voice_command",
                    "text": "Tap Profile",
                    "confidence": 0.95,
                    "duration_ms": 900,
                }
            )
            msgs_bad = _drain_ws_until(ws, lambda m: m["type"] == "state_update" and m["state"] == "IDLE")
            err = next(m for m in msgs_bad if m["type"] == "error")
            assert err["code"] == "invalid_node"
            assert err["message"] == voice.get_string("en-IN", "error_invalid_node")
            assert gw.calls == 2  # initial + single retry


# ---------------------------------------------------------------------------
# 9. MAX_SWIPES_PER_STEP = 5 & MAX_TOTAL_STEPS_PER_COMMAND = 12 Caps
# ---------------------------------------------------------------------------


def test_max_swipes_and_max_steps_caps(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    voice = VoicePipeline(settings=settings)
    app = create_app(settings)

    with TestClient(app) as client:
        with client.websocket_connect("/ws/agent") as ws:
            ws.receive_json()
            ws.send_json(
                {
                    "type": "ui_snapshot",
                    "package_name": "com.demo",
                    "screen_name": "Demo",
                    "secure_screen": False,
                    "nodes": [{"id": 1, "label": "Other", "clickable": True}],
                }
            )
            ws.receive_json()

            # 1. Trigger 5 swipes -> 6th swipe must abort with error_max_swipes
            ws.send_json(
                {
                    "type": "voice_command",
                    "text": "Tap MissingItem",
                    "confidence": 0.95,
                    "duration_ms": 800,
                }
            )
            for i in range(config.MAX_SWIPES_PER_STEP):
                msgs = _drain_ws_until(ws, lambda m: m["type"] == "execute_action")
                assert msgs[-1]["action"] == "swipe_up", f"Swipe {i + 1} expected"
                ws.send_json(
                    {
                        "type": "ui_snapshot",
                        "package_name": "com.demo",
                        "screen_name": "Demo",
                        "secure_screen": False,
                        "nodes": [{"id": 1, "label": "Other", "clickable": True}],
                    }
                )
            cap_msgs = _drain_ws_until(ws, lambda m: m["type"] == "state_update" and m["state"] == "IDLE")
            err = next(m for m in cap_msgs if m["type"] == "error")
            assert err["code"] == "max_swipes"
            assert err["message"] == voice.get_string("en-IN", "error_max_swipes")

    # 2. Verify MAX_TOTAL_STEPS_PER_COMMAND = 12 cap
    class ManyStepsGateway(ModelGateway):
        async def plan(self, *args: Any, **kwargs: Any) -> PlannerOutput:
            return PlannerOutput(steps=[f"tap Item{i}" for i in range(15)], clarify=None)

    app2 = create_app(settings, gateway=ManyStepsGateway(settings))
    with TestClient(app2) as client2:
        with client2.websocket_connect("/ws/agent") as ws2:
            ws2.receive_json()
            nodes = [{"id": i + 1, "label": f"Item{i}", "clickable": True} for i in range(15)]
            ws2.send_json(
                {
                    "type": "ui_snapshot",
                    "package_name": "com.demo",
                    "screen_name": "Demo",
                    "secure_screen": False,
                    "nodes": nodes,
                }
            )
            ws2.receive_json()

            ws2.send_json(
                {
                    "type": "voice_command",
                    "text": "Do many taps",
                    "confidence": 0.95,
                    "duration_ms": 1000,
                }
            )
            for _ in range(config.MAX_TOTAL_STEPS_PER_COMMAND):
                msgs = _drain_ws_until(ws2, lambda m: m["type"] == "execute_action")
                assert msgs[-1]["action"] == "tap"
                ws2.send_json(
                    {
                        "type": "ui_snapshot",
                        "package_name": "com.demo",
                        "screen_name": "Demo",
                        "secure_screen": False,
                        "nodes": nodes,
                    }
                )
            step_cap_msgs = _drain_ws_until(ws2, lambda m: m["type"] == "state_update" and m["state"] == "IDLE")
            err_steps = next(m for m in step_cap_msgs if m["type"] == "error")
            assert err_steps["code"] == "max_steps"
            assert err_steps["message"] == voice.get_string("en-IN", "error_max_steps")


# ---------------------------------------------------------------------------
# 10. Missing URL / Key Notice for llamacpp & openai_compatible
# ---------------------------------------------------------------------------


def test_missing_gateway_url_or_key_safe_notice(tmp_path: Path) -> None:
    for provider in ("llamacpp", "openai_compatible"):
        settings = _make_settings(tmp_path, llm_provider=provider)
        gw = ModelGateway(settings)
        status = gw.status()
        assert status["provider"] == provider
        assert status["configured"] is False
        assert status["notice"] is not None
        assert "Key / endpoint not set" in status["notice"]

        with pytest.raises(GatewayConfigurationError, match="Key / endpoint not set"):
            asyncio.run(gw.plan("Open YouTube", "Open YouTube"))

        app = create_app(settings)
        with TestClient(app) as client:
            health = client.get("/health").json()
            assert health["status"] == "ok"
            assert health["llm_provider"] == provider
            assert health["gateway_configured"] is False
            assert "Key / endpoint not set" in health["gateway_notice"]

            with client.websocket_connect("/ws/agent") as ws:
                ws.receive_json()
                ws.send_json(
                    {
                        "type": "voice_command",
                        "text": "Open YouTube",
                        "confidence": 0.95,
                        "duration_ms": 900,
                    }
                )
                msgs = _drain_ws_until(ws, lambda m: m["type"] == "state_update" and m["state"] == "IDLE")
                err = next(m for m in msgs if m["type"] == "error")
                assert err["code"] == "gateway_unconfigured"
                assert "Key / endpoint not set" in err["message"]


# ---------------------------------------------------------------------------
# 11. Multi-Client WS Hub (Android + Console), Locale Switch & Cancel
# ---------------------------------------------------------------------------


def test_multi_client_ws_hub_cancel_and_locale_switch(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    app = create_app(settings)

    with TestClient(app) as client:
        with client.websocket_connect("/ws/agent") as ws_console:
            ws_console.receive_json()
            ws_console.send_json(
                {
                    "type": "register_client",
                    "client_type": "console",
                    "locale": "en-IN",
                }
            )
            ws_console.receive_json()

            with client.websocket_connect("/ws/agent") as ws_android:
                ws_android.receive_json()
                ws_android.send_json(
                    {
                        "type": "register_client",
                        "client_type": "android",
                        "locale": "en-IN",
                        "device_name": "Pixel-Demo",
                        "installed_apps": [{"package": "com.whatsapp", "label": "WhatsApp"}],
                    }
                )
                # Both clients receive android_connected=True
                android_state = ws_android.receive_json()
                console_state = ws_console.receive_json()
                assert android_state["android_connected"] is True
                assert console_state["android_connected"] is True

                health = client.get("/health").json()
                assert health["connected_android"] is True
                assert health["connected_consoles"] == 1

                # Switch locale to RTL ur-IN from console
                ws_console.send_json({"type": "set_locale", "locale": "ur-IN"})
                ws_android.receive_json()
                ws_console.receive_json()

                # Trigger command from console -> execute_action routed to android
                ws_console.send_json(
                    {
                        "type": "voice_command",
                        "text": "Open WhatsApp",
                        "confidence": 0.95,
                        "duration_ms": 900,
                    }
                )
                android_msgs = _drain_ws_until(ws_android, lambda m: m["type"] == "execute_action")
                assert android_msgs[-1]["action"] == "home"

                # Cancel resets FSM cleanly to IDLE and notifies both clients
                ws_console.send_json({"type": "cancel"})
                console_done = _drain_ws_until(
                    ws_console,
                    lambda m: m["type"] == "state_update" and m["state"] == "IDLE",
                )
                assert any(m["type"] == "done" for m in console_done)
                _drain_ws_until(
                    ws_android,
                    lambda m: m["type"] == "state_update" and m["state"] == "IDLE",
                )

            # After Android disconnects, console receives android_connected=False
            disc_state = ws_console.receive_json()
            assert disc_state["type"] == "state_update"
            assert disc_state["android_connected"] is False
