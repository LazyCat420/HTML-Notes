"""Recipe data_cards must never commit as snippet-only link lists.

Regression for R1-codex-1: the data-card quality floor accepted a card with no
answer whenever every linked item carried a description/snippet, and hydration
then committed it unchanged. A recipe request now requires a substantive answer
(ingredients + steps) before the card reaches the canvas: it is synthesized via
the existing build_answer_config path when possible, and rejected with
actionable feedback for the model when synthesis cannot produce one.
"""
import pytest
import app.main  # noqa: F401 — prime app.main before direct app.utils/imports (circular-import order)

from app.harness.hydration import (
    _is_recipe_request,
    _recipe_answer_is_substantive,
    _text_has_cooking_intent,
    commit_widget_to_canvas,
)

_SNIPPET_ONLY_CARD = {
    "title": "Chicken Soup with Beans",
    "items": [
        {
            "title": "Chicken Soup with Beans Recipe",
            "url": "https://recipes.example/one",
            "description": "A hearty soup with chicken and white beans.",
        },
        {
            "title": "Easy Bean Chicken Soup",
            "url": "https://recipes.example/two",
            "snippet": "Simmer chicken, beans and vegetables.",
        },
    ],
}

_RECIPE_ANSWER = (
    "## Ingredients\n"
    "- 1 lb chicken thighs, diced\n"
    "- 2 cans white beans, drained\n"
    "- 6 cups chicken broth\n\n"
    "## Steps\n"
    "1. Brown the chicken in a large pot.\n"
    "2. Add the beans and broth, then simmer 25 minutes.\n"
)


@pytest.mark.asyncio
async def test_recipe_answer_uses_3000_char_bodies_and_falls_back_to_page_fetch(monkeypatch):
    from app import fast_prompts
    from app.fast_prompts import answer_request

    monkeypatch.setattr(fast_prompts, "is_recipe_query", lambda q: True)
    calls = {}

    async def attach_bodies(items, max_items=8, max_chars=2500):
        calls["attach"] = (max_items, max_chars)
        for it in items:
            it["body"] = ""
        return items

    async def fetch_pages(results, limit=2, max_chars=2500, timeout_s=14.0,
                          context_label=""):
        calls["fetch"] = (limit, max_chars)
        return ["x" * 4000, "y" * 4000]

    async def enrich(items, timeout=5.0):
        return None

    results = [
        {"title": "Chicken soup", "url": "https://recipes.example/soup",
         "snippet": "Short snippet.", "image": "https://img.example/soup.jpg",
         "body": ""},
        {"title": "Chicken stew", "url": "https://recipes.example/stew",
         "snippet": "Short snippet.", "image": "https://img.example/stew.jpg",
         "body": ""},
    ]
    hooks = {"attach_bodies": attach_bodies, "fetch_pages": fetch_pages,
             "enrich_news": enrich, "host_of": lambda u: "recipes.example"}
    instruction, tokens = await answer_request("chicken soup recipe", results, 2, hooks)

    assert calls["attach"] == (2, 3000)
    assert calls["fetch"] == (2, 3000)
    assert "x" * 3000 in instruction
    assert "x" * 3001 not in instruction
    assert "y" * 3000 in instruction
    assert "y" * 3001 not in instruction
    assert tokens == 1800


@pytest.mark.asyncio
async def test_snippet_only_recipe_card_gets_substantive_answer_before_commit(patch_server, monkeypatch):
    calls = {}

    async def fake_build_answer(query, results=None, read_top=2):
        calls["query"] = query
        return {
            "title": "Chicken Soup with Beans",
            "answer": _RECIPE_ANSWER,
            "items": [{
                "title": "Chicken Soup with Beans Recipe",
                "url": "https://recipes.example/one",
                "description": "Ingredients and step-by-step method.",
                "image": "https://img.example/soup.jpg",
            }],
        }

    import app.recipe_extract as recipe_extract

    async def no_jsonld(query, results=None):
        return None

    patch_server("build_answer_config", fake_build_answer)
    monkeypatch.setattr(recipe_extract, "build_recipe_card", no_jsonld)

    session = "test-recipe-card-synth"
    wid, evt, wtype, cfg = await commit_widget_to_canvas(
        session,
        "data_card",
        dict(_SNIPPET_ONLY_CARD),
        user_message="chicken soup with beans",
    )

    assert wtype == "data_card"
    assert wid and evt, "the synthesized recipe card must reach the canvas"
    assert calls["query"] == "chicken soup with beans"
    assert "## Ingredients" in cfg["answer"]
    assert "## Steps" in cfg["answer"]
    assert "1 lb chicken thighs" in cfg["answer"]
    assert "simmer 25 minutes" in cfg["answer"]
    assert "simmer 25 minutes" in evt, "the committed canvas event must carry the recipe"


