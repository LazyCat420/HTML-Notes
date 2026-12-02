"""Wikidata grounding for checklist asks carrying a factual constraint.

Keyless SPARQL (no API key). Films and TV series only for now.
"""
import os
import re
import time
from dataclasses import dataclass

import httpx

WIKIDATA_SPARQL_URL = os.environ.get("WIKIDATA_SPARQL_URL", "https://query.wikidata.org/sparql")
USER_AGENT = "html-notes/1.0 (checklist grounding)"

# (url, year, genre, kind, limit) -> (fetched_at, items); a broad year-only
# query takes ~9s on Wikidata, so repeats inside the TTL are free.
_FETCH_CACHE: dict[tuple, tuple[float, list[dict]]] = {}
_CACHE_TTL = 600.0

GENRE_QIDS = {
    "action": "Q188473", "horror": "Q200092", "comedy": "Q157443",
    "drama": "Q130232", "sci-fi": "Q471839", "science fiction": "Q471839",
    "thriller": "Q2484376", "romance": "Q1054574",
    "animated": "Q202866", "animation": "Q202866", "documentary": "Q93204",
}
FILM_QID = "Q11424"
TV_QID = "Q5398426"
# TV genre classes are named "<genre> television series" (e.g. Q343782 action
# television series), so TV genre matching uses the class label, not a film QID.
_TV_GENRE_TERM = {"sci-fi": "science fiction", "animation": "animated"}


class GroundingUnavailable(RuntimeError):
    """Raised when Wikidata cannot answer (network error or non-200)."""


@dataclass(frozen=True)
class ListConstraints:
    year: int | None = None
    genre: str | None = None
    kind: str | None = None  # "film" | "tv"
    count: int | None = None

    @property
    def factual(self) -> bool:
        # A year plus a genre word is not enough: "sci-fi books of 2026" or
        # "action items for 2026" must not be grounded in Wikidata films.
        return self.year is not None and self.kind in ("film", "tv")


_YEAR_RE = re.compile(r"\b(19\d{2}|20\d{2})\b")
_COUNT_RE = re.compile(r"\b(?:top|best)\s+(\d{1,2})\b", re.IGNORECASE)
_COUNT_RE_ALT = re.compile(r"\b(\d{1,2})\s+(?:best|top)\b", re.IGNORECASE)
_FILM_RE = re.compile(r"\b(movies?|films?)\b", re.IGNORECASE)
# TV asks need a shows/series qualifier: bare "tv" can mean hardware, actors
# or awards, and bare "series" can be books/podcasts/world series.
_TV_RE = re.compile(r"\b(?:tv|television)\s+(?:shows?|series)\b", re.IGNORECASE)
# The film word is only a qualifier in these compounds, so they must not be
# treated as a request for films.
_FILM_COMPOUND_RE = re.compile(
    r"\b(movies?|films?)\s+(festivals?|awards?|schools?|studios?|posters?|"
    r"reviews?|ratings?|collections?|trivia|history|industry|budgets?|"
    r"soundtracks?|scores?|songs?|quotes?|scenes?|characters?|actors?|"
    r"directors?|cameos?)\b",
    re.IGNORECASE)
# Same idea for TV: "tv show actors", "tv series soundtracks".
_TV_COMPOUND_RE = re.compile(
    r"\b(?:tv|television)\s+(?:shows?|series)\s+(actors?|actresses?|awards?|"
    r"soundtracks?|characters?|quotes?|reviews?|ratings?|themes?|posters?|"
    r"episodes?|seasons?)\b",
    re.IGNORECASE)


def _genre_pattern(key: str) -> re.Pattern[str]:
    return re.compile(rf"\b{re.escape(key)}\b", re.IGNORECASE)


