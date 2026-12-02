"""No-blank-list contract & list builder guards."""
import os
import pytest

os.environ.setdefault("DATABASE_URL", "data/test_list_routing.db")

from app import main as m
from app import config
from app.list_config import ListBuildUnavailable, build_list_config


@pytest.mark.parametrize("text", [
    "give me a grocery list",
    "make a shopping list for tacos",
    "add a checklist",
    "to-do list",
    "to do list for moving",
    "make me a list of chores",
    "the guest list",
    "gift list ideas",
    "watchlist",
    "make me a list of baby names",
    "start a new list",
    "christmas list",
    "list of baby names",
    "i need a list for my camping trip",
    "add a list",
    "build me a list for costco",
    "camping list",
    "draft a list for the party",
])
def test_real_list_asks_still_match(text):
    assert m.LIST_INTENT_RE.search(text), text


@pytest.mark.asyncio
async def test_build_list_raises_on_none(monkeypatch):
    async def fake(_prompt):
        return None
    monkeypatch.setattr(m, "fast_llm_json", fake)
    with pytest.raises(ListBuildUnavailable):
        await build_list_config("give me a grocery list")


@pytest.mark.asyncio
async def test_build_list_raises_on_empty_items(monkeypatch):
    async def fake(_prompt):
        return {"title": "x", "items": []}
    monkeypatch.setattr(m, "fast_llm_json", fake)
    with pytest.raises(ListBuildUnavailable):
        await build_list_config("give me a grocery list")


@pytest.mark.asyncio
async def test_build_list_returns_title_and_items(monkeypatch):
    async def fake(_prompt):
        return {"title": "T", "items": ["a", "b"]}
    monkeypatch.setattr(m, "fast_llm_json", fake)
    result = await build_list_config("give me a grocery list")
    assert result["title"] == "T"
    assert result["items"] == ["a", "b"]


def test_jetson_endpoint_in_default_cluster():
    assert "http://10.0.0.30:8000" in config.VLLM_ENDPOINTS, config.VLLM_ENDPOINTS
    assert any("10.0.0.30" in u for u in m._configured_vllm_urls()), \
        m._configured_vllm_urls()
