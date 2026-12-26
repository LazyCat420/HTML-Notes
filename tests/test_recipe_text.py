"""Recipe heading and serving-info regression tests."""
from app.recipe_text import _recipe_answer_is_substantive


def _with_steps(ingredients_heading: str, body: str = "- flour\n- water") -> str:
    return (f"{ingredients_heading}\n{body}\n\n"
            "## Steps\n1. Combine the ingredients.\n2. Knead the dough.")


def test_accepts_trailing_ingredient_heading_qualifiers():
    for heading in (
        "## Ingredients for the dough",
        "## Ingredients — serves 4",
        "## Ingredients - serves 4",
        '## Ingredients (3 pizzas, 30cm/12")',
    ):
        assert _recipe_answer_is_substantive(_with_steps(heading)) is True


def test_accepts_prefix_and_suffix_ingredient_heading_qualifiers():
    assert _recipe_answer_is_substantive(
        _with_steps('DOUGH INGREDIENTS (3 pizzas, 30cm/12")')
    ) is True
    assert _recipe_answer_is_substantive(
        _with_steps("Dry Ingredients for the dough")
    ) is True


def test_empty_serving_only_recipe_is_not_substantive():
    for heading in (
        "## Ingredients (serves 4)",
        "## Ingredients — serves 4",
        "## Ingredients for the dough",
    ):
        assert _recipe_answer_is_substantive(
            _with_steps(heading, body="")
        ) is False


def test_serving_info_is_not_counted_as_an_ingredient():
    assert _recipe_answer_is_substantive(
        _with_steps("## Ingredients: serves 4", body="")
    ) is False
    assert _recipe_answer_is_substantive(
        "## Ingredients\n- 1 lb chicken\n- serves 4\n\n"
        "## Steps\n1. Brown the chicken.\n2. Simmer until tender."
    ) is False
    assert _recipe_answer_is_substantive(
        "## Ingredients\n- 1 lb chicken\n- 2 cans white beans\n\n"
        "## Steps\n1. Brown the chicken.\n2. Simmer until tender."
    ) is True
