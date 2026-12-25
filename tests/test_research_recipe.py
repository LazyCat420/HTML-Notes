"""Recipe/research answers must carry page content and a full card answer.

Covers the two halves of the recipe failure:
1. `web_search` attaches readable page excerpts to the top hits so the model
   sees ingredients/steps instead of only short snippets.
2. The system prompt requires using those excerpts (or `read_web_page`) and
   writing the full recipe/explanation into the data_card, without the old
   "1 research step" stop-fast rule that contradicted that.
"""
import asyncio

import pytest

from app.harness.hooks import HarnessTurnContext
from app.harness.prompt import build_system_prompt
from app.harness.tools import research_tools


def _run(coro):
    return asyncio.run(coro)


def test_web_search_attaches_content_to_top_two_results_only(monkeypatch):
    import app.main as m

    hits = [
        {"title": "Thai Green Curry", "url": "https://recipes.example/one", "snippet": "Spicy curry."},
        {"title": "Thai Green Curry Steps", "url": "https://recipes.example/two", "snippet": "Curry paste."},
        {"title": "Third Recipe", "url": "https://recipes.example/three", "snippet": "Other."},
    ]

    async def fake_search(query, limit=6):
        return hits, False

    calls = {}

    async def fake_fetch(results, *, limit, max_chars, timeout_s, context_label):
        calls.update({
            "results": results,
            "limit": limit,
            "max_chars": max_chars,
            "timeout_s": timeout_s,
            "context_label": context_label,
        })
        return ["400g coconut milk; simmer 10 min", "  fry paste, add milk  "]

    monkeypatch.setattr(m, "web_search_ex", fake_search)
    monkeypatch.setattr(research_tools, "fetch_top_result_page_texts", fake_fetch)

    out = _run(research_tools._web_search(
        research_tools.WebSearchArgs(query="thai green curry recipe"),
        HarnessTurnContext(session_id="s-recipe", user_message="thai green curry recipe"),
    ))

    assert calls["limit"] == 2
    assert calls["max_chars"] == 1800
    assert calls["timeout_s"] == 20.0
    assert "web_search(" in calls["context_label"]
    results = out["results"]
    assert len(results) == 3
    assert results[0]["content"] == "400g coconut milk; simmer 10 min"
    assert results[1]["content"] == "fry paste, add milk"
    assert "content" not in results[2]
    assert out["count"] == 3


def test_web_search_survives_page_fetch_failure(monkeypatch):
    import app.main as m

    hits = [{"title": "Soup", "url": "https://recipes.example/soup", "snippet": "Warm."}]

    async def fake_search(query, limit=6):
        return hits, False

    async def boom(*args, **kwargs):
        raise RuntimeError("page fetch exploded")

    monkeypatch.setattr(m, "web_search_ex", fake_search)
    monkeypatch.setattr(research_tools, "fetch_top_result_page_texts", boom)

    out = _run(research_tools._web_search(
        research_tools.WebSearchArgs(query="soup recipe"),
        HarnessTurnContext(session_id="s-recipe-fail", user_message="soup recipe"),
    ))

    assert out["count"] == 1
    assert out["results"][0]["title"] == "Soup"
    assert "content" not in out["results"][0]


def test_system_prompt_requires_full_recipe_answer_and_page_content():
    prompt = build_system_prompt(HarnessTurnContext(
        session_id="s-prompt",
        user_message="how do I make thai green curry?",
    ))

    assert "1 research step" not in prompt
    assert "STOP FAST" not in prompt
    assert "`content`" in prompt
    assert "read_web_page" in prompt
    assert "not just a link list" in prompt
    assert "ingredients + step-by-step method" in prompt
    assert "supporting links only" in prompt
    assert "do NOT add a year to evergreen recipes" in prompt
