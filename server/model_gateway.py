from __future__ import annotations

import json
import re
from typing import Any, Sequence, TypeVar

import httpx
from pydantic import BaseModel, ValidationError
from rapidfuzz import fuzz

import config
import prompts
from config import Settings
from schemas import ExecutorOutput, InstalledApp, PlannerOutput, UiNode, strict_json_schema

TModel = TypeVar("TModel", bound=BaseModel)


class GatewayConfigurationError(RuntimeError):
    """Raised when an external LLM provider is selected without required URL/key configuration."""


class GatewayExecutionError(RuntimeError):
    """Raised when a remote LLM request fails or returns invalid structured JSON."""


_DEFAULT_KNOWN_APPS: tuple[str, ...] = (
    "WhatsApp",
    "Settings",
    "YouTube",
    "Phone",
    "Gallery",
    "Photos",
    "Messages",
    "GPay",
    "Google Pay",
    "Paytm",
    "PhonePe",
    "Camera",
    "Chrome",
    "Maps",
    "Gmail",
    "Calendar",
    "Clock",
    "Contacts",
)

_CLAUSE_SPLIT_RE = re.compile(r"\b(?:and\s+then|then|and|aur|phir|uske\s+baad)\b", re.IGNORECASE)
_CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE | re.DOTALL)

_NON_NAME_WORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "app",
        "attach",
        "back",
        "buy",
        "call",
        "confirm",
        "delete",
        "dial",
        "disable",
        "do",
        "down",
        "ei",
        "enable",
        "file",
        "for",
        "from",
        "go",
        "hello",
        "hi",
        "home",
        "i",
        "image",
        "in",
        "it",
        "launch",
        "me",
        "message",
        "my",
        "no",
        "off",
        "on",
        "open",
        "order",
        "pay",
        "photo",
        "pic",
        "picture",
        "please",
        "remove",
        "scroll",
        "search",
        "send",
        "share",
        "start",
        "switch",
        "tap",
        "text",
        "that",
        "the",
        "then",
        "this",
        "to",
        "transfer",
        "turn",
        "type",
        "uninstall",
        "up",
        "using",
        "via",
        "video",
        "wi-fi",
        "wifi",
        "with",
        "yes",
    }
)


def normalize_installed_apps(
    installed_apps: Sequence[InstalledApp | dict[str, Any] | str] | None,
) -> list[str]:
    """Normalize InstalledApp/dict/str entries into deduplicated app label strings."""
    labels: list[str] = []
    seen: set[str] = set()
    for item in installed_apps or []:
        if isinstance(item, InstalledApp):
            label = item.label.strip() or item.package.split(".")[-1].strip()
        elif isinstance(item, dict):
            raw_label = str(item.get("label") or "").strip()
            raw_pkg = str(item.get("package") or "").strip()
            label = raw_label or (raw_pkg.split(".")[-1].strip() if raw_pkg else "")
        else:
            label = str(item).strip()
        if not label:
            continue
        key = label.lower()
        if key not in seen:
            seen.add(key)
            labels.append(label)
    return labels


def _strip_code_fences(content: str) -> str:
    cleaned = content.strip()
    if cleaned.startswith("```"):
        cleaned = _CODE_FENCE_RE.sub("", cleaned).strip()
    return cleaned


def _score(a: str, b: str) -> float:
    al = a.strip().lower()
    bl = b.strip().lower()
    if not al or not bl:
        return 0.0
    if al == bl:
        return 100.0
    return float(fuzz.WRatio(al, bl))


def _canonical_setting_name(raw_setting: str) -> str:
    cleaned = re.sub(r"\s+", " ", raw_setting.strip(" .?!"))
    low = cleaned.lower()
    if low in {"wifi", "wi fi", "wi-fi"}:
        return "Wi-Fi"
    if low == "bluetooth":
        return "Bluetooth"
    if low in {"mobile data", "data"}:
        return "Mobile Data"
    if low in {"airplane mode", "flight mode"}:
        return "Airplane Mode"
    if low in {"flashlight", "torch"}:
        return "Flashlight"
    if low == "location":
        return "Location"
    return cleaned