@pytest.mark.asyncio
async def test_snippet_only_recipe_card_is_rejected_with_actionable_feedback(patch_server, monkeypatch):
    import app.recipe_extract as recipe_extract

    async def no_jsonld(query, results=None):
        return None

    async def degraded_build_answer(query, results=None, read_top=2):
        # What build_answer_config degrades to when the synthesis pass fails:
        # summarized links, still no recipe answer.
        return {"title": query, "items": [
            {"title": "Chicken Soup with Beans Recipe", "url": "https://recipes.example/one",
             "description": "A hearty soup."},
        ]}

    patch_server("build_answer_config", degraded_build_answer)
    monkeypatch.setattr(recipe_extract, "build_recipe_card", no_jsonld)

    with pytest.raises(ValueError) as excinfo:
        await commit_widget_to_canvas(
            "test-recipe-card-reject",
            "data_card",
            dict(_SNIPPET_ONLY_CARD),
            user_message="chicken soup with beans",
        )

    message = str(excinfo.value)
    assert "## Ingredients" in message
    assert "## Steps" in message
    assert "measurements" in message.lower()
    assert "bake temperature" in message.lower()
    assert "config.answer" in message, "feedback must tell the model what to fix"


@pytest.mark.parametrize("answer", [
    "## Ingredients\n\n## Steps\n1. Brown the chicken.\n2. Simmer it.",
    "Ingredients:\nSee source\nSteps:\n1. Brown the chicken.\n2. Simmer it.",
    "Ingredients:\n- 1 lb chicken thighs\n- 2 cans beans\n\n**Instructions**\n"
    "1. Follow the link.\n2. See source.",
    "## Ingredients\n- 1 lb chicken thighs\n- 2 cans beans\n\n## Steps\n"
    "1. Follow the link.\n2. See source.",
    "## Ingredients\n- See source\n- Follow the link\n\n## Steps\n"
    "1. See recipe below.\n2. Follow the link.",
    "## Ingredients\n- 1 lb chicken thighs\n\n## Steps\nSee source: https://recipes.example/one",
    "Ingredients: see source\n\nSteps: follow the link",
])
def test_recipe_answer_substantive_rejects_empty_or_placeholder_sections(answer):
    assert _recipe_answer_is_substantive(answer) is False


def test_recipe_answer_substantive_accepts_entries_and_actionable_steps():
    assert _recipe_answer_is_substantive(_RECIPE_ANSWER) is True
    assert _recipe_answer_is_substantive(
        "Ingredients:\n- 1 lb chicken\n- 2 cans white beans\n\n"
        "Method:\n- Brown the chicken in a large pot.\n"
        "- Add the beans and broth, then simmer 25 minutes."
    ) is True
    assert _recipe_answer_is_substantive(
        "Ingredients:\n- 1 lb chicken\n- 2 cans white beans\n"
        "**Instructions**\n1. Brown the chicken in a large pot.\n"
        "2. Add the beans and broth, then simmer 25 minutes."
    ) is True
    assert _recipe_answer_is_substantive(
        "Ingredients:\n- 1 lb chicken\n- 2 cans white beans\n\n"
        "1. Brown the chicken in a large pot.\n"
        "2. Add the beans and broth, then simmer 25 minutes."
    ) is True
    assert _recipe_answer_is_substantive(
        "## Ingredients\n- 1 lb chicken\n- 2 cans white beans\n\n"
        "### For the Soup\n- Brown the chicken and omit aromatics\n"
        "### For the Beans\n- Simmer the beans and broth together\n"
    ) is False
    assert _recipe_answer_is_substantive(
        "## Ingredients\n- 1 lb chicken\n- 2 cans white beans\n\n"
        "## Method\n1. Brown the chicken in a large pot.\n"
        "2. Add the beans and broth, then simmer 25 minutes."
    ) is True


def test_recipe_answer_accepts_qualified_ingredient_heading_with_serving_info():
    assert _recipe_answer_is_substantive(
        'DOUGH INGREDIENTS (3 pizzas, 30cm/12")\n'
        "• 500 g bread flour\n"
        "• 2 tsp yeast\n\n"
        "METHOD — DOUGH\n"
        "1. Mix flour and yeast in a large bowl.\n"
        "2. Knead five minutes until smooth."
    ) is True
    assert _recipe_answer_is_substantive(
        "Ingredients: 1 lb chicken thighs, 2 cans white beans\n\n"
        "Steps:\n1. Brown the chicken in a large pot.\n"
        "2. Add the beans and broth, then simmer 25 minutes."
    ) is True


