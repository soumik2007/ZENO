from __future__ import annotations

import copy
from typing import Annotated, Any, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter


# ---------------------------------------------------------------------------
# Strict 1B LLM Output Contracts (temperature = 0.0)
# ---------------------------------------------------------------------------


class PlannerOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    steps: list[str]
    clarify: str | None


class ExecutorOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal[
        "tap",
        "type",
        "swipe_up",
        "swipe_down",
        "swipe_left",
        "swipe_right",
        "back",
        "done",
    ]
    id: int | None
    text: str | None


def _normalize_schema_node(node: Any) -> None:
    if not isinstance(node, dict):
        return

    defs = node.get("$defs")
    if isinstance(defs, dict):
        for sub in defs.values():
            _normalize_schema_node(sub)

    definitions = node.get("definitions")
    if isinstance(definitions, dict):
        for sub in definitions.values():
            _normalize_schema_node(sub)

    properties = node.get("properties")
    if isinstance(properties, dict):
        for prop_schema in properties.values():
            _normalize_schema_node(prop_schema)

    items = node.get("items")
    if isinstance(items, dict):
        _normalize_schema_node(items)
    elif isinstance(items, list):
        for item in items:
            _normalize_schema_node(item)

    prefix_items = node.get("prefixItems")
    if isinstance(prefix_items, list):
        for item in prefix_items:
            _normalize_schema_node(item)

    additional_props = node.get("additionalProperties")
    if isinstance(additional_props, dict):
        _normalize_schema_node(additional_props)

    any_of = node.get("anyOf")
    if isinstance(any_of, list):
        for branch in any_of:
            _normalize_schema_node(branch)

        has_null = any(isinstance(b, dict) and b.get("type") == "null" for b in any_of)
        non_null = [b for b in any_of if not (isinstance(b, dict) and b.get("type") == "null")]

        if has_null and non_null and all(isinstance(b, dict) and "type" in b and "$ref" not in b for b in non_null):
            types: list[str] = []
            for branch in non_null:
                branch_type = branch["type"]
                if isinstance(branch_type, list):
                    for t in branch_type:
                        if t != "null" and t not in types:
                            types.append(t)
                elif isinstance(branch_type, str) and branch_type != "null" and branch_type not in types:
                    types.append(branch_type)
            types.append("null")

            if len(non_null) == 1:
                for k, v in non_null[0].items():
                    if k not in ("type", "title", "description", "default"):
                        node[k] = v

            node["type"] = types
            del node["anyOf"]

    if node.get("type") == "object" or isinstance(properties, dict):
        node["additionalProperties"] = False
        if isinstance(properties, dict):
            node["required"] = list(properties.keys())

    node.pop("default", None)


def strict_json_schema(model_cls: type[BaseModel]) -> dict[str, Any]:
    """Return a JSON Schema with all keys required, nullable type arrays, and additionalProperties=False."""
    schema = copy.deepcopy(model_cls.model_json_schema())
    _normalize_schema_node(schema)
    return schema


# ---------------------------------------------------------------------------
# UI & WebSocket Protocol Contracts (PROJECT.md § Interface Contracts § 4)
# ---------------------------------------------------------------------------


class InstalledApp(BaseModel):
    package: str
    label: str


class UiNode(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int
    label: str
    type: str = "button"
    clickable: bool = True
    editable: bool = False
    state: Literal["on", "off"] | None = None


class RegisterClientEvent(BaseModel):
    type: Literal["register_client"] = "register_client"
    client_type: Literal["android", "console"]
    locale: str = "en-IN"
    device_name: str | None = None
    installed_apps: list[InstalledApp | str] = Field(default_factory=list)


class SetLocaleEvent(BaseModel):
    type: Literal["set_locale"] = "set_locale"
    locale: str


class VoiceCommandEvent(BaseModel):
    type: Literal["voice_command"] = "voice_command"
    text: str
    confidence: float
    duration_ms: int
    locale: str | None = None


class UiSnapshotEvent(BaseModel):
    type: Literal["ui_snapshot"] = "ui_snapshot"
    package_name: str | None = None
    screen_name: str | None = None
    secure_screen: bool = False
    nodes: list[UiNode] = Field(default_factory=list)
    installed_apps: list[InstalledApp | str] | None = None


class ConfirmResponseEvent(BaseModel):
    type: Literal["confirm_response"] = "confirm_response"
    approved: bool


class CancelEvent(BaseModel):
    type: Literal["cancel"] = "cancel"


ClientEvent = Annotated[
    Union[
        RegisterClientEvent,
        SetLocaleEvent,
        VoiceCommandEvent,
        UiSnapshotEvent,
        ConfirmResponseEvent,
        CancelEvent,
    ],
    Field(discriminator="type"),
]

_CLIENT_EVENT_ADAPTER: TypeAdapter[ClientEvent] = TypeAdapter(ClientEvent)


def parse_client_event(data: dict[str, Any]) -> ClientEvent:
    return _CLIENT_EVENT_ADAPTER.validate_python(data)


class StateUpdateEvent(BaseModel):
    type: Literal["state_update"] = "state_update"
    state: str
    message: str | None = None
    step_index: int | None = None
    total_steps: int | None = None
    fsm_history: list[str] | None = None
    gateway: dict[str, Any] | None = None
    spatial_memory: dict[str, Any] | None = None
    planner_log: list[dict[str, Any]] | None = None
    ui_snapshot: dict[str, Any] | None = None
    android_connected: bool | None = None


class ClarifyPromptEvent(BaseModel):
    type: Literal["clarify_prompt"] = "clarify_prompt"
    message: str
    options: list[str] | None = None


class ExecuteActionEvent(BaseModel):
    type: Literal["execute_action"] = "execute_action"
    action: Literal[
        "tap",
        "type",
        "swipe_up",
        "swipe_down",
        "swipe_left",
        "swipe_right",
        "home",
        "back",
        "launch_package",
        "snapshot",
        "done",
    ]
    id: int | None = None
    text: str | None = None
    package_name: str | None = None
    status_text: str


class RequestConfirmationEvent(BaseModel):
    type: Literal["request_confirmation"] = "request_confirmation"
    action: str
    id: int | None = None
    label: str
    prompt: str
    yes_words: list[str]
    no_words: list[str]


class SpeakAndShowEvent(BaseModel):
    type: Literal["speak_and_show"] = "speak_and_show"
    message: str
    state: str


class DoneEvent(BaseModel):
    type: Literal["done"] = "done"
    message: str


class ErrorEvent(BaseModel):
    type: Literal["error"] = "error"
    code: str
    message: str


ServerEvent = Annotated[
    Union[
        StateUpdateEvent,
        ClarifyPromptEvent,
        ExecuteActionEvent,
        RequestConfirmationEvent,
        SpeakAndShowEvent,
        DoneEvent,
        ErrorEvent,
    ],
    Field(discriminator="type"),
]