class ModelGateway:
    """Swappable Planner/Executor gateway supporting builtin zero-key, llama.cpp, and OpenAI-compatible APIs."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.settings = settings or config.settings
        self._transport = transport

    def status(self) -> dict[str, Any]:
        configured, notice = self.settings.gateway_status()
        provider = self.settings.llm_provider
        if provider == "builtin":
            model: str | None = "builtin-rule-v1"
        elif provider == "llamacpp":
            model = self.settings.llamacpp_model
        elif provider == "openai_compatible":
            model = self.settings.openai_model or "default"
        else:
            model = None
        return {
            "provider": provider,
            "configured": configured,
            "notice": notice,
            "model": model,
            "temperature": config.LLM_TEMPERATURE,
        }

    def build_chat_payload(
        self,
        messages: list[dict[str, str]],
        output_cls: type[PlannerOutput] | type[ExecutorOutput],
        max_tokens: int,
    ) -> dict[str, Any]:
        status_info = self.status()
        return {
            "model": status_info["model"] or "default",
            "messages": messages,
            "temperature": config.LLM_TEMPERATURE,
            "max_tokens": max_tokens,
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": output_cls.__name__,
                    "strict": True,
                    "schema": strict_json_schema(output_cls),
                },
            },
        }

    async def plan(
        self,
        raw_text: str,
        english_text: str,
        locale: str = "en-IN",
        installed_apps: Sequence[InstalledApp | dict[str, Any] | str] | None = None,
        current_app: str | None = None,
    ) -> PlannerOutput:
        app_labels = normalize_installed_apps(installed_apps)
        messages = prompts.build_planner_messages(
            raw_text=raw_text,
            english_text=english_text,
            locale=locale,
            installed_apps=app_labels,
        )
        provider = self.settings.llm_provider
        if provider == "builtin":
            return self._builtin_plan(raw_text, english_text, locale, app_labels, current_app=current_app)

        configured, notice = self.settings.gateway_status()
        if not configured:
            raise GatewayConfigurationError(notice or "Key / endpoint not set")

        return await self._call_remote_json(messages, PlannerOutput, config.PLANNER_MAX_TOKENS)

    async def decide_action(
        self,
        goal: str,
        last_action: str | None,
        ui_nodes: Sequence[UiNode | dict[str, Any]],
        screen_name: str | None = None,
    ) -> ExecutorOutput:
        nodes = [n if isinstance(n, UiNode) else UiNode.model_validate(n) for n in ui_nodes]
        messages = prompts.build_executor_messages(
            goal=goal,
            last_action=last_action,
            ui_nodes=nodes,
            screen_name=screen_name,
        )
        provider = self.settings.llm_provider
        if provider == "builtin":
            return self._builtin_decide_action(goal, last_action, nodes, screen_name)

        configured, notice = self.settings.gateway_status()
        if not configured:
            raise GatewayConfigurationError(notice or "Key / endpoint not set")

        return await self._call_remote_json(messages, ExecutorOutput, config.EXECUTOR_MAX_TOKENS)

    async def _call_remote_json(
        self,
        messages: list[dict[str, str]],
        output_cls: type[TModel],
        max_tokens: int,
    ) -> TModel:
        provider = self.settings.llm_provider
        if provider == "llamacpp":
            base = self.settings.llamacpp_base_url.rstrip("/")
            headers = {"Content-Type": "application/json"}
        else:
            base = self.settings.openai_base_url.rstrip("/")
            headers = {
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.settings.openai_api_key}",
            }

        url = f"{base}/chat/completions" if base.endswith("/v1") else f"{base}/v1/chat/completions"
        payload = self.build_chat_payload(messages, output_cls, max_tokens)

        try:
            async with httpx.AsyncClient(
                timeout=self.settings.llm_timeout_seconds,
                transport=self._transport,
            ) as client:
                resp = await client.post(url, json=payload, headers=headers)
                resp.raise_for_status()
                body = resp.json()
            raw_content = body["choices"][0]["message"]["content"]
            if not isinstance(raw_content, str):
                raise GatewayExecutionError("Remote LLM returned non-string message content")
            cleaned = _strip_code_fences(raw_content)
            return output_cls.model_validate_json(cleaned)
        except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError, ValidationError) as exc:
            raise GatewayExecutionError(f"Remote LLM execution failed: {exc}") from exc

    # ------------------------------------------------------------------
    # Built-in Zero-Key Planner & Executor Engine
    # ------------------------------------------------------------------

    @staticmethod
    def _known_app_pool(app_labels: Sequence[str]) -> list[str]:
        pool: list[str] = []
        seen: set[str] = set()
        for app in [*app_labels, *_DEFAULT_KNOWN_APPS]:
            key = app.lower()
            if key not in seen:
                seen.add(key)
                pool.append(app)
        # Sort by length descending so longer compound names match before shorter substrings
        pool.sort(key=lambda x: len(x), reverse=True)
        return pool

    def _find_app_in_text(self, text: str, app_labels: Sequence[str]) -> str | None:
        pool = self._known_app_pool(app_labels)
        for app in pool:
            if re.search(rf"(?<!\w){re.escape(app)}(?!\w)", text, re.IGNORECASE):
                return app

        # Explicit "open <App>" or "launch <App>" or "<App> kholo/open"
        m_open = re.search(
            r"\b(?:open|launch|start)\s+([A-Za-z][A-Za-z0-9_.\- ]{0,40})",
            text,
            re.IGNORECASE,
        )
        if m_open:
            candidate = m_open.group(1).strip(" .?!")
            # Trim trailing conjunctions if any
            candidate = _CLAUSE_SPLIT_RE.split(candidate)[0].strip()
            if candidate and candidate.lower() not in _NON_NAME_WORDS:
                return candidate

        m_post = re.search(
            r"\b([A-Za-z][A-Za-z0-9_.\-]*)\s+(?:pe|par)\b",
            text,
            re.IGNORECASE,
        )
        if m_post:
            cand = m_post.group(1).strip()
            if cand.lower() not in _NON_NAME_WORDS:
                return cand

        m_via = re.search(
            r"\b(?:on|in|via|using)\s+([A-Z][A-Za-z0-9_.\-]*)\b",
            text,
        )
        if m_via:
            cand = m_via.group(1).strip()
            if cand.lower() not in _NON_NAME_WORDS:
                return cand
        return None

    @staticmethod
    def _extract_recipient(
        clause: str,
        raw_text: str,
        app_name: str | None,
    ) -> str | None:
        app_low = app_name.lower() if app_name else ""

        def _clean_cand(raw_cand: str) -> str:
            c = re.sub(r"^(?:pe|par|ko|se|mein|me|to|in|on|at)\s+", "", raw_cand.strip(), flags=re.IGNORECASE).strip()
            c = re.sub(r"\s+(?:via|on|in|from|using|through|with|pe|par|se|ko)\b.*$", "", c, flags=re.IGNORECASE).strip()
            return c

        # 1. Explicit "to <Name>" in English clause
        for m in re.finditer(
            r"\bto\s+([A-Za-z0-9'\-]*(?:\s+[A-Za-z0-9'\-]*)?)",
            clause,
            re.IGNORECASE,
        ):
            cand = _clean_cand(m.group(1))
            if cand and cand.lower() != app_low and cand.lower() not in _NON_NAME_WORDS:
                return cand.title()

        # 2. Hindi/Hinglish "<Name> ko" in raw_text
        for m in re.finditer(
            r"\b([A-Za-z0-9'\-]*(?:\s+[A-Za-z0-9'\-]*)?)\s+ko\b",
            raw_text,
            re.IGNORECASE,
        ):
            cand = _clean_cand(m.group(1))
            if cand and cand.lower() != app_low and cand.lower() not in _NON_NAME_WORDS:
                return cand.title()

        # 3. "<verb> <Name>" (call/dial/pay/message)
        m_verb = re.search(
            r"\b(?:call|dial|pay|transfer\s+to|message|text)\s+([A-Za-z0-9'\-]*(?:\s+[A-Za-z0-9'\-]*)?)",
            clause,
            re.IGNORECASE,
        )
        if m_verb:
            cand = _clean_cand(m_verb.group(1))
            if cand and cand.lower() != app_low and cand.lower() not in _NON_NAME_WORDS:
                return cand.title()

        # 4. Capitalized proper noun in raw_text or clause (helpful for merged clarification replies)
        for source in (clause, raw_text):
            tokens = re.findall(r"[A-Za-z][A-Za-z0-9'\-]*", source)
            for idx, tok in enumerate(tokens):
                low = tok.lower()
                if low == app_low or low in _NON_NAME_WORDS:
                    continue
                if tok[0].isupper() and (idx > 0 or len(tok) > 1):
                    # Avoid leading verbs like "Send" / "Open" / "Turn" (already in _NON_NAME_WORDS)
                    return tok
        return None

    @staticmethod
    def _extract_media_descriptor(clause: str, raw_text: str) -> str | None:
        # Prefer raw descriptor before "wala/wali/wale photo" (e.g. "mandir wala photo")
        m_raw = re.search(
            r"\b([A-Za-z][A-Za-z0-9'\-]*)\s+(?:wala|wali|wale)\s+(?:photo|pic|picture|image|video)\b",
            raw_text,
            re.IGNORECASE,
        )
        if m_raw:
            desc = m_raw.group(1).strip()
            if desc.lower() not in _NON_NAME_WORDS:
                return desc

        m_en = re.search(
            r"\b(?:the|a|an)?\s*([A-Za-z][A-Za-z0-9'\-]*)\s+(?:photo|pic|picture|image)\b",
            clause,
            re.IGNORECASE,
        )
        if m_en:
            desc = m_en.group(1).strip()
            if desc.lower() not in _NON_NAME_WORDS:
                return desc
        return None

    def _builtin_plan(
        self,
        raw_text: str,
        english_text: str,
        locale: str,
        app_labels: Sequence[str],
        current_app: str | None = None,
    ) -> PlannerOutput:
        text_en = re.sub(r"\s+", " ", english_text).strip()
        text_raw = re.sub(r"\s+", " ", raw_text).strip()
        if not text_en and not text_raw:
            return PlannerOutput(steps=[], clarify="Could you repeat what you want me to do?")

        source_for_split = text_en or text_raw
        clauses = [c.strip(" ,.") for c in _CLAUSE_SPLIT_RE.split(source_for_split) if c.strip(" ,.")]
        if not clauses:
            return PlannerOutput(steps=[], clarify="Could you repeat what you want me to do?")

        steps: list[str] = []
        for clause in clauses:
            clause_steps, clarify = self._plan_single_clause(clause, text_raw, app_labels, current_app=current_app)
            if clarify is not None:
                return PlannerOutput(steps=[], clarify=clarify)
            for s in clause_steps:
                if steps and s.lower() == steps[-1].lower():
                    continue
                steps.append(s)

        if not steps:
            return PlannerOutput(
                steps=[],
                clarify="Could you clarify what app or action you want?",
            )
        return PlannerOutput(steps=steps, clarify=None)

    def _plan_single_clause(
        self,
        clause: str,
        raw_text: str,
        app_labels: Sequence[str],
        current_app: str | None = None,
    ) -> tuple[list[str], str | None]:
        low = clause.lower().strip()

        # 0. Direct action buttons & UI navigation (priority before generic multi-step regex)
        if low in (
            "send", "send now", "send photo", "send mandir photo",
            "pay", "pay now", "delete", "remove", "call", "dial",
            "buy", "order", "transfer", "confirm payment", "uninstall",
        ):
            return [f"tap {clause.strip()}"], None

        m_tap = re.match(r"^(?:tap|click|select|press)\s+(.+)$", clause, re.IGNORECASE)
        if m_tap:
            target = m_tap.group(1).strip()
            return [f"tap {target}"], None

        m_type = re.match(r"^(?:type|enter)\s+(.+)$", clause, re.IGNORECASE)
        if m_type:
            payload = m_type.group(1).strip()
            return [f"type {payload}"], None

        if re.search(r"\b(?:go\s+back|back)\b", low):
            return ["back"], None

        if re.search(r"\b(?:scroll\s+down|swipe\s+up)\b", low):
            return ["swipe_up"], None

        if re.search(r"\b(?:scroll\s+up|swipe\s+down)\b", low):
            return ["swipe_down"], None

        # 1. Settings toggles: "turn off Wi-Fi", "Wi-Fi turn off", "enable Bluetooth"
        m_toggle_prefix = re.match(
            r"^(?:please\s+)?(?:turn|switch)\s+(on|off)\s+(.+)$",
            clause,
            re.IGNORECASE,
        )
        if m_toggle_prefix:
            state = m_toggle_prefix.group(1).lower()
            setting = _canonical_setting_name(m_toggle_prefix.group(2))
            return [f"open Settings", f"turn {state} {setting}"], None

        m_toggle_enable = re.match(
            r"^(?:please\s+)?(enable|disable)\s+(.+)$",
            clause,
            re.IGNORECASE,
        )
        if m_toggle_enable:
            state = "on" if m_toggle_enable.group(1).lower() == "enable" else "off"
            setting = _canonical_setting_name(m_toggle_enable.group(2))
            return [f"open Settings", f"turn {state} {setting}"], None

        m_toggle_suffix = re.match(
            r"^(.+?)\s+(?:turn\s+(on|off)|band\s+karo|chalu\s+karo)$",
            clause,
            re.IGNORECASE,
        )
        if m_toggle_suffix:
            setting = _canonical_setting_name(m_toggle_suffix.group(1))
            state = (m_toggle_suffix.group(2) or ("off" if "band" in low else "on")).lower()
            return [f"open Settings", f"turn {state} {setting}"], None

        # 2. Send / share / forward intent
        if re.search(r"\b(?:send|share|forward|bhej|pathao|pathiye)\b", low) or "পাঠিয়ে" in raw_text or "भेज" in raw_text:
            app_name = self._find_app_in_text(clause, app_labels) or self._find_app_in_text(raw_text, app_labels) or current_app
            recipient = self._extract_recipient(clause, raw_text, app_name)
            is_media = bool(re.search(r"\b(?:photo|pic|picture|image|video)\b", f"{clause} {raw_text}", re.IGNORECASE)) or (
                "ছবি" in raw_text or "फोटो" in raw_text
            )

            if is_media:
                if not app_name and not recipient:
                    return [], "Which app and person should I send the photo to?"
                if not recipient:
                    return [], "Who should I send this to?"
                if not app_name:
                    return [], f"Which app should I use to send the photo to {recipient}?"
                desc = self._extract_media_descriptor(clause, raw_text)
                attach_step = f"attach {desc} photo" if desc else "attach photo"
                return [f"open {app_name}", f"tap {recipient}", attach_step, "tap Send"], None

            # Text message send
            if not recipient or not app_name:
                if not app_name and not recipient:
                    return [], "Which app and person should I send this to?"
                if not recipient:
                    return [], "Who should I send this to?"
                return [], f"Which app should I use to message {recipient}?"

            m_msg = re.search(
                r"\b(?:send|message|text)\s+(?:the\s+message\s+)?[\"']?(.+?)[\"']?\s+to\b",
                clause,
                re.IGNORECASE,
            )
            msg_text = m_msg.group(1).strip() if m_msg else "Hello"
            return [f"open {app_name}", f"tap {recipient}", f"type {msg_text}", "tap Send"], None

        # 3. Pay / transfer intent
        if re.search(r"\b(?:pay|transfer|upi)\b", low):
            app_name = self._find_app_in_text(clause, app_labels) or self._find_app_in_text(raw_text, app_labels) or current_app
            recipient = self._extract_recipient(clause, raw_text, app_name or "")
            m_amt = re.search(r"(?:₹|rs\.?|inr)?\s*(\d+(?:\.\d+)?)", clause, re.IGNORECASE)
            if m_amt and not recipient and not app_name:
                # Bare "Pay 500" without named app or recipient — execute action directly on current screen
                amount = m_amt.group(1)
                return [f"tap Pay {amount}"], None
            app_name = app_name or "GPay"
            if not recipient or not m_amt:
                return [], "Who do you want to pay and how much?"
            amount = m_amt.group(1)
            return [f"open {app_name}", "tap Pay", f"tap {recipient}", f"type {amount}", "tap Pay"], None

        # 4. Call / dial intent
        if re.search(r"\b(?:call|dial)\b", low):
            app_name = self._find_app_in_text(clause, app_labels) or current_app or "Phone"
            recipient = self._extract_recipient(clause, raw_text, app_name)
            if not recipient:
                return [], "Who would you like me to call?"
            return [f"open {app_name}", f"tap {recipient}", "tap Call"], None

        # 5. Search & Play intents (in-app search or media playback)
        m_search_in = re.match(
            r"^(?:please\s+)?(?:open\s+)?(?:search|find|look)\s+(?:for\s+)?(.+?)\s+(?:on|in|from|via|using|pe|par|me|mein)\s+(.+)$",
            clause,
            re.IGNORECASE,
        )
        if m_search_in:
            query = m_search_in.group(1).strip(" .?!'\"")
            target_app = m_search_in.group(2).strip(" .?!'\"")
            app_name = self._find_app_in_text(target_app, app_labels) or target_app
            return [f"open {app_name}", "tap Search", f"type {query}", f"tap {query}"], None

        m_app_search = re.match(
            r"^(?:please\s+)?open\s+(.+?)\s+(?:and\s+)?(?:search|find|look)\s+(?:for\s+)?(.+)$",
            clause,
            re.IGNORECASE,
        )
        if m_app_search:
            target_app = m_app_search.group(1).strip(" .?!'\"")
            query = m_app_search.group(2).strip(" .?!'\"")
            app_name = self._find_app_in_text(target_app, app_labels) or target_app
            return [f"open {app_name}", "tap Search", f"type {query}", f"tap {query}"], None

        m_play = re.match(
            r"^(?:please\s+)?play\s+(.+?)(?:\s+(?:on|in|from|via|using|pe|par|me|mein)\s+(.+))?$",
            clause,
            re.IGNORECASE,
        )
        if m_play and not re.search(r"\b(?:store|game|games)\b", low):
            target = m_play.group(1).strip(" .?!'\"")
            app_raw = m_play.group(2)
            app_name = (self._find_app_in_text(app_raw, app_labels) if app_raw else None) or current_app or "YouTube"
            return [f"open {app_name}", "tap Search", f"type {target}", f"tap {target}"], None

        m_search_standalone = re.match(
            r"^(?:please\s+)?(?:search|find|look|dhoondho|khojo)\s+(?:for\s+)?(.+)$",
            clause,
            re.IGNORECASE,
        )
        if m_search_standalone:
            query_raw = m_search_standalone.group(1).strip(" .?!'\"")
            # Check for trailing app target (e.g. "search music songs YouTube", "search wifi settings")
            m_tail = re.match(
                r"^(.*?)(?:\s+(?:on|in|pe|me|par))?\s+([A-Za-z0-9_.\-]+)$",
                query_raw,
                re.IGNORECASE,
            )
            if m_tail:
                cand_query = m_tail.group(1).strip()
                cand_app = m_tail.group(2).strip()
                if cand_query:
                    app_from_tail = self._find_app_in_text(cand_app, app_labels)
                    if app_from_tail:
                        return [f"open {app_from_tail}", "tap Search", f"type {cand_query}", f"tap {cand_query}"], None
            return ["tap Search", f"type {query_raw}", f"tap {query_raw}"], None

        # 6. Open / launch app intent (multi-dialect / Hinglish / Indic verbs supported)
        m_open = re.match(
            r"^(?:please\s+)?(?:open|launch|start|kholo|khol|khol\s+do|kholiye|open\s+karo|open\s+kor|open\s+koro|upendra|open\s+the)\s+(.+)$",
            clause,
            re.IGNORECASE,
        )
        if m_open:
            target_raw = m_open.group(1).strip(" .?!")
            matched_app = self._find_app_in_text(f"open {target_raw}", app_labels) or target_raw
            return [f"open {matched_app}"], None

        m_open_suffix = re.match(
            r"^(.+?)\s+(?:open|kholo|khol|khol\s+do|kholiye|open\s+karo|open\s+kor|open\s+koro|chalu\s+karo|chalu\s+kor|chalu\s+koro)$",
            clause,
            re.IGNORECASE,
        )
        if m_open_suffix:
            target_raw = m_open_suffix.group(1).strip(" .?!")
            matched_app = self._find_app_in_text(f"open {target_raw}", app_labels) or target_raw
            return [f"open {matched_app}"], None

        # Standalone app name (e.g. user just said "WhatsApp" or "YouTube" or "Clash of Clans")
        matched_standalone = self._find_app_in_text(clause, app_labels)
        if matched_standalone and (_score(clause, matched_standalone) >= 80 or matched_standalone.lower() == low):
            return [f"open {matched_standalone}"], None


        return [], None

    # ------------------------------------------------------------------
    # Built-in Zero-Key Executor Engine
    # ------------------------------------------------------------------

    @staticmethod
    def _best_node_match(
        query: str,
        nodes: Sequence[UiNode],
        *,
        clickable_only: bool = False,
        editable_only: bool = False,
        threshold: int = config.FUZZY_MATCH_THRESHOLD,
    ) -> UiNode | None:
        best_node: UiNode | None = None
        best_score = 0.0
        for node in nodes:
            if clickable_only and not node.clickable:
                continue
            if editable_only and not node.editable:
                continue
            score = _score(query, node.label)
            if score >= threshold and score > best_score:
                best_score = score
                best_node = node
        return best_node

    def _builtin_decide_action(
        self,
        goal: str,
        last_action: str | None,
        nodes: Sequence[UiNode],
        screen_name: str | None,
    ) -> ExecutorOutput:
        goal_clean = goal.strip()
        goal_low = goal_clean.lower()

        # 1. "open <App>"
        if goal_low.startswith("open "):
            target_app = goal_clean[5:].strip()
            if screen_name and _score(target_app, screen_name) >= config.FUZZY_MATCH_THRESHOLD:
                return ExecutorOutput(action="done", id=None, text=None)
            node = self._best_node_match(target_app, nodes, clickable_only=True) or self._best_node_match(
                target_app, nodes, clickable_only=False
            )
            if node is not None:
                if last_action and last_action.lower() == f"tapped:{node.label.lower()}":
                    return ExecutorOutput(action="done", id=None, text=None)
                return ExecutorOutput(action="tap", id=node.id, text=None)
            return ExecutorOutput(action="swipe_up", id=None, text=None)

        # 2. "turn on/off <Setting>"
        m_toggle = re.match(r"^turn\s+(on|off)\s+(.+)$", goal_clean, re.IGNORECASE)
        if m_toggle:
            desired = m_toggle.group(1).lower()
            target = m_toggle.group(2).strip()
            node = self._best_node_match(target, nodes, clickable_only=False)
            if node is not None:
                if node.state == desired:
                    return ExecutorOutput(action="done", id=None, text=None)
                if node.state is None and last_action and last_action.lower() == f"tapped:{node.label.lower()}":
                    return ExecutorOutput(action="done", id=None, text=None)
                return ExecutorOutput(action="tap", id=node.id, text=None)
            return ExecutorOutput(action="swipe_up", id=None, text=None)

        # 3. "type <payload>" / "enter <payload>"
        m_type = re.match(r"^(?:type|enter)\s+(.+)$", goal_clean, re.IGNORECASE)
        if m_type:
            payload = m_type.group(1).strip()
            if last_action and (
                last_action == f"typed:{payload}"
                or last_action.lower().startswith("typed:")
            ):
                return ExecutorOutput(action="done", id=None, text=None)
            editable_nodes = [n for n in nodes if n.editable]
            if not editable_nodes:
                editable_nodes = [
                    n for n in nodes
                    if n.type == "input"
                    or any(w in n.label.lower() for w in ("search", "find", "query", "type", "edit"))
                ]
            if editable_nodes:
                return ExecutorOutput(action="type", id=editable_nodes[0].id, text=payload)
            return ExecutorOutput(action="done", id=None, text=None)

        # 4. "back" / "go back"
        if goal_low in {"back", "go back"}:
            if last_action == "back":
                return ExecutorOutput(action="done", id=None, text=None)
            return ExecutorOutput(action="back", id=None, text=None)

        # 5. Explicit directional swipes
        if goal_low in {"swipe_up", "swipe up", "scroll down"}:
            if last_action == "swipe_up":
                return ExecutorOutput(action="done", id=None, text=None)
            return ExecutorOutput(action="swipe_up", id=None, text=None)
        if goal_low in {"swipe_down", "swipe down", "scroll up"}:
            if last_action == "swipe_down":
                return ExecutorOutput(action="done", id=None, text=None)
            return ExecutorOutput(action="swipe_down", id=None, text=None)
        if goal_low in {"swipe_left", "swipe left"}:
            return ExecutorOutput(action="swipe_left", id=None, text=None)
        if goal_low in {"swipe_right", "swipe right"}:
            return ExecutorOutput(action="swipe_right", id=None, text=None)

        # 6. "attach <desc> photo"
        m_attach = re.match(r"^attach\s+(?:(?P<desc>.+?)\s+)?photo$", goal_clean, re.IGNORECASE)
        if m_attach:
            desc = (m_attach.group("desc") or "").strip()
            if last_action and last_action.lower().startswith("tapped:"):
                tapped_label = last_action[7:].strip().lower()
                if (desc and desc.lower() in tapped_label) or ("photo" in tapped_label and "attach" not in tapped_label):
                    return ExecutorOutput(action="done", id=None, text=None)

            # Try specific photo match first (e.g., "Mandir Photo")
            if desc:
                photo_node = self._best_node_match(f"{desc} photo", nodes, clickable_only=True) or self._best_node_match(
                    desc, nodes, clickable_only=True
                )
                if photo_node is not None:
                    return ExecutorOutput(action="tap", id=photo_node.id, text=None)

            # Next try attachment / gallery entry buttons, avoiding repeating the exact last tap
            for trigger in ("Gallery", "Photos", "Attach", "Photo", "Media", "Camera"):
                trig_node = self._best_node_match(trigger, nodes, clickable_only=True)
                if trig_node is not None and (
                    not last_action or last_action.lower() != f"tapped:{trig_node.label.lower()}"
                ):
                    return ExecutorOutput(action="tap", id=trig_node.id, text=None)

            return ExecutorOutput(action="swipe_up", id=None, text=None)

        # 7. "tap <Target>" or generic target
        target = goal_clean[4:].strip() if goal_low.startswith("tap ") else goal_clean
        if last_action and last_action.lower().startswith("tapped:"):
            tapped_label = last_action[7:].strip()
            if (
                _score(target, tapped_label) >= config.FUZZY_MATCH_THRESHOLD
                or target.lower() in ("search", "find", "menu", "back", "done")
            ):
                return ExecutorOutput(action="done", id=None, text=None)

        node = self._best_node_match(target, nodes, clickable_only=True) or self._best_node_match(
            target, nodes, clickable_only=False
        )
        if node is None and any(w in target.lower() for w in ("pay", "send", "confirm")):
            for fallback_btn in ("Send", "Pay", "Confirm", "Confirm Payment"):
                node = self._best_node_match(fallback_btn, nodes, clickable_only=True)
                if node is not None:
                    break

        if node is None and any(w in target.lower() for w in ("search", "find", "query")):
            # Case-insensitive substring match on any node containing "search"
            for n in nodes:
                nl = n.label.lower()
                if "search" in nl or "find" in nl:
                    node = n
                    break
            # If search input already present on screen, select it
            if node is None:
                editable_nodes = [n for n in nodes if n.editable]
                if editable_nodes:
                    node = editable_nodes[0]

        if node is not None:
            return ExecutorOutput(action="tap", id=node.id, text=None)

        # Header targets like "Search" are at the top of the screen: do NOT scroll down away from them!
        if any(w in target.lower() for w in ("search", "menu", "profile", "account")):
            editable_nodes = [n for n in nodes if n.editable]
            if editable_nodes:
                return ExecutorOutput(action="tap", id=editable_nodes[0].id, text=None)
            return ExecutorOutput(action="done", id=None, text=None)

        # If the last action was typing into a search box, don't scroll away from suggestions!
        if last_action and "typed:" in last_action.lower():
            candidate_suggestions = [
                n for n in nodes
                if not n.editable
                and n.type != "input"
                and not any(w in n.label.lower() for w in ("navigate up", "back", "clear query", "voice search", "search youtube", "search"))
            ]
            if candidate_suggestions:
                return ExecutorOutput(action="tap", id=candidate_suggestions[0].id, text=None)
            return ExecutorOutput(action="done", id=None, text=None)

        return ExecutorOutput(action="swipe_up", id=None, text=None)
