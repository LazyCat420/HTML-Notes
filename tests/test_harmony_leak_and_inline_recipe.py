"""Regression tests for Harmony system-prompt/tool-schema leaks and inline-bullet recipe parsing."""
from __future__ import annotations

import json
import pytest

from app.harness import llm_gateway as gw_mod
from app.harness.json_repair import (
    has_repetitive_line_loop,
    is_degenerate_prompt_echo,
    looks_like_tool_markup,
    strip_dangling_tool_markup,
)
from app.recipe_text import (
    _recipe_answer_is_substantive,
    _recipe_sections,
    _substantive_ingredients,
    _substantive_steps,
)
from bench.jarvis.gates import check_universal_gates


LEAKED_HARMONY_PAYLOAD = (
    'filtered through the unified quality & PR-spam guardrail. For stock market or finance news, '
    'prefer market_briefing.", "parameters": {"properties": {"topic": {"default": "", '
    '"description": "Specific news topic (leave blank for top general headlines)."}}, '
    '"required": []}}, {"name": "get_images", "description": "Find verified images for a visual subject.", '
    '"parameters": {"properties": {"query": {"description": "Visual subject."}}, "required": ["query"]}}]}\n\n'
    "You are an AI assistant accessed via an API.\n\n"
    "# Valid channels: analysis, commentary, final. Channel must be included for every message.\n\n"
    + "\n\n".join(["# Juice: 128"] * 24)
)

INLINE_BULLET_TIKKA_RECIPE = (
    "article\nChicken Tikka Masala\nclose\n"
    "CHICKEN TIKKA MARINADE • 600 g (1.2 lb) boneless, skinless chicken thighs, cut into 3 cm cubes "
    "• 1/2 cup plain full-fat yogurt • 6 cloves garlic, minced • 1 tbsp fresh ginger, grated "
    "• 1 tsp garam masala • 1 tsp each salt, ground cumin, ground coriander, paprika "
    "• 1 tbsp vegetable oil • 1/8 tsp cayenne • Pinch black pepper • 2 tsp lemon juice\n"
    "CURRY SAUCE SPICES • 2 tsp turmeric • 1 tbsp garam masala • 2 tsp ground coriander "
    "• 1 tsp ground cumin • 1/8 tsp cardamom powder • 1/8 tsp cayenne\n"
    "CURRY SAUCE • 3 tbsp vegetable oil • 30 g (2 tbsp) unsalted butter • 1 onion, finely chopped "
    "• 1 tsp salt • 2 tbsp fresh ginger, grated • 6 cloves garlic, crushed • 1 tbsp paprika "
    "• 400 ml tomato passata • 400 ml water • 100 ml cream • 1 tsp sugar • 50 g unsalted butter\n"
    "METHOD\n"
    "1. MARINATE: Mix all marinade ingredients except the chicken in a bowl, add chicken and chill 3 hours.\n"
    "2. CHAR THE CHICKEN: Heat 1 tbsp oil in a non-stick pan over high heat and char chicken 2 minutes per side.\n"
    "3. START THE SAUCE: Cook onion, ginger and salt in oil and butter 5-7 minutes until golden.\n"
    "4. BLOOM THE SPICES: Reduce heat to medium, add garlic, paprika and curry sauce spices and stir 2 minutes.\n"
    "5. SIMMER: Add tomato passata and water, cover and simmer 15 minutes.\n"
    "6. BLEND: Puree the sauce with a stick blender until silky smooth.\n"
    "7. FINISH: Stir in cream, sugar, butter and chicken and simmer until cooked through.\n"
    "8. SERVE over basmati rice with fresh coriander and naan.\n"
    "NOTES • Use a neutral high-smoke-point oil (canola, grapeseed, coconut) — not olive oil. "
    "• Leftovers keep 3 days in the fridge or 3 months frozen.\n"
)


