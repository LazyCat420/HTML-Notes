# JARVIS sweet test

Reusable latency + quality benchmark for the html-notes JARVIS fast paths.
It drives the real `/session/message` SSE endpoint with fresh `bench-<uuid>`
sessions, measures phase timings from the event stream, and grades each answer
against the same shared classifiers/validators the server uses.

```bash
python3 bench/jarvis/run.py --base-url http://10.0.0.16:8035 \
  --json-out /tmp/jarvis_after.json
```

Default prompts:

| Prompt | Kind |
|---|---|
| `give me a pizza recipe` | recipe |
| `give me a chicken pot pie recipe` | recipe |
| `news for the day please` | news |
| `show me a chart of bitcoin price` | chart |
| `play some jazz` | music |

Quality gates:

- recipe: at least 2 substantive ingredients, 2 substantive steps, 3 distinct
  reference links;
- news: a >=120-char summary, >=3 resolved publisher links (Google News stubs
  do not count), and a data card;
- chart: a chart widget with numeric observations in every dataset;
- music: a `mini_music_player` widget.

A run fails on HTTP errors, SSE error frames, missing `done`, or an unknown
prompt/classifier result. Timings cover total/TTFC plus planning, tool
execution, hydration/render, composition and streaming; multi-round tool
batches are charged to tool execution once.
