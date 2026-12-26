# JARVIS sweet-test evidence — 2026-12-25

Comparable live runs against `http://10.0.0.16:8035` using fresh `bench-*` sessions.
Command: `python3 bench/jarvis/run.py --base-url http://10.0.0.16:8035 --json-out <path>`

- Baseline: commit `b9165ce` (pre-change), generated `2026-12-25T12:40:46`, failed prompts: give me a chicken pot pie recipe, news for the day please, show me a chart of bitcoin price
- After: commit `a8a92de`, generated `2026-12-25T17:42:05`, failed prompts: none
- Runtime: Python 3.12.3 on linux; live container on NAS; RAG model endpoints Qwen4-35B-A3B-NVFP4 (`10.0.0.30:8000`) and DeepSeek-V4.1-Flash-1214 (`10.0.0.37:8888`), raced for recipe synthesis.

| Prompt | Before total | Before quality | After total | After quality | After widget |
|---|---:|---|---:|---|---|
| give me a pizza recipe | 61.0s | PASS | 24.3s | PASS | data_card |
| give me a chicken pot pie recipe | 18.8s | FAIL | 13.0s | PASS | data_card |
| news for the day please | 18.8s | FAIL | 11.1s | PASS | data_card |
| show me a chart of bitcoin price | 45.7s | FAIL | 0.6s | PASS | crypto_card |
| play some jazz | 10.4s | PASS | 1.6s | PASS | mini_music_player |

## Quality details after change

- **give me a pizza recipe**: known_prompt=PASS, ingredients=PASS, steps=PASS, reference_links=PASS
- **give me a chicken pot pie recipe**: known_prompt=PASS, ingredients=PASS, steps=PASS, reference_links=PASS
- **news for the day please**: known_prompt=PASS, summary_120=PASS, links_3=PASS, data_card_widget=PASS
- **show me a chart of bitcoin price**: known_prompt=PASS, chart_widget=PASS, chart_has_data=PASS
- **play some jazz**: known_prompt=PASS, mini_music_player_widget=PASS

## Baseline failure details

- **give me a chicken pot pie recipe**: ingredients: 0 substantive ingredient entries; steps: 0 substantive step entries; reference_links: 0 distinct reference links
- **news for the day please**: links_3: 0 distinct links (need >=3); data_card_widget: widget types: ['none']
- **show me a chart of bitcoin price**: chart_has_data: chart data detected: no

Raw runs: `bench/jarvis/results/2026-12-25-baseline.json` and `bench/jarvis/results/2026-12-25-after.json`.
