"""Checklist config builders: create, merge-into and remove-from.

Split out of app/config_builders.py so that 2,500-line module stops growing.
Every main-level name (fast_llm_json, _persist_list_state) is resolved through
`app.main` at call time because main imports this module late in its own import.
"""
import json

import app.main as main
from app.list_grounding import (GroundingUnavailable, ListConstraints,
                                extract_list_constraints, fetch_list,
                                verify_items)


class ListBuildUnavailable(RuntimeError):
    """The local model could not be reached or returned no list items."""


def _generic_prompt(message: str) -> str:
    return (
        'Return ONLY a JSON object, no prose and no markdown fence:\n'
        '{"title": "<short title, max 4 words>", "items": ["<item>", ...]}\n'
        f'The user asked: "{message}"\n'
        'Produce the concrete list they want: 5-12 short, specific items. '
        'For a grocery list use buyable ingredients, for a to-do list use actionable tasks.'
    )


async def build_list_config(message: str) -> dict:
    """Checklist config with real items, written by one direct completion.

    Factual asks (a year plus a film/TV kind, with an optional genre) are
    grounded in Wikidata and every draft item is verified before commit, so
    "top action movies of 2026" cannot ship pre-2026 films. Everything else
    keeps the plain path.
    """
    constraints = extract_list_constraints(message)
    if constraints.factual:
        return await _build_factual_list(message, constraints)
    data = await main.fast_llm_json(_generic_prompt(message))
    if (not data or not isinstance(data.get("items"), list)
            or not [i for i in data["items"] if str(i).strip()]):
        raise ListBuildUnavailable("no items returned by the local model")
    result = {
        "title": str(data.get("title") or "Checklist")[:60],
        "items": [str(i)[:120] for i in data["items"] if str(i).strip()][:14],
    }
    main._persist_list_state(result)
    return result


def _constraint_desc(c: ListConstraints) -> str:
    """Human phrase for provenance, e.g. "action films first released in 2026"."""
    kind = "TV series" if c.kind == "tv" else "films"
    what = f"{c.genre} {kind}" if c.genre else kind
    return f"{what} first released in {c.year}"


def _factual_title(c: ListConstraints, n: int) -> str:
    """Deterministic, truthful title: "Top 10 Action Movies of 2026" (n is what
    actually shipped, so a short list never claims "Top 10")."""
    parts = ["Top"]
    if n:
        parts.append(str(n))
    if c.genre:
        parts.append(c.genre.title())
    parts.append("TV Series" if c.kind == "tv" else "Movies")
    parts.append(f"of {c.year}")
    return " ".join(parts)[:60]


def _hardened_prompt(message: str, c: ListConstraints) -> str:
    n = c.count or 10
    kind = "TV series" if c.kind == "tv" else "film"
    genre = f" and whose genre is {c.genre}" if c.genre else ""
    return _generic_prompt(message) + (
        f'\nHARD REQUIREMENTS: every item must be a {kind} whose FIRST release '
        f'year is {c.year}{genre}. Do not substitute titles from other years. '
        'Never pad the list with wrong-year titles. If you cannot name '
        f'{n} qualifying titles, return fewer, and return {{"items": []}} if '
        'you can name none.'
    )


async def _llm_verify(message: str, c: ListConstraints,
                      items: list[str]) -> list[str]:
    """Model-side verification used only when Wikidata cannot answer."""
    data = await main.fast_llm_json(
        'Return ONLY a JSON object, no prose and no markdown fence:\n'
        '{"items": ["<item>", ...]}\n'
        f'The user asked: "{message}"\n'
        f'Candidates: {json.dumps(items)}\n'
        f'Return ONLY the items that genuinely are a '
        f'{"TV series" if c.kind == "tv" else "film"} first released in '
        f'{c.year}{f" with genre {c.genre}" if c.genre else ""}. '
        'Return {"items": []} if you cannot confirm any.'
    )
    if not data or not isinstance(data, dict) or not isinstance(data.get("items"), list):
        return []
    # The verifier may only confirm draft candidates; a title it invents
    # (a hallucinated film) must never reach the committed list.
    by_lower = {i.strip().lower(): i.strip() for i in items}
    kept = []
    seen: set[str] = set()
    for raw in data["items"]:
        key = str(raw).strip().lower()
        hit = by_lower.get(key)
        if hit and key not in seen:
            kept.append(hit[:120])
            seen.add(key)
        if len(kept) >= 20:
            break
    return kept


def _ship_grounded(grounded: list[dict], year: int, limit: int = 14) -> list[str]:
    """Grounded labels that really belong to the requested year.

    A re-release can otherwise slip through, and distinct QIDs can share one
    label, so rows are year-checked and deduped case-insensitively.
    """
    shipped = []
    seen = set()
    for g in grounded:
        key = g["text"].strip().casefold()
        if g.get("year") == year and key not in seen:
            seen.add(key)
            shipped.append(g["text"])
            if len(shipped) >= limit:
                break
    return shipped


