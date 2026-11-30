"""Shared E2E fixtures, opaque-box server/WS harnesses, mock LLM server, and canonical UI snapshots.

Strictly opaque-box: ZERO imports from ``server`` or ``server.*``.
Uses synchronous pytest, httpx.Client, websockets.sync.client (with asyncio fallback),
and Python stdlib only (no pytest-asyncio or pyyaml required).
"""

from __future__ import annotations

import asyncio
import contextlib
import http.server
import json
import os
import queue
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator
from urllib.parse import urlparse

import httpx
import pytest

try:
    from websockets.sync.client import connect as _ws_sync_connect
except ImportError:  # pragma: no cover - fallback for older websockets versions
    _ws_sync_connect = None

try:
    import websockets as _websockets_pkg
except ImportError:  # pragma: no cover
    _websockets_pkg = None


PROJECT_ROOT = Path(__file__).resolve().parent.parent
SERVER_DIR = PROJECT_ROOT / "server"
ANDROID_DIR = PROJECT_ROOT / "android-app"
LOCALES_JSON_PATH = SERVER_DIR / "locales.json"
ANDROID_TRANSLATIONS_PATH = ANDROID_DIR / "app" / "src" / "main" / "assets" / "translations.json"

ALL_23_LOCALES: tuple[str, ...] = (
    "en-IN",
    "as-IN",
    "bn-IN",
    "brx-IN",
    "doi-IN",
    "gu-IN",
    "hi-IN",
    "kn-IN",
    "kok-IN",
    "mai-IN",
    "ml-IN",
    "mni-IN",
    "mr-IN",
    "ne-IN",
    "or-IN",
    "pa-IN",
    "sa-IN",
    "sat-IN",
    "ta-IN",
    "te-IN",
    "ks-IN",
    "sd-IN",
    "ur-IN",
)
RTL_LOCALES: frozenset[str] = frozenset({"ks-IN", "sd-IN", "ur-IN"})
LTR_LOCALES: frozenset[str] = frozenset(ALL_23_LOCALES) - RTL_LOCALES

REQUIRED_37_STRING_KEYS: tuple[str, ...] = (
    "app_title",
    "language_picker_title",
    "accessibility_disclosure",
    "accessibility_enabled",
    "accessibility_disabled",
    "grant_accessibility_btn",
    "server_url_label",
    "connect_btn",
    "disconnect_btn",
    "connected_label",
    "disconnected_label",
    "trigger_btn",
    "volume_up_hint",
    "listening_label",
    "working_label",
    "confirming_label",
    "done",
    "stopped",
    "confirm_btn",
    "cancel_btn",
    "stop_btn",
    "noise_rejected",
    "secure_screen",
    "connection_lost",
    "tts_unavailable_banner",
    "confirm_prompt_template",
    "disambiguate_template",
    "clarify_missing_detail",
    "working_opening",
    "working_tapping",
    "working_typing",
    "working_swiping",
    "error_app_not_found",
    "error_max_steps",
    "error_max_swipes",
    "error_invalid_node",
    "error_generic",
)

HIGH_STAKES_KEYWORDS: tuple[str, ...] = (
    "send",
    "pay",
    "delete",
    "remove",
    "call",
    "dial",
    "buy",
    "order",
    "transfer",
    "confirm payment",
    "uninstall",
)

ALLOWED_FSM_STATES: frozenset[str] = frozenset(
    {
        "IDLE",
        "LISTENING",
        "TRANSCRIBING",
        "PLANNING",
        "EXECUTING",
        "CONFIRMING",
        "VERIFYING",
        "DONE",
        "ERROR",
    }
)

LLM_ENV_VARS_TO_SCRUB: tuple[str, ...] = (
    "LLM_PROVIDER",
    "LLM_BASE_URL",
    "LLM_API_KEY",
    "LLM_MODEL",
    "LLAMACPP_URL",
    "LLAMACPP_BASE_URL",
    "LLAMACPP_MODEL",
    "OPENAI_BASE_URL",
    "OPENAI_API_KEY",
    "OPENAI_MODEL",
    "OPENAI_COMPATIBLE_URL",
    "OPENAI_COMPATIBLE_BASE_URL",
    "OPENAI_COMPATIBLE_API_KEY",
    "MODEL_GATEWAY_URL",
    "API_KEY",
    "SPATIAL_MEMORY_PATH",
)

