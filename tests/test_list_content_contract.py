"""Content contract for checklist asks carrying a factual constraint.

Measured 2026-12-01: "top action movies of 2026" committed a list of pre-2026
films because build_list_config sent one generic prompt and kept whatever came
back. These pin the fixed contract: a Wikidata-grounded answer wins without any
model call, a model draft is verified (Wikidata, or the model as fallback)
before commit, and nothing unverified is ever committed.
"""
import asyncio

import pytest

from app import main as main_module
from app import list_config
from app.list_config import ListBuildUnavailable, build_list_config
from app.list_grounding import GroundingUnavailable
from app.routes.fast_path import resolve_fast_path_config

FACTUAL = "top action movies of 2026 give me a list"


def _run(coro):
    return asyncio.run(coro)


class _LLM:
    """Records every prompt and returns a canned JSON payload."""

    def __init__(self, payload):
        self.payload = payload
        self.prompts = []

    async def __call__(self, prompt):
        self.prompts.append(prompt)
        return self.payload


def _patch_llm(monkeypatch, payload):
    fake = _LLM(payload)
    monkeypatch.setattr(main_module, "fast_llm_json", fake)
    return fake


def _patch_grounding(monkeypatch, *, fetch=None, verify=None, llm_verify=None):
    if fetch is not None:
        monkeypatch.setattr(list_config, "fetch_list", fetch)
    if verify is not None:
        monkeypatch.setattr(list_config, "verify_items", verify)
    if llm_verify is not None:
        monkeypatch.setattr(list_config, "_llm_verify", llm_verify)


# ── 1. grounded path wins over the model ───────────────────────────────────

def test_grounded_path_wins_and_never_calls_the_model(monkeypatch):
    async def fetch(c, limit=12, transport=None):
        return [{"text": "Spider-Man: Brand New Day", "year": 2026,
                 "qid": "Q1", "sitelinks": 40}]

    _patch_grounding(monkeypatch, fetch=fetch)
    llm = _patch_llm(monkeypatch, {"title": "Action Movies",
                                   "items": ["Die Hard", "Predator"]})

    cfg = _run(build_list_config(FACTUAL))

    assert cfg["items"] == ["Spider-Man: Brand New Day"]
    assert "2026" in cfg["title"]
    assert cfg["provenance"].startswith("wikidata:")
    assert llm.prompts == []


def test_grounded_rows_with_wrong_year_are_dropped(monkeypatch):
    """A re-release row can carry an older recorded year: only rows matching the
    requested year may ship, even though the model never ran."""
    async def fetch(c, limit=12, transport=None):
        return [{"text": "Old Film", "year": 2019, "qid": "Q2", "sitelinks": 5},
                {"text": "New Film", "year": 2026, "qid": "Q3", "sitelinks": 9}]

    _patch_grounding(monkeypatch, fetch=fetch)
    llm = _patch_llm(monkeypatch, {"title": "Action Movies",
                                   "items": ["Old Film", "New Film"]})

    cfg = _run(build_list_config(FACTUAL))

    assert cfg["items"] == ["New Film"]
    assert cfg["provenance"].startswith("wikidata:")
    assert llm.prompts == []


def test_all_grounded_rows_wrong_year_falls_back(monkeypatch):
    """When every grounded row is off-year the grounded path has nothing to
    ship, so the answer falls back to the verified model draft instead."""
    async def fetch(c, limit=12, transport=None):
        return [{"text": "Old Film", "year": 2019, "qid": "Q2", "sitelinks": 5},
                {"text": "Older Film", "year": 2018, "qid": "Q4", "sitelinks": 4}]

    async def verify(items, c, transport=None):
        return (["New Film"], list(items))

    _patch_grounding(monkeypatch, fetch=fetch, verify=verify)
    _patch_llm(monkeypatch, {"title": "Action Movies",
                             "items": ["Old Film", "New Film"]})

    cfg = _run(build_list_config(FACTUAL))

    assert not cfg["provenance"].startswith("wikidata:")
    assert cfg["items"] == ["New Film"]
    assert "Old Film" not in cfg["items"]


# ── 2. verification drops wrong-year items ─────────────────────────────────