def test_harmony_tool_schema_leak_detected_and_rejected() -> None:
    assert looks_like_tool_markup(LEAKED_HARMONY_PAYLOAD) is True
    assert has_repetitive_line_loop(LEAKED_HARMONY_PAYLOAD) is True
    assert is_degenerate_prompt_echo(LEAKED_HARMONY_PAYLOAD, "make it dairy-free and double the servings") is True

    stripped = strip_dangling_tool_markup(LEAKED_HARMONY_PAYLOAD)
    assert '"parameters": {"properties":' not in stripped
    assert "# Valid channels:" not in stripped
    assert "# Juice: 128" not in stripped

    checks: dict[str, tuple[bool, str]] = {}
    parsed = {"text": "", "answer_prose": "", "widgets": []}
    check_universal_gates(parsed, LEAKED_HARMONY_PAYLOAD, lambda name, ok, detail: checks.__setitem__(name, (ok, detail)))
    assert checks["no_tool_leak"][0] is False
    assert checks["no_degenerate_reply"][0] is False


def test_code_block_tool_schema_and_normal_prose_not_flagged() -> None:
    fenced_example = (
        "Here is how an OpenAI tool schema looks:\n"
        "```json\n"
        '{"name": "get_weather", "description": "Fetch weather for a city.", '
        '"parameters": {"properties": {"city": {"type": "string"}}}}\n'
        "```\n"
    )
    assert looks_like_tool_markup(fenced_example) is False
    assert is_degenerate_prompt_echo(fenced_example, "show me an OpenAI tool schema example") is False

    normal_table = "\n".join(
        ["| Item | Qty |", "| --- | --- |"]
        + [f"| Ingredient {i} | {i} tbsp |" for i in range(1, 11)]
    )
    assert has_repetitive_line_loop(normal_table) is False
    assert is_degenerate_prompt_echo(normal_table, "give me a table") is False

    long_prose = (
        "To make chicken tikka masala dairy-free and double the yield to 10 servings, replace the yogurt "
        "in the marinade with unsweetened coconut yogurt, swap the butter for neutral oil or vegan butter, "
        "and finish the simmered tomato sauce with full-fat coconut cream instead of heavy cream."
    )
    assert looks_like_tool_markup(long_prose) is False
    assert has_repetitive_line_loop(long_prose) is False
    assert is_degenerate_prompt_echo(long_prose, "make it dairy-free and double the servings") is False


def test_inline_bullet_recipe_extracts_ingredients_and_excludes_notes() -> None:
    ingredients, steps = _recipe_sections(INLINE_BULLET_TIKKA_RECIPE)
    sub_ing = _substantive_ingredients(ingredients)
    sub_steps = _substantive_steps(steps)
    assert len(sub_ing) >= 20
    assert len(sub_steps) == 8
    assert not any("Leftovers keep 3 days" in item for item in sub_ing)
    assert not any("high-smoke-point oil" in item for item in sub_ing)


def test_inline_bullet_metadata_header_does_not_false_positive() -> None:
    meta_only = "Prep: 15 min • Cook: 30 min • Serves 4\nTotal time: 45 min • Difficulty: Easy\n"
    ingredients, _steps = _recipe_sections(meta_only)
    assert _substantive_ingredients(ingredients) == []


