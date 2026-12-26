"""Stdlib-only recipe intent, heading and substance helpers.

Shared by server hydration and the offline benchmark so recipe scoring uses
exactly the same section parsing and placeholder checks as the live validator.
"""
from __future__ import annotations

import re

_RECIPE_WORD_RE = re.compile(r"\b(?:recipe|recipes)\b", re.I)
_INGREDIENT_WORD_RE = re.compile(r"\bingredients?\b", re.I)
_FALSE_RECIPE_RE = re.compile(
    r"\brecipe for (?:disaster|failure|success|trouble)\b", re.I)
_COOK_VERB_RE = re.compile(
    r"\b(?:cook|cooking|bake|baking|make|making|prepare|preparing|roast|grill|fry|boil|simmer)\b",
    re.I)
# Unambiguous cooking terms only. Consumable words like cookies, pie, bread,
# eggs or salmon also appear in privacy, finance, health and news queries.
_FOOD_WORD_RE = re.compile(
    r"\b(?:chicken|beef|pork|lamb|shrimp|tofu|soup|stew|chili|curry|pasta|"
    r"noodles?|rice|salad|sauce|marinade|dough|batter|beans?|lentils?|"
    r"potatoes?|tomatoes?|vegetables?|dinner|lunch|breakfast|meal|dish)\b", re.I)
_DISH_QUERY_RE = re.compile(
    r"\b(?:chicken|beef|pork|lamb|shrimp|tofu|soup|stew|chili|curry|pasta|"
    r"noodles?|rice|salad|sauce|marinade|beans?|lentils?|potatoes?|tomatoes?|"
    r"vegetables?)\b.*\b(?:with|and|style)\b", re.I)
_DISH_PAIR_RE = re.compile(
    r"\b(?:chicken|beef|pork|lamb|shrimp|tofu|beans?|lentils?|potatoes?|"
    r"tomatoes?|vegetables?)\s+(?:soup|stew|chili|curry|pasta|salad|rice|sauce)\b",
    re.I)
_NON_COOKING_INTENT_RE = re.compile(
    r"\b(?:news|headlines?|prices?|pricing|inflation|business|stocks?|markets?|"
    r"finance|financial|economy|economic|histor(?:y|ical|ic)|recalls?|recalled|"
    r"charts?|graphs?|plots?|diagrams?|privacy|browsers?|tracking|sunscreen|"
    r"skincare|cosmetics?)\b", re.I)
_NUTRITION_INTENT_RE = re.compile(
    r"\b(?:calories?|nutrition(?:al)?|macros?|low[- ]calorie|low[- ]carb)\b",
    re.I)
_CULINARY_STOCK_RE = re.compile(
    r"\b(?:chicken|beef|pork|lamb|turkey|ham|fish|seafood|vegetable|veggie|"
    r"bone|mushroom)\s+stock\b", re.I)
_COOKABLE_FOOD_RE = re.compile(
    r"\b(?:chicken|beef|pork|lamb|fish|salmon|shrimp|tofu|eggs?|bread|cake|"
    r"cookies?|cheese|butter|soup|stew|chili|curry|pasta|noodles?|rice|salad|"
    r"sauce|marinade|dough|batter|beans?|lentils?|potatoes?|tomatoes?|"
    r"vegetables?)\b", re.I)
_STEP_VERB_RE = re.compile(
    r"(?i)^\s*(?:brown|simmer|fry|saut[eé]|add|mix|stir|combine|bake|cook|"
    r"boil|heat|whisk|beat|blend|chop|dice|mince|slice|peel|season|drain|"
    r"rinse|preheat|roast|grill|serve|garnish|cover|cool|melt|fold|knead|"
    r"pour|place|transfer|bring|reduce|toss)\b")
_INGREDIENT_HEADING_RE = re.compile(
    r"(?i)^\s*(?:>\s*)?(?:#{1,6}\s*)?[*_]*(?:\d+[.)]\s*)?"
    r"(?:(?-i:(?:[A-Z][A-Za-z/&'-]*\s+){1,3}))?"
    r"ingredients?[*_]*\s*(?:\([^)]*\))?[*_]*"
    r"(?:(?::\s*|—\s*|-\s+)(.*)"
    r"|\s+(?:for|of|with|to|makes?|serves?|yield)\b.*)?$")
_SERVING_INFO_RE = re.compile(
    r"(?i)^\s*\(?\s*(?:serves?|servings?|serving\s+size|yield|makes?|"
    r"enough\s+for|sufficient\s+for)\b|"
    r"^\s*\(?\s*(?:\d+|one|two|three|four|six|eight|twelve)\s+"
    r"(?:pizzas?|servings?|portions?|cookies?|cakes?|people)\b")
