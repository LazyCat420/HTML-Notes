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
                expected_range="6mo",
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

ACCURACY_EXTRA = (
    BenchCase("accuracy_22", (
        BenchTurn('Show me a video of the Apollo 11 moon landing', 'video', expected_entities=('Apollo',)),
    )),
    BenchCase("accuracy_23", (
        BenchTurn('Find a YouTube tutorial on tying a bowline knot', 'video', expected_entities=('bowline',)),
    )),
    BenchCase("accuracy_24", (
        BenchTurn('Pull up a video of a red panda eating bamboo', 'video', expected_entities=('panda',)),
    )),
    BenchCase("accuracy_25", (
        BenchTurn('Show me a video on changing a flat bicycle tire', 'video', expected_entities=('tire', 'tyre')),
    )),
    BenchCase("accuracy_26", (
        BenchTurn('Find a video of the northern lights in Norway', 'video', expected_entities=('northern lights', 'aurora')),
    )),
    BenchCase("accuracy_27", (
        BenchTurn('I want to watch a sourdough bread tutorial', 'video', expected_entities=('sourdough',)),
    )),
    BenchCase("accuracy_28", (
        BenchTurn('Play a video about how solar panels work', 'video', expected_entities=('solar',)),
    )),
    BenchCase("accuracy_29", (
        BenchTurn('Find me a beginner Blender donut tutorial on YouTube', 'video', expected_entities=('donut', 'doughnut')),
    )),
    BenchCase("accuracy_30", (
        BenchTurn('Show me a video of a SpaceX rocket landing', 'video', expected_entities=('SpaceX',)),
    )),
    BenchCase("accuracy_31", (
        BenchTurn('Can I watch a time lapse of a sunflower growing?', 'video', expected_entities=('sunflower',)),
    )),
    BenchCase("accuracy_32", (
        BenchTurn('Show a YouTube video about the water cycle for kids', 'video', expected_entities=('water cycle',)),
    )),
    BenchCase("accuracy_33", (
        BenchTurn('Find a video of penguins swimming underwater', 'video', expected_entities=('penguin',)),
    )),
    BenchCase("accuracy_34", (
        BenchTurn('Pull up a video tutorial on making an origami crane', 'video', expected_entities=('crane',)),
    )),
    BenchCase("accuracy_35", (
        BenchTurn('Find me a video of a total solar eclipse', 'video', expected_entities=('eclipse',)),
    )),
    BenchCase("accuracy_36", (
        BenchTurn('I want a video explaining binary search', 'video', expected_entities=('binary search',)),
    )),
    BenchCase("accuracy_37", (
        BenchTurn('Show me a video of a hummingbird in slow motion', 'video', expected_entities=('hummingbird',)),
    )),
    BenchCase("accuracy_38", (
        BenchTurn('Find a YouTube guide to repotting orchids', 'video', expected_entities=('orchid',)),
    )),
    BenchCase("accuracy_39", (
        BenchTurn('Play a video of a steam locomotive in action', 'video', expected_entities=('steam',)),
    )),
    BenchCase("accuracy_40", (
        BenchTurn('Show me a video tutorial for a basic crochet chain', 'video', expected_entities=('crochet',)),
    )),
    BenchCase("accuracy_41", (
        BenchTurn('Find a video of the Mars Perseverance rover landing', 'video', expected_entities=('perseverance',)),
    )),
    BenchCase("accuracy_42", (
        BenchTurn('Play some classical music', 'music'),
    )),
    BenchCase("accuracy_43", (
        BenchTurn('Play blues music', 'music'),
    )),
    BenchCase("accuracy_44", (
        BenchTurn('Put on some reggae', 'music'),
    )),
    BenchCase("accuracy_45", (
        BenchTurn('Play some lo-fi hip hop', 'music'),
    )),
    BenchCase("accuracy_46", (
        BenchTurn('Play some ambient music', 'music'),
    )),
    BenchCase("accuracy_47", (
        BenchTurn('Play some bossa nova', 'music'),
    )),
    BenchCase("accuracy_48", (
        BenchTurn('Can you play instrumental piano music?', 'music'),
    )),
    BenchCase("accuracy_49", (
        BenchTurn('Play some funk music', 'music'),
    )),
    BenchCase("accuracy_50", (
        BenchTurn('Play some bluegrass', 'music'),
    )),
    BenchCase("accuracy_51", (
        BenchTurn('Play electronic dance music', 'music'),
    )),
    BenchCase("accuracy_52", (
        BenchTurn('Play my favorites', 'music'),
    )),
    BenchCase("accuracy_53", (
        BenchTurn('Play some music from my local library', 'music'),
    )),
    BenchCase("accuracy_54", (
        BenchTurn('Play jazz radio', 'music'),
    )),
    BenchCase("accuracy_55", (
        BenchTurn("I'd like to listen to smooth jazz", 'music'),
    )),
    BenchCase("accuracy_56", (
        BenchTurn('Shuffle my music', 'music'),
    )),
    BenchCase("accuracy_57", (
        BenchTurn('Give me a banana bread recipe', 'recipe'),
    )),
    BenchCase("accuracy_58", (
        BenchTurn('Find me a recipe for vegan chili', 'recipe'),
    )),
    BenchCase("accuracy_59", (
        BenchTurn('How do I make pancakes from scratch?', 'recipe'),
    )),
    BenchCase("accuracy_60", (
        BenchTurn('Give me a gluten-free brownie recipe', 'recipe'),
    )),
    BenchCase("accuracy_61", (
        BenchTurn('Show me a recipe for spaghetti carbonara', 'recipe'),
    )),
    BenchCase("accuracy_62", (
        BenchTurn('I need a recipe for hummus without tahini', 'recipe'),
    )),
    BenchCase("accuracy_63", (
        BenchTurn('Give me a recipe for tomato soup', 'recipe'),
    )),
    BenchCase("accuracy_64", (
        BenchTurn('Give me a chocolate chip cookie recipe', 'recipe'),
    )),
    BenchCase("accuracy_65", (
        BenchTurn('Find a recipe for chicken fried rice', 'recipe'),
    )),
    BenchCase("accuracy_66", (
        BenchTurn('Can I have a recipe for vegetarian lasagna?', 'recipe'),
    )),
    BenchCase("accuracy_67", (
        BenchTurn('Give me a no-bake cheesecake recipe', 'recipe'),
    )),
    BenchCase("accuracy_68", (
        BenchTurn('Show me how to make guacamole', 'recipe'),
    )),
    BenchCase("accuracy_69", (
        BenchTurn('Give me a recipe for lentil soup', 'recipe'),
    )),
    BenchCase("accuracy_70", (
        BenchTurn('Give me a dairy-free pancake recipe', 'recipe'),
    )),
    BenchCase("accuracy_71", (
        BenchTurn('Find me a recipe for Thai green curry', 'recipe'),
    )),
    BenchCase("accuracy_72", (
        BenchTurn('Give me a recipe for two servings of oatmeal', 'recipe'),
    )),
    BenchCase("accuracy_73", (
        BenchTurn('Give me a recipe for pesto without nuts', 'recipe'),
    )),
    BenchCase("accuracy_74", (
        BenchTurn('What is the capital of Australia?', 'short_answer', expected_entities=('Canberra',)),
    )),
    BenchCase("accuracy_75", (
        BenchTurn('How many minutes are in 2 hours and 45 minutes?', 'short_answer', expected_entities=('165',)),
    )),
    BenchCase("accuracy_76", (
        BenchTurn('Which planet is closest to the Sun?', 'short_answer', expected_entities=('Mercury',)),
    )),
    BenchCase("accuracy_77", (
        BenchTurn('What is 17 times 24?', 'short_answer', expected_entities=('408',)),
    )),
    BenchCase("accuracy_78", (
        BenchTurn('Who wrote Pride and Prejudice?', 'short_answer', expected_entities=('Jane Austen',)),
    )),
    BenchCase("accuracy_79", (
        BenchTurn('Convert 68 degrees Fahrenheit to Celsius.', 'short_answer', expected_entities=('20',)),
    )),
    BenchCase("accuracy_80", (
        BenchTurn('What is the chemical symbol for potassium?', 'short_answer', expected_entities=('K',)),
    )),
    BenchCase("accuracy_81", (
        BenchTurn('How many sides does a regular dodecagon have?', 'short_answer', expected_entities=('12',)),
    )),
    BenchCase("accuracy_82", (
        BenchTurn('What year did Apollo 11 land on the moon?', 'short_answer', expected_entities=('1969',)),
    )),
    BenchCase("accuracy_83", (
        BenchTurn('Which is larger, 0.9 or 0.11?', 'short_answer', expected_entities=('0.9',)),
    )),
    BenchCase("accuracy_84", (
        BenchTurn('How many grams are in 2.5 kilograms?', 'short_answer', expected_entities=('2,500', '2500')),
    )),
    BenchCase("accuracy_85", (
        BenchTurn('What does CPU stand for?', 'short_answer', expected_entities=('Central Processing Unit',)),
    )),
    BenchCase("accuracy_86", (
        BenchTurn('If a $60 shirt is 25 percent off, what do I pay before tax?', 'short_answer', expected_entities=('45',)),
    )),
    BenchCase("accuracy_87", (
        BenchTurn('What gas do plants absorb for photosynthesis?', 'short_answer', expected_entities=('carbon dioxide', 'CO₂')),
    )),
    BenchCase("accuracy_88", (
        BenchTurn('What is the square root of 144?', 'short_answer', expected_entities=('12',)),
    )),
    BenchCase("accuracy_89", (
        BenchTurn('How many days were in February 1900?', 'short_answer', expected_entities=('28',)),
    )),
    BenchCase("accuracy_90", (
        BenchTurn('What is the sum of the first ten positive integers?', 'short_answer', expected_entities=('55',)),
    )),
    BenchCase("accuracy_91", (
        BenchTurn("Don't play a video. Explain what a time lapse is in one sentence.", 'short_answer', expected_entities=('frame', 'frames', 'interval', 'intervals'), forbidden_widgets=('youtube_player',)),
    )),
    BenchCase("accuracy_92", (
        BenchTurn("Don't give me a recipe. Why do onions make you cry?", 'short_answer', expected_entities=('irritant', 'sulfur', 'gas'), forbidden_widgets=('recipe',)),
    )),
    BenchCase("accuracy_93", (
        BenchTurn('Without playing any music, what does BPM mean in music?', 'short_answer', expected_entities=('beats per minute',), forbidden_widgets=('mini_music_player',)),
    )),
    BenchCase("accuracy_94", (
        BenchTurn('What is 14 plus 27?', 'short_answer', expected_entities=('41',)),
        BenchTurn('Now triple that result.', 'short_answer', expected_entities=('123',)),
        BenchTurn('Subtract 23 from that.', 'short_answer', expected_entities=('100',)),
    )),
    BenchCase("accuracy_97", (
        BenchTurn('What is the capital of Canada?', 'short_answer', expected_entities=('Ottawa',)),
        BenchTurn('Which province is that city in?', 'short_answer', expected_entities=('Ontario',)),
    )),
    BenchCase("accuracy_99", (
        BenchTurn('Convert 3 miles to kilometers.', 'short_answer', expected_entities=('4.83', '4.828032')),
        BenchTurn('And what about 5 miles?', 'short_answer', expected_entities=('8.05', '8.04672')),
    )),
)

SUITES: Dict[str, Tuple[BenchCase, ...]] = {
    "sweet": SWEET_SUITE,
    "full": FULL_SUITE,
    "accuracy": FULL_SUITE + ACCURACY_EXTRA,
}


def get_suite(name: str) -> Tuple[BenchCase, ...]:
    """Return the named benchmark suite (``sweet`` or ``full``)."""
    key = (name or "sweet").strip().lower()
    if key not in SUITES:
        raise ValueError(f"Unknown benchmark suite: {name!r} (expected one of {sorted(SUITES)})")
    return SUITES[key]
