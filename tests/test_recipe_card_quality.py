"""Recipe data_cards must never commit as snippet-only link lists.

Regression for R1-codex-1: the data-card quality floor accepted a card with no
answer whenever every linked item carried a description/snippet, and hydration
then committed it unchanged. A recipe request now requires a substantive answer
(ingredients + steps) before the card reaches the canvas: it is synthesized via
the existing build_answer_config path when possible, and rejected with
actionable feedback for the model when synthesis cannot produce one.
"""
import pytest

from app.harness.hydration import commit_widget_to_canvas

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
async def test_snippet_only_recipe_card_gets_substantive_answer_before_commit(patch_server):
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

    patch_server("build_answer_config", fake_build_answer)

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
async def test_snippet_only_recipe_card_is_rejected_with_actionable_feedback(patch_server):
    async def degraded_build_answer(query, results=None, read_top=2):
        # What build_answer_config degrades to when the synthesis pass fails:
        # summarized links, still no recipe answer.
        return {"title": query, "items": [
            {"title": "Chicken Soup with Beans Recipe", "url": "https://recipes.example/one",
             "description": "A hearty soup."},
        ]}

    patch_server("build_answer_config", degraded_build_answer)

    with pytest.raises(ValueError) as excinfo:
        await commit_widget_to_canvas(
            "test-recipe-card-reject",
            "data_card",
            dict(_SNIPPET_ONLY_CARD),
            user_message="chicken soup with beans",
        )

    message = str(excinfo.value)
    assert "ingredients" in message.lower()
    assert "steps" in message.lower()
    assert "answer" in message.lower(), "feedback must tell the model what to fix"
