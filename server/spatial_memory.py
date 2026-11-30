from __future__ import annotations

import copy
import json
import os
import re
import tempfile
import threading
from pathlib import Path
from typing import Any, Sequence

import config
from config import Settings

_COORDINATE_PATTERN = re.compile(
    r"(?i)(?:\b(?:cx|cy|x|y|bounds|coords?|pixels?)\s*[:=]|\(\s*\d+\s*,\s*\d+\s*\)|\b\d+\s*,\s*\d+\b)"
)


class SpatialMemory:
    """Thread-safe, atomic JSON persistence for symbolic app launch routes (never raw pixels)."""

    def __init__(self, path: Path | str | None = None, settings: Settings | None = None) -> None:
        resolved_settings = settings or config.settings
        self.path = Path(path) if path is not None else resolved_settings.spatial_memory_path
        self._lock = threading.RLock()
        self._data: dict[str, dict[str, Any]] = {"packages": {}, "drawer_routes": {}}
        self._load()

    @staticmethod
    def normalize_key(app_name: str) -> str:
        return re.sub(r"\s+", " ", app_name.strip().lower())

    @staticmethod
    def _is_safe_value(value: Any) -> bool:
        if not isinstance(value, str):
            return False
        stripped = value.strip()
        if not stripped:
            return False
        return _COORDINATE_PATTERN.search(stripped) is None

    @classmethod
    def _is_safe_route_step(cls, step: Any) -> bool:
        return cls._is_safe_value(step)

    def _load(self) -> None:
        with self._lock:
            if not self.path.is_file():
                self._data = {"packages": {}, "drawer_routes": {}}
                return
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self._data = {"packages": {}, "drawer_routes": {}}
                return
            if not isinstance(raw, dict):
                self._data = {"packages": {}, "drawer_routes": {}}
                return

            packages: dict[str, str] = {}
            raw_packages = raw.get("packages")
            if isinstance(raw_packages, dict):
                for k, v in raw_packages.items():
                    if isinstance(k, str) and self._is_safe_value(v):
                        norm_k = self.normalize_key(k)
                        if norm_k:
                            packages[norm_k] = v.strip()

            drawer_routes: dict[str, list[str]] = {}
            raw_routes = raw.get("drawer_routes")
            if isinstance(raw_routes, dict):
                for k, steps in raw_routes.items():
                    if isinstance(k, str) and isinstance(steps, list):
                        norm_k = self.normalize_key(k)
                        safe_steps = [s.strip() for s in steps if self._is_safe_route_step(s)]
                        if norm_k and safe_steps:
                            drawer_routes[norm_k] = safe_steps

            self._data = {"packages": packages, "drawer_routes": drawer_routes}

    def _save_locked(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(self._data, ensure_ascii=False, indent=2)
        fd, tmp_name = tempfile.mkstemp(
            dir=str(self.path.parent),
            prefix=f".{self.path.stem}_",
            suffix=".tmp",
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
            os.replace(tmp_name, self.path)
        except BaseException:
            try:
                if os.path.exists(tmp_name):
                    os.unlink(tmp_name)
            except OSError:
                pass
            raise

    def get_package(self, app_name: str) -> str | None:
        key = self.normalize_key(app_name)
        if not key:
            return None
        with self._lock:
            return self._data["packages"].get(key)

    def record_package(self, app_name: str, package_name: str) -> None:
        key = self.normalize_key(app_name)
        pkg = package_name.strip()
        if not key or not self._is_safe_value(pkg):
            return
        if pkg.lower() == "com.voiceagent.app" and key not in ("voice agent", "voice assistant"):
            return
        with self._lock:
            self._data["packages"][key] = pkg
            self._save_locked()

    def get_drawer_route(self, app_name: str) -> list[str] | None:
        key = self.normalize_key(app_name)
        if not key:
            return None
        with self._lock:
            route = self._data["drawer_routes"].get(key)
            return list(route) if route is not None else None

    def record_drawer_route(self, app_name: str, route: Sequence[str]) -> None:
        key = self.normalize_key(app_name)
        if not key:
            return
        safe_steps = [step.strip() for step in route if self._is_safe_route_step(step)]
        if not safe_steps:
            return
        with self._lock:
            self._data["drawer_routes"][key] = safe_steps
            self._save_locked()

    def resolve_launch(self, app_name: str) -> tuple[str, str | None]:
        pkg = self.get_package(app_name)
        if pkg:
            return ("launch_package", pkg)
        return ("home", None)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._data)

    def clear(self) -> None:
        with self._lock:
            self._data = {"packages": {}, "drawer_routes": {}}
            self._save_locked()
