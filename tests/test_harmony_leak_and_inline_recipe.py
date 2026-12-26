"""Regression tests for Harmony system-prompt/tool-schema leaks and inline-bullet recipe parsing."""
from __future__ import annotations

from app.harness.json_repair import (
    has_repetitive_line_loop,
    is_degenerate_prompt_echo,
    looks_like_tool_markup,
    strip_dangling_tool_markup,
)
from app.recipe_text import _recipe_sections, _substantive_ingredients, _substantive_steps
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