@pytest.mark.asyncio
async def test_toolless_final_pass_fails_over_after_clean_prefix_and_harmony_leak(monkeypatch) -> None:
    gw_mod.reset_caches()
    clean_prefix = (
        "Here is your updated dairy-free chicken tikka masala recipe card with doubled servings "
        "using coconut yogurt for the marinade, neutral oil instead of butter, and full-fat coconut "
        "cream to finish the spiced tomato sauce smoothly for ten generous portions.\n\n"
    )
    assert len(clean_prefix) > 220
    leaked_tail = "# Valid channels: analysis, commentary, final.\n\n" + "\n".join(["# Juice: 128"] * 10)
    backup_reply = "Updated the card to a dairy-free 10-serving chicken tikka masala with coconut cream."

    class _FakeResp:
        status_code = 200
        def __init__(self, lines: list[str]) -> None:
            self._lines = lines
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def aiter_lines(self):
            for ln in self._lines:
                yield ln

    seen_urls: list[str] = []

    class _FakeClient:
        def __init__(self, *a, **kw) -> None: pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def get(self, url, **kw):
            mid = "DeepSeek-Primary" if "primary" in url else "Qwen-Backup"
            return type("_R", (), {"status_code": 200, "json": lambda self: {"data": [{"id": mid}]}})()
        def stream(self, method, url, **kw):
            seen_urls.append(url)
            if "primary" in url:
                return _FakeResp([
                    f"data: {json.dumps({'choices': [{'delta': {'content': clean_prefix}}]})}",
                    f"data: {json.dumps({'choices': [{'delta': {'content': leaked_tail}, 'finish_reason': 'stop'}]})}",
                    "data: [DONE]",
                ])
            return _FakeResp([
                f"data: {json.dumps({'choices': [{'delta': {'content': backup_reply}, 'finish_reason': 'stop'}]})}",
                "data: [DONE]",
            ])

    monkeypatch.setattr(gw_mod.httpx, "AsyncClient", _FakeClient)
    gw = gw_mod.LLMGateway(las_url="http://primary.local:5591", fallback_endpoints=["http://backup.local:8000"])
    evs = [
        ev async for ev in gw.stream_chat(
            [{"role": "user", "content": "make it dairy-free and double the servings"}],
            tools=None,
            validate_full=True,
        )
    ]
    out = "".join(ev.text for ev in evs if ev.kind == "text_delta")
    assert out == backup_reply
    assert "# Valid channels:" not in out
    assert "# Juice: 128" not in out
    assert len(seen_urls) == 2


def test_native_harmony_namespace_functions_schema_detected() -> None:
    native_harmony = (
        "# Tools\n\n"
        "## functions\n\n"
        "namespace functions {\n"
        "// Find verified images for a visual subject\n"
        "type get_images = (_: { query: string }) => any;\n"
        "}\n"
    )
    assert looks_like_tool_markup(native_harmony) is True
    assert is_degenerate_prompt_echo(native_harmony, "show me pictures of alps") is True

    fenced = f"Example TypeScript namespace:\n```ts\n{native_harmony}```\n"
    assert looks_like_tool_markup(fenced) is False


def test_ingredients_heading_splits_inline_bullets() -> None:
    for header in (
        "Ingredients:\n• 2 eggs • 1 cup flour • 1 cup milk",
        "Ingredients: 2 eggs • 1 cup flour • 1 cup milk",
        "BATTER • 2 eggs • 1 cup flour • 1 cup milk",
    ):
        recipe = f"{header}\nMethod\n1. Mix everything in a bowl.\n2. Cook in a skillet until golden."
        ing, steps = _recipe_sections(recipe)
        assert len(_substantive_ingredients(ing)) == 3
        assert len(_substantive_steps(steps)) == 2
        assert _recipe_answer_is_substantive(recipe) is True


def test_single_ingredient_component_lines_recovered() -> None:
    mixed = "SAUCE • 1 cup cream\nBASE • 2 eggs • 100 g flour • salt to taste"
    ing, _ = _recipe_sections(mixed)
    cleaned = _substantive_ingredients(ing)
    assert "1 cup cream" in cleaned
    assert "2 eggs" in cleaned
    assert "100 g flour" in cleaned

    single_each = "EGGS • 2 eggs\nSAUCE • 1 cup cream"
    ing2, _ = _recipe_sections(single_each)
    cleaned2 = _substantive_ingredients(ing2)
    assert cleaned2 == ["2 eggs", "1 cup cream"]


def test_fenced_repeated_grid_not_flagged_as_loop() -> None:
    grid_reply = "Here is the grid:\n```text\n" + ("........\n" * 8) + "```"
    assert looks_like_tool_markup(grid_reply) is False
    assert has_repetitive_line_loop(grid_reply) is False
    assert is_degenerate_prompt_echo(grid_reply, "draw an empty 8 by 8 grid") is False

    checks: dict[str, tuple[bool, str]] = {}
    parsed = {"text": "", "answer_prose": "", "widgets": []}
    check_universal_gates(parsed, grid_reply, lambda name, ok, detail: checks.__setitem__(name, (ok, detail)))
    assert checks["no_degenerate_reply"][0] is True