def test_verification_drops_wrong_year_items(monkeypatch):
    _patch_llm(monkeypatch, {"title": "Action Movies",
                             "items": ["Die Hard", "Spider-Man: Brand New Day"]})

    async def verify(items, c, transport=None):
        return (["Spider-Man: Brand New Day"], ["Die Hard"])

    async def fetch(c, limit=12, transport=None):
        raise GroundingUnavailable("down")

    _patch_grounding(monkeypatch, fetch=fetch, verify=verify)

    cfg = _run(build_list_config(FACTUAL))

    assert cfg["items"] == ["Spider-Man: Brand New Day"]
    assert "kept 1/2" in cfg["provenance"]


def test_requested_count_is_honored_on_the_fallback_path(monkeypatch):
    _patch_llm(monkeypatch, {"title": "Action Movies",
                             "items": ["Die Hard", "Predator", "Commando",
                                       "Rambo", "Cobra", "Tango & Cash"]})

    async def verify(items, c, transport=None):
        return (items, [])

    async def fetch(c, limit=12, transport=None):
        raise GroundingUnavailable("down")

    _patch_grounding(monkeypatch, fetch=fetch, verify=verify)

    cfg = _run(build_list_config("top 5 action movies of 2026 give me a list"))

    assert len(cfg["items"]) == 5
    assert cfg["items"] == ["Die Hard", "Predator", "Commando", "Rambo", "Cobra"]


def test_model_draft_items_are_stripped_and_deduped(monkeypatch):
    _patch_llm(monkeypatch, {"title": "Action Movies",
                             "items": ["  Spider-Man: Brand New Day ",
                                       "Spider-Man: Brand New Day",
                                       "", "   "]})

    async def verify(items, c, transport=None):
        return (items, [])

    async def fetch(c, limit=12, transport=None):
        raise GroundingUnavailable("down")

    _patch_grounding(monkeypatch, fetch=fetch, verify=verify)

    cfg = _run(build_list_config(FACTUAL))

    assert cfg["items"] == ["Spider-Man: Brand New Day"]
    assert "kept 1/1" in cfg["provenance"]


# ── 3. nothing survives verification → no commit ───────────────────────────

def test_nothing_surviving_verification_raises(monkeypatch):
    async def fetch(c, limit=12, transport=None):
        raise GroundingUnavailable("down")

    async def verify(items, c, transport=None):
        return ([], list(items))

    _patch_grounding(monkeypatch, fetch=fetch, verify=verify)
    _patch_llm(monkeypatch, {"title": "Action Movies",
                             "items": ["Die Hard", "Predator"]})

    with pytest.raises(ListBuildUnavailable):
        _run(build_list_config(FACTUAL))


# ── 4. Wikidata fully down and the model verifier keeps nothing ────────────

def test_wikidata_down_and_llm_verifier_empty_raises(monkeypatch):
    async def fetch(c, limit=12, transport=None):
        raise GroundingUnavailable("down")

    async def verify(items, c, transport=None):
        raise GroundingUnavailable("down")

    async def llm_verify(message, c, items):
        return []

    _patch_grounding(monkeypatch, fetch=fetch, verify=verify,
                     llm_verify=llm_verify)
    _patch_llm(monkeypatch, {"title": "Action Movies",
                             "items": ["Die Hard", "Predator"]})

    with pytest.raises(ListBuildUnavailable):
        _run(build_list_config(FACTUAL))


# ── 5. Wikidata down but the LLM verifier keeps one item ───────────────────

def test_llm_verifier_fallback_commits_kept_item(monkeypatch):
    async def fetch(c, limit=12, transport=None):
        raise GroundingUnavailable("down")

    async def verify(items, c, transport=None):
        raise GroundingUnavailable("down")

    async def llm_verify(message, c, items):
        return ["Spider-Man: Brand New Day"]

    _patch_grounding(monkeypatch, fetch=fetch, verify=verify,
                     llm_verify=llm_verify)
    _patch_llm(monkeypatch, {"title": "Action Movies",
                             "items": ["Die Hard", "Spider-Man: Brand New Day"]})

    cfg = _run(build_list_config(FACTUAL))

    assert cfg["items"] == ["Spider-Man: Brand New Day"]
    assert "model verifier used" in cfg["provenance"]
    # Wikidata was down, so the model verifier is not independent: the title
    # must say so rather than look source-verified.
    assert cfg["title"].endswith("(unverified)")


