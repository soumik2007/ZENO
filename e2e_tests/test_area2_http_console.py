"""Area 2: Server HTTP Endpoints & Companion Control Console E2E Tests.

Covers ORIGINAL_REQUEST.md §R4, §R5 and PROJECT.md Features #11 (HTTP) & #12.
Tier 1 (6 tests) + Tier 2 (5 tests) = 11 tests.
"""

from __future__ import annotations

import re

import pytest

from conftest import (
    ALL_23_LOCALES,
    ALLOWED_FSM_STATES,
    connect_ws,
    register_android,
    register_console,
)


def _fetch_console_bundle(http_client) -> tuple[str, str, str]:
    """Fetch GET / HTML and any linked CSS/JS files under /static/."""
    root_resp = http_client.get("/")
    assert root_resp.status_code == 200
    html = root_resp.text

    css_links = re.findall(r'href=["\']([^"\']*static/[^"\']+\.css[^"\']*)["\']', html)
    js_links = re.findall(r'src=["\']([^"\']*static/[^"\']+\.js[^"\']*)["\']', html)

    css_text = ""
    for link in css_links:
        path = link if link.startswith("/") else f"/{link}"
        r = http_client.get(path.split("?")[0])
        assert r.status_code == 200, f"Failed to load stylesheet {path}: HTTP {r.status_code}"
        css_text += "\n" + r.text

    js_text = ""
    for link in js_links:
        path = link if link.startswith("/") else f"/{link}"
        r = http_client.get(path.split("?")[0])
        assert r.status_code == 200, f"Failed to load script {path}: HTTP {r.status_code}"
        js_text += "\n" + r.text

    return html, css_text, js_text


# ---------------------------------------------------------------------------
# Tier 1 — Happy-Path Feature Coverage (6 tests)
# ---------------------------------------------------------------------------


@pytest.mark.tier1
def test_get_root_returns_dark_mode_console_html(http_client) -> None:
    """T1-2.1: GET / serves a dark-mode Control Console HTML page, not raw JSON/Swagger."""
    resp = http_client.get("/")
    assert resp.status_code == 200
    ctype = resp.headers.get("content-type", "").lower()
    assert "text/html" in ctype, f"Expected text/html, got {ctype!r}"

    html = resp.text
    lower = html.lower()
    assert "<html" in lower and "</html>" in lower
    assert "swagger-ui" not in lower, "GET / must be the Control Console, not Swagger docs"
    assert "/static/" in html or "<style" in lower, "GET / must include console styling/assets"


@pytest.mark.tier1
def test_get_health_contract(http_client) -> None:
    """T1-2.2: GET /health returns exact schema and default builtin gateway status."""
    resp = http_client.get("/health")
    assert resp.status_code == 200
    data = resp.json()

    expected_keys = {
        "status",
        "llm_provider",
        "gateway_configured",
        "gateway_notice",
        "default_locale",
        "connected_android",
        "connected_consoles",
    }
    missing = expected_keys - set(data.keys())
    assert not missing, f"/health missing contract keys: {missing} (got {data})"

    assert data["status"] == "ok"
    assert isinstance(data["llm_provider"], str) and data["llm_provider"] == "builtin"
    assert data["gateway_configured"] is True
    assert data["gateway_notice"] is None or isinstance(data["gateway_notice"], str)
    assert data["default_locale"] == "en-IN"
    assert isinstance(data["connected_android"], bool)
    assert isinstance(data["connected_consoles"], int) and data["connected_consoles"] >= 0


@pytest.mark.tier1
def test_get_api_locales_contract(http_client) -> None:
    """T1-2.3: GET /api/locales returns default_locale='en-IN' and all 23 locales."""
    resp = http_client.get("/api/locales")
    assert resp.status_code == 200
    data = resp.json()
    assert data.get("default_locale") == "en-IN"
    locales = data.get("locales")
    assert isinstance(locales, dict)
    assert set(locales.keys()) == set(ALL_23_LOCALES)


@pytest.mark.tier1
def test_console_static_assets_served(http_client) -> None:
    """T1-2.4: Static CSS/JS console assets load with HTTP 200, dark styling, and WS console registration."""
    html, css_text, js_text = _fetch_console_bundle(http_client)
    combined_css = css_text + "\n" + html
    combined_js = js_text + "\n" + html

    assert css_text.strip() or "<style" in html.lower(), "Console must serve non-empty CSS"
    assert js_text.strip() or "<script" in html.lower(), "Console must serve non-empty JS"
    # Dark mode indicators in CSS
    assert re.search(r"(#0|#1|rgb\(\s*[0-3]\d|background)", combined_css, re.IGNORECASE), (
        "Console CSS must configure dark-mode colors/backgrounds"
    )
    assert "/ws/agent" in combined_js, "Console JS must connect to /ws/agent"
    assert "console" in combined_js, "Console JS must register with client_type='console'"


