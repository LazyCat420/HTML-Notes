"""Tests for Wikidata grounding of constrained checklist asks (no network)."""
import asyncio
import json
from urllib.parse import parse_qs

import httpx
import pytest

from app import list_grounding as lg
from app.list_grounding import (
    FILM_QID,
    GENRE_QIDS,
    TV_QID,
    GroundingUnavailable,
    ListConstraints,
    extract_list_constraints,
    fetch_list,
    verify_items,
)


@pytest.fixture(autouse=True)
def _clear_fetch_cache():
    """fetch_list memoizes real results for 10 minutes; tests must not inherit
    a cached list from a previous test (that would skip the transport handler)."""
    from app import list_grounding
    lg._FETCH_CACHE.clear()
    yield
    lg._FETCH_CACHE.clear()


def _sparql_response(bindings):
    return httpx.Response(
        200,
        json={"results": {"bindings": bindings}},
        headers={"content-type": "application/sparql-results+json"},
    )


def _uri(value):
    return {"type": "uri", "value": value}


def _literal(value):
    return {"type": "literal", "value": value}


def _query_from_request(request):
    body = parse_qs(request.content.decode())
    return body["query"][0]


def _run(coro):
    return asyncio.run(coro)


# --- extraction ---------------------------------------------------------

def test_extract_action_movies_2026():
    c = extract_list_constraints("top action movies of 2026 give me a list")
    assert c.year == 2026
    assert c.genre == "action"
    assert c.kind == "film"
    assert c.factual is True


def test_extract_count_horror_2025():
    c = extract_list_constraints("top 10 horror movies of 2025")
    assert c.count == 10
    assert c.genre == "horror"
    assert c.year == 2025
    assert c.factual is True


def test_extract_count_is_case_insensitive():
    c = extract_list_constraints("Top 5 action movies of 2026 give me a list")
    assert c.count == 5
    assert c.genre == "action"
    assert c.year == 2026
    assert c.factual is True


def test_extract_movies_2026_without_genre():
    c = extract_list_constraints("give me a list of the top movies of 2026")
    assert c.year == 2026
    assert c.genre is None
    assert c.kind == "film"
    assert c.factual is True


def test_extract_grocery_list_not_factual():
    c = extract_list_constraints("give me a grocery list for tacos")
    assert c.factual is False


def test_extract_linux_listing_not_factual():
    c = extract_list_constraints("how to list files in linux")
    assert c.factual is False


def test_extract_show_verb_is_not_tv():
    """"show" is the verb here, not TV shows: a chores list with a year must
    stay on the model path instead of shipping Wikidata TV series."""
    c = extract_list_constraints("show me a list of chores for 2026")
    assert c.kind is None
    assert c.factual is False
    c2 = extract_list_constraints("list of goals for 2026 to show my boss")
    assert c2.kind is None
    assert c2.factual is False
    assert extract_list_constraints("top 10 tv shows of 2025").kind == "tv"


def test_extract_bare_series_is_not_tv():
    """Bare "series" is ambiguous (book/podcast/world series), so only an
    explicit "tv"/"television" qualifier may select the TV kind."""
    for message in ("best sci-fi book series of 2026 give me a list",
                    "world series 2025 roster list",
                    "top podcast series of 2026 list"):
        c = lg.extract_list_constraints(message)
        assert c.kind is None, message
        assert c.factual is False, message

    sci_fi = lg.extract_list_constraints(
        "best sci-fi book series of 2026 give me a list")
    assert sci_fi.genre == "sci-fi"
    assert sci_fi.kind is None

    tv = lg.extract_list_constraints("top 10 tv series of 2025 give me a list")
    assert tv.kind == "tv"
    assert tv.genre is None
    assert tv.factual is True


def test_extract_genre_books_with_year_not_factual():
    """A genre word plus a year is not a film/TV ask: no Wikidata grounding."""
    c = extract_list_constraints("best sci-fi books of 2026 list")
    assert c.year == 2026
    assert c.genre == "sci-fi"
    assert c.kind is None
    assert c.factual is False


def test_extract_action_items_with_year_not_factual():
    c = extract_list_constraints("make a list of action items for 2026")
    assert c.year == 2026
    assert c.genre == "action"
    assert c.kind is None
    assert c.factual is False


# --- fetch_list ---------------------------------------------------------

