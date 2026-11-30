from __future__ import annotations

import math
import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

HIGH_STAKES_KEYWORDS: list[str] = [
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
]

MAX_SWIPES_PER_STEP: int = 5
MAX_TOTAL_STEPS_PER_COMMAND: int = 12

MIN_DURATION_MS: int = 400
MIN_CONFIDENCE: float = 0.45
FUZZY_MATCH_THRESHOLD: int = 75
CONTACT_TIE_DELTA: int = 8

LLM_TEMPERATURE: float = 0.0
PLANNER_MAX_TOKENS: int = 128
EXECUTOR_MAX_TOKENS: int = 48

DEFAULT_LOCALE: str = "en-IN"
RTL_LOCALES: frozenset[str] = frozenset({"ks-IN", "sd-IN", "ur-IN"})

FSM_STATES: tuple[str, ...] = (
    "IDLE",
    "LISTENING",
    "TRANSCRIBING",
    "PLANNING",
    "EXECUTING",
    "CONFIRMING",
    "VERIFYING",
    "DONE",
    "ERROR",
)

VALID_LLM_PROVIDERS: tuple[str, ...] = ("builtin", "gemini", "llamacpp", "openai_compatible")


def _parse_int_env(
    name: str,
    default: int,
    *,
    min_value: int | None = None,
    max_value: int | None = None,
) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        val = int(raw)
    except ValueError:
        return default
    if min_value is not None and val < min_value:
        return default
    if max_value is not None and val > max_value:
        return default
    return val


def _parse_float_env(
    name: str,
    default: float,
    *,
    positive_only: bool = False,
) -> float:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        val = float(raw)
    except ValueError:
        return default
    if not math.isfinite(val):
        return default
    if positive_only and val <= 0.0:
        return default
    return val


@dataclass(frozen=True)
class Settings:
    llm_provider: str
    llamacpp_base_url: str
    llamacpp_model: str
    openai_base_url: str
    openai_api_key: str
    openai_model: str
    default_locale: str
    host: str
    port: int
    spatial_memory_path: Path
    locales_path: Path
    llm_timeout_seconds: float
    google_translate_api_key: str = ""
    translation_timeout_seconds: float = 3.0

    @classmethod
    def from_env(cls) -> "Settings":
        provider = os.getenv("LLM_PROVIDER", "builtin").strip().lower() or "builtin"
        spatial_raw = os.getenv("SPATIAL_MEMORY_PATH", "").strip()
        locales_raw = os.getenv("LOCALES_PATH", "").strip()
        google_translate_key = (
            os.getenv("GOOGLE_TRANSLATE_API_KEY", "").strip()
            or os.getenv("GOOGLE_API_KEY", "").strip()
        )
        gemini_key = os.getenv("GEMINI_API_KEY", "").strip() or os.getenv("GOOGLE_API_KEY", "").strip()
        if provider == "builtin" and gemini_key and os.getenv("LLM_PROVIDER") is None:
            provider = "gemini"

        openai_base = os.getenv("OPENAI_BASE_URL", "").strip().rstrip("/")
        openai_key = os.getenv("OPENAI_API_KEY", "").strip()
        openai_model_name = os.getenv("OPENAI_MODEL", "").strip()

        if provider == "gemini":
            if not openai_base:
                openai_base = "https://generativelanguage.googleapis.com/v1beta/openai"
            if not openai_key:
                openai_key = gemini_key
            if not openai_model_name:
                openai_model_name = os.getenv("GEMINI_MODEL", "gemini-2.0-flash").strip() or "gemini-2.0-flash"

        return cls(
            llm_provider=provider,
            llamacpp_base_url=os.getenv("LLAMACPP_BASE_URL", "").strip().rstrip("/"),
            llamacpp_model=os.getenv("LLAMACPP_MODEL", "qwen2.5-1.5b-instruct").strip()
            or "qwen2.5-1.5b-instruct",
            openai_base_url=openai_base,
            openai_api_key=openai_key,
            openai_model=openai_model_name,
            default_locale=os.getenv("DEFAULT_LOCALE", DEFAULT_LOCALE).strip() or DEFAULT_LOCALE,
            host=os.getenv("HOST", "0.0.0.0").strip() or "0.0.0.0",
            port=_parse_int_env("PORT", 8000, min_value=1, max_value=65535),
            spatial_memory_path=Path(spatial_raw)
            if spatial_raw
            else (BASE_DIR / "spatial_memory.json"),
            locales_path=Path(locales_raw) if locales_raw else (BASE_DIR / "locales.json"),
            llm_timeout_seconds=_parse_float_env("LLM_TIMEOUT_SECONDS", 10.0, positive_only=True),
            google_translate_api_key=google_translate_key,
            translation_timeout_seconds=_parse_float_env("TRANSLATION_TIMEOUT_SECONDS", 3.0, positive_only=True),
        )

    def gateway_status(self) -> tuple[bool, str | None]:
        if self.llm_provider == "builtin":
            return True, None
        if self.llm_provider == "gemini":
            if self.openai_api_key:
                return True, None
            return (
                False,
                "Key / endpoint not set: GEMINI_API_KEY or GOOGLE_API_KEY is required when LLM_PROVIDER=gemini",
            )
        if self.llm_provider == "llamacpp":
            if self.llamacpp_base_url:
                return True, None
            return (
                False,
                "Key / endpoint not set: LLAMACPP_BASE_URL is required when LLM_PROVIDER=llamacpp",
            )
        if self.llm_provider == "openai_compatible":
            if self.openai_base_url and self.openai_api_key:
                return True, None
            return (
                False,
                "Key / endpoint not set: OPENAI_BASE_URL and OPENAI_API_KEY are required when LLM_PROVIDER=openai_compatible",
            )
        return (
            False,
            f"Unknown LLM_PROVIDER '{self.llm_provider}'. Expected one of: {', '.join(VALID_LLM_PROVIDERS)}",
        )


settings = Settings.from_env()