@pytest.mark.tier1
def test_console_topbar_and_left_panel_elements(http_client) -> None:
    """T1-2.5: Console includes top bar, 23-lang RTL selector, 4-screen debugger, mic, and 5 hero utterances."""
    html, _, js_text = _fetch_console_bundle(http_client)
    combined = html + "\n" + js_text
    lower = combined.lower()

    # Top bar essentials
    assert "adb reverse tcp:8000 tcp:8000" in combined, "Missing adb reverse setup command"
    assert "apk" in lower, "Missing APK download slot"
    assert "dir" in lower and ("rtl" in lower or "/api/locales" in combined), (
        "Console must support 23-language selector with RTL dir preview"
    )
    assert "gateway" in lower or "builtin" in lower, "Console must display ModelGateway mode badge"

    # Left panel: 4 debugger screens + browser microphone trigger
    for screen_kw in ("home", "settings", "whatsapp", "upi"):
        assert screen_kw in lower, f"Missing debugger screen reference for {screen_kw!r}"
    assert "flag_secure" in lower or "secure" in lower, "Missing FLAG_SECURE screen reference"
    assert "speechrecognition" in lower or "mic" in lower, "Missing browser microphone trigger"

    # All 5 hero utterances
    hero_utterances = (
        "WhatsApp pe Rahul ko mandir wala photo bhej do",
        "Turn off Wi-Fi and open YouTube",
        "Send this photo",
        "Open NonExistentApp",
        "Noisy input",
    )
    for utt in hero_utterances:
        assert utt in combined, f"Console missing hero utterance {utt!r}"


@pytest.mark.tier1
def test_console_right_panel_telemetry_and_modal(http_client) -> None:
    """T1-2.6: Console includes 9-state FSM tracker, UI JSON, planner log, spatial memory, and Amber modal."""
    html, _, js_text = _fetch_console_bundle(http_client)
    combined = html + "\n" + js_text
    lower = combined.lower()

    for state in ALLOWED_FSM_STATES:
        assert state in combined, f"Console FSM tracker missing state label {state!r}"

    assert "spatial_memory" in combined or "spatial memory" in lower, (
        "Console missing spatial_memory.json live view"
    )
    assert "planner" in lower and "executor" in lower, (
        "Console missing Planner/Executor JSON log panel"
    )
    assert "ui_snapshot" in combined or "compressed ui" in lower, (
        "Console missing compressed UI JSON panel"
    )
    assert "confirm_response" in combined, "Amber modal must wire Confirm/Cancel to confirm_response"
    assert "request_confirmation" in combined, "Console must handle request_confirmation modal"


# ---------------------------------------------------------------------------
# Tier 2 — Boundary, Negative & Corner Cases (5 tests)
# ---------------------------------------------------------------------------


@pytest.mark.tier2
def test_unknown_http_route_returns_404(http_client) -> None:
    """T2-2.1: Unknown HTTP routes cleanly return 404 without crashing."""
    resp = http_client.get("/does-not-exist-e2e")
    assert resp.status_code == 404
    health = http_client.get("/health")
    assert health.status_code == 200


@pytest.mark.tier2
def test_disallowed_http_methods_return_405(http_client) -> None:
    """T2-2.2: Unsupported HTTP methods on /health and /api/locales return 405."""
    r1 = http_client.post("/health")
    r2 = http_client.delete("/api/locales")
    assert r1.status_code == 405
    assert r2.status_code == 405


@pytest.mark.tier2
def test_health_tracks_console_and_android_counts(server_factory) -> None:
    """T2-2.3: /health accurately reflects live connected_android and connected_consoles counts."""
    with server_factory(clean_spatial_memory=True) as srv:
        with srv.client() as client:
            h0 = client.get("/health").json()
            assert h0["connected_android"] is False
            assert h0["connected_consoles"] == 0

            with connect_ws(srv.ws_url) as ws_c1, connect_ws(srv.ws_url) as ws_c2, connect_ws(
                srv.ws_url
            ) as ws_a:
                register_console(ws_c1)
                register_console(ws_c2)
                register_android(ws_a)

                h1 = client.get("/health").json()
                assert h1["connected_android"] is True
                assert h1["connected_consoles"] == 2

            # After all 3 WebSockets close, counts return to baseline
            import time

            deadline = time.monotonic() + 3.0
            h2 = client.get("/health").json()
            while (h2["connected_android"] or h2["connected_consoles"] != 0) and time.monotonic() < deadline:
                time.sleep(0.1)
                h2 = client.get("/health").json()
            assert h2["connected_android"] is False
            assert h2["connected_consoles"] == 0


@pytest.mark.tier2
def test_static_path_traversal_blocked(http_client) -> None:
    """T2-2.4: Path traversal attempts on /static/ never leak server Python files."""
    for bad_path in ("/static/../../config.py", "/static/%2e%2e/main.py", "/static/../schemas.py"):
        resp = http_client.get(bad_path)
        assert resp.status_code in (400, 403, 404), (
            f"Unexpected status {resp.status_code} for {bad_path}"
        )
        assert "HIGH_STAKES_KEYWORDS" not in resp.text
        assert "FastAPI" not in resp.text


@pytest.mark.tier2
def test_console_js_uses_dynamic_ws_host(http_client) -> None:
    """T2-2.5: Console JS derives WebSocket host dynamically from window.location."""
    html, _, js_text = _fetch_console_bundle(http_client)
    combined = html + "\n" + js_text
    assert "location.host" in combined or "window.location" in combined, (
        "Console JS must build WS URL from window.location so localhost/127.0.0.1/LAN all work"
    )
    assert re.search(r"ws://192\.168\.\d+\.\d+", combined) is None, (
        "Console JS must not hardcode a private LAN IP"
    )
