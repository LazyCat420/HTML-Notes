"""Recipe heading, metadata, and completeness regression tests."""
from app.recipe_text import (
    _recipe_answer_is_substantive,
    _recipe_json_is_usable,
    _recipe_sections,
    _substantive_steps,
)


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
        "2. Bake at 425°F for 20 minutes.\n"
        "3. Serve warm."
    )
    assert _recipe_answer_is_substantive(recipe) is True
    recipe2 = (
        "## Ingredients\n- 2 cups flour\n- 1 cup water\n\n"
        "## Steps\n"
        "1. Combine ingredients in a large bowl until smooth.\n"
        "2. Knead the dough for ten minutes.\n"
        "3. Bake at 425°F for 20 minutes."
    )
    assert _recipe_answer_is_substantive(recipe2) is True


def test_numbered_markdown_ingredient_heading_still_valid():
    recipe = (
        "## 1. Ingredients\n- 2 cups flour\n- 1 cup water\n\n"
        "## Steps\n"
        "1. Mix ingredients thoroughly.\n"
        "2. Bake at 425°F for 20 minutes.\n"
        "3. Serve warm."
    )
    assert _recipe_answer_is_substantive(recipe) is True


def test_numbered_step_starting_with_ingredient_word_stays_a_step():
    recipe = (
        "## Ingredients\n- 2 cups flour\n- 1 cup water\n\n"
        "## Steps\n"
        "1. Gather Ingredients\n"
        "2. Mix flour and water until smooth.\n"
        "3. Bake at 425°F for 20 minutes."
    )
    assert _recipe_answer_is_substantive(recipe) is True


