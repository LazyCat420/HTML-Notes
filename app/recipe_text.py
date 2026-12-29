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
    r"preheat(?:ing)?\s+(?:the\s+)?broiler|pot\s+roast)\b")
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


_APOSTROPHE_TRANS = str.maketrans({"\u2018": "'", "\u2019": "'", "\u02bc": "'", "`": "'"})
_EXPLANATORY_QUESTION_RE = re.compile(
    r"^\s*(?:why\s+(?:do|does|did|is|are|should|would|can)\b"
    r"|explain\s+(?:why|the\s+(?:science|reason|difference))\b"
    r"|what\s+(?:is\s+the\s+(?:science|reason|purpose|role|difference)\b|"
    r"does\s+.{1,40}\s+do\s+in\b))",
    re.I,
)
_SUBSTITUTION_QUESTION_RE = re.compile(
    r"\b(?:good\s+)?(?:substitut(?:e|es|ion)|replacement)\s+for\b"
    r"|\bwhat\s+(?:can|could|should)\s+i\s+(?:use|substitute)\s+(?:instead\s+of|for)\b",
    re.I,
)
_DURATION_ONLY_RE = re.compile(
    r"(?i)\b\d+(?:\s*[-–]\s*\d+)?\s*(?:seconds?|secs?|minutes?|mins?|hours?|hrs?)\b"
)
_COMPONENT_HEADING_RE = re.compile(
    r"(?i)^\s*(?:>\s*)?(?:#{1,6}\s*)?[*_]*"
    r"(?:for\s+the\s+[a-z][a-z\s/&'-]{1,30}"
    r"|(?:[a-z/&'-]+\s+){0,2}(?:dough|sauce|toppings?|crust|filling|marinade|"
    r"batter|glaze|dressing|garnish|base|frosting|spices?|seasoning|broth|"
    r"stock|syrup|cream|mix|rub|paste|salsa|slaw|salad|noodles?|rice|pasta|"
    r"meat|chicken|beef|pork|tofu|fish|eggs?|veggies?|vegetables?)"
    r"(?:\s+[a-z/&'-]+){0,2})"
    r"[*_]*\s*(?:\([^)]*\))?[*_]*\s*:?\s*$"
)
_STEP_PREFIX_LINE_RE = re.compile(
    r"(?i)^\s*(?:[*_]*)(?:step\s+(\d+)\s*[:.)\-]|(\d+)[.)])\s*(?:[*_]*)\s*(.*)$"
)
_INNER_STEP_PREFIX_RE = re.compile(r"(?i)^step\s+\d+\s*[:.)\-]\s*")
_UNIT_RE = re.compile(
    r"(?i)\b(?:cups?|tbsp|tablespoons?|tsp|teaspoons?|oz|ounces?|lbs?|pounds?|"
    r"g|grams?|kg|ml|milliliters?|liters?|pinch(?:es)?|cloves?|cans?|"
    r"slices?|stalks?|sprigs?|bunches?|handfuls?|packages?|sticks?|dash(?:es)?)\b"
)
_FALLBACK_STEP_VERB_RE = re.compile(
    r"(?i)\b(?:brown|simmer|fry|saut[eé]|add|mix|stir|combine|bake|cook|"
    r"boil|heat|whisk|beat|blend|chop|dice|mince|slice|peel|season|drain|"
    r"rinse|preheat|roast|grill|serve|garnish|cover|cool|melt|fold|knead|"
    r"pour|place|transfer|bring|reduce|toss|stretch|shape|spread|top|roll|"
    r"press|let|allow|divide|brush|drizzle|sprinkle|assemble|layer|warm|"
    r"dissolve|bloom|rest|chill|refrigerate|slide|remove|crush|mash|grate|"
    r"shred|cut|trim|pat|coat|sear|braise|broil|steam|poach|whip|cream|"
    r"sift|line|grease)\b"
)
_NON_VERB_FOOD_PHRASE_RE = re.compile(
    r"(?i)\b(?:brown\s+sugar|baking\s+(?:powder|soda|chocolate|cocoa|mix|sheet|dish|pan|tray|paper)|"
    r"whipping\s+cream|heavy\s+cream|sour\s+cream|cream\s+cheese|olive\s+oil|"
    r"melted\s+butter|chopped\s+\w+|diced\s+\w+|minced\s+\w+|sliced\s+\w+|"
    r"grated\s+\w+|shredded\s+\w+|crushed\s+\w+)\b"
)


def _text_is_excluded_from_recipe(text: str) -> bool:
    """True when text is negated, explanatory, substitution-only, or non-cooking."""
    from app.jarvis_intent import is_negated_request

    normalized = (text or "").translate(_APOSTROPHE_TRANS).strip()
    if not normalized:
        return True
    if (_FALSE_RECIPE_RE.search(normalized)
            or _DIRECT_NUTRITION_QUESTION_RE.search(normalized)
            or _text_has_non_cooking_intent(normalized)):
        return True
    return bool(
        is_negated_request(normalized)
        or _EXPLANATORY_QUESTION_RE.search(normalized)
        or _SUBSTITUTION_QUESTION_RE.search(normalized)
    )