def extract_list_constraints(message: str) -> ListConstraints:
    text = message or ""

    year = None
    m = _YEAR_RE.search(text)
    if m:
        year = int(m.group(1))

    count = None
    m = _COUNT_RE.search(text)
    if m:
        count = int(m.group(1))
    else:
        m = _COUNT_RE_ALT.search(text)
        if m:
            count = int(m.group(1))

    kind = None
    if _FILM_RE.search(text):
        kind = "film"
    elif _TV_RE.search(text):
        kind = "tv"
    # "film festivals", "movie awards", "movie posters": the film word is a
    # qualifier on some other list entity, so Wikidata films would be wrong.
    if kind == "film" and _FILM_COMPOUND_RE.search(text):
        kind = None
    if kind == "tv" and _TV_COMPOUND_RE.search(text):
        kind = None

    genre = None
    for key in GENRE_QIDS:
        if _genre_pattern(key).search(text):
            genre = key
            break

    return ListConstraints(year=year, genre=genre, kind=kind, count=count)


def _genre_clause(constraints: ListConstraints, indent: str = "") -> str:
    """SPARQL clause matching the requested genre for the requested kind.

    Film genres have exact QIDs (action film = Q188473). TV genres use their own
    classes ("action television series", "science fiction television series"),
    so TV matches on the genre class label instead of a film QID.
    """
    if not constraints.genre or constraints.genre not in GENRE_QIDS:
        return ""
    if constraints.kind != "tv":
        return f"{indent}?item wdt:P136 wd:{GENRE_QIDS[constraints.genre]} ."
    term = _TV_GENRE_TERM.get(constraints.genre, constraints.genre)
    return (f'{indent}?item wdt:P136 ?g . ?g rdfs:label ?gl . '
            f'FILTER(LANG(?gl) = "en" && CONTAINS(LCASE(?gl), "{term}"))')


def _date_pattern(constraints: ListConstraints, var: str = "?date",
                  indent: str = "  ") -> str:
    """Release/start date pattern: films use P577, TV series start on P580."""
    if constraints.kind != "tv":
        return f"{indent}?item wdt:P577 {var} ."
    return (f"{indent}{{ ?item wdt:P577 {var} }} UNION "
            f"{{ ?item wdt:P580 {var} }}")


def _sparql_fetch_query(constraints: ListConstraints, limit: int) -> str:
    type_qid = TV_QID if constraints.kind == "tv" else FILM_QID
    genre_clause = _genre_clause(constraints)
    date_clause = _date_pattern(constraints)
    if constraints.kind == "tv":
        earlier = ("  FILTER NOT EXISTS { { ?item wdt:P577 ?d2 } UNION "
                   f"{{ ?item wdt:P580 ?d2 }} FILTER(YEAR(?d2) < "
                   f"{constraints.year}) }}\n")
    else:
        earlier = ("  FILTER NOT EXISTS { ?item wdt:P577 ?d2 . "
                   f"FILTER(YEAR(?d2) < {constraints.year}) }}\n")
    return (
        "SELECT ?item ?itemLabel (MIN(?date) AS ?first) ?sl WHERE {\n"
        f"  ?item wdt:P31 wd:{type_qid} .\n"
        f"{date_clause}\n"
        "  ?item wikibase:sitelinks ?sl .\n"
        f"  FILTER(YEAR(?date) = {constraints.year})\n"
        f"{earlier}"
        f"  {genre_clause}\n"
        '  SERVICE wikibase:label { bd:serviceParam wikibase:language "en". }\n'
        "}\n"
        "GROUP BY ?item ?itemLabel ?sl\n"
        "ORDER BY DESC(?sl)\n"
        f"LIMIT {limit}"
    )


async def _sparql_post(query: str, transport=None, timeout: float = 25.0) -> dict:
    """POST one SPARQL query and return the parsed JSON document.

    Every transport failure, non-200 and malformed body becomes
    GroundingUnavailable so callers have a single fallback path.
    """
    headers = {
        "Accept": "application/sparql-results+json",
        "User-Agent": USER_AGENT,
    }
    try:
        async with httpx.AsyncClient(timeout=timeout, transport=transport) as client:
            resp = await client.post(
                WIKIDATA_SPARQL_URL,
                data={"query": query, "format": "json"},
                headers=headers,
            )
    except httpx.RequestError as exc:
        raise GroundingUnavailable(str(exc)) from exc
    if resp.status_code != 200:
        raise GroundingUnavailable(f"wikidata {resp.status_code}")
    try:
        data = resp.json()
    except ValueError as exc:
        raise GroundingUnavailable("wikidata returned invalid JSON") from exc
    if not isinstance(data, dict):
        raise GroundingUnavailable("wikidata returned a non-object body")
    return data