def test_numbered_ingredients_and_steps_headings_both_parse():
    recipe = (
        "## 1. Ingredients\n- 2 cups flour\n- 1 cup water\n\n"
        "## 2. Steps\n"
        "1. Mix the flour and water.\n"
        "2. Bake at 425°F for 20 minutes."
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


def test_time_metadata_is_not_counted_as_ingredients():
    heading_only = (
        "## Ingredients: serves 4, prep time 10 minutes, cook time 20 minutes\n"
        "## Steps\n"
        "1. Mix the ingredients thoroughly.\n"
        "2. Bake at 425°F for 20 minutes."
    )
    ingredients, _ = _recipe_sections(heading_only)
    assert ingredients == []
    assert _recipe_answer_is_substantive(heading_only) is False

    recipe = (
        "## Ingredients\n"
        "- 2 cups flour\n"
        "- 1 cup water\n"
        "- prep time 10 minutes\n"
        "- cooking time 20 minutes\n"
        "- resting time 15 minutes\n"
        "- total time 45 minutes\n\n"
        "## Steps\n"
        "1. Mix the flour and water.\n"
        "2. Knead the dough."
    )
    ingredients, _ = _recipe_sections(recipe)
    assert ingredients == ["- 2 cups flour", "- 1 cup water"]
    assert _recipe_answer_is_substantive(recipe) is True


def test_advisory_tip_note_serving_equipment_lines_are_not_steps():
    steps = [
        "1. Mix the flour and water in a large bowl.",
        "2. Knead the dough until smooth.",
        "3. Tip: use warm water for a softer dough.",
        "4. Note: the dough can rest overnight.",
        "5. Serving suggestion: top with fresh herbs.",
        "6. Equipment: a large mixing bowl and scale.",
    ]
    substantive = _substantive_steps(steps)
    assert len(substantive) == 2
    assert _substantive_steps(
        ["- Tip: use warm water.", "- Note: rest overnight."]
    ) == []
    bullet_recipe = (
        "## Ingredients\n- 2 cups flour\n- 1 cup water\n\n"
        "## Steps\n"
        "- Mix the flour and water in a large bowl.\n"
        "- Knead the dough until smooth.\n"
        "- Serving suggestion: top with fresh herbs.\n"
        "- Equipment: a large mixing bowl."
    )
    assert _recipe_answer_is_substantive(bullet_recipe) is True


def test_rejects_baked_recipe_missing_ingredient_quantities():
    pizza_without_amounts = (
        "## Ingredients\n"
        "- All-purpose flour\n"
        "- Salt\n"
        "- Warm water\n"
        "- Active dry yeast\n"
        "- Olive oil\n"
        "## Steps\n"
        "1. Mix the flour, water, and yeast into a dough.\n"
        "2. Knead until smooth, then let rise until doubled.\n"
        "3. Preheat oven to 500°F and bake 8 to 10 minutes.\n"
    )
    assert _recipe_answer_is_substantive(pizza_without_amounts) is False


def test_rejects_baked_recipe_missing_oven_temperature():
    pot_pie_without_temp = (
        "## Ingredients\n"
        "- 2 cups flour\n"
        "- 1/2 cup butter\n"
        "- 2 cups chicken stock\n"
        "- 2 cups cooked chicken\n"
        "## Steps\n"
        "1. Combine the flour and butter into a crust.\n"
        "2. Simmer the chicken in the stock, then fill the pie dish.\n"
        "3. Bake until the crust is golden, roughly 1 hour to 1 hour 15 minutes.\n"
    )
    assert _recipe_answer_is_substantive(pot_pie_without_temp) is False


def test_accepts_complete_baked_recipe_and_usable_json():
    complete = (
        "## Ingredients\n"
        "- 500 g bread flour\n"
        "- 2 tsp active dry yeast\n"
        "- 325 g warm water\n"
        "- 2 tbsp olive oil\n\n"
        "## Steps\n"
        "1. Mix the flour, yeast, water, and oil into a dough.\n"
        "2. Knead until smooth, then let rise until doubled.\n"
        "3. Preheat oven to 500°F with a 12-inch pizza pan.\n"
        "4. Bake at 500°F for 10 to 12 minutes until golden.\n"
    )
    assert _recipe_answer_is_substantive(complete) is True
    assert _recipe_json_is_usable({"answer": complete}) is True
    assert _recipe_json_is_usable({"answer": "## Ingredients\n- flour"}) is False
    assert _recipe_json_is_usable({"overview": complete}) is False
    assert _recipe_json_is_usable(None) is False
    assert _recipe_json_is_usable([complete]) is False


def test_bake_completeness_handles_split_oven_steps_prep_only_and_baking_powder():
    split_oven = (
        "## Ingredients\n- 2 cups flour\n- 1 cup water\n"
        "## Steps\n1. Preheat oven to 400°F.\n2. Mix both ingredients.\n"
        "3. Place in oven for 20 minutes."
    )
    assert _recipe_answer_is_substantive(split_oven) is True

    prep_only_time = (
        "## Ingredients\n- 2 cups flour\n- 1 cup water\n"
        "## Steps\n1. Preheat oven to 400°F.\n2. Let dough rest for 30 minutes.\n"
        "3. Bake until golden brown."
    )
    assert _recipe_answer_is_substantive(prep_only_time) is False

    cooling_only_time = (
        "## Ingredients\n- 2 cups flour\n- 1 cup water\n"
        "## Steps\n1. Preheat oven to 400°F.\n2. Mix flour and water.\n"
        "3. Bake until golden brown.\n4. Remove from oven and cool for 20 minutes."
    )
    assert _recipe_answer_is_substantive(cooling_only_time) is False

    pancakes = (
        "## Ingredients\n- 1 cup flour\n- 2 tsp baking powder\n- 1 cup milk\n"
        "## Steps\n1. Whisk flour and baking powder in a bowl.\n"
        "2. Stir in milk until combined.\n"
        "3. Cook on a hot griddle for 2 minutes per side."
    )
    assert _recipe_answer_is_substantive(pancakes) is True
    assert _recipe_json_is_usable({"answer": pancakes}) is True


def test_score_quality_rejects_numbered_ingredients_without_cooking_steps():
    from bench.jarvis.core import score_quality

    ingredients_only = (
        "<div class=data-card><div class=answer-prose>"
        "<h2>Ingredients</h2><ul><li>2 cups flour</li><li>1 cup milk</li></ul>"
        "<ol><li>1 tsp salt</li><li>2 tbsp sugar</li><li>1 tsp baking powder</li></ol>"
        "</div><a href=https://a.com>A</a><a href=https://b.com>B</a></div>"
    )
    result = score_quality("pizza recipe", ingredients_only)
    assert result["passed"] is False
    assert result["metrics"]["recipe"]["steps"] == 0

    mixed_verbs = (
        "<div class=data-card><div class=answer-prose>"
        "<ul><li>2 cups flour</li><li>1 cup water</li></ul>"
        "<ol><li>Mix flour and water.</li><li>Let the dough rest.</li>"
        "<li>Roll out the dough.</li><li>Cook in a hot pan.</li></ol>"
        "</div><a href=https://a.com>A</a><a href=https://b.com>B</a></div>"
    )
    ok = score_quality("pizza recipe", mixed_verbs)
    assert ok["passed"] is True
    assert ok["metrics"]["recipe"] == {"ingredients": 2, "steps": 4}


def test_clause_bake_time_handles_rest_stand_mixer_and_rejects_preheat_only():
    base = "## Ingredients\n- 2 cups flour\n- 1 cup water\n## Steps\n1. Preheat oven to 400°F.\n2. Mix flour and water.\n3. "
    for valid_step in (
        "Let the dough rest for 10 minutes, then bake for 25 minutes.",
        "Combine ingredients in a stand mixer and bake for 30 minutes.",
        "Let melted butter cool slightly, fold into batter, and bake for 25 minutes.",
    ):
        assert _recipe_answer_is_substantive(base + valid_step) is True, valid_step
    for invalid_step in (
        "Preheat the oven for 20 minutes, then bake until golden.",
        "Bake until golden, then leave in the switched-off oven for 20 minutes to cool.",
    ):
        assert _recipe_answer_is_substantive(base + invalid_step) is False, invalid_step


def test_score_quality_rejects_brown_sugar_numbered_ingredients():
    from bench.jarvis.core import score_quality

    html = (
        "<div class=data-card><div class=answer-prose>"
        "<ul><li>2 cups flour</li><li>1 cup milk</li></ul>"
        "<ol><li>Brown sugar</li><li>1 tsp salt</li><li>2 tbsp butter</li></ol>"
        "</div><a href=https://a.com>A</a><a href=https://b.com>B</a></div>"
    )
    result = score_quality("pizza recipe", html)
    assert result["passed"] is False
    assert result["metrics"]["recipe"]["steps"] == 0


def test_non_recipe_culinary_questions_rejected():
    from app.recipe_text import _text_is_explicit_cooking_request

    for question in (
        "why does a recipe for pizza dough need cold fermentation?",
        "why do recipes call for baking soda?",
        "what is a good substitute for butter in baking?",
        "I don't want a recipe, just tell me how long to boil eggs",
    ):
        assert _text_is_explicit_cooking_request(question) is False, question

    for valid in (
        "give me a pizza dough recipe with cold fermentation",
        "chocolate cake recipe without eggs",
        "How do I bake a cake and what temperature?",
    ):
        assert _text_is_explicit_cooking_request(valid) is True, valid


def test_multi_component_pizza_recipe_parses_via_structural_fallback():
    pizza = (
        "**DOUGH (2 x 12-inch pizzas)**\n"
        "- 500 g bread flour\n"
        "- 325 g warm water\n"
        "- 10 g fine sea salt\n"
        "- 2 tsp instant yeast\n"
        "- 1 tbsp olive oil\n\n"
        "**SAUCE**\n"
        "- 1 can (28 oz) San Marzano tomatoes\n"
        "- 2 cloves garlic, minced\n"
        "- 1 tbsp olive oil\n"
        "- 1 tsp salt\n\n"
        "**TOPPING**\n"
        "- 8 oz fresh mozzarella, torn\n"
        "- 1/4 cup grated Parmesan\n\n"
        "1. Mix the flour, water, salt, and yeast into a shaggy dough and knead 8 minutes.\n"
        "2. Cover and let rise for 1 to 2 hours until doubled in size.\n"
        "3. Preheat the oven to 500°F with a pizza stone inside.\n"
        "4. Stretch the dough into rounds, top with sauce and cheese, and bake at 500°F for 10 to 12 minutes.\n"
    )
    ingredients, steps = _recipe_sections(pizza)
    assert len(ingredients) == 11
    assert len(steps) == 4
    assert _recipe_answer_is_substantive(pizza) is True


def test_structural_fallback_handles_step_prefix_and_skips_notes():
    recipe = (
        "FOR THE BATTER\n"
        "- 2 cups all-purpose flour\n"
        "- 1 cup milk\n"
        "- 2 tbsp melted butter\n\n"
        "Step 1: Whisk the flour, milk, and melted butter in a bowl until smooth.\n"
        "Step 2: Cook on a hot griddle for 2 minutes per side until golden.\n\n"
        "## Notes\n"
        "- 320 calories per serving\n"
    )
    ingredients, steps = _recipe_sections(recipe)
    assert len(ingredients) == 3
    assert len(steps) == 2
    assert steps[0].startswith("1. Whisk")
    assert _recipe_answer_is_substantive(recipe) is True