def test_fetch_list_parses_bindings_and_drops_unlabeled():
    seen = {}

    def handler(request):
        seen["query"] = _query_from_request(request)
        return _sparql_response([
            {
                "item": _uri("http://www.wikidata.org/entity/Q1234567"),
                "itemLabel": _literal("Spider-Man: Brand New Day"),
                "first": _literal("2026-07-29T00:00:00Z"),
                "sl": _literal("56"),
            },
            {
                "item": _uri("http://www.wikidata.org/entity/Q131547207"),
                "itemLabel": _literal("Q131547207"),
                "first": _literal("2026-01-01T00:00:00Z"),
                "sl": _literal("3"),
            },
        ])

    constraints = ListConstraints(year=2026, genre="action", kind="film")
    items = _run(fetch_list(constraints, transport=httpx.MockTransport(handler)))
    assert items == [{
        "text": "Spider-Man: Brand New Day",
        "year": 2026,
        "qid": "Q1234567",
        "sitelinks": 56,
    }]
    assert GENRE_QIDS["action"] in seen["query"]
    assert "2026" in seen["query"]
    assert FILM_QID in seen["query"]
    # A doubled brace made Wikidata answer 400 (caught live, not by this test
    # until this line existed): the generated query must be well-formed SPARQL.
    assert "WHERE {" in seen["query"] and "WHERE {{" not in seen["query"]


def test_fetch_list_requires_a_media_kind():
    """kind=None is no longer factual (genre-only asks stay off Wikidata), so
    fetch_list short-circuits instead of defaulting to the film type."""
    calls = []

    def handler(request):
        calls.append(request)
        return _sparql_response([])

    items = _run(fetch_list(ListConstraints(year=2026, genre="action", kind=None),
                            transport=httpx.MockTransport(handler)))
    assert items == []
    assert calls == []


def test_fetch_list_kind_tv_uses_tv_qid():
    seen = {}

    def handler(request):
        seen["query"] = _query_from_request(request)
        return _sparql_response([])

    _run(fetch_list(ListConstraints(year=2026, kind="tv"), transport=httpx.MockTransport(handler)))
    assert TV_QID in seen["query"]
    assert FILM_QID not in seen["query"]


def test_tv_genre_clause_matches_label_not_film_qid():
    """TV genres are classes ("action television series"), not film QIDs: a TV
    ask must filter on the genre class label, never on Q188473 (action film)."""
    c = lg.ListConstraints(year=2025, genre="action", kind="tv", count=10)
    query = lg._sparql_fetch_query(c, limit=10)
    assert 'CONTAINS(LCASE(?gl), "action")' in query
    assert "wd:Q188473" not in query
    assert lg.TV_QID in query

    clause = lg._genre_clause(c, indent="  ")
    assert 'CONTAINS(LCASE(?gl), "action")' in clause
    assert "wd:Q188473" not in clause

    film = lg.ListConstraints(year=2025, genre="action", kind="film", count=10)
    assert "wd:Q188473" in lg._genre_clause(film, indent="  ")
    assert "wd:Q188473" in lg._sparql_fetch_query(film, limit=10)


def test_tv_date_uses_start_time_property():
    """TV series record their start in P580, often without P577."""
    tv = lg.ListConstraints(year=2025, kind="tv")
    query = lg._sparql_fetch_query(tv, limit=10)
    assert "wdt:P580" in query and "wdt:P577" in query
    assert "wdt:P580" in lg._date_pattern(tv)
    film = lg.ListConstraints(year=2025, kind="film")
    assert "wdt:P580" not in lg._sparql_fetch_query(film, limit=10)
    assert "wdt:P580" not in lg._date_pattern(film)


def test_custom_transport_bypasses_the_fetch_cache():
    """A mocked transport must always run: a cache hit would hide the request."""
    calls = []

    def handler(request):
        calls.append(1)
        return _sparql_response([
            {"item": _uri("http://www.wikidata.org/entity/Q1"),
             "itemLabel": _literal("Cached Film"), "first": _literal("2026-01-01T00:00:00Z"),
             "sl": _literal("5")},
        ])

    c = ListConstraints(year=2026, kind="film")
    for _ in range(2):
        _run(fetch_list(c, transport=httpx.MockTransport(handler)))
    assert len(calls) == 2
    assert not lg._FETCH_CACHE