_TIME_METADATA_RE = re.compile(
    r"(?i)^\s*\(?\s*(?:prep(?:aration)?|cook(?:ing)?|rest(?:ing)?|total|"
    r"active|bake|baking|chill(?:ing)?|ris(?:e|ing)|proof(?:ing)?|"
    r"marinat(?:e|ing))(?:\s+time)?\s*(?:is\s+)?[:\-–—]?\s*\d")
_ADVISORY_STEP_RE = re.compile(
    r"(?i)^\s*(?:tips?|notes?|serving(?:\s+suggestions?)?|"
    r"equipment(?:\s+(?:needed|list))?|variations?|make[- ]ahead)\s*[:\-–—]")
_QUANTITY_RE = re.compile(r"\d|[½¼¾⅓⅔]")
_NON_BAKE_NOUN_RE = re.compile(
    r"(?i)\b(?:baking\s+(?:powder|soda|chocolate|cocoa|mix|sheet|dish|pan|tray|paper)|"
    r"pot\s+roast)\b")
_BAKE_STEP_RE = re.compile(r"(?i)\b(?:bake|baking|roast|roasting|preheat)\b")
_OVEN_STEP_RE = re.compile(r"(?i)\b(?:oven|bake|baking|roast|roasting|preheat|broil)\b")
_ACTIVE_BAKE_RE = re.compile(
    r"(?i)\b(?:bake|baking|roast|roasting|broil|in\s+(?:the\s+)?oven|into\s+(?:the\s+)?oven)\b")
_POST_BAKE_RE = re.compile(
    r"(?i)\b(?:cool(?:ing)?|rest(?:ing)?|let\s+(?:it\s+|them\s+)?(?:sit|cool|rest|stand)|"
    r"stand\s+for|remove\s+from\s+(?:the\s+)?oven|"
    r"take\s+(?:it\s+|them\s+)?out\s+of\s+(?:the\s+)?oven|switched[- ]off\s+oven)\b")
_CLAUSE_SPLIT_RE = re.compile(r"(?i)[.;]|,\s*(?:then\s+)?|\b(?:and\s+then|then)\b")
_OVEN_TEMP_RE = re.compile(
    r"(?i)\b\d{2,3}\s*(?:°\s*[FC]?|[FC]\b|degrees?\b|fahrenheit\b|celsius\b)")
_BAKE_TIME_RE = re.compile(
    r"(?i)\b\d+(?:\.\d+)?(?:\s*(?:to|-|–)\s*\d+(?:\.\d+)?)?\s*"
    r"(?:hours?|hrs?|minutes?|mins?)\b")
_STEP_HEADING_RE = re.compile(
    r"(?i)^\s*(?:>\s*)?(?:#{1,6}\s+(?:\d+[.)]\s+)?"
    r"|\b\d+[.)]\s+(?=[*_]*(?:steps?|method|instructions?|directions?|"
    r"preparation)[*_]*\s*(?::|$)))?[*_]*(?:steps?|method|"
    r"instructions?|directions?|preparation)[*_]*\s*:?\s*(.*)$")
_OTHER_SECTION_RE = re.compile(
    r"(?i)^\s*(?:>\s*)?(?:#{1,6}\s*)?[*_]*(?:notes?|tips?|nutrition|serves?|"
    r"servings?|yield|source|sources|links?|video|more|equipment)\b")
_MARKDOWN_HEADING_RE = re.compile(r"^\s*(#{1,6})\s+")
_NUMBERED_STEP_LINE_RE = re.compile(r"^\s*\d+[.)]\s+(.*)$")
_BULLET_LINE_RE = re.compile(r"^\s*[-*•]\s+(.*)$")
_PLACEHOLDER_RE = re.compile(
    r"(?i)\b(?:see|follow|refer(?:\s+to)?|check|click|visit|view|open|read)\b"
    r".*\b(?:source|sources|link|links|recipe|site|website|page|url|article|"
    r"video|below|above)\b|https?://|www\.")


def _text_has_non_cooking_intent(text: str) -> bool:
    cleaned = _CULINARY_STOCK_RE.sub("", text or "")
    return bool(_NON_COOKING_INTENT_RE.search(cleaned))


_HOW_TO_COOK_RE = re.compile(
    r"\b(?:how\s+(?:do\s+i|to|can\s+i)|ways?\s+to)\s+"
    r"(?:make|making|cook|cooking|bake|baking|prepare|preparing|boil|simmer|"
    r"roast|grill|fry)\b", re.I)
