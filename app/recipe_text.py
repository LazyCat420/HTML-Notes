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


def _recipe_sections(text: str) -> tuple[list, list]:
    lines = text.splitlines()
    has_step_heading = any(_STEP_HEADING_RE.match(line) for line in lines)
    ingredients: list = []
    steps: list = []
    state = ""
    level = 0
    numbered_ingredients = False
    for raw in lines:
        ing = _INGREDIENT_HEADING_RE.match(raw)
        if ing:
            stripped = re.sub(
                r"^\s*(?:>\s*)?(?:#{1,6}\s*)?[*_]*(?:\d+[.)]\s*)?", "", raw
            ).strip("*_ ")
            if _STEP_VERB_RE.match(stripped):
                ing = None
        stp = _STEP_HEADING_RE.match(raw)
        # Bare numbered lines inside steps are instructions (e.g.
        # "1. Gather Ingredients"), never a heading rollback. Explicit
        # headings (#, bold/italic, quote) do not match this pattern.
        if state == "steps" and _NUMBERED_STEP_LINE_RE.match(raw):
            ing = None
            stp = None
        md = _MARKDOWN_HEADING_RE.match(raw)
        md_level = len(md.group(1)) if md else 0
        if ing or stp:
            same = (state == "ingredients" and ing) or (state == "steps" and stp)
            if state and same:
                continue
            match = ing or stp
            state = "ingredients" if ing else "steps"
            level = md_level
            entries = _recipe_inline_entries(match, state)
            target = ingredients if state == "ingredients" else steps
            target.extend(entries)
            continue
        if not state:
            continue
        if _OTHER_SECTION_RE.match(raw):
            state = ""
            continue
        if md:
            if state and level and md_level > level:
                continue
            state = ""
            continue
        if not raw.strip():
            continue
        if state == "ingredients":
            numbered = _NUMBERED_STEP_LINE_RE.match(raw)
            if numbered and _is_headingless_step_line(
                    numbered, ingredients, numbered_ingredients, has_step_heading):
                state = "steps"
                steps.append(raw.strip())
            else:
                numbered_ingredients = numbered_ingredients or bool(numbered)
                ingredients.append(raw.strip())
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
            and not _SERVING_INFO_RE.match(entry)]


def _substantive_steps(body: list) -> list:
    numbered = [m.group(1).strip() for line in body
                if (m := _NUMBERED_STEP_LINE_RE.match(line))]
    bullets = [m.group(1).strip() for line in body
               if (m := _BULLET_LINE_RE.match(line))]
    valid = lambda entries: [
        entry for entry in entries
        if len(entry) >= 8 and len(re.findall(r"[A-Za-z]{2,}", entry)) >= 2
        and not _PLACEHOLDER_RE.search(entry)
    ]
    strong_numbered = valid(numbered)
    if len(strong_numbered) >= 2:
        return strong_numbered
    return valid(bullets)


def _recipe_answer_is_substantive(answer: str) -> bool:
    text = (answer or "").strip()
    if not text:
        return False
    ingredients, steps = _recipe_sections(text)
    return (len(_substantive_ingredients(ingredients)) >= 2
            and len(_substantive_steps(steps)) >= 2)
