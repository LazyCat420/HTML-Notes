"""Repo-owned Agentic Harness for HTML-Notes."""
from app.harness.hooks import HarnessTurnContext, HookPipeline
from app.harness.llm_gateway import LLMGateway, LLMGatewayError, get_llm_gateway
from app.harness.loop import AgentHarness
from app.harness.registry import ToolRegistry, ToolSpec, tool_registry

__all__ = [
    "AgentHarness",
    "HarnessTurnContext",
    "HookPipeline",
    "LLMGateway",
    "LLMGatewayError",
    "ToolRegistry",
    "ToolSpec",
    "get_llm_gateway",
    "tool_registry",
]
