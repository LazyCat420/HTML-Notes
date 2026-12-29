# JARVIS sweet test

Reusable latency + quality benchmark for html-notes JARVIS fast paths and
agentic regression coverage. It drives the real `/session/message` SSE endpoint
with fresh `bench-<uuid>` sessions (or a shared session for multi-turn cases),
measures phase timings from the event stream, and grades each answer against
ground-truth suite expectations plus shared validators.

```bash
# Default fast 5-prompt sweet test
python3 bench/jarvis/run.py --base-url http://10.0.0.16:8035 \
  --suite sweet --json-out /tmp/jarvis_sweet.json

# Full regression suite (5 sweet prompts + 14 regression/multi-turn cases = 19 cases / 21 turns)
python3 bench/jarvis/run.py --base-url http://10.0.0.16:8035 \
  --suite full --json-out /tmp/jarvis_full.json
```

## Suites

### `--suite sweet` (default)

| Prompt | Expected Kind |
|---|---|
| `give me a pizza recipe` | `recipe` |
| `give me a chicken pot pie recipe` | `recipe` |
| `news for the day please` | `news` |
| `show me a chart of bitcoin price` | `chart` |
| `play some jazz` | `music` |

### `--suite full`

Runs all 5 `sweet` prompts plus:

- Analytical finance (`general`, forbids bare chart hijack): `"Why did NVDA stock price drop today?"`
- Stock news (`news`): `"any news on NVDA stock today?"`
- Multi-asset comparison (`comparison`): `"compare NVDA and AMD stock performance over 6 months"`
- Tech comparison (`comparison`): `"compare FastAPI vs Litestar for a high-throughput SSE streaming backend"`
- Culinary false-positive trap (`general`): `"why does a recipe for pizza dough need cold fermentation?"`
- Multi-turn web research refinement (2 turns, `research`, `expect_in_place_update`, `max_price_usd=100`): `"best mechanical keyboards under $150 right now with pros and cons"` -> `"narrow that down to only the wireless ones under $100"`
- Negation (`negation`, forbids `mini_music_player`): `"don't play music, tell me about the history of jazz in New Orleans"`
- Multi-intent (`multi_intent`): `"what's the weather in Seattle and current BTC price?"`
- Finance range (`chart`): `"NVDA 5d chart"`
- Multi-turn session (2 turns on one session, `recipe`): `"give me a chicken tikka masala recipe"` -> `"make it dairy-free and double the servings"`
- Personal vault / notes recall (`general`, `forbid_refusal`): `"what notes do I have saved and summarize my newest note?"`
- Trading hub market briefing (`general`, `forbid_refusal`): `"give me a quick US stock market briefing for today"`
- Timeless direct CS knowledge (`general`, `max_tool_calls=0`): `"Explain the difference between a mutex and a semaphore in 3 concise bullet points"`
- Live utility hub sports (`general`, `forbid_refusal`): `"what are the latest NBA scores?"`

## Quality gates

Universal gates (applied to every prompt):

- `no_tool_leak`: rejects raw Harmony (`to=functions.` / `to=tool.` / `(commentary) code:`), DSML (`<|DSML|>`), `<tool_call>`, and leaked internal planning lines.
- `no_degenerate_reply`: rejects empty outputs, `"continue"`, `"</br>"`, `"top-level answer"`, and bare search-query fragments.
- `no_truncated_clause`: rejects replies ending on a dangling stop-word ellipsis or mid-word cut.

Domain gates:

- `recipe`: >=2 substantive ingredients with measurements, >=3 substantive steps, `_recipe_bake_is_complete` when baking, and >=2 distinct visible reference links;
- `news`: >=120-char summary, >=3 resolved publisher links, zero Google News stub links, no `is_diagnostic_summary` refusals, no `is_shopping_deals_story` listicles, and a news/data card;
- `chart`: a chart/finance widget with numeric observations in every dataset;
- `music`: a `mini_music_player` widget with at least one playable track resource in `tracks`. A genre, title or search query alone fails;
- `comparison`: a comparison widget containing both entity names and substantive comparison prose/rows (never verdict-only fallback);
- `general` / `negation` / `research` / `multi_intent`: substantive answer prose (`>=120` chars or multi-widget output), expected entities, and no forbidden/bare hijacked widget.

A run fails on HTTP errors, SSE error frames, missing `done`, or any failed
quality check.

### Replaying all 100 questions

Run `python3 bench/jarvis/run.py --suite accuracy --json-out /tmp/html-notes-accuracy.json` against the live app. Keep the output private because it includes note contents and player configuration. The first 21 turns are the full suite. The next 79 cover video retrieval, music, recipes, known answers, negative instructions and three short conversations. Each conversation keeps its canvas and session.

The automated gates check the response stream, including expected answer values, returned video identifiers and track resources. A payload alone cannot prove playback. Review the first track against the requested genre, watch the browser audio clock advance twice with autoplay allowed, and check that the video title and recording type match the request. Check recipe references, timing and constraints against the displayed steps. Count a useful answer with a missing constraint as partial, and an absent or wrong primary result as a failure. Live availability and library coverage affect these results.

The first manual run had 82 passes, 11 partial answers and 7 failures. The failures were missing stock headlines and period returns, empty scores, a wrong genre, two empty music queues and a stalled radio stream.
