"""Unit tests for JSON-LD recipe extraction, broiler bake validation, and hydration retry guard."""
from __future__ import annotations

import json

import pytest

import app.main  # noqa: F401 — preload app.main before order-sensitive wildcard imports
from app.harness.hooks import HarnessTurnContext
from app.harness.tools.canvas_tools import CanvasUpsertWidgetArgs, _canvas_upsert_widget
from app.recipe_extract import extract_recipe_anchor_excerpt, extract_recipe_jsonld_from_html
from app.recipe_text import _recipe_answer_is_substantive


_SAMPLE_GRAPH_HTML = """<!doctype html><html><head>
<script type="application/ld+json">
{
  "@context": "https://schema.org",
  "@graph": [
    {"@type": "WebPage", "name": "Blog"},
    {
      "@type": "Recipe",
      "name": "Classic Homemade Pizza",
      "description": "Crispy chewy homemade pizza baked at 500F.",
      "recipeYield": ["2 pizzas"],
      "prepTime": "PT20M",
      "cookTime": "PT12M",
      "image": {"@type": "ImageObject", "url": "https://cdn.example.com/pizza.jpg"},
      "recipeIngredient": [
        "3 cups all-purpose flour",
        "1 cup warm water",
        "2 teaspoons instant yeast",
        "1 teaspoon salt",
        "2 tablespoons olive oil"
      ],
      "recipeInstructions": [
        {"@type": "HowToSection", "name": "Dough", "itemListElement": [
          {"@type": "HowToStep", "text": "Combine flour, yeast, salt, water, and oil in a bowl and knead 6 minutes."},
          {"@type": "HowToStep", "text": "Let dough rise in an oiled bowl for 1 hour until doubled."}
        ]},
        {"@type": "HowToStep", "text": "Preheat oven to 500°F, shape dough, add toppings, and bake for 10-12 minutes until golden."}
      ]
    }
  ]
}
</script></head><body>Long food blog life story...</body></html>"""


def test_extract_recipe_jsonld_parses_graph_and_sections():
    rec = extract_recipe_jsonld_from_html(_SAMPLE_GRAPH_HTML, source_url="https://example.com/pizza")
    assert rec is not None
    assert rec["title"] == "Classic Homemade Pizza"
    assert rec["image"] == "https://cdn.example.com/pizza.jpg"
    assert "Yield: 2 pizzas" in rec["answer"]
    assert "Prep: 20 min" in rec["answer"]
    assert "3 cups all-purpose flour" in rec["answer"]
    assert "Preheat oven to 500°F" in rec["answer"]
    assert _recipe_answer_is_substantive(rec["answer"])


def test_extract_recipe_anchor_excerpt_skips_blog_intro():
    intro = "When I was growing up in Italy, my grandmother always loved Sundays. " * 80
    body = intro + "\n## Ingredients\n- 2 cups flour\n- 1 cup water\n## Steps\n1. Mix well.\n"
    excerpt = extract_recipe_anchor_excerpt(body, max_chars=400)
    assert "## Ingredients" in excerpt
    assert "2 cups flour" in excerpt


def test_broiler_only_recipe_passes_bake_complete_without_oven_temp():
    tikka = (
        "## Ingredients\n"
        "- 1/2 cup whole milk yogurt\n"
        "- 1.5 tsp salt\n"
        "- 2 lbs chicken breasts\n"
        "- 1 cup crushed tomatoes\n"
        "- 1 cup heavy cream\n\n"
        "## Steps\n"
        "1. Whisk yogurt and spices, coat chicken, and refrigerate 1 hour.\n"
        "2. Preheat broiler. Line a baking sheet with foil and broil chicken for 7-8 minutes until browned.\n"
        "3. Simmer tomatoes and cream for 15 minutes, add chicken, and serve with rice.\n"
    )
    assert _recipe_answer_is_substantive(tikka)


def test_oven_bake_without_temp_still_fails_bake_complete():
    bad_pizza = (
        "## Ingredients\n"
        "- 3 cups flour\n"
        "- 1 cup water\n"
        "- 1 tsp yeast\n\n"
        "## Steps\n"
        "1. Mix flour, water, and yeast into a dough.\n"
        "2. Shape into a round and top with sauce and cheese.\n"
        "3. Bake until golden brown.\n"
    )
    assert not _recipe_answer_is_substantive(bad_pizza)


@pytest.mark.asyncio
async def test_hydration_does_not_repeat_recipe_synthesis_on_retry(monkeypatch):
    from app.harness import hydration

    synth_calls = []

    async def fake_synth(cfg, hint, main):
        synth_calls.append(hint)
        return None

    monkeypatch.setattr(hydration, "_synthesize_recipe_card", fake_synth)
    ctx = HarnessTurnContext(session_id="sess-r", user_message="give me a pizza recipe")
    bad_args = CanvasUpsertWidgetArgs(
        widget_type="data_card",
        config={"title": "Pizza", "answer": "Short placeholder text."},
    )

    with pytest.raises(ValueError):
        await _canvas_upsert_widget(bad_args, ctx)
    assert len(synth_calls) == 1
    assert ctx.recipe_synthesis_attempted is True

    with pytest.raises(ValueError):
        await _canvas_upsert_widget(bad_args, ctx)
    # Second attempt must fail fast without re-running synthesis.
    assert len(synth_calls) == 1


