from __future__ import annotations

import asyncio
import json
import logging
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError

# Filter noisy polling logs so console remains clean and readable
class HealthCheckFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        return "/health" not in record.getMessage()

logging.getLogger("uvicorn.access").addFilter(HealthCheckFilter())

logger = logging.getLogger("voice_agent")
if not logger.handlers:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S"))
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import config
from config import Settings
from model_gateway import ModelGateway
from schemas import (
    ErrorEvent,
    ExecuteActionEvent,
    ServerEvent,
    StateUpdateEvent,
    parse_client_event,
)
from spatial_memory import SpatialMemory
from state_machine import VoiceAgentStateMachine
from voice_pipeline import VoicePipeline

_FALLBACK_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Voice Agent Control Console</title>
  <style>
    body {
      margin: 0;
      font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
      background: #0d1117;
      color: #e6edf3;
      display: flex;
      align-items: center;
      justify-content: center;
      min-height: 100vh;
    }
    .card {
      max-width: 640px;
      background: #161b22;
      border: 1px solid #30363d;
      border-radius: 12px;
      padding: 28px;
      box-shadow: 0 8px 24px rgba(0, 0, 0, 0.35);
    }
    h1 { margin-top: 0; font-size: 1.4rem; color: #58a6ff; }
    p { line-height: 1.5; color: #8b949e; }
    code {
      background: #0d1117;
      border: 1px solid #30363d;
      padding: 2px 6px;
      border-radius: 6px;
      color: #e6edf3;
    }
    a { color: #58a6ff; text-decoration: none; margin-right: 16px; }
    a:hover { text-decoration: underline; }
  </style>
</head>
<body>
  <div class="card">
    <h1>Voice Agent Server Ready</h1>
    <p>The M2 FastAPI &amp; WebSocket engine is running. The M3 Control Console static UI (<code>server/static/index.html</code>) is pending.</p>
    <p>WebSocket endpoint: <code>WS /ws/agent</code></p>
    <p>
      <a href="/health">/health</a>
      <a href="/api/locales">/api/locales</a>
    </p>
  </div>
</body>
</html>
"""


@dataclass
class ClientConnection:
    websocket: WebSocket
    client_type: str | None = None
    locale: str = config.DEFAULT_LOCALE


class ConnectionHub:
    """Manages active Android and Control Console WebSocket connections."""

    def __init__(self) -> None:
        self.clients: dict[WebSocket, ClientConnection] = {}
        self.lock = asyncio.Lock()

    @property
    def android_clients(self) -> list[WebSocket]:
        return [
            ws for ws, info in self.clients.items() if info.client_type == "android"
        ]

    @property
    def console_clients(self) -> list[WebSocket]:
        return [
            ws for ws, info in self.clients.items() if info.client_type == "console"
        ]

    @property
    def android_connected(self) -> bool:
        return len(self.android_clients) > 0

    @property
    def console_count(self) -> int:
        return len(self.console_clients)

    def register_ws(self, ws: WebSocket) -> None:
        self.clients[ws] = ClientConnection(websocket=ws)

    def update_client(
        self,
        ws: WebSocket,
        *,
        client_type: str | None = None,
        locale: str | None = None,
    ) -> None:
        info = self.clients.get(ws)
        if info is None:
            info = ClientConnection(websocket=ws)
            self.clients[ws] = info
        if client_type is not None:
            info.client_type = client_type
        if locale is not None:
            info.locale = locale

    def unregister_ws(self, ws: WebSocket) -> bool:
        info = self.clients.pop(ws, None)
        return info is not None and info.client_type == "android"

    async def _safe_send(self, ws: WebSocket, payload: dict[str, Any]) -> None:
        try:
            await ws.send_json(payload)
        except Exception:
            pass

    async def broadcast_state(self, event: StateUpdateEvent) -> None:
        payload = event.model_dump()
        for ws in list(self.clients.keys()):
            await self._safe_send(ws, payload)

    async def dispatch_events(
        self,
        events: list[ServerEvent],
        sender_ws: WebSocket,
    ) -> None:
        android_list = self.android_clients
        target_ws = android_list[-1] if android_list else sender_ws
        consoles = self.console_clients

        for ev in events:
            payload = ev.model_dump()
            if isinstance(ev, StateUpdateEvent):
                logger.info("[FSM State] -> %s (msg: '%s')", ev.state, ev.message or "")
                await self.broadcast_state(ev)
                continue

            if isinstance(ev, ExecuteActionEvent):
                logger.info(
                    "[Action] %s | id=%s | text='%s' | pkg=%s",
                    ev.action,
                    ev.id,
                    ev.text or "",
                    ev.package_name or "",
                )
                await self._safe_send(target_ws, payload)
                continue

            # clarify_prompt, request_confirmation, speak_and_show, done, error:
            # send to active target and mirror to connected console clients (deduped)
            logger.info("[Server Event] %s: %s", ev.type, getattr(ev, "message", getattr(ev, "prompt", "")))
            sent_to: set[int] = set()
            await self._safe_send(target_ws, payload)
            sent_to.add(id(target_ws))
            for console_ws in consoles:
                if id(console_ws) not in sent_to:
                    await self._safe_send(console_ws, payload)
                    sent_to.add(id(console_ws))


def create_app(
    settings_override: Settings | None = None,
    *,
    gateway: ModelGateway | None = None,
) -> FastAPI:
    app_settings = settings_override or config.Settings.from_env()
    spatial_memory = SpatialMemory(path=app_settings.spatial_memory_path, settings=app_settings)
    voice_pipeline = VoicePipeline(settings=app_settings, locales_path=app_settings.locales_path)
    model_gateway = gateway or ModelGateway(settings=app_settings)
    fsm = VoiceAgentStateMachine(
        gateway=model_gateway,
        voice=voice_pipeline,
        spatial_memory=spatial_memory,
        settings=app_settings,
    )
    hub = ConnectionHub()

    app = FastAPI(title="Voice Agent Server", version="0.1.0")
    app.state.settings = app_settings
    app.state.spatial_memory = spatial_memory
    app.state.voice_pipeline = voice_pipeline
    app.state.model_gateway = model_gateway
    app.state.fsm = fsm
    app.state.hub = hub

    static_dir = BASE_DIR / "static"
    if static_dir.is_dir():
        app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    @app.get("/", response_class=HTMLResponse)
    async def root() -> Any:
        index_file = static_dir / "index.html"
        if index_file.is_file():
            return FileResponse(str(index_file), media_type="text/html")
        return HTMLResponse(content=_FALLBACK_HTML, status_code=200)

    @app.get("/app-debug.apk")
    @app.get("/download-apk")
    async def download_apk() -> Any:
        apk_candidates = [
            BASE_DIR.parent / "android-app" / "app" / "build" / "outputs" / "apk" / "debug" / "app-debug.apk",
            BASE_DIR / "app-debug.apk",
        ]
        for c in apk_candidates:
            if c.is_file():
                return FileResponse(
                    str(c),
                    media_type="application/vnd.android.package-archive",
                    filename="app-debug.apk",
                )
        raise HTTPException(status_code=404, detail="APK not found")

    @app.get("/health")
    async def health() -> JSONResponse:
        gw = model_gateway.status()
        return JSONResponse(
            content={
                "status": "ok",
                "llm_provider": gw["provider"],
                "gateway_configured": gw["configured"],
                "gateway_notice": gw["notice"],
                "default_locale": app_settings.default_locale,
                "connected_android": hub.android_connected,
                "connected_consoles": hub.console_count,
            }
        )

    @app.get("/api/locales")
    async def get_locales() -> JSONResponse:
        return JSONResponse(content=voice_pipeline.locales_payload)

    @app.websocket("/ws/agent")
    async def ws_agent(websocket: WebSocket) -> None:
        await websocket.accept()
        hub.register_ws(websocket)
        logger.info("[WS Connected] %s", websocket.client)
        async with hub.lock:
            fsm.android_connected = hub.android_connected
            await websocket.send_json(fsm.build_state_update().model_dump())

        try:
            while True:
                raw_text = await websocket.receive_text()
                try:
                    raw_data = json.loads(raw_text)
                    if not isinstance(raw_data, dict):
                        raise ValueError("WebSocket message must be a JSON object.")
                    client_event = parse_client_event(raw_data)
                except (json.JSONDecodeError, ValidationError, ValueError) as exc:
                    logger.warning("[WS Invalid Event] %s", exc)
                    err = ErrorEvent(code="invalid_event", message=f"Invalid event payload: {exc}")
                    await websocket.send_json(err.model_dump())
                    continue

                async with hub.lock:
                    if client_event.type == "register_client":
                        hub.update_client(
                            websocket,
                            client_type=client_event.client_type,
                            locale=client_event.locale,
                        )
                        fsm.android_connected = hub.android_connected
                        logger.info(
                            "[Client Registered] %s | device=%s | locale=%s | apps=%d",
                            client_event.client_type,
                            client_event.device_name,
                            client_event.locale,
                            len(client_event.installed_apps or []),
                        )
                    elif client_event.type == "voice_command":
                        logger.info(
                            "[Voice Command] '%s' (conf=%.2f, dur=%dms, loc=%s)",
                            client_event.text,
                            client_event.confidence,
                            client_event.duration_ms,
                            client_event.locale,
                        )
                    elif client_event.type == "ui_snapshot":
                        logger.info(
                            "[UI Snapshot] screen=%s | pkg=%s | nodes=%d | secure=%s",
                            client_event.screen_name,
                            client_event.package_name,
                            len(client_event.nodes),
                            client_event.secure_screen,
                        )
                    elif client_event.type == "set_locale":
                        hub.update_client(websocket, locale=client_event.locale)
                        logger.info("[Set Locale] %s", client_event.locale)

                    server_events = await fsm.handle_event(client_event)
                    await hub.dispatch_events(server_events, websocket)
        except WebSocketDisconnect:
            logger.info("[WS Disconnected] %s", websocket.client)
        finally:
            async with hub.lock:
                was_android = hub.unregister_ws(websocket)
                fsm.android_connected = hub.android_connected
                if was_android:
                    logger.info("[Client Disconnected] Resetting state machine to IDLE")
                    fsm._reset_execution_state(clear_clarification=True)
                    fsm._transition("IDLE")
                    await hub.broadcast_state(
                        fsm.build_state_update(message="Android client disconnected")
                    )

    return app


app = create_app()
