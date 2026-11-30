from __future__ import annotations

import json
from typing import Any, Sequence

from schemas import UiNode

PLANNER_SYSTEM_PROMPT = """You are a compact Android task planner.
Output ONLY valid JSON matching this exact schema with all keys present:
{"steps": [string], "clarify": string | null}

Rules:
1. Prefix every app launch step with "open " (for example: "open WhatsApp", "open Settings", "open YouTube").
2. Preserve proper nouns (person names, place names, photo descriptors, app names) verbatim from <raw> alongside <english>.
3. If critical details are missing (for example, missing recipient or app in "Send this photo"), return "steps": [] and one short clarifying question in "clarify". Otherwise set "clarify": null.
4. Keep steps concise, ordered, and actionable on Android UI.

Examples:
<raw>WhatsApp pe Rahul ko mandir wala photo bhej do</raw>
<english>Send the temple photo to Rahul on WhatsApp</english>
Output: {"steps": ["open WhatsApp", "tap Rahul", "attach mandir photo", "tap Send"], "clarify": null}

<raw>Turn off Wi-Fi and open YouTube</raw>
<english>Turn off Wi-Fi and open YouTube</english>
Output: {"steps": ["open Settings", "turn off Wi-Fi", "open YouTube"], "clarify": null}

<raw>Ei photo ta pathiye dao</raw>
<english>Send this photo</english>
Output: {"steps": [], "clarify": "Which app and person should I send the photo to?"}"""

EXECUTOR_SYSTEM_PROMPT = """You are a compact Android UI action executor.
Output ONLY valid JSON matching this exact schema with all keys present:
{"action": "tap"|"type"|"swipe_up"|"swipe_down"|"swipe_left"|"swipe_right"|"back"|"done", "id": int | null, "text": string | null}

Rules:
1. Pick exactly one next action to advance <goal> given <last_action> and <ui>.
2. Never use pixel coordinates. Reference interactive elements ONLY by their integer "id" from <ui>.
3. Set "id" to an integer present in <ui> for "tap" and "type"; otherwise set "id": null.
4. Set "text" to the string to enter only when "action" is "type"; otherwise set "text": null.
5. Return {"action": "done", "id": null, "text": null} when <goal> is already achieved on screen.
6. Use "swipe_up" or "swipe_down" when the target element is likely off-screen."""


def build_planner_messages(
    raw_text: str,
    english_text: str,
    locale: str = "en-IN",
    installed_apps: Sequence[str] | None = None,
) -> list[dict[str, str]]:
    apps_list = [app.strip() for app in (installed_apps or []) if app and app.strip()]
    apps_str = ", ".join(apps_list) if apps_list else "none"
    user_content = (
        f"<locale>{locale}</locale>\n"
        f"<raw>{raw_text}</raw>\n"
        f"<english>{english_text}</english>\n"
        f"<apps>{apps_str}</apps>"
    )
    return [
        {"role": "system", "content": PLANNER_SYSTEM_PROMPT},
        {"role": "user", "content": user_content},
    ]


def _sanitize_ui_nodes(ui_nodes: Sequence[UiNode | dict[str, Any]]) -> list[dict[str, Any]]:
    sanitized: list[dict[str, Any]] = []
    for node in ui_nodes:
        if isinstance(node, UiNode):
            sanitized.append(node.model_dump())
        elif isinstance(node, dict):
            projected = {
                "id": node["id"],
                "label": node["label"],
                "type": node.get("type", "button"),
                "clickable": bool(node.get("clickable", True)),
                "editable": bool(node.get("editable", False)),
                "state": node.get("state"),
            }
            validated = UiNode.model_validate(projected)
            sanitized.append(validated.model_dump())
    return sanitized


def build_executor_messages(
    goal: str,
    last_action: str | None,
    ui_nodes: Sequence[UiNode | dict[str, Any]],
    screen_name: str | None = None,
) -> list[dict[str, str]]:
    compact_nodes = _sanitize_ui_nodes(ui_nodes)
    ui_json = json.dumps(compact_nodes, ensure_ascii=False, separators=(",", ":"))
    parts = [
        f"<goal>{goal}</goal>",
        f"<last_action>{last_action or 'none'}</last_action>",
    ]
    if screen_name:
        parts.append(f"<screen>{screen_name}</screen>")
    parts.append(f"<ui>{ui_json}</ui>")
    return [
        {"role": "system", "content": EXECUTOR_SYSTEM_PROMPT},
        {"role": "user", "content": "\n".join(parts)},
    ]