def test_candidate_matches_query_rejects_mismatched_dietary_constraint():
    from app.recipe_extract import _candidate_matches_query

    dairy_tikka = "## Ingredients\n- 1 cup heavy cream\n- 2 lbs chicken\n## Steps\n1. Cook chicken.\n2. Add cream.\n3. Serve."
    assert _candidate_matches_query("give me a chicken tikka masala recipe", "Chicken Tikka Masala", dairy_tikka)
    assert not _candidate_matches_query("dairy-free chicken tikka masala recipe", "Chicken Tikka Masala", dairy_tikka)
    assert not _candidate_matches_query("give me a pizza recipe", "Chicken Tikka Masala", dairy_tikka)


def test_dairy_free_rejects_conflicting_heavy_cream_even_with_coconut():
    from app.recipe_extract import _candidate_matches_query

    mixed = "## Ingredients\n- 1 cup coconut milk\n- 1 cup heavy cream\n- 1 lb chicken\n## Steps\n1. Simmer.\n2. Stir.\n3. Serve."
    clean = "## Ingredients\n- 1 cup coconut milk\n- 2 tbsp olive oil (instead of butter)\n- 1 lb chicken\n## Steps\n1. Simmer.\n2. Stir.\n3. Serve."
    assert not _candidate_matches_query("dairy-free chicken tikka masala recipe", "Chicken Tikka Masala", mixed)
    assert _candidate_matches_query("dairy-free chicken tikka masala recipe", "Dairy-Free Chicken Tikka Masala", clean)


def test_recipe_matcher_rejects_unrelated_dish_and_filters_multi_node_jsonld():
    from app.recipe_extract import _candidate_matches_query, extract_recipe_jsonld_from_html

    assert not _candidate_matches_query("chicken curry recipe", "Chicken noodle soup", "Simmer chicken with noodles.")
    soup_node = {
        "@type": "Recipe",
        "name": "Classic Chicken Noodle Soup",
        "recipeIngredient": [f"{i} cup soup item {i}" for i in range(1, 9)],
        "recipeInstructions": [f"Soup step {i} simmer well." for i in range(1, 7)],
    }
    curry_node = {
        "@type": "Recipe",
        "name": "Weeknight Chicken Curry",
        "recipeIngredient": ["1 lb chicken thighs", "2 tbsp curry powder", "1 cup coconut milk"],
        "recipeInstructions": [
            "Brown chicken thighs in a hot skillet for 5 minutes.",
            "Stir in curry powder and cook 1 minute until fragrant.",
            "Pour in coconut milk and simmer 15 minutes until thickened.",
        ],
    }
    html = f'<script type="application/ld+json">{json.dumps({"@graph": [soup_node, curry_node]})}</script>'
    picked = extract_recipe_jsonld_from_html(html, source_url="https://cook.example/multi", query="chicken curry recipe")
    assert picked is not None
    assert "Curry" in picked["title"]


def test_conversational_recipe_query_and_plain_cream_and_conjunction_conflict():
    from app.recipe_extract import _candidate_matches_query

    good_pasta = "## Ingredients\n- 1 lb pasta\n- 2 tbsp olive oil\n## Steps\n1. Boil.\n2. Toss.\n3. Serve."
    assert _candidate_matches_query("Can you give me a quick pasta recipe for dinner tonight?", "Garlic Pasta", good_pasta)

    plain_cream = "## Ingredients\n- 1 cup coconut milk\n- 1/2 cup cream\n- 1 lb chicken\n## Steps\n1. Cook.\n2. Stir.\n3. Serve."
    assert not _candidate_matches_query("dairy-free chicken curry", "Chicken Curry", plain_cream)
    assert not _candidate_matches_query("vegan curry recipe", "Vegan Curry", plain_cream)

    rice_and_chicken = "## Ingredients\n- 1 cup coconut milk\n- 1 cup rice and chicken\n- 1 tbsp curry powder\n## Steps\n1. Mix.\n2. Simmer.\n3. Serve."
    assert not _candidate_matches_query("vegan curry recipe", "Vegan Curry", rice_and_chicken)


def test_dinner_rolls_rejects_cinnamon_rolls_and_flavored_soy_yogurt_passes():
    from app.recipe_extract import _candidate_matches_query

    cinnamon = "## Ingredients\n- 2 cups flour\n- 1 cup warm water\n- 2 tbsp cinnamon sugar\n## Steps\n1. Mix.\n2. Rise.\n3. Bake at 350 F for 25 minutes."
    assert not _candidate_matches_query("Give me a dinner rolls recipe", "Cinnamon Rolls", cinnamon)

    smoothie = "## Ingredients\n- 2 cups diced mango\n- 1 cup soy vanilla yogurt\n- 1 cup orange juice\n## Steps\n1. Peel mango.\n2. Combine with soy vanilla yogurt.\n3. Blend until smooth."
    assert _candidate_matches_query("vegan mango smoothie recipe", "Vegan Mango Smoothie", smoothie)