def _parse_fetch_bindings(bindings: list[dict], limit: int) -> list[dict]:
    """Turn SPARQL result rows into item dicts, dropping unlabeled QID rows."""
    items: list[dict] = []
    for row in bindings:
        label = (row.get("itemLabel") or {}).get("value", "")
        if not label or re.fullmatch(r"Q\d+", label):
            continue
        first = (row.get("first") or {}).get("value", "")
        if len(first) < 4 or not first[:4].isdigit():
            continue
        item_uri = (row.get("item") or {}).get("value", "")
        sl = (row.get("sl") or {}).get("value", "0")
        if not sl.isdigit():
            continue  # malformed popularity value: drop the row, keep the rest
        items.append({
            "text": label,
            "year": int(first[:4]),
            "qid": item_uri.split("/")[-1],
            "sitelinks": int(sl),
        })
        if len(items) >= limit:
            break
    return items


async def fetch_list(constraints: ListConstraints, limit: int = 12, transport=None) -> list[dict]:
    if not constraints.factual:
        return []
    # Broad asks ("top movies of 2026", no genre) make Wikidata scan every film
    # of that year and can take ~9s; a 10-minute cache keeps repeat asks fast.
    cache_key = (WIKIDATA_SPARQL_URL, constraints.year, constraints.genre,
                 constraints.kind, limit)
    cached = _FETCH_CACHE.get(cache_key)
    if transport is None and cached and time.time() - cached[0] < _CACHE_TTL:
        return list(cached[1])
    doc = await _sparql_post(_sparql_fetch_query(constraints, limit), transport)
    items = _parse_fetch_bindings(_bindings(doc), limit)
    if items and transport is None:
        _FETCH_CACHE[cache_key] = (time.time(), list(items))
    return items


def _escape_value(name: str) -> str:
    return (name.replace("\\", "\\\\").replace('"', '\\"')
            .replace("\n", "\\n").replace("\r", "\\r"))


def _bindings(doc: dict) -> list[dict]:
    """The rows of a SPARQL result, or GroundingUnavailable when the body does
    not have the expected shape (a proxy can return 200 with {"results": []})."""
    results = doc.get("results")
    if not isinstance(results, dict):
        raise GroundingUnavailable("wikidata response missing results")
    bindings = results.get("bindings")
    if not isinstance(bindings, list):
        raise GroundingUnavailable("wikidata response missing bindings")
    return [row for row in bindings if isinstance(row, dict)]


def _sparql_verify_query(names: list[str], constraints: ListConstraints) -> str:
    type_qid = TV_QID if constraints.kind == "tv" else FILM_QID
    genre_clause = _genre_clause(constraints, indent="  ")
    if genre_clause:
        genre_clause += "\n"
    values = " ".join(f'"{_escape_value(n)}"@en' for n in names)
    return (
        "SELECT ?name ?item (MIN(?date) AS ?first) WHERE {\n"
        f"  VALUES ?name {{ {values} }}\n"
        "  ?item rdfs:label ?name .\n"
        f"  ?item wdt:P31 wd:{type_qid} .\n"
        f"{_date_pattern(constraints)}\n"
        f"{genre_clause}"
        "}\n"
        "GROUP BY ?name ?item"
    )


def _parse_verify_bindings(bindings: list[dict], year: int) -> set[str]:
    matched: set[str] = set()
    for row in bindings:
        name = (row.get("name") or {}).get("value", "")
        first = (row.get("first") or {}).get("value", "")
        if not name or len(first) < 4 or not first[:4].isdigit():
            continue
        if int(first[:4]) == year:
            matched.add(name)
    return matched


async def verify_items(items: list[str], constraints: ListConstraints, transport=None) -> tuple[list[str], list[str]]:
    names = [n for n in items if n]
    if not names:
        return [], []
    doc = await _sparql_post(_sparql_verify_query(names, constraints),
                             transport, timeout=8.0)
    matched = _parse_verify_bindings(_bindings(doc), constraints.year)

    kept = []
    seen = set()
    for n in items:
        if n in matched and n not in seen:
            seen.add(n)
            kept.append(n)
    dropped = [n for n in items if n not in matched]
    return kept, dropped
