"""Single canonical tool registry for html-notes's in-repo agent harness.

Replaces all 7 previously drifting schema/manifest files with one Python +
Pydantic v2 source of truth. OpenAI function-calling tool schemas are generated
directly from each tool's Pydantic `args_model`.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Literal, Optional, Tuple, Type

from pydantic import BaseModel, ValidationError

from app.harness.json_repair import parse_llm_json_object

logger = logging.getLogger("html_notes.harness.registry")

SideEffect = Literal["read", "ui_mutate", "write", "external_action"]


class EmptyToolArgs(BaseModel):
    """Shared Pydantic argument schema for parameterless harness tools."""


@dataclass
class ToolSpec:
    name: str
    description: str
    args_model: Type[BaseModel]
    handler: Callable[[BaseModel, Any], Awaitable[Dict[str, Any]]]
    category: str = "general"
    side_effect: SideEffect = "read"
    destructive: bool = False
    max_repeats: int = 2

    def openai_schema(self) -> Dict[str, Any]:
        raw = self.args_model.model_json_schema()
        # Strip Pydantic metadata noise so local models get clean, compact schemas
        cleaned = _clean_json_schema(raw)
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": cleaned,
            },
        }


def _clean_json_schema(schema: Dict[str, Any]) -> Dict[str, Any]:
    """Produce a compact OpenAI-compatible JSON schema without redundant titles."""
    out: Dict[str, Any] = {}
    for k, v in schema.items():
        if k == "title":
            continue
        if isinstance(v, dict):
            out[k] = _clean_json_schema(v)
        elif isinstance(v, list):
            out[k] = [_clean_json_schema(x) if isinstance(x, dict) else x for x in v]
        else:
            out[k] = v
    if "type" not in out and "properties" in out:
        out["type"] = "object"
    return out


class ToolRegistry:
    """In-repo canonical registry of all agent-callable tools."""

    def __init__(self) -> None:
        self._tools: Dict[str, ToolSpec] = {}

    def register(
        self,
        *,
        name: str,
        description: str,
        args_model: Type[BaseModel],
        category: str = "general",
        side_effect: SideEffect = "read",
        destructive: bool = False,
        max_repeats: int = 2,
    ) -> Callable[[Callable[[BaseModel, Any], Awaitable[Dict[str, Any]]]], Callable[[BaseModel, Any], Awaitable[Dict[str, Any]]]]:
        def _decorator(fn: Callable[[BaseModel, Any], Awaitable[Dict[str, Any]]]):
            if name in self._tools:
                raise ValueError(f"Duplicate tool registration: {name}")
            self._tools[name] = ToolSpec(
                name=name,
                description=description.strip(),
                args_model=args_model,
                handler=fn,
                category=category,
                side_effect=side_effect,
                destructive=destructive,
                max_repeats=max_repeats,
            )
            return fn

        return _decorator

    def register_spec(self, spec: ToolSpec) -> None:
        if spec.name in self._tools:
            raise ValueError(f"Duplicate tool registration: {spec.name}")
        self._tools[spec.name] = spec

    def get(self, name: str) -> Optional[ToolSpec]:
        return self._tools.get(name)

    def names(self) -> List[str]:
        return list(self._tools.keys())

    def all_specs(self) -> List[ToolSpec]:
        return list(self._tools.values())

    def openai_tools(self, categories: Optional[List[str]] = None) -> List[Dict[str, Any]]:
        specs = self._tools.values()
        if categories:
            allowed = set(categories)
            specs = [s for s in specs if s.category in allowed]
        return [s.openai_schema() for s in specs]

    def validate_args(self, name: str, raw_args: Any) -> Tuple[Optional[BaseModel], Optional[str]]:
        spec = self._tools.get(name)
        if spec is None:
            return None, f"Unknown tool '{name}'. Available tools: {', '.join(sorted(self._tools.keys()))}"
        # Never accept truncated string values for mutating/write tools so partial
        # generations cannot overwrite saved notes or canvas state.
        allow_trunc = spec.side_effect == "read"
        parsed_args, parse_err = parse_llm_json_object(raw_args, allow_truncated_strings=allow_trunc)
        if parse_err or parsed_args is None:
            return None, f"{parse_err or 'Invalid JSON arguments'} for {name}"
        try:
            return spec.args_model.model_validate(parsed_args), None
        except ValidationError as e:
            compact = "; ".join(
                f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}"
                for err in e.errors()[:4]
            )
            expected_keys = ", ".join(spec.args_model.model_fields.keys())
            hint = f" (expected keys: {expected_keys})" if expected_keys else ""
            return None, f"Invalid arguments for {name}: {compact}{hint}"


# Shared singleton registry populated on import of `app.harness.tools`
tool_registry = ToolRegistry()