def test_recipe_answer_rejects_serving_info_as_ingredients():
    assert _recipe_answer_is_substantive(
        'DOUGH INGREDIENTS (3 pizzas, 30cm/12")\n\n'
        "METHOD — DOUGH\n"
        "1. Mix flour and yeast in a large bowl.\n"
        "2. Knead five minutes until smooth."
    ) is False


@pytest.mark.parametrize("query,title,items,expected", [
    ("browser cookies and privacy", "", [], False),
    ("egg prices and inflation", "", [], False),
    ("how many calories in chicken soup", "", [], False),
    ("how to make a pie chart", "", [], False),
    ("history of bread", "", [], False),
    ("egg recall 2026", "", [], False),
    ("history of bread", "How to bake bread", [], False),
    ("how many calories in chicken soup", "Chicken Soup", [], False),
    ("top business news", "Top Business News", [
        {"title": "recipe for disaster"},
        {"title": "Sunscreen ingredients"},
    ], False),
    ("", "Sunscreen ingredients", [], False),
    ("", "Daily Digest", [
        {"title": "Chicken Soup with Beans Recipe"},
    ], False),
    ("chicken soup with beans recipe under 400 calories", "", [], True),
    ("chicken stock recipe", "", [], True),
    ("how to bake bread", "", [], True),
    ("how to cook salmon", "", [], True),
    ("chicken soup with beans recipe", "", [], True),
    ("how do I make thai green curry", "", [], True),
    ("chicken soup with beans", "Chicken Soup with Beans", [
        {"title": "Chicken Soup with Beans Recipe", "url": "https://recipes.example/one"},
    ], True),
    ("", "Latest", [
        {"title": "Chicken Soup with Beans Recipe", "url": "https://recipes.example/one"},
        {"title": "Easy Bean Chicken Soup", "url": "https://recipes.example/two"},
    ], True),
])
def test_recipe_request_detection_uses_cooking_intent(query, title, items, expected):
    cfg = {"title": title, "items": items}
    if title == "Daily Digest":
        cfg["answer"] = "Top stories from business and technology today."
    assert _is_recipe_request(query, cfg) is expected


def test_quality_gap_recognizes_summary_and_overview_prose():
    from app.utils import _data_card_quality_gap

    items = [{"title": "Source", "url": "https://recipes.example/one"}]
    for key in ("summary", "overview"):
        assert _data_card_quality_gap({key: "Substantive prose.", "items": items}) == ""


@pytest.mark.asyncio
async def test_complete_recipe_in_overview_survives_failed_bare_link_enrichment(patch_server):
    async def no_enrich(items, timeout=6.0):
        return items

    async def fake_llm(*args, **kwargs):
        return {"answer": "Short generated overview."}

    patch_server("_enrich_news", no_enrich)
    patch_server("fast_llm_json", fake_llm)

    card = {
        "title": "Chicken Soup with Beans",
        "overview": _RECIPE_ANSWER,
        "items": [{
            "title": "Chicken Soup with Beans Recipe",
            "url": "https://recipes.example/one",
        }],
    }
    wid, evt, wtype, cfg = await commit_widget_to_canvas(
        "test-recipe-overview-preserve",
        "data_card",
        card,
        user_message="chicken soup with beans recipe",
    )

    assert wid and evt and wtype == "data_card"
    assert cfg["answer"].strip() == _RECIPE_ANSWER.strip()
    assert "Short generated overview." not in cfg["answer"]
    assert "Short generated overview." not in (evt or "")
    assert "1 lb chicken thighs" in (evt or "")


def test_recipe_answer_rejects_plain_steps_heading_with_missing_ingredients():
    assert _recipe_answer_is_substantive(
        "Ingredients:\nSee source\nSteps:\n1. Brown the chicken.\n2. Simmer it."
    ) is False
    assert _recipe_answer_is_substantive(
        "Ingredients:\n- 1 lb chicken thighs\n- 2 cans beans\n\n"
        "**Instructions**\n1. Follow the link.\n2. See source."
    ) is False


def test_recipe_answer_accepts_numbered_method_without_heading():
    assert _recipe_answer_is_substantive(
        "## Ingredients\n- Chicken\n- Beans\n\n"
        "1. Brown the chicken.\n2. Simmer with beans for 30 minutes."
    ) is True