def test_cache_key_includes_the_endpoint(monkeypatch):
    """A cached list from one endpoint must not be served after the URL changes."""
    calls = []

    async def fake_post(query, transport=None, timeout=None):
        calls.append(1)
        return {"results": {"bindings": [
            {"item": _uri("http://www.wikidata.org/entity/Q1"),
             "itemLabel": _literal("Film"), "first": _literal("2026-01-01T00:00:00Z"),
             "sl": _literal("5")},
        ]}}

    monkeypatch.setattr(lg, "_sparql_post", fake_post)
    monkeypatch.setattr(lg, "WIKIDATA_SPARQL_URL", "https://a.example/sparql")
    c = ListConstraints(year=2026, kind="film")
    _run(fetch_list(c))
    _run(fetch_list(c))  # cached
    assert len(calls) == 1
    monkeypatch.setattr(lg, "WIKIDATA_SPARQL_URL", "https://b.example/sparql")
    _run(fetch_list(c))  # different endpoint -> miss
    assert len(calls) == 2


def test_extract_tv_show_compounds_not_factual():
    for message in ("top tv show actors of 2026 list",
                    "best tv show soundtracks of 2025",
                    "top tv series soundtracks of 2024 give me a list"):
        c = lg.extract_list_constraints(message)
        assert c.kind is None, message
        assert c.factual is False, message


def test_verify_items_dedupes_kept_items():
    def handler(request):
        return _sparql_response([
            {"name": _literal("Good"), "item": _uri("http://www.wikidata.org/entity/Q2"),
             "first": _literal("2026-06-01T00:00:00Z")},
        ])

    kept, dropped = _run(verify_items(["Good", "Good"], ListConstraints(year=2026, kind="film"),
                                      transport=httpx.MockTransport(handler)))
    assert kept == ["Good"]
    assert dropped == []


# --- verify_items -------------------------------------------------------

def test_verify_items_keeps_matching_year_only():
    def handler(request):
        return _sparql_response([
            {
                "name": _literal("Midnight Run"),
                "item": _uri("http://www.wikidata.org/entity/Q111"),
                "first": _literal("1988-07-20T00:00:00Z"),
            },
            {
                "name": _literal("Spider-Man: Brand New Day"),
                "item": _uri("http://www.wikidata.org/entity/Q222"),
                "first": _literal("2026-07-29T00:00:00Z"),
            },
        ])

    constraints = ListConstraints(year=2026, kind="film")
    kept, dropped = _run(verify_items(
        ["Midnight Run", "Spider-Man: Brand New Day", "Totally Unknown Film"],
        constraints,
        transport=httpx.MockTransport(handler),
    ))
    assert kept == ["Spider-Man: Brand New Day"]
    assert dropped == ["Midnight Run", "Totally Unknown Film"]


def test_verify_items_carries_genre_and_drops_wrong_genre():
    seen = {}

    def handler(request):
        seen["query"] = _query_from_request(request)
        # Wikidata itself applies the P136 filter: a romance film is only
        # returned when the genre clause is missing from the query.
        if GENRE_QIDS["action"] in seen["query"]:
            return _sparql_response([])
        return _sparql_response([
            {
                "name": _literal("A Romance of 2026"),
                "item": _uri("http://www.wikidata.org/entity/Q333"),
                "first": _literal("2026-02-14T00:00:00Z"),
            },
        ])

    constraints = ListConstraints(year=2026, genre="action", kind="film")
    kept, dropped = _run(verify_items(
        ["A Romance of 2026"], constraints,
        transport=httpx.MockTransport(handler),
    ))
    assert GENRE_QIDS["action"] in seen["query"]
    assert "wikibase:label" not in seen["query"]
    assert kept == []
    assert dropped == ["A Romance of 2026"]


# --- failures -----------------------------------------------------------

def test_verify_items_escapes_newlines_in_values():
    seen = {}

    def handler(request):
        seen["query"] = _query_from_request(request)
        return _sparql_response([])

    constraints = ListConstraints(year=2026, kind="film")
    _run(verify_items(["Line One\nLine Two"], constraints,
                      transport=httpx.MockTransport(handler)))
    query = seen["query"]
    assert '"Line One\\nLine Two"@en' in query
    assert "Line One\nLine Two" not in query


def _raising_handler(request):
    raise httpx.ConnectError("connection refused")


def test_fetch_list_raises_on_connect_error():
    constraints = ListConstraints(year=2026, genre="action", kind="film")
    with pytest.raises(GroundingUnavailable):
        _run(fetch_list(constraints, transport=httpx.MockTransport(_raising_handler)))


