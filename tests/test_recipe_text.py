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


def test_numbered_steps_mentioning_ingredients_do_not_reset_section():
    recipe = (
        "## Ingredients\n- 2 cups flour\n- 1 cup water\n\n"
        "## Steps\n"
        "1. Mix ingredients thoroughly.\n"
        "2. Bake until golden.\n"
        "3. Serve warm."
    )
    assert _recipe_answer_is_substantive(recipe) is True
    recipe2 = (
        "## Ingredients\n- 2 cups flour\n- 1 cup water\n\n"
        "## Steps\n"
        "1. Combine ingredients in a large bowl until smooth.\n"
        "2. Knead the dough for ten minutes.\n"
        "3. Bake until golden."
    )
    assert _recipe_answer_is_substantive(recipe2) is True


def test_numbered_markdown_ingredient_heading_still_valid():
    recipe = (
        "## 1. Ingredients\n- 2 cups flour\n- 1 cup water\n\n"
        "## Steps\n"
        "1. Mix ingredients thoroughly.\n"
        "2. Bake until golden.\n"
        "3. Serve warm."
    )
    assert _recipe_answer_is_substantive(recipe) is True


def test_numbered_step_starting_with_ingredient_word_stays_a_step():
    recipe = (
        "## Ingredients\n- 2 cups flour\n- 1 cup water\n\n"
        "## Steps\n"
        "1. Gather Ingredients\n"
        "2. Mix flour and water until smooth.\n"
        "3. Bake until golden."
    )
    assert _recipe_answer_is_substantive(recipe) is True


def test_numbered_ingredients_and_steps_headings_both_parse():
    recipe = (
        "## 1. Ingredients\n- 2 cups flour\n- 1 cup water\n\n"
        "## 2. Steps\n"
        "1. Mix the flour and water.\n"
        "2. Bake until golden."
    )
    assert _recipe_answer_is_substantive(recipe) is True


def test_explicit_numbered_ingredient_heading_inside_steps_still_switches():
    recipe = (
        "## Steps\n"
        "1. Mix the flour and water.\n"
        "2. Knead the dough.\n\n"
        "## 1. Ingredients\n- 2 cups flour\n- 1 cup water"
    )
    assert _recipe_answer_is_substantive(recipe) is True