# ── 6. non-factual ask keeps the generic prompt ────────────────────────────

def test_grocery_ask_stays_generic(monkeypatch):
    llm = _patch_llm(monkeypatch, {"title": "Taco Grocery List",
                                   "items": ["tortillas", "ground beef"]})

    cfg = _run(build_list_config("give me a grocery list for tacos"))

    assert cfg["items"] == ["tortillas", "ground beef"]
    assert len(llm.prompts) == 1
    assert "HARD REQUIREMENTS" not in llm.prompts[0]


# ── 7. the fallback prompt is hardened ─────────────────────────────────────

def test_factual_fallback_prompt_carries_hard_requirements(monkeypatch):
    async def fetch(c, limit=12, transport=None):
        raise GroundingUnavailable("down")

    async def verify(items, c, transport=None):
        return (list(items), [])

    _patch_grounding(monkeypatch, fetch=fetch, verify=verify)
    llm = _patch_llm(monkeypatch, {"title": "Top Action Movies of 2026",
                                   "items": ["Spider-Man: Brand New Day"]})

    cfg = _run(build_list_config(FACTUAL))

    prompt = llm.prompts[0]
    assert "HARD REQUIREMENTS" in prompt
    assert "2026" in prompt
    assert "action" in prompt
    assert cfg["items"] == ["Spider-Man: Brand New Day"]


# ── 8. unavailable builder yields an error frame, commits nothing ──────────

def test_fast_path_config_reports_list_build_unavailable(monkeypatch):
    async def builder():
        raise ListBuildUnavailable("no item satisfied the requested year/genre")

    base = {"title": "Old"}
    cfg, error_sse = _run(resolve_fast_path_config("checklist", base, builder))

    assert cfg == {"title": "Old"}
    assert "LIST_BUILD_UNAVAILABLE" in error_sse
    assert '"type": "done"' in error_sse


# ── 9. the generic path still persists once ────────────────────────────────

def test_generic_path_persists_once(monkeypatch):
    persisted = []
    monkeypatch.setattr(main_module, "_persist_list_state",
                        lambda result: persisted.append(result))
    _patch_llm(monkeypatch, {"title": "Taco Grocery List",
                             "items": ["tortillas"]})

    cfg = _run(build_list_config("give me a grocery list for tacos"))

    assert len(persisted) == 1
    assert persisted[0] == cfg


# ── 10. the title counts what ships, not what was requested ────────────────

def test_grounded_truncation_drives_the_title(monkeypatch):
    async def fetch(c, limit=12, transport=None):
        return [{"text": f"Film {i}", "year": 2026, "qid": f"Q{i}",
                 "sitelinks": 50} for i in range(20)]

    _patch_grounding(monkeypatch, fetch=fetch)
    _patch_llm(monkeypatch, {"title": "Action Movies",
                             "items": ["Die Hard"]})

    cfg = _run(build_list_config("top 20 action movies of 2026 give me a list"))

    assert len(cfg["items"]) == 14
    assert cfg["title"].startswith("Top 14")
    assert "Top 20" not in cfg["title"]
    assert "n=14" in cfg["provenance"]


# ── 11. the model verifier cannot invent titles ────────────────────────────

def test_llm_verifier_keeps_only_draft_candidates(monkeypatch):
    """Draft ["A", "B"]; the verifier answers ["B", "Injected"] -> only "B"
    ships. A title the verifier invented was never in the draft."""
    async def fetch(c, limit=12, transport=None):
        raise GroundingUnavailable("down")

    async def verify(items, c, transport=None):
        raise GroundingUnavailable("down")

    prompts = []

    async def fake_llm(prompt):
        prompts.append(prompt)
        if "Candidates:" in prompt:
            return {"items": ["B", "Injected"]}
        return {"title": "Action Movies", "items": ["A", "B"]}

    _patch_grounding(monkeypatch, fetch=fetch, verify=verify)
    monkeypatch.setattr(main_module, "fast_llm_json", fake_llm)

    cfg = _run(build_list_config(FACTUAL))

    assert cfg["items"] == ["B"]
    assert "Injected" not in cfg["items"]
    assert "model verifier used" in cfg["provenance"]