def test_verify_items_raises_on_connect_error():
    constraints = ListConstraints(year=2026, kind="film")
    with pytest.raises(GroundingUnavailable):
        _run(verify_items(
            ["Spider-Man: Brand New Day"],
            constraints,
            transport=httpx.MockTransport(_raising_handler),
        ))


def _invalid_json_handler(request):
    """A 200 whose body is not JSON at all (an error page from a proxy, say)."""
    return httpx.Response(
        200,
        content=b"not json",
        headers={"content-type": "application/sparql-results+json"},
    )


def test_fetch_list_raises_on_invalid_json():
    constraints = ListConstraints(year=2026, genre="action", kind="film")
    with pytest.raises(GroundingUnavailable):
        _run(fetch_list(constraints, transport=httpx.MockTransport(_invalid_json_handler)))


def test_verify_items_raises_on_invalid_json():
    constraints = ListConstraints(year=2026, kind="film")
    with pytest.raises(GroundingUnavailable):
        _run(verify_items(
            ["Spider-Man: Brand New Day"],
            constraints,
            transport=httpx.MockTransport(_invalid_json_handler),
        ))


def _json_array_handler(request):
    """A 200 whose body parses but is not an object (e.g. an array)."""
    return httpx.Response(
        200,
        json=[],
        headers={"content-type": "application/sparql-results+json"},
    )


def test_fetch_list_raises_on_non_object_json():
    constraints = ListConstraints(year=2026, kind="film")
    with pytest.raises(GroundingUnavailable):
        _run(fetch_list(constraints, transport=httpx.MockTransport(_json_array_handler)))


# --- non-factual short circuit -----------------------------------------

def test_fetch_list_non_factual_makes_no_request():
    calls = []

    def handler(request):
        calls.append(request)
        return _sparql_response([])

    items = _run(fetch_list(ListConstraints(year=None), transport=httpx.MockTransport(handler)))
    assert items == []
    assert calls == []

    items = _run(fetch_list(ListConstraints(year=2026), transport=httpx.MockTransport(handler)))
    assert items == []
    assert calls == []


def test_extract_film_compounds_not_factual():
    """The film word is a qualifier here, so Wikidata films would be wrong."""
    for ask in ("make a list of film festivals in 2026",
                "best movie awards of 2026 give me a list",
                "top movie posters of 2025 list"):
        c = extract_list_constraints(ask)
        assert c.kind is None, ask
        assert c.factual is False, ask
    assert extract_list_constraints("top 10 action movies of 2026").factual is True


def _empty_results_handler(request):
    """A 200 whose results is not a mapping: must raise, not AttributeError."""
    return httpx.Response(
        200,
        json={"results": []},
        headers={"content-type": "application/sparql-results+json"},
    )


def test_malformed_results_shape_raises():
    constraints = ListConstraints(year=2026, kind="film")
    with pytest.raises(GroundingUnavailable):
        _run(fetch_list(constraints, transport=httpx.MockTransport(_empty_results_handler)))
    with pytest.raises(GroundingUnavailable):
        _run(verify_items(["Spider-Man: Brand New Day"], constraints,
                          transport=httpx.MockTransport(_empty_results_handler)))


def test_extract_tv_compounds_not_factual():
    """Bare "tv" means hardware/actors/awards, not TV series."""
    for message in ("best 4k tv of 2026 give me a list",
                    "top tv actors of 2026 list",
                    "best tv awards of 2026 list"):
        c = lg.extract_list_constraints(message)
        assert c.kind is None, message
        assert c.factual is False, message
    shows = lg.extract_list_constraints("best tv shows of 2026 give me a list")
    assert shows.kind == "tv" and shows.factual is True


def test_fetch_list_skips_malformed_sitelinks_row():
    """A nonnumeric sitelinks value drops the row instead of raising."""
    def handler(request):
        return _sparql_response([
            {"item": _uri("http://www.wikidata.org/entity/Q1"),
             "itemLabel": _literal("Broken"), "first": _literal("2026-05-01T00:00:00Z"),
             "sl": _literal("n/a")},
            {"item": _uri("http://www.wikidata.org/entity/Q2"),
             "itemLabel": _literal("Good"), "first": _literal("2026-06-01T00:00:00Z"),
             "sl": _literal("7")},
        ])

    items = _run(fetch_list(ListConstraints(year=2026, kind="film"),
                            transport=httpx.MockTransport(handler)))
    assert [i["text"] for i in items] == ["Good"]