@pytest.mark.asyncio
async def test_exhausted_endpoints_never_leak_rejected_text_in_sse_error(monkeypatch) -> None:
    from app import database
    from app.harness.hooks import HarnessTurnContext
    from app.harness.loop import AgentHarness
    from app.harness.registry import ToolRegistry

    gw_mod.reset_caches()
    secret_opening = "# Valid channels: analysis, commentary, final. SECRET_HARMONY_HEADER"
    leaked_reply = f"{secret_opening}\n\n" + "\n".join(["# Juice: 128"] * 8)

    class _FakeResp:
        status_code = 200
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def aiter_lines(self):
            yield f"data: {json.dumps({'choices': [{'delta': {'content': leaked_reply}, 'finish_reason': 'stop'}]})}"
            yield "data: [DONE]"

    class _FakeClient:
        def __init__(self, *a, **kw) -> None: pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def get(self, url, **kw):
            return type("_R", (), {"status_code": 200, "json": lambda self: {"data": [{"id": "DeepSeek-Only"}]}})()
        def stream(self, method, url, **kw):
            return _FakeResp()

    monkeypatch.setattr(gw_mod.httpx, "AsyncClient", _FakeClient)
    sid = "sess-exhausted-leak-redaction"
    database.create_chat_session(sid, "Leak Redaction Test")
    gw = gw_mod.LLMGateway(las_url="http://only.local:5591", fallback_endpoints=[])
    loop = AgentHarness(registry=ToolRegistry(), gateway=gw)
    ctx = HarnessTurnContext(session_id=sid, user_message="summarize the recipe", max_iterations=1)
    frames = [line async for line in loop.run_turn(ctx)]
    joined_frames = "\n".join(frames)
    assert '"type": "error"' in joined_frames
    assert "SECRET_HARMONY_HEADER" not in joined_frames
    assert "# Valid channels:" not in joined_frames
    assert "# Juice: 128" not in joined_frames


def test_tools_heading_before_fenced_namespace_not_flagged_or_stripped() -> None:
    doc = "# Tools\n\n```ts\nnamespace functions { }\n```"
    assert looks_like_tool_markup(doc) is False
    assert strip_dangling_tool_markup(doc) == doc


def test_leading_bullet_ingredient_not_dropped_as_component_heading() -> None:
    recipe = "Ingredients:\n• Rice • Water\nMethod\n1. Mix everything in a bowl.\n2. Cook in a skillet until golden."
    ing, steps = _recipe_sections(recipe)
    cleaned = _substantive_ingredients(ing)
    assert cleaned == ["Rice", "Water"]
    assert len(_substantive_steps(steps)) == 2
    assert _recipe_answer_is_substantive(recipe) is True


def test_single_leading_bullet_preserves_comma_ingredient_splitting() -> None:
    recipe = "Ingredients: • 2 eggs, 1 cup flour, 1 cup milk\nMethod\n1. Mix everything in a bowl.\n2. Cook in a skillet until golden."
    ing, steps = _recipe_sections(recipe)
    cleaned = _substantive_ingredients(ing)
    assert cleaned == ["2 eggs", "1 cup flour", "1 cup milk"]
    assert len(_substantive_steps(steps)) == 2
    assert _recipe_answer_is_substantive(recipe) is True


def test_distinct_inline_code_commands_not_flagged_as_loop() -> None:
    cmds = "\n".join(f"- Use `git {x}`" for x in "add status log push diff pull".split())
    assert has_repetitive_line_loop(cmds) is False
    checks: dict[str, tuple[bool, str]] = {}
    parsed = {"text": "", "answer_prose": "", "widgets": []}
    check_universal_gates(parsed, cmds, lambda name, ok, detail: checks.__setitem__(name, (ok, detail)))
    assert checks["no_degenerate_reply"][0] is True
