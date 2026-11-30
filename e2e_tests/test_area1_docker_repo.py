"""Area 1: Docker, Environment, Repository Layout & Documentation E2E Tests.

Covers ORIGINAL_REQUEST.md §R1 and PROJECT.md Features #1 & #2.
Tier 1 (6 tests) + Tier 2 (5 tests) = 11 tests.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import httpx
import pytest

from conftest import ANDROID_DIR, PROJECT_ROOT, SERVER_DIR, get_free_port, spawn_server


# ---------------------------------------------------------------------------
# Tier 1 — Happy-Path Feature Coverage (6 tests)
# ---------------------------------------------------------------------------


@pytest.mark.tier1
def test_compose_uses_var_defaults_no_env_file() -> None:
    """T1-1.1: docker-compose.yml exposes 8000:8000, uses ${VAR:-default}, never env_file."""
    compose_path = PROJECT_ROOT / "docker-compose.yml"
    assert compose_path.is_file(), f"Missing {compose_path}"
    text = compose_path.read_text(encoding="utf-8")

    assert re.search(r"env_file\s*:", text) is None, "docker-compose.yml must NEVER use env_file"
    assert re.search(r"8000\s*:\s*8000", text), "docker-compose.yml must map port 8000:8000"
    assert re.search(r"\$\{LLM_PROVIDER:-[^}]+\}", text), (
        "docker-compose.yml must use ${LLM_PROVIDER:-default} syntax in environment:"
    )
    assert re.search(r"environment\s*:", text), "docker-compose.yml must declare environment:"


@pytest.mark.tier1
def test_env_example_placeholders_no_secrets() -> None:
    """T1-1.2: .env.example defines placeholder vars with no secrets; .env is absent."""
    env_example = PROJECT_ROOT / ".env.example"
    assert env_example.is_file(), f"Missing {env_example}"
    assert not (PROJECT_ROOT / ".env").exists(), "Real .env must not be committed in repo root"
    assert not (SERVER_DIR / ".env").exists(), "Real .env must not be committed in server/"

    text = env_example.read_text(encoding="utf-8")
    assert "LLM_PROVIDER" in text, ".env.example must define LLM_PROVIDER placeholder"
    assert re.search(r"(BASE_URL|LLAMACPP_URL|OPENAI_.*URL)", text), (
        ".env.example must define placeholder URL env var"
    )
    assert re.search(r"(API_KEY|LLM_API_KEY)", text), (
        ".env.example must define placeholder API_KEY env var"
    )
    # Guard against accidentally committed real OpenAI/Anthropic/Google keys
    assert re.search(r"sk-[A-Za-z0-9]{20,}", text) is None, "Real secret key detected in .env.example"
    assert re.search(r"AIza[0-9A-Za-z\-_]{30,}", text) is None, "Real Google key detected in .env.example"


@pytest.mark.tier1
def test_server_dockerfile_slim_no_model_weights() -> None:
    """T1-1.3: server/Dockerfile uses python:3.11-slim, installs requirements, no model downloads."""
    dockerfile = SERVER_DIR / "Dockerfile"
    assert dockerfile.is_file(), f"Missing {dockerfile}"
    text = dockerfile.read_text(encoding="utf-8")
    lower = text.lower()

    assert re.search(r"FROM\s+python:3\.11-slim", text), "Dockerfile must use python:3.11-slim"
    assert "requirements.txt" in text, "Dockerfile must install server/requirements.txt"
    assert "8000" in text and "uvicorn" in lower, "Dockerfile must run uvicorn on port 8000"

    forbidden_weight_markers = (
        ".gguf",
        "hf_hub_download",
        "huggingface.co/",
        "ollama pull",
        "snapshot_download",
    )
    for marker in forbidden_weight_markers:
        assert marker not in lower, f"Dockerfile must not download model weights ({marker!r})"


@pytest.mark.tier1
def test_server_requirements_complete() -> None:
    """T1-1.4: server/requirements.txt includes all 7 required Python packages."""
    req_path = SERVER_DIR / "requirements.txt"
    assert req_path.is_file(), f"Missing {req_path}"
    lines = [
        ln.strip().lower()
        for ln in req_path.read_text(encoding="utf-8").splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ]
    joined = "\n".join(lines)
    required_pkgs = ("fastapi", "uvicorn", "websockets", "pydantic", "rapidfuzz", "httpx", "pytest")
    for pkg in required_pkgs:
        assert re.search(rf"(^|\n){re.escape(pkg)}(\[|=|<|>|!|~|\s|$)", joined), (
            f"server/requirements.txt missing required package {pkg!r}"
        )


@pytest.mark.tier1
def test_readme_documents_all_workflows() -> None:
    """T1-1.5: README.md documents Docker startup, APK build, adb reverse, and llamacpp."""
    readme = PROJECT_ROOT / "README.md"
    assert readme.is_file(), f"Missing {readme}"
    text = readme.read_text(encoding="utf-8")
    lower = text.lower()

    assert "docker compose up --build" in lower or "docker-compose up --build" in lower, (
        "README.md must document one-command Docker startup"
    )
    assert "android studio" in lower and "apk" in lower, (
        "README.md must document building/installing the Android APK in Android Studio"
    )
    assert "adb reverse tcp:8000 tcp:8000" in text, (
        "README.md must document USB bridging via adb reverse tcp:8000 tcp:8000"
    )
    assert "LLM_PROVIDER=llamacpp" in text and "gguf" in lower, (
        "README.md must document switching LLM_PROVIDER=llamacpp for local 1B GGUF inference"
    )


@pytest.mark.tier1
def test_zero_env_server_startup() -> None:
    """T1-1.6: Zero-.env startup works via Docker (if daemon running) or Python FastAPI fallback."""
    assert not (PROJECT_ROOT / ".env").exists(), "Repo must not require .env"
    docker_bin = shutil.which("docker")
    if docker_bin is not None:
        info = subprocess.run([docker_bin, "info"], capture_output=True, text=True, timeout=15)
        if info.returncode == 0:
            up = subprocess.run(
                [docker_bin, "compose", "up", "--build", "-d"],
                cwd=str(PROJECT_ROOT),
                capture_output=True,
                text=True,
                timeout=180,
            )
            try:
                assert up.returncode == 0, f"docker compose up failed: {up.stderr}"
                with httpx.Client(timeout=5.0) as client:
                    health = client.get("http://127.0.0.1:8000/health")
                    root = client.get("http://127.0.0.1:8000/")
                assert health.status_code == 200
                assert health.json()["status"] == "ok"
                assert root.status_code == 200 and "<html" in root.text.lower()
                return
            finally:
                subprocess.run(
                    [docker_bin, "compose", "down"],
                    cwd=str(PROJECT_ROOT),
                    capture_output=True,
                    timeout=30,
                )

    # Explicit fallback per ORIGINAL_REQUEST.md:51 when Docker daemon is unavailable
    with spawn_server(env_overrides=None, clean_spatial_memory=True) as srv:
        with srv.client() as client:
            health = client.get("/health")
            root = client.get("/")
            locales = client.get("/api/locales")
        assert health.status_code == 200
        assert health.json()["status"] == "ok"
        assert root.status_code == 200 and "text/html" in root.headers.get("content-type", "")
        assert locales.status_code == 200 and len(locales.json().get("locales", {})) == 23


# ---------------------------------------------------------------------------
# Tier 2 — Boundary, Negative & Corner Cases (5 tests)
# ---------------------------------------------------------------------------


@pytest.mark.tier2
def test_startup_with_all_llm_env_vars_unset(server_factory) -> None:
    """T2-1.1: Scrubbing all LLM env vars still boots builtin gateway cleanly with no tracebacks."""
    with server_factory(env_overrides=None, clean_spatial_memory=True) as srv:
        with srv.client() as client:
            resp = client.get("/health")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "ok"
        assert data["llm_provider"] == "builtin"
        assert data["gateway_configured"] is True
    assert "Traceback (most recent call last)" not in srv.stderr_text


@pytest.mark.tier2
def test_dockerignore_gitignore_exclude_secrets_and_artifacts() -> None:
    """T2-1.2: .dockerignore and .gitignore exclude secrets, venvs, runtime state, and build outputs."""
    dockerignore = PROJECT_ROOT / ".dockerignore"
    gitignore = PROJECT_ROOT / ".gitignore"
    assert dockerignore.is_file(), f"Missing {dockerignore}"
    assert gitignore.is_file(), f"Missing {gitignore}"

    di_text = dockerignore.read_text(encoding="utf-8")
    gi_text = gitignore.read_text(encoding="utf-8")

    for pattern in (".env", ".venv", "__pycache__", "spatial_memory.json"):
        assert pattern in di_text, f".dockerignore missing exclusion for {pattern!r}"
        assert pattern in gi_text, f".gitignore missing exclusion for {pattern!r}"

    assert "build" in gi_text and ".gradle" in gi_text, (
        ".gitignore must exclude Android Gradle build outputs (.gradle and build/)"
    )


@pytest.mark.tier2
def test_required_repository_tree_complete() -> None:
    """T2-1.3: Every required file in PROJECT.md § Code Layout exists with zero server TODO/FIXMEs."""
    required_paths = [
        PROJECT_ROOT / "docker-compose.yml",
        PROJECT_ROOT / ".env.example",
        PROJECT_ROOT / ".dockerignore",
        PROJECT_ROOT / ".gitignore",
        PROJECT_ROOT / "README.md",
        SERVER_DIR / "Dockerfile",
        SERVER_DIR / "requirements.txt",
        SERVER_DIR / "config.py",
        SERVER_DIR / "locales.json",
        SERVER_DIR / "schemas.py",
        SERVER_DIR / "prompts.py",
        SERVER_DIR / "model_gateway.py",
        SERVER_DIR / "voice_pipeline.py",
        SERVER_DIR / "spatial_memory.py",
        SERVER_DIR / "state_machine.py",
        SERVER_DIR / "main.py",
        SERVER_DIR / "static" / "index.html",
        SERVER_DIR / "tests" / "test_pipeline.py",
        ANDROID_DIR / "settings.gradle.kts",
        ANDROID_DIR / "build.gradle.kts",
        ANDROID_DIR / "gradle.properties",
        ANDROID_DIR / "app" / "build.gradle.kts",
        ANDROID_DIR / "app" / "src" / "main" / "AndroidManifest.xml",
        ANDROID_DIR / "app" / "src" / "main" / "assets" / "translations.json",
        ANDROID_DIR / "app" / "src" / "main" / "res" / "values" / "strings.xml",
        ANDROID_DIR / "app" / "src" / "main" / "res" / "xml" / "accessibility_service_config.xml",
    ]
    missing = [str(p.relative_to(PROJECT_ROOT)) for p in required_paths if not p.is_file()]
    assert not missing, f"Missing required repository files: {missing}"

    # Verify zero TODO/FIXME placeholders in server Python and JSON sources
    todo_hits: list[str] = []
    for path in sorted(SERVER_DIR.rglob("*")):
        if ".venv" in path.parts or "__pycache__" in path.parts or not path.is_file():
            continue
        if path.suffix in (".py", ".json"):
            content = path.read_text(encoding="utf-8")
            if re.search(r"\b(TODO|FIXME)\b", content):
                todo_hits.append(str(path.relative_to(PROJECT_ROOT)))
    assert not todo_hits, f"Found TODO/FIXME placeholders in server files: {todo_hits}"


@pytest.mark.tier2
def test_custom_port_env_override(server_factory) -> None:
    """T2-1.4: Server binds cleanly to a non-default ephemeral port and serves /health."""
    custom_port = get_free_port()
    assert custom_port != 8000
    with server_factory(port=custom_port, clean_spatial_memory=True) as srv:
        assert srv.port == custom_port
        with srv.client() as client:
            resp = client.get("/health")
        assert resp.status_code == 200
        assert resp.json()["status"] == "ok"


@pytest.mark.tier2
def test_docker_compose_valid_yaml_single_service_port() -> None:
    """T2-1.5: docker-compose.yml has valid structure, maps port 8000, and avoids host-only paths."""
    compose_path = PROJECT_ROOT / "docker-compose.yml"
    text = compose_path.read_text(encoding="utf-8")

    # Optional PyYAML structural check if installed in environment; stdlib check always runs
    try:
        import yaml  # type: ignore[import-not-found]

        parsed = yaml.safe_load(text)
        assert isinstance(parsed, dict), "docker-compose.yml must parse as YAML mapping"
        services = parsed.get("services", {})
        assert isinstance(services, dict) and len(services) >= 1, "Must define at least one service"
        svc = next(iter(services.values()))
        ports_str = " ".join(str(p) for p in svc.get("ports", []))
        assert "8000:8000" in ports_str, f"Service ports must map 8000:8000, got {ports_str!r}"
    except ImportError:
        assert re.search(r"(?m)^services\s*:", text), "Missing top-level services: section"
        assert re.search(r"8000\s*:\s*8000", text), "Missing 8000:8000 port mapping"

    # Must not hardcode Windows drive letters or private LAN IPs that break Linux Docker builds
    assert re.search(r"[A-Za-z]:\\", text) is None, "Windows drive path found in docker-compose.yml"
    assert re.search(r"\b192\.168\.\d+\.\d+\b", text) is None, "Hardcoded LAN IP in docker-compose.yml"