DEFAULT_INSTALLED_APPS: list[dict[str, str]] = [
    {"package": "com.whatsapp", "label": "WhatsApp"},
    {"package": "com.android.settings", "label": "Settings"},
    {"package": "com.google.android.youtube", "label": "YouTube"},
    {"package": "com.google.android.apps.nbu.paisa.user", "label": "Google Pay"},
]


def pytest_configure(config: pytest.Config) -> None:
    """Register custom tier and environment markers."""
    config.addinivalue_line("markers", "tier1: Tier 1 happy-path feature coverage tests")
    config.addinivalue_line("markers", "tier2: Tier 2 boundary, negative, and corner-case tests")
    config.addinivalue_line("markers", "tier3: Tier 3 cross-feature pairwise combination tests")
    config.addinivalue_line("markers", "tier4: Tier 4 real-world hackathon demo scenarios")
    config.addinivalue_line("markers", "docker: Requires live Docker daemon CLI")
    config.addinivalue_line("markers", "android_gradle: Runs Android Gradle verification build")


def get_free_port() -> int:
    """Bind an ephemeral localhost TCP port and return its number."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def resolve_server_python() -> Path:
    """Return the server virtualenv Python executable when available, else sys.executable."""
    candidates = [
        SERVER_DIR / ".venv" / "Scripts" / "python.exe",
        SERVER_DIR / ".venv" / "bin" / "python",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return Path(sys.executable)


def build_sanitized_env(env_overrides: dict[str, str | None] | None = None) -> dict[str, str]:
    """Create a clean subprocess env with all LLM provider/key vars scrubbed by default."""
    env = os.environ.copy()
    for key in LLM_ENV_VARS_TO_SCRUB:
        env.pop(key, None)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    existing_pp = env.get("PYTHONPATH", "")
    extra_pp = f"{SERVER_DIR}{os.pathsep}{PROJECT_ROOT}"
    env["PYTHONPATH"] = f"{extra_pp}{os.pathsep}{existing_pp}" if existing_pp else extra_pp

    if env_overrides:
        for key, value in env_overrides.items():
            if value is None:
                env.pop(key, None)
            else:
                env[key] = str(value)
    return env


def candidate_spatial_memory_paths() -> list[Path]:
    """Return possible on-disk spatial_memory.json locations in priority order."""
    return [SERVER_DIR / "spatial_memory.json", PROJECT_ROOT / "spatial_memory.json"]


def find_spatial_memory_file() -> Path | None:
    """Return the first existing spatial_memory.json path, or None."""
    for path in candidate_spatial_memory_paths():
        if path.is_file():
            return path
    return None


def read_spatial_memory_data() -> dict[str, Any] | None:
    """Read and parse spatial_memory.json if present on disk."""
    path = find_spatial_memory_file()
    if path is None:
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def load_server_locales() -> dict[str, Any]:
    """Load server/locales.json from disk."""
    return json.loads(LOCALES_JSON_PATH.read_text(encoding="utf-8"))


def _snapshot_files(paths: list[Path]) -> dict[Path, bytes | None]:
    return {p: (p.read_bytes() if p.exists() else None) for p in paths}


def _restore_files(snapshots: dict[Path, bytes | None]) -> None:
    for path, content in snapshots.items():
        if content is None:
            path.unlink(missing_ok=True)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)


@dataclass
class ServerInstance:
    """Handle to a running opaque-box Uvicorn subprocess."""

    port: int
    http_url: str
    ws_url: str
    process: subprocess.Popen[bytes]
    stdout_text: str = ""
    stderr_text: str = ""

    def client(self, timeout: float = 10.0) -> httpx.Client:
        return httpx.Client(base_url=self.http_url, timeout=timeout)


@contextlib.contextmanager
def spawn_server(
    env_overrides: dict[str, str | None] | None = None,
    clean_spatial_memory: bool = True,
    port: int | None = None,
    seed_spatial_memory: dict[str, Any] | None = None,
    startup_timeout: float = 15.0,
) -> Iterator[ServerInstance]:
    """Spawn an isolated Uvicorn server subprocess and clean up on exit."""
    assert (SERVER_DIR / "main.py").is_file(), f"Missing server entrypoint: {SERVER_DIR / 'main.py'}"
    chosen_port = port or get_free_port()
    py_exe = resolve_server_python()
    sm_paths = candidate_spatial_memory_paths()
    snapshots = _snapshot_files(sm_paths)

    if clean_spatial_memory:
        for path in sm_paths:
            path.unlink(missing_ok=True)
    if seed_spatial_memory is not None:
        (SERVER_DIR / "spatial_memory.json").write_text(
            json.dumps(seed_spatial_memory, indent=2), encoding="utf-8"
        )

    env = build_sanitized_env(env_overrides)
    env["PORT"] = str(chosen_port)

    cmd = [
        str(py_exe),
        "-m",
        "uvicorn",
        "main:app",
        "--host",
        "127.0.0.1",
        "--port",
        str(chosen_port),
        "--log-level",
        "warning",
    ]
    proc = subprocess.Popen(
        cmd,
        cwd=str(SERVER_DIR),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    http_url = f"http://127.0.0.1:{chosen_port}"
    ws_url = f"ws://127.0.0.1:{chosen_port}/ws/agent"
    instance = ServerInstance(port=chosen_port, http_url=http_url, ws_url=ws_url, process=proc)

    try:
        deadline = time.monotonic() + startup_timeout
        last_err: str = ""
        with httpx.Client(timeout=0.5) as client:
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    out, err = proc.communicate(timeout=2)
                    raise AssertionError(
                        f"Uvicorn exited prematurely with code {proc.returncode}.\n"
                        f"STDOUT:\n{out.decode('utf-8', errors='replace')}\n"
                        f"STDERR:\n{err.decode('utf-8', errors='replace')}"
                    )
                try:
                    resp = client.get(f"{http_url}/health")
                    if resp.status_code == 200:
                        break
                    last_err = f"HTTP {resp.status_code}: {resp.text}"
                except Exception as exc:  # pragma: no cover - polling
                    last_err = str(exc)
                time.sleep(0.1)
            else:
                proc.terminate()
                out, err = proc.communicate(timeout=3)
                raise AssertionError(
                    f"Server failed to become healthy within {startup_timeout}s ({last_err}).\n"
                    f"STDOUT:\n{out.decode('utf-8', errors='replace')}\n"
                    f"STDERR:\n{err.decode('utf-8', errors='replace')}"
                )
        yield instance
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                out, err = proc.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                out, err = proc.communicate(timeout=3)
        else:
            out, err = proc.communicate()
        instance.stdout_text = out.decode("utf-8", errors="replace")
        instance.stderr_text = err.decode("utf-8", errors="replace")
        _restore_files(snapshots)


@pytest.fixture(scope="session")
def live_server() -> Iterator[ServerInstance]:
    """Session-scoped default built-in server with sanitized zero-key env."""
    with spawn_server(env_overrides=None, clean_spatial_memory=True) as server:
        yield server


@pytest.fixture
def server_factory() -> Callable[..., contextlib.AbstractContextManager[ServerInstance]]:
    """Factory fixture spawning isolated servers with custom env overrides."""
    return spawn_server


@pytest.fixture
def http_client(live_server: ServerInstance) -> Iterator[httpx.Client]:
    """Synchronous HTTP client bound to the session live_server."""
    with live_server.client() as client:
        yield client


# ---------------------------------------------------------------------------
# Local OpenAI-Compatible Mock LLM Server (Opaque-Box Gateway Verification)
# ---------------------------------------------------------------------------


@dataclass
class RecordedLLMRequest:
    path: str
    headers: dict[str, str]
    body: dict[str, Any]
    role: str  # "planner" or "executor"


class MockLLMServer:
    """Thread-safe local HTTP server mimicking OpenAI-compatible chat completions."""

    def __init__(self) -> None:
        self.requests: list[RecordedLLMRequest] = []
        self._lock = threading.Lock()
        self._planner_queue: list[dict[str, Any]] = []
        self._executor_queue: list[dict[str, Any]] = []
        self._custom_handler: Callable[[RecordedLLMRequest], dict[str, Any]] | None = None
        self._default_planner = {"steps": ["open Settings"], "clarify": None}
        self._default_executor = {"action": "done", "id": None, "text": None}

        parent = self

        class _Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def do_GET(self) -> None:  # noqa: N802
                if self.path.rstrip("/") in ("/v1/models", "/models", "/health"):
                    payload = {"object": "list", "data": [{"id": "mock-1b", "object": "model"}]}
                    raw = json.dumps(payload).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                    return
                self.send_response(404)
                self.end_headers()

            def do_POST(self) -> None:  # noqa: N802
                req_path = urlparse(self.path).path.rstrip("/")
                if req_path not in (
                    "/v1/chat/completions",
                    "/chat/completions",
                    "/v1/v1/chat/completions",
                    "/completion",
                ):
                    self.send_response(404)
                    self.end_headers()
                    return

                length = int(self.headers.get("Content-Length", "0"))
                raw_body = self.rfile.read(length) if length > 0 else b"{}"
                try:
                    body = json.loads(raw_body.decode("utf-8"))
                except json.JSONDecodeError:
                    self.send_response(400)
                    self.end_headers()
                    return

                role = parent._classify_request(body)
                rec = RecordedLLMRequest(
                    path=self.path,
                    headers={k.lower(): v for k, v in self.headers.items()},
                    body=body,
                    role=role,
                )
                content_obj = parent._next_response(rec)

                if req_path == "/completion":
                    resp_obj = {"content": json.dumps(content_obj)}
                else:
                    resp_obj = {
                        "id": "chatcmpl-mock-1b",
                        "object": "chat.completion",
                        "model": body.get("model", "mock-1b"),
                        "choices": [
                            {
                                "index": 0,
                                "message": {
                                    "role": "assistant",
                                    "content": json.dumps(content_obj),
                                },
                                "finish_reason": "stop",
                            }
                        ],
                    }

                out = json.dumps(resp_obj).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

        self._httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.port = int(self._httpd.server_address[1])
        self.base_url = f"http://127.0.0.1:{self.port}/v1"
        self.root_url = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)

    @staticmethod
    def _classify_request(body: dict[str, Any]) -> str:
        max_tokens = body.get("max_tokens")
        if max_tokens == 48:
            return "executor"
        if max_tokens == 128:
            return "planner"
        rf = json.dumps(body.get("response_format") or {})
        if '"action"' in rf:
            return "executor"
        if '"steps"' in rf:
            return "planner"
        msgs = json.dumps(body.get("messages") or [])
        if "<ui>" in msgs or "<last_action>" in msgs:
            return "executor"
        return "planner"

    def _next_response(self, rec: RecordedLLMRequest) -> dict[str, Any]:
        with self._lock:
            self.requests.append(rec)
            if self._custom_handler is not None:
                return self._custom_handler(rec)
            if rec.role == "planner":
                if self._planner_queue:
                    return self._planner_queue.pop(0)
                return dict(self._default_planner)
            if self._executor_queue:
                return self._executor_queue.pop(0)
            return dict(self._default_executor)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()
        self._thread.join(timeout=3)

    def reset(self) -> None:
        with self._lock:
            self.requests.clear()
            self._planner_queue.clear()
            self._executor_queue.clear()
            self._custom_handler = None

    def enqueue_planner(self, *responses: dict[str, Any]) -> None:
        with self._lock:
            self._planner_queue.extend(responses)

    def enqueue_executor(self, *responses: dict[str, Any]) -> None:
        with self._lock:
            self._executor_queue.extend(responses)

    def set_handler(self, handler: Callable[[RecordedLLMRequest], dict[str, Any]]) -> None:
        with self._lock:
            self._custom_handler = handler

    def openai_env(self, api_key: str = "test-e2e-key") -> dict[str, str]:
        """Return standard OpenAI-compatible env vars pointing to this mock."""
        return {
            "LLM_PROVIDER": "openai_compatible",
            "LLM_BASE_URL": self.base_url,
            "LLM_API_KEY": api_key,
            "OPENAI_BASE_URL": self.base_url,
            "OPENAI_API_KEY": api_key,
            "OPENAI_COMPATIBLE_URL": self.base_url,
            "OPENAI_COMPATIBLE_BASE_URL": self.base_url,
            "OPENAI_COMPATIBLE_API_KEY": api_key,
        }


@pytest.fixture
def mock_llm_server() -> Iterator[MockLLMServer]:
    """Function-scoped OpenAI-compatible HTTP mock server."""
    srv = MockLLMServer()
    srv.start()
    try:
        yield srv
    finally:
        srv.stop()


# ---------------------------------------------------------------------------
# Synchronous WebSocket Client & Fallback Wrapper
# ---------------------------------------------------------------------------


class _AsyncWsAdapter:
    """Synchronous WebSocket adapter if websockets.sync.client is unavailable."""

    def __init__(self, url: str, open_timeout: float = 5.0) -> None:
        if _websockets_pkg is None:
            raise RuntimeError("websockets package is not installed")
        self._url = url
        self._in_q: queue.Queue[Any] = queue.Queue()
        self._ready = threading.Event()
        self._err: BaseException | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._ws: Any = None
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        if not self._ready.wait(timeout=open_timeout):
            raise TimeoutError(f"Timed out connecting WS to {url}")
        if self._err is not None:
            raise self._err

    def _run(self) -> None:
        async def _driver() -> None:
            async with _websockets_pkg.connect(self._url) as ws:
                self._ws = ws
                self._ready.set()
                try:
                    async for msg in ws:
                        self._in_q.put(msg)
                except Exception as exc:  # pragma: no cover
                    self._in_q.put(exc)

        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(_driver())
        except BaseException as exc:
            self._err = exc
            self._ready.set()
            self._in_q.put(exc)
        finally:
            self._loop.close()

    def send(self, data: str | bytes) -> None:
        assert self._loop is not None and self._ws is not None
        fut = asyncio.run_coroutine_threadsafe(self._ws.send(data), self._loop)
        fut.result(timeout=5.0)

    def recv(self, timeout: float | None = None) -> Any:
        item = self._in_q.get(timeout=timeout)
        if isinstance(item, BaseException):
            raise item
        return item

    def close(self) -> None:
        if self._loop is not None and self._ws is not None:
            try:
                fut = asyncio.run_coroutine_threadsafe(self._ws.close(), self._loop)
                fut.result(timeout=2.0)
            except Exception:
                pass
        self._thread.join(timeout=2.0)


@contextlib.contextmanager
def connect_ws(ws_url: str, open_timeout: float = 5.0) -> Iterator[Any]:
    """Open a synchronous WebSocket connection to /ws/agent."""
    if _ws_sync_connect is not None:
        with _ws_sync_connect(ws_url, open_timeout=open_timeout, close_timeout=2.0) as ws:
            yield ws
        return

    adapter = _AsyncWsAdapter(ws_url, open_timeout=open_timeout)
    try:
        yield adapter
    finally:
        adapter.close()


def send_json(ws: Any, payload: dict[str, Any]) -> None:
    """Serialize payload as JSON and send over WebSocket."""
    ws.send(json.dumps(payload, ensure_ascii=False))


def recv_json(ws: Any, timeout: float = 5.0) -> dict[str, Any]:
    """Receive one JSON object frame from WebSocket."""
    raw = ws.recv(timeout=timeout)
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8")
    return json.loads(raw)


def drain_messages(ws: Any, quiet_window: float = 0.25) -> list[dict[str, Any]]:
    """Drain any currently queued WS JSON frames until quiet_window elapses."""
    msgs: list[dict[str, Any]] = []
    while True:
        try:
            msgs.append(recv_json(ws, timeout=quiet_window))
        except TimeoutError:
            break
        except Exception as exc:
            if "timed out" in str(exc).lower() or "empty" in type(exc).__name__.lower():
                break
            raise
    return msgs


def recv_until(
    ws: Any,
    predicate: Callable[[dict[str, Any]], bool],
    timeout: float = 6.0,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Read WS frames until predicate(msg) is True; return (matched_msg, all_frames)."""
    deadline = time.monotonic() + timeout
    frames: list[dict[str, Any]] = []
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError(
                f"Timed out after {timeout}s waiting for WS condition. "
                f"Received {len(frames)} frames: {frames}"
            )
        try:
            msg = recv_json(ws, timeout=remaining)
        except Exception as exc:
            raise TimeoutError(
                f"WS recv failed ({exc!r}) while waiting for condition. "
                f"Received {len(frames)} frames: {frames}"
            ) from exc
        frames.append(msg)
        if predicate(msg):
            return msg, frames