def _text_is_explicit_cooking_request(text: str) -> bool:
    text = (text or "").strip()
    if _text_is_excluded_from_recipe(text):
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
    if _text_is_excluded_from_recipe(text):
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
        cleaned = re.sub(r"^\s*[-*•]\s*", "", inline)
        sep = r"•" if "•" in cleaned else r"[,;]"
        return [part.strip() for part in re.split(sep, cleaned) if part.strip()]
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
    if stp and _INNER_STEP_PREFIX_RE.match(raw.strip("*_ ")):
        stp = None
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
    if "•" in raw:
        has_leading_label = not raw.lstrip().startswith("•")
        parts = [part.strip() for part in raw.split("•") if part.strip()]
        if len(parts) >= 2:
            if has_leading_label and _COMPONENT_HEADING_RE.match(parts[0]) and not _QUANTITY_RE.search(parts[0]):
                parts = parts[1:]
            for part in parts:
                if not _is_ingredient_metadata(_clean_recipe_entry(part)):
                    ingredients.append(f"• {part}")
            return state, numbered_ingredients
    if not _is_ingredient_metadata(_clean_recipe_entry(raw)):
        ingredients.append(raw.strip())
    return state, numbered_ingredients


def _is_fallback_cooking_step(body: str) -> bool:
    cleaned = _NON_VERB_FOOD_PHRASE_RE.sub("", body or "").strip("*_ ")
    if not cleaned or _ADVISORY_STEP_RE.match(cleaned) or _PLACEHOLDER_RE.search(cleaned):
        return False
    if _STEP_VERB_RE.match(cleaned):
        return True
    words = re.findall(r"[A-Za-z]{2,}", cleaned)
    return len(words) >= 3 and bool(_FALLBACK_STEP_VERB_RE.search(cleaned))


def _is_fallback_ingredient_bullet(raw: str) -> bool:
    """True when a bullet line looks like a real measured ingredient, not a timed step."""
    cleaned = _clean_recipe_entry(raw)
    without_durations = _DURATION_ONLY_RE.sub("", cleaned)
    return bool(
        cleaned
        and not _is_ingredient_metadata(cleaned)
        and not _ADVISORY_STEP_RE.match(cleaned)
        and not _PLACEHOLDER_RE.search(cleaned)
        and not _STEP_VERB_RE.match(cleaned)
        and (_QUANTITY_RE.search(without_durations) or _UNIT_RE.search(without_durations))
    )


def _inline_bullet_ingredients(raw: str) -> list[str]:
    """Extract inline `•`-delimited measured ingredients from a single component line."""
    if "•" not in raw:
        return []
    has_leading_label = not raw.lstrip().startswith("•")
    parts = [part.strip() for part in raw.split("•") if part.strip()]
    min_items = 2
    if has_leading_label and len(parts) >= 2 and _COMPONENT_HEADING_RE.match(parts[0]) and not _QUANTITY_RE.search(parts[0]):
        parts = parts[1:]
        min_items = 1
    items = [f"• {part}" for part in parts if _is_fallback_ingredient_bullet(f"• {part}")]
    return items if len(items) >= min_items else []


def _structural_recipe_fallback(
    lines: list, need_ingredients: bool, need_steps: bool
) -> tuple[list, list]:
    """Recover ingredients/steps from component-headed or headingless recipes."""
    fb_ingredients: list = []
    fb_steps: list = []
    in_other = False
    in_steps = False
    for raw in lines:
        if _OTHER_SECTION_RE.match(raw):
            in_other = True
            in_steps = False
            continue
        if _STEP_HEADING_RE.match(raw) and not _INNER_STEP_PREFIX_RE.match(raw.strip("*_ ")):
            in_other = False
            in_steps = True
            continue
        if _INGREDIENT_HEADING_RE.match(raw) or _COMPONENT_HEADING_RE.match(raw):
            in_other = False
            in_steps = False
            continue
        if _MARKDOWN_HEADING_RE.match(raw):
            in_other = False
            in_steps = False
            continue
        if in_other or not raw.strip():
            continue
        if need_ingredients and not in_steps:
            inline_items = _inline_bullet_ingredients(raw)
            if inline_items:
                fb_ingredients.extend(inline_items)
                continue
            if _BULLET_LINE_RE.match(raw) and _is_fallback_ingredient_bullet(raw):
                fb_ingredients.append(raw.strip())
                continue
        if need_steps:
            match = _STEP_PREFIX_LINE_RE.match(raw)
            if match:
                num = match.group(1) or match.group(2)
                body = _INNER_STEP_PREFIX_RE.sub("", match.group(3).strip()).strip("*_ ")
                if _is_fallback_cooking_step(body):
                    fb_steps.append(f"{num}. {body}")
    return fb_ingredients, fb_steps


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
    if not ingredients or not steps:
        fb_ingredients, fb_steps = _structural_recipe_fallback(
            lines, need_ingredients=not ingredients, need_steps=not steps)
        if not ingredients:
            ingredients = fb_ingredients
        if not steps:
            steps = fb_steps
    return ingredients, steps


def _clean_recipe_entry(line: str) -> str:
    return re.sub(r"^\s*[-*•]\s+|\s*\d+[.)]\s+", "", line or "").strip("*_ ").strip()


def _substantive_ingredients(body: list) -> list:
    return [entry for line in body
            if (entry := _clean_recipe_entry(line))
            and len(entry) >= 3 and re.search(r"[A-Za-z]", entry)
            and not _PLACEHOLDER_RE.search(entry)
            and not _is_ingredient_metadata(entry)]


def _extract_numbered_step(line: str) -> str:
    match = _STEP_PREFIX_LINE_RE.match(line)
    if not match:
        return ""
    return _INNER_STEP_PREFIX_RE.sub("", match.group(3).strip()).strip("*_ ")


def _substantive_steps(body: list) -> list:
    numbered = [step for line in body if (step := _extract_numbered_step(line))]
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