_DIRECT_NUTRITION_QUESTION_RE = re.compile(
    r"\bhow\s+(?:many|much)\s+(?:calories|carbs?|protein|fat)\b|"
    r"\bcalorie\s+count\b|\bcalories\s+in\b", re.I)
_CALORIE_CONSTRAINT_RE = re.compile(
    r"\b(?:under|below|less\s+than|at\s+most|max(?:imum)?|up\s+to|"
    r"no\s+more\s+than)\s+\d+\s*(?:kcal|calories?|cal|carbs?)\b",
    re.I)


def _text_is_explicit_cooking_request(text: str) -> bool:
    text = (text or "").strip()
    if not text or _FALSE_RECIPE_RE.search(text):
        return False
    if _DIRECT_NUTRITION_QUESTION_RE.search(text) or _text_has_non_cooking_intent(text):
        return False
    if _RECIPE_WORD_RE.search(text):
        return True
    if _HOW_TO_COOK_RE.search(text) and _COOKABLE_FOOD_RE.search(text):
        return True
    if (_NUTRITION_INTENT_RE.search(text)
            and not _CALORIE_CONSTRAINT_RE.search(text)):
        return False
    return bool(_COOK_VERB_RE.search(text) and _COOKABLE_FOOD_RE.search(text))


def _text_has_cooking_intent(text: str) -> bool:
    text = (text or "").strip()
    if (not text or _DIRECT_NUTRITION_QUESTION_RE.search(text)
            or _text_has_non_cooking_intent(text)):
        return False
    if _text_is_explicit_cooking_request(text):
        return True
    if (_NUTRITION_INTENT_RE.search(text)
            and not _CALORIE_CONSTRAINT_RE.search(text)):
        return False
    if _DISH_QUERY_RE.search(text) or _DISH_PAIR_RE.search(text):
        return True
    return bool(_INGREDIENT_WORD_RE.search(text)
                and (_FOOD_WORD_RE.search(text) or _COOK_VERB_RE.search(text)))


def _is_ingredient_metadata(entry: str) -> bool:
    return bool(_SERVING_INFO_RE.match(entry) or _TIME_METADATA_RE.match(entry))


def _recipe_inline_entries(match: re.Match, state: str) -> list:
    inline = (match.group(1) or "").strip()
    if not inline:
        return []
    if state == "ingredients":
        return [part.strip() for part in re.split(r"[,;]", inline) if part.strip()]
    return [inline]


def _is_headingless_step_line(numbered: re.Match, ingredients: list,
                              numbered_ingredients: bool,
                              has_step_heading: bool) -> bool:
    return bool(not numbered_ingredients and ingredients and not has_step_heading
                and _STEP_VERB_RE.match(numbered.group(1).strip()))


def _strip_ingredient_heading_prefix(raw: str) -> str:
    return re.sub(
        r"^\s*(?:>\s*)?(?:#{1,6}\s*)?[*_]*(?:\d+[.)]\s*)?", "", raw
    ).strip("*_ ")


def _recipe_heading_matches(raw: str, state: str) -> tuple:
    ing = _INGREDIENT_HEADING_RE.match(raw)
    if ing and _STEP_VERB_RE.match(_strip_ingredient_heading_prefix(raw)):
        ing = None
    stp = _STEP_HEADING_RE.match(raw)
    # Bare numbered lines inside steps are instructions (e.g.
    # "1. Gather Ingredients"), never a heading rollback. Explicit
    # headings (#, bold/italic, quote) do not match this pattern.
    if state == "steps" and _NUMBERED_STEP_LINE_RE.match(raw):
        return None, None
    return ing, stp


def _enter_recipe_heading(state: str, level: int, ing, stp,
                          md_level: int, ingredients: list,
                          steps: list) -> tuple:
    if not (ing or stp):
        return state, level, False
    same = ((state == "ingredients" and bool(ing))
            or (state == "steps" and bool(stp)))
    if state and same:
        return state, level, True
    new_state = "ingredients" if ing else "steps"
    entries = _recipe_inline_entries(ing or stp, new_state)
    if new_state == "ingredients":
        entries = [e for e in entries if not _is_ingredient_metadata(e)]
        ingredients.extend(entries)
    else:
        steps.extend(entries)
    return new_state, md_level, True


def _section_transition(raw: str, state: str, level: int,
                        md, md_level: int) -> tuple:
    if not state or _OTHER_SECTION_RE.match(raw):
        return "", True
    if md:
        if state and level and md_level > level:
            return state, True
        return "", True
    return state, False