def register_android(
    ws: Any,
    locale: str = "en-IN",
    installed_apps: list[dict[str, str]] | None = None,
    device_name: str = "Pixel-E2E",
) -> list[dict[str, Any]]:
    """Register an Android WebSocket client and consume initial state frames."""
    send_json(
        ws,
        {
            "type": "register_client",
            "client_type": "android",
            "locale": locale,
            "device_name": device_name,
            "installed_apps": installed_apps if installed_apps is not None else list(DEFAULT_INSTALLED_APPS),
        },
    )
    return drain_messages(ws, quiet_window=0.25)


def register_console(ws: Any, locale: str = "en-IN") -> list[dict[str, Any]]:
    """Register a Control Console WebSocket client and consume initial state frames."""
    send_json(
        ws,
        {
            "type": "register_client",
            "client_type": "console",
            "locale": locale,
        },
    )
    return drain_messages(ws, quiet_window=0.25)


def extract_fsm_states(frames: list[dict[str, Any]]) -> list[str]:
    """Collect observed FSM states from state_update frames (and fsm_history if present)."""
    states: list[str] = []
    for frame in frames:
        if frame.get("type") == "state_update":
            st = frame.get("state")
            if isinstance(st, str):
                states.append(st)
    return states


def drive_android_command(
    ws: Any,
    voice_text: str,
    screen_provider: Callable[[dict[str, Any] | None, int], dict[str, Any]],
    confidence: float = 0.92,
    duration_ms: int = 1200,
    locale: str | None = None,
    initial_snapshot: dict[str, Any] | None = None,
    auto_approve_confirm: bool | None = None,
    clarify_reply: str | None = None,
    max_turns: int = 80,
    timeout_per_frame: float = 5.0,
    raise_on_timeout: bool = True,
) -> list[dict[str, Any]]:
    """Drive a voice command loop over WS, responding to actions/clarify/confirmations."""
    if initial_snapshot is not None:
        send_json(ws, initial_snapshot)

    cmd: dict[str, Any] = {
        "type": "voice_command",
        "text": voice_text,
        "confidence": confidence,
        "duration_ms": duration_ms,
    }
    if locale is not None:
        cmd["locale"] = locale
    send_json(ws, cmd)

    frames: list[dict[str, Any]] = []
    action_count = 0
    clarify_sent = False
    saw_exec_done = False
    idle_after_terminal = False

    for _ in range(max_turns):
        read_timeout = min(timeout_per_frame, 0.5) if saw_exec_done else timeout_per_frame
        try:
            msg = recv_json(ws, timeout=read_timeout)
        except TimeoutError as exc:
            if saw_exec_done:
                break
            if raise_on_timeout:
                raise TimeoutError(
                    f"Timed out after {read_timeout}s waiting for WS frame in drive_android_command "
                    f"(voice_text={voice_text!r}, received={len(frames)} frames): {frames}"
                ) from exc
            break
        except Exception as exc:
            if "timed out" in str(exc).lower() or "empty" in type(exc).__name__.lower():
                if saw_exec_done:
                    break
                if raise_on_timeout:
                    raise TimeoutError(
                        f"Timed out waiting for WS frame in drive_android_command "
                        f"({exc!r}, voice_text={voice_text!r}, received={len(frames)} frames): {frames}"
                    ) from exc
                break
            raise
        frames.append(msg)
        mtype = msg.get("type")

        if mtype == "execute_action":
            action = msg.get("action")
            if action == "done":
                saw_exec_done = True
                continue
            action_count += 1
            snap = screen_provider(msg, action_count)
            send_json(ws, snap)
        elif mtype == "request_confirmation":
            if auto_approve_confirm is not None:
                send_json(ws, {"type": "confirm_response", "approved": auto_approve_confirm})
            else:
                break
        elif mtype == "clarify_prompt":
            if clarify_reply is not None and not clarify_sent:
                clarify_sent = True
                send_json(
                    ws,
                    {
                        "type": "voice_command",
                        "text": clarify_reply,
                        "confidence": 0.95,
                        "duration_ms": 1100,
                    },
                )
            else:
                break
        elif mtype in ("done", "error"):
            idle_after_terminal = True
            # Collect immediate trailing IDLE state_update if emitted
            frames.extend(drain_messages(ws, quiet_window=0.2))
            break
        elif mtype == "state_update" and msg.get("state") == "IDLE" and saw_exec_done:
            idle_after_terminal = True
            frames.extend(drain_messages(ws, quiet_window=0.15))
            break

    if not idle_after_terminal and not saw_exec_done:
        frames.extend(drain_messages(ws, quiet_window=0.15))
    return frames