async def _build_factual_list(message: str, c: ListConstraints) -> dict:
    """Grounded path: Wikidata first, model draft verified before commit."""
    limit = min(c.count or 10, 14)
    try:
        grounded = await fetch_list(c, limit=limit)
    except GroundingUnavailable:
        grounded = []
    if grounded:
        shipped = _ship_grounded(grounded, c.year, limit=limit)
        if shipped:
            result = {
                "title": _factual_title(c, len(shipped)),
                "items": shipped,
                "provenance": f"wikidata: {_constraint_desc(c)} "
                              f"(n={len(shipped)}, grounded)",
            }
            main._persist_list_state(result)
            return result

    data = await main.fast_llm_json(_hardened_prompt(message, c))
    items = []
    if isinstance(data, dict) and isinstance(data.get("items"), list):
        seen = set()
        for raw in data["items"]:
            name = str(raw).strip()[:120]
            key = name.casefold()
            if name and key not in seen:
                seen.add(key)
                items.append(name)
        items = items[:14]
    if not items:
        raise ListBuildUnavailable("no items returned by the local model")

    try:
        kept, _ = await verify_items(items, c)
        suffix = (f"model draft verified against wikidata: "
                  f"kept {len(kept)}/{len(items)}")
        unverified = False
    except GroundingUnavailable:
        kept = await _llm_verify(message, c, items)
        suffix = "wikidata unavailable — model verifier used"
        unverified = True
    if not kept:
        raise ListBuildUnavailable("no item satisfied the requested year/genre")

    # The model's own title ("Action Movies") can contradict a verified
    # year/genre list, so the factual path always uses the deterministic title.
    # When Wikidata itself was down, the title says so: the model-side verifier
    # is not independent, so the list must never look source-verified.
    shipped = kept[:limit]
    title = _factual_title(c, len(shipped))
    if unverified:
        title = (title[:60 - len(" (unverified)")] + " (unverified)")[:60]
    result = {
        "title": title,
        "items": shipped,
        "provenance": f"model draft verified: {_constraint_desc(c)} ({suffix})",
    }
    main._persist_list_state(result)
    return result


async def build_list_add_config(message: str, existing_title: str,
                                existing_items: list) -> dict:
    """Merge the newly-requested items INTO an existing checklist, preserving the
    prior items (and their done flags). Used to edit a list in place instead of
    spawning a second one for "add greek salad to the grocery list"."""
    data = await main.fast_llm_json(
        'Return ONLY a JSON object, no prose and no markdown fence:\n'
        '{"items": ["<item>", ...]}\n'
        f'There is already a checklist titled "{existing_title}". The user now '
        f'asked: "{message}"\n'
        'List ONLY the NEW items to add (do not repeat existing ones). Use buyable '
        'ingredients for a grocery list, actionable tasks otherwise. If they named '
        'a dish (e.g. "greek salad"), expand it into its ingredients. 1-12 items.'
    )
    merged = list(existing_items)
    seen = {i["text"].strip().lower() for i in merged if i.get("text")}
    if data and isinstance(data.get("items"), list):
        for raw in data["items"]:
            t = str(raw).strip()[:120]
            if t and t.lower() not in seen:
                merged.append({"text": t, "done": False})
                seen.add(t.lower())
    result = {"title": existing_title, "items": merged[:40]}
    main._persist_list_state(result)
    return result


async def build_list_remove_config(message: str, existing_title: str,
                                   existing_items: list) -> dict:
    """Remove the item(s) the user named from an existing checklist, keeping the
    rest. Powers "delete the veggies from the grocery list" as an in-place edit
    instead of the whole widget being removed."""
    data = await main.fast_llm_json(
        'Return ONLY a JSON object, no prose and no markdown fence:\n'
        '{"remove": ["<exact existing item text to remove>", ...]}\n'
        f'The checklist "{existing_title}" currently has these items:\n'
        f'{json.dumps([i.get("text", "") for i in existing_items])}\n'
        f'The user asked: "{message}"\n'
        'Return the EXACT texts (copied from the list above) of the items to '
        'remove. A category word like "veggies"/"dairy" means remove every item '
        'in the list that fits it. Return an empty list if nothing matches.'
    )
    to_remove = set()
    if data and isinstance(data.get("remove"), list):
        to_remove = {str(x).strip().lower() for x in data["remove"] if str(x).strip()}
    remaining = [i for i in existing_items
                 if i.get("text", "").strip().lower() not in to_remove]
    # If the model matched nothing (or everything by mistake would empty it),
    # keep what we have rather than nuking the list.
    result = {"title": existing_title,
              "items": remaining if remaining else existing_items}
    main._persist_list_state(result)
    return result
