"""Benchmark suites for JARVIS latency and quality regression testing."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Tuple


@dataclass(frozen=True)
class BenchTurn:
    """One prompt turn with explicit ground-truth quality expectations."""

    prompt: str
    expected_kind: str
    expected_entities: Tuple[str, ...] = ()
    expected_range: str = ""
    forbidden_widgets: Tuple[str, ...] = ()
    forbid_bare_widgets: Tuple[str, ...] = ()
    must_change_from_prev: bool = False
    expect_doubled_yield: bool = False
    expect_in_place_update: bool = False
    max_tool_calls: int | None = None
    max_price_usd: float | None = None
    forbid_refusal: bool = False
    required_any_terms: Tuple[str, ...] = ()
    forbidden_terms: Tuple[str, ...] = ()


@dataclass(frozen=True)
class BenchCase:
    """One single-turn or multi-turn benchmark case."""

    id: str
    turns: Tuple[BenchTurn, ...]

    @property
    def prompt(self) -> str:
        return self.turns[0].prompt


SWEET_SUITE: Tuple[BenchCase, ...] = (
    BenchCase(
        id="pizza_recipe",
        turns=(BenchTurn("give me a pizza recipe", expected_kind="recipe"),),
    ),
    BenchCase(
        id="chicken_pot_pie_recipe",
        turns=(BenchTurn("give me a chicken pot pie recipe", expected_kind="recipe"),),
    ),
    BenchCase(
        id="daily_news",
        turns=(BenchTurn("news for the day please", expected_kind="news"),),
    ),
    BenchCase(
        id="btc_chart",
        turns=(BenchTurn("show me a chart of bitcoin price", expected_kind="chart"),),
    ),
    BenchCase(
        id="play_jazz",
        turns=(BenchTurn("play some jazz", expected_kind="music"),),
    ),
)

FULL_EXTRA_CASES: Tuple[BenchCase, ...] = (
    BenchCase(
        id="analytical_finance_nvda",
        turns=(
            BenchTurn(
                "Why did NVDA stock price drop today?",
                expected_kind="general",
                expected_entities=("NVDA",),
                forbid_bare_widgets=("stock_card", "crypto_card", "chart"),
            ),
        ),
    ),
    BenchCase(
        id="stock_news_nvda",
        turns=(
            BenchTurn(
                "any news on NVDA stock today?",
                expected_kind="news",
                expected_entities=("NVDA",),
            ),
        ),
    ),
    BenchCase(
        id="compare_nvda_amd",
        turns=(
            BenchTurn(
                "compare NVDA and AMD stock performance over 6 months",
                expected_kind="comparison",
                expected_entities=("NVDA", "AMD"),
            ),
        ),
    ),
    BenchCase(
        id="compare_fastapi_litestar",
        turns=(
            BenchTurn(
                "compare FastAPI vs Litestar for a high-throughput SSE streaming backend",
                expected_kind="comparison",
                expected_entities=("FastAPI", "Litestar"),
            ),
        ),
    ),
    BenchCase(
        id="culinary_fermentation_trap",
        turns=(
            BenchTurn(
                "why does a recipe for pizza dough need cold fermentation?",
                expected_kind="general",
                expected_entities=("fermentation",),
            ),
        ),
    ),
    BenchCase(
        id="multiturn_keyboards_refinement",
        turns=(
            BenchTurn(
                "best mechanical keyboards under $150 right now with pros and cons",
                expected_kind="research",
                expected_entities=("keyboard",),
            ),
            BenchTurn(
                "narrow that down to only the wireless ones under $100",
                expected_kind="research",
                expected_entities=("wireless",),
                must_change_from_prev=True,
                expect_in_place_update=True,
                max_price_usd=100.0,
                forbidden_terms=("wired only", "wired-only"),
            ),
        ),
    ),
    BenchCase(
        id="negation_jazz",
        turns=(
            BenchTurn(
                "don't play music, tell me about the history of jazz in New Orleans",
                expected_kind="negation",
                expected_entities=("jazz", "New Orleans"),
                forbidden_widgets=("mini_music_player", "music_player"),
            ),
        ),
    ),
    BenchCase(
        id="multi_intent_seattle_btc",
        turns=(
            BenchTurn(
                "what's the weather in Seattle and current BTC price?",
                expected_kind="multi_intent",
                expected_entities=("Seattle", "BTC"),
            ),
        ),
    ),
    BenchCase(
        id="finance_range_nvda_5d",
        turns=(
            BenchTurn(
                "NVDA 5d chart",
                expected_kind="chart",
                expected_entities=("NVDA",),
                expected_range="5d",
            ),
        ),
    ),
    BenchCase(
        id="multiturn_tikka_dairy_free",
        turns=(
            BenchTurn(
                "give me a chicken tikka masala recipe",
                expected_kind="recipe",
                expected_entities=("tikka",),
            ),
            BenchTurn(
                "make it dairy-free and double the servings",
                expected_kind="recipe",
                expected_entities=("tikka",),
                must_change_from_prev=True,
                expect_doubled_yield=True,
                required_any_terms=(
                    "coconut", "dairy-free", "dairy free", "oat milk",
                    "almond milk", "cashew", "plant-based", "vegan",
                ),
                forbidden_terms=(
                    "heavy cream", "whole milk", "plain yogurt", "greek yogurt",
                    "butter", "ghee", "cream", "milk", "yogurt",
                ),
            ),
        ),
    ),
    BenchCase(
        id="notes_vault_recall",
        turns=(
            BenchTurn(
                "what notes do I have saved and summarize my newest note?",
                expected_kind="general",
                forbid_refusal=True,
                required_any_terms=("note", "notes", "vault", "journal"),
            ),
        ),
    ),
    BenchCase(
        id="trading_market_briefing",
        turns=(
            BenchTurn(
                "give me a quick US stock market briefing for today",
                expected_kind="general",
                forbid_refusal=True,
                required_any_terms=("s&p", "nasdaq", "dow", "vix", "market"),
            ),
        ),
    ),
    BenchCase(
        id="timeless_direct_cs",
        turns=(
            BenchTurn(
                "Explain the difference between a mutex and a semaphore in 3 concise bullet points",
                expected_kind="general",
                expected_entities=("mutex", "semaphore"),
                max_tool_calls=0,
            ),
        ),
    ),
    BenchCase(
        id="live_sports_nba",
        turns=(
            BenchTurn(
                "what are the latest NBA scores?",
                expected_kind="general",
                expected_entities=("NBA",),
                forbid_refusal=True,
                required_any_terms=("vs", "quarter", "final", "score", "matchup", "no games", "est", "pst"),
            ),
        ),
    ),
)

FULL_SUITE: Tuple[BenchCase, ...] = SWEET_SUITE + FULL_EXTRA_CASES

SUITES: Dict[str, Tuple[BenchCase, ...]] = {
    "sweet": SWEET_SUITE,
    "full": FULL_SUITE,
}


def get_suite(name: str) -> Tuple[BenchCase, ...]:
    """Return the named benchmark suite (``sweet`` or ``full``)."""
    key = (name or "sweet").strip().lower()
    if key not in SUITES:
        raise ValueError(f"Unknown benchmark suite: {name!r} (expected one of {sorted(SUITES)})")
    return SUITES[key]