# ---------------------------------------------------------------------------
# Canonical 4-Screen UI Snapshot Builders
# ---------------------------------------------------------------------------


def _node(
    node_id: int,
    label: str,
    node_type: str = "button",
    clickable: bool = True,
    editable: bool = False,
    state: str | None = None,
) -> dict[str, Any]:
    return {
        "id": node_id,
        "label": label,
        "type": node_type,
        "clickable": clickable,
        "editable": editable,
        "state": state,
    }


def home_screen_snapshot(
    installed_apps: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    return {
        "type": "ui_snapshot",
        "package_name": "com.android.launcher3",
        "screen_name": "HomeScreen",
        "secure_screen": False,
        "nodes": [
            _node(1, "Phone"),
            _node(2, "Messages"),
            _node(3, "Settings"),
            _node(4, "WhatsApp"),
        ],
        "installed_apps": installed_apps if installed_apps is not None else list(DEFAULT_INSTALLED_APPS),
    }


def launcher_drawer_snapshot(
    apps: list[str] | None = None,
    installed_apps: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    labels = apps if apps is not None else ["Camera", "Clock", "Settings", "WhatsApp", "YouTube"]
    return {
        "type": "ui_snapshot",
        "package_name": "com.android.launcher3",
        "screen_name": "AppDrawer",
        "secure_screen": False,
        "nodes": [_node(i + 1, lbl) for i, lbl in enumerate(labels)],
        "installed_apps": installed_apps if installed_apps is not None else list(DEFAULT_INSTALLED_APPS),
    }


def settings_screen_snapshot(
    wifi_on: bool = True,
    installed_apps: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    return {
        "type": "ui_snapshot",
        "package_name": "com.android.settings",
        "screen_name": "Settings",
        "secure_screen": False,
        "nodes": [
            _node(1, "Wi-Fi", node_type="switch", clickable=True, state="on" if wifi_on else "off"),
            _node(2, "Bluetooth", node_type="switch", clickable=True, state="off"),
            _node(3, "Display", node_type="item", clickable=True),
            _node(4, "Sound & vibration", node_type="item", clickable=True),
        ],
        "installed_apps": installed_apps if installed_apps is not None else list(DEFAULT_INSTALLED_APPS),
    }


def whatsapp_contacts_snapshot(
    contacts: list[str] | None = None,
    installed_apps: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    names = contacts if contacts is not None else ["Rahul Sharma", "Rahul Verma", "Mom", "Office Group"]
    return {
        "type": "ui_snapshot",
        "package_name": "com.whatsapp",
        "screen_name": "WhatsAppContacts",
        "secure_screen": False,
        "nodes": [_node(i + 1, name, node_type="contact_row") for i, name in enumerate(names)],
        "installed_apps": installed_apps if installed_apps is not None else list(DEFAULT_INSTALLED_APPS),
    }


def whatsapp_chat_gallery_snapshot(
    stage: str = "chat",
    installed_apps: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    if stage == "chat":
        nodes = [
            _node(1, "Attach", node_type="button"),
            _node(2, "Gallery", node_type="button"),
            _node(3, "Message input", node_type="edit_text", clickable=True, editable=True),
            _node(4, "Camera", node_type="button"),
        ]
    elif stage == "gallery":
        nodes = [
            _node(1, "mandir photo", node_type="image"),
            _node(2, "sunset photo", node_type="image"),
            _node(3, "Cancel", node_type="button"),
        ]
    else:  # "send_preview"
        nodes = [
            _node(1, "mandir photo preview", node_type="image", clickable=False),
            _node(2, "Add a caption", node_type="edit_text", clickable=True, editable=True),
            _node(3, "Send", node_type="button"),
        ]
    return {
        "type": "ui_snapshot",
        "package_name": "com.whatsapp",
        "screen_name": f"WhatsApp_{stage}",
        "secure_screen": False,
        "nodes": nodes,
        "installed_apps": installed_apps if installed_apps is not None else list(DEFAULT_INSTALLED_APPS),
    }


def youtube_home_snapshot(
    installed_apps: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    return {
        "type": "ui_snapshot",
        "package_name": "com.google.android.youtube",
        "screen_name": "YouTubeHome",
        "secure_screen": False,
        "nodes": [
            _node(1, "Search", node_type="button"),
            _node(2, "Home", node_type="tab"),
            _node(3, "Subscriptions", node_type="tab"),
        ],
        "installed_apps": installed_apps if installed_apps is not None else list(DEFAULT_INSTALLED_APPS),
    }


def upi_secure_snapshot(
    secure_screen: bool = True,
    with_nodes: bool = False,
    installed_apps: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    nodes = (
        [_node(1, "Enter UPI PIN", node_type="edit_text", editable=True), _node(2, "Confirm Payment")]
        if with_nodes
        else []
    )
    return {
        "type": "ui_snapshot",
        "package_name": "com.google.android.apps.nbu.paisa.user",
        "screen_name": "UpiPinEntry",
        "secure_screen": secure_screen,
        "nodes": nodes,
        "installed_apps": installed_apps if installed_apps is not None else list(DEFAULT_INSTALLED_APPS),
    }


# ---------------------------------------------------------------------------
# Windows Android SDK & Gradle Discovery
# ---------------------------------------------------------------------------


def find_gradle_and_env() -> tuple[list[str], dict[str, str]]:
    """Locate Gradle executable and inject ANDROID_HOME / JAVA_HOME for Windows builds."""
    env = os.environ.copy()
    local_app_data = os.environ.get("LOCALAPPDATA", "")
    sdk_candidates = [
        os.environ.get("ANDROID_HOME"),
        os.environ.get("ANDROID_SDK_ROOT"),
        str(Path(local_app_data) / "Android" / "Sdk") if local_app_data else None,
        str(Path.home() / "AppData" / "Local" / "Android" / "Sdk"),
    ]
    sdk_dir = next((c for c in sdk_candidates if c and Path(c).is_dir()), None)
    assert sdk_dir is not None, (
        "Android SDK directory not found. Checked ANDROID_HOME, ANDROID_SDK_ROOT, "
        "and %LOCALAPPDATA%\\Android\\Sdk."
    )
    env["ANDROID_HOME"] = sdk_dir
    env["ANDROID_SDK_ROOT"] = sdk_dir

    if not env.get("JAVA_HOME"):
        jdk_candidates = [
            Path("C:/Program Files/Microsoft/jdk-21.0.12.101-hotspot"),
            Path("C:/Program Files/Android/Android Studio/jbr"),
        ]
        for jdk in jdk_candidates:
            if jdk.is_dir():
                env["JAVA_HOME"] = str(jdk)
                break

    wrapper_jar = ANDROID_DIR / "gradle" / "wrapper" / "gradle-wrapper.jar"
    gradlew_bat = ANDROID_DIR / "gradlew.bat"
    gradlew_sh = ANDROID_DIR / "gradlew"

    gradle_exe: str | None = None
    if os.name == "nt":
        if gradlew_bat.is_file() and wrapper_jar.is_file():
            gradle_exe = str(gradlew_bat)
        elif shutil.which("gradle"):
            gradle_exe = shutil.which("gradle")
        else:
            cached = sorted(
                Path.home().glob(".gradle/wrapper/dists/gradle-8.14.3-*/*/gradle-8.14.3/bin/gradle.bat")
            )
            if cached:
                gradle_exe = str(cached[0])
        assert gradle_exe is not None, (
            "No Gradle executable found (gradlew.bat needs gradle-wrapper.jar, or gradle on PATH, "
            "or cached gradle-8.14.3)."
        )
        return ["cmd", "/c", gradle_exe], env

    if gradlew_sh.is_file() and wrapper_jar.is_file():
        gradle_exe = str(gradlew_sh)
    elif shutil.which("gradle"):
        gradle_exe = shutil.which("gradle")
    else:
        cached = sorted(
            Path.home().glob(".gradle/wrapper/dists/gradle-8.14.3-*/*/gradle-8.14.3/bin/gradle")
        )
        if cached:
            gradle_exe = str(cached[0])
    assert gradle_exe is not None, "No Gradle executable found on POSIX host."
    return [gradle_exe], env