def test_recipe_intent_precedence_keeps_explicit_cooking_requests():
    for query in ("chicken stock recipe",
                  "chicken soup with beans recipe under 400 calories",
                  "how to bake bread", "how to cook salmon"):
        assert _is_recipe_request(query, {"title": query}) is True


def test_recipe_intent_precedence_rejects_non_cooking_dish_query():
    assert _is_recipe_request(
        "how many calories in chicken soup",
        {"title": "Chicken Soup", "answer": "A comforting dish."},
    ) is False


@pytest.mark.asyncio
async def test_recipe_card_with_whitespace_answer_uses_summary_prose(patch_server):
    async def no_enrich(items, timeout=6.0):
        return items

    patch_server("_enrich_news", no_enrich)
    card = {
        "title": "Chicken Soup with Beans",
        "answer": "   ",
        "summary": _RECIPE_ANSWER,
        "items": [{"title": "Chicken Soup with Beans Recipe",
                   "url": "https://recipes.example/one"}],
    }
    wid, evt, wtype, cfg = await commit_widget_to_canvas(
        "test-recipe-whitespace-answer", "data_card", card,
        user_message="chicken soup with beans recipe",
    )
    assert wid and evt and wtype == "data_card"
    assert cfg["answer"].strip() == _RECIPE_ANSWER.strip()


def test_recipe_answer_rejects_numbered_ingredients_without_steps_and_accepts_with_heading():
    assert _recipe_answer_is_substantive(
        "Ingredients:\n1. Chicken\n2. Beans\n3. Chicken broth\n4. Olive oil"
    ) is False
    assert _recipe_answer_is_substantive(
        "Ingredients:\n1. Chicken thighs\n2. White beans\nSteps:\n"
        "1. Brown chicken.\n2. Simmer with beans."
    ) is True


def test_recipe_intent_rejects_nutrition_and_privacy_questions_with_cooking_words():
    assert _text_has_cooking_intent("how many calories in this chicken soup recipe?") is False
    assert _text_has_cooking_intent("how to make browser cookies more private") is False
    assert _is_recipe_request("how many calories in this chicken soup recipe?", {"title": "Chicken Soup"}) is False


def test_recipe_intent_accepts_calorie_limit_dish_without_recipe_word():
    assert _is_recipe_request(
        "chicken soup with beans under 400 calories",
        {"title": "Chicken Soup with Beans"},
    ) is True
    assert _is_recipe_request("how many calories in chicken soup", {"title": "Chicken Soup"}) is False


def test_recipe_followup_with_vague_answer_uses_recipe_title():
    assert _is_recipe_request(
        "make it vegetarian",
        {
            "title": "Vegetarian Soup Recipe",
            "answer": "Try beans.",
            "items": [{"title": "Soup source", "url": "https://recipes.example/one"}],
        },
    ) is True


def test_recipe_answer_accepts_deeper_peer_instructions_heading():
    assert _recipe_answer_is_substantive(
        "## Ingredients\n- 1 lb chicken thighs\n- 2 cans white beans\n\n"
        "### Instructions\n- Brown the chicken in a large pot.\n"
        "- Add the beans and broth, then simmer 25 minutes."
    ) is True


def test_recipe_answer_rejects_numbered_ingredients_with_brown_rice_as_step():
    assert _recipe_answer_is_substantive(
        "Ingredients:\n1. Chicken\n2. Beans\n3. Brown rice\n4. Olive oil"
    ) is False
    assert _recipe_answer_is_substantive(
        "Ingredients:\n1. Chicken\n2. Beans\n3. Brown sugar\n4. Olive oil"
    ) is False


def test_recipe_intent_accepts_recipe_with_nutrition_facts():
    assert _is_recipe_request(
        "Give me a chicken soup recipe with nutrition facts",
        {"title": "Chicken Soup Recipe"},
    ) is True
    assert _is_recipe_request(
        "chicken soup nutrition facts 300 calories",
        {"title": "Chicken Soup"},
    ) is False
    assert _is_recipe_request(
        "low-calorie chicken soup recall",
        {"title": "Chicken Soup"},
    ) is False


def test_recipe_intent_rejects_storage_followup_with_dish_title():
    assert _is_recipe_request(
        "Can I freeze it?",
        {"title": "Freezing Chicken Soup", "answer": "Yes, freeze in portions."},
    ) is False


def test_recipe_intent_rejects_financial_stock_queries():
    assert _is_recipe_request(
        "best stocks for chicken and pork",
        {"title": "Best Food Stocks"},
    ) is False
    assert _is_recipe_request(
        "how to make money in bread stocks",
        {"title": "Bread Stocks"},
    ) is False