def _consume_ingredient_line(raw: str, state: str, ingredients: list,
                             steps: list, numbered_ingredients: bool,
                             has_step_heading: bool) -> tuple:
    numbered = _NUMBERED_STEP_LINE_RE.match(raw)
    if numbered and _is_headingless_step_line(
            numbered, ingredients, numbered_ingredients, has_step_heading):
        steps.append(raw.strip())
        return "steps", numbered_ingredients
    numbered_ingredients = numbered_ingredients or bool(numbered)
    if not _is_ingredient_metadata(_clean_recipe_entry(raw)):
        ingredients.append(raw.strip())
    return state, numbered_ingredients


def _recipe_sections(text: str) -> tuple[list, list]:
    lines = text.splitlines()
    has_step_heading = any(_STEP_HEADING_RE.match(line) for line in lines)
    ingredients: list = []
    steps: list = []
    state = ""
    level = 0
    numbered_ingredients = False
    for raw in lines:
        ing, stp = _recipe_heading_matches(raw, state)
        md = _MARKDOWN_HEADING_RE.match(raw)
        md_level = len(md.group(1)) if md else 0
        state, level, handled = _enter_recipe_heading(
            state, level, ing, stp, md_level, ingredients, steps)
        if handled:
            continue
        state, skip = _section_transition(raw, state, level, md, md_level)
        if skip or not raw.strip():
            continue
        if state == "ingredients":
            state, numbered_ingredients = _consume_ingredient_line(
                raw, state, ingredients, steps, numbered_ingredients,
                has_step_heading)
        else:
            steps.append(raw.strip())
    return ingredients, steps


def _clean_recipe_entry(line: str) -> str:
    return re.sub(r"^\s*[-*•]\s+|\s*\d+[.)]\s+", "", line or "").strip("*_ ").strip()


def _substantive_ingredients(body: list) -> list:
    return [entry for line in body
            if (entry := _clean_recipe_entry(line))
            and len(entry) >= 3 and re.search(r"[A-Za-z]", entry)
            and not _PLACEHOLDER_RE.search(entry)
            and not _is_ingredient_metadata(entry)]


def _substantive_steps(body: list) -> list:
    numbered = [m.group(1).strip() for line in body
                if (m := _NUMBERED_STEP_LINE_RE.match(line))]
    bullets = [m.group(1).strip() for line in body
               if (m := _BULLET_LINE_RE.match(line))]
    valid = lambda entries: [
        entry for entry in entries
        if len(entry) >= 8 and len(re.findall(r"[A-Za-z]{2,}", entry)) >= 2
        and not _PLACEHOLDER_RE.search(entry)
        and not _ADVISORY_STEP_RE.match(entry)
    ]
    strong_numbered = valid(numbered)
    if len(strong_numbered) >= 2:
        return strong_numbered
    return valid(bullets)


def _recipe_bake_is_complete(ingredients: list, steps: list) -> bool:
    cleaned_steps = [_NON_BAKE_NOUN_RE.sub("", s) for s in steps]
    bake_steps = [s for s in cleaned_steps if _BAKE_STEP_RE.search(s)]
    if not bake_steps:
        return True
    oven_steps = [s for s in cleaned_steps if _OVEN_STEP_RE.search(s)]
    oven_text = " ".join(oven_steps)
    has_active_time = any(
        _ACTIVE_BAKE_RE.search(clause)
        and _BAKE_TIME_RE.search(clause)
        and not _POST_BAKE_RE.search(clause)
        for step in oven_steps
        for clause in _CLAUSE_SPLIT_RE.split(step)
    )
    if not (_OVEN_TEMP_RE.search(oven_text) and has_active_time):
        return False
    quantified = [e for e in ingredients if _QUANTITY_RE.search(e)]
    return len(quantified) >= 2 and len(quantified) * 2 >= len(ingredients)


def _recipe_answer_is_substantive(answer: str) -> bool:
    text = (answer or "").strip()
    if not text:
        return False
    ingredients, steps = _recipe_sections(text)
    substances = _substantive_ingredients(ingredients)
    substantive_steps = _substantive_steps(steps)
    if len(substances) < 2 or len(substantive_steps) < 2:
        return False
    return _recipe_bake_is_complete(substances, substantive_steps)


def _recipe_json_is_usable(data) -> bool:
    if not isinstance(data, dict):
        return False
    answer = data.get("answer")
    return isinstance(answer, str) and _recipe_answer_is_substantive(answer)
