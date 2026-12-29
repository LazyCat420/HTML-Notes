"""Helpers extracted from config_builders to keep builder complexity bounded."""
import asyncio
import logging
import re

from app.fast_prompts import is_google_news_stub
from app.presentation.speech import first_sentences

logger = logging.getLogger("app.main")

_STOCK_QUERY_FILLER = frozenset({
    "chart", "charts", "graph", "graphs", "plot", "show", "display", "give",
    "me", "a", "an", "the", "of", "for", "stock", "stocks", "share", "shares",
    "price", "prices", "quote", "quotes", "over", "last", "past", "previous",
    "during", "in", "on", "to", "please", "current", "custom", "range",
    "what", "how", "is", "are", "was", "were", "doing", "tell", "about",
    "today", "now", "much", "worth", "can", "you", "do", "does", "did",
    "this", "that", "these", "those", "it", "its", "s",
    "has", "have", "had", "performing", "performed", "performance", "trend",
    "day", "days", "week", "weeks", "month", "months", "year", "years", "ytd",
})
_SHOPPING_DEALS_RE = re.compile(
    r"\b(?:best|top)\b[^.|]{0,80}\b(?:gifts?|watches|bargains?|products?|gadgets?)\b"
    r"|\b(?:best|top|holiday|spring|summer|winter|weekend)\s+deals?\b"
    r"|\bpriced\s+(?:between|under|from)\b"
    r"|\b(?:gift|shopping|buying|deal)\s+(?:guide|roundup|list)\b"
    r"|\b(?:black\s+friday|cyber\s+monday|prime\s+day)\s+deals?\b"
    r"|\bdeal\s+of\s+the\s+day\b|\bdeals?\s+under\s+\$\d+"
    r"|\bthings\s+to\s+buy\b", re.I)
_DIAGNOSTIC_SUMMARY_RE = re.compile(
    r"\bno factual summary\b|\bcannot\s+(?:derive|summari[sz]e|determine|extract)\b"
    r"|\b(?:unable|impossible)\s+to\s+(?:summari[sz]e|derive|determine|extract)\b"
    r"|\b(?:does|do)\s+not\s+(?:contain|include|provide)\s+(?:a\s+)?(?:coherent|"
    r"relevant|usable|actual)?\s*news\b"
    r"|\b(?:the\s+|this\s+|provided\s+)?(?:source\s+text|source\s+material|text|article|summary|content|material)"
    r"\s+(?:is|was|appears?|seems?)\s+(?:largely\s+|completely\s+|mostly\s+)?incoherent\b"
    r"|\bincoherent\s+(?:source\s+(?:text|material)|text|article|summary|content|material)\b"
    r"|\bmismatched\s+content\b"
    r"|\bunusable\s+(?:source|article|content|text)\b"
    r"|\bnot\s+(?:a\s+)?(?:usable|coherent|valid)\s+(?:news\s+)?(?:article|source|summary|content)\b"
    r"|\bprovided\s+text\s+does\s+not\b", re.I)


def clean_stock_query(query: str, window_re=None) -> str:
    if window_re is None:
        from app import config_builders as cb
        window_re = cb._TIME_WINDOW_PHRASE_RE
    trimmed = window_re.sub(" ", query or "")
    trimmed = re.sub(r"\bhalf\s+(?:a\s+)?year\b", " ", trimmed, flags=re.I)
    kept = [w for w in re.split(r"[^A-Za-z0-9.&\-]+", trimmed)
            if w and w.lower() not in _STOCK_QUERY_FILLER]
    return " ".join(kept).strip()


def is_diagnostic_summary(text: str) -> bool:
    return bool(text and _DIAGNOSTIC_SUMMARY_RE.search(str(text)))


def is_shopping_deals_story(item: dict) -> bool:
    return bool(_SHOPPING_DEALS_RE.search(str((item or {}).get("title") or "")))


def stock_range_key(range_, valid_ranges=None) -> str:
    if range_ is None:
        return None
    key = str(range_).strip()
    if not key:
        return None
    if valid_ranges is None:
        from app import config_builders as cb
        from app import main
        valid_ranges = (getattr(main, "STOCK_RANGES", None)
                        or getattr(cb, "STOCK_RANGES", ()))
    return key if key in (valid_ranges or ()) else None


def _main_or_cb(name: str):
    from app import main
    fn = getattr(main, name, None)
    if fn is not None:
        return fn
    from app import config_builders as cb
    return getattr(cb, name)


async def summarize_sources_individually(items: list, topic: str,
                                         concurrency: int = 3,
                                         deadline=None) -> list:
    llm_fn = _main_or_cb("fast_llm_json")
    strip_cites = _main_or_cb("_strip_citation_markers")
    sem = asyncio.Semaphore(concurrency)
    loop = asyncio.get_running_loop()

    async def summarize_one(article: dict):
        text = (article.get("body") or article.get("snippet") or "").strip()
        if len(text) < 80:
            return ""
        prompt = (
            "Summarise this news article in 2-3 sentences: what happened and why "
            f"it matters{' for ' + repr(topic) if topic else ''}. Use ONLY facts "
            "stated in the text below; never add any. Return ONLY JSON: "
            '{"summary": "<2-3 sentences>"}\n\n'
            f"HEADLINE: {article.get('title', '')}\nTEXT:\n{text[:1800]}")
        async with sem:
            remaining = (deadline - loop.time()) if deadline is not None else None
            if remaining is not None and remaining <= 0:
                return ""
            try:
                if remaining is not None:
                    call = llm_fn(prompt, max_tokens=300,
                                  endpoint_timeout=max(1.0, remaining))
                    data = await asyncio.wait_for(call, timeout=remaining)
                else:
                    data = await llm_fn(prompt, max_tokens=300)
            except Exception as e:
                logger.info(f"[NEWS] single-source summary failed: {type(e).__name__}")
                return ""
        summary = (data or {}).get("summary") if isinstance(data, dict) else ""
        if not isinstance(summary, str):
            return ""
        summary = strip_cites(summary.strip())
        if is_diagnostic_summary(summary):
            return None
        return summary

    return list(await asyncio.gather(*(summarize_one(article) for article in items)))


def validate_range_text(range_text: str, range_key_fn):
    if not range_text:
        return None, True
    key = range_key_fn(range_text)
    return key, key is not None


async def build_trending_router_config(message: str, query: str, range_text: str,
                                       trending_re, range_key_fn, build_fn):
    if not trending_re.search(message or ""):
        return None
    trend_range, valid = validate_range_text(range_text, range_key_fn)
    if not valid:
        return None
    if trend_range:
        return await build_fn(query or message, range_=trend_range)
    return await build_fn(query or message)


async def build_trending_from_stock_query(message: str, stock_query: str, stock_range,
                                          trending_re, extract_tickers_fn, build_fn):
    trending = trending_re.search(stock_query) or trending_re.search(message)
    if not trending or len(extract_tickers_fn(stock_query)) >= 2:
        return None
    if stock_range:
        return await build_fn(message, range_=stock_range)
    return await build_fn(message)


async def extract_stock_symbol(stock_query: str, extract_tickers_fn,
                               clean_query_fn, resolve_ticker_fn):
    explicit = extract_tickers_fn(stock_query)
    if len(explicit) == 1:
        return explicit[0]
    if len(explicit) > 1:
        return None
    cleaned = clean_query_fn(stock_query)
    if not cleaned or len(cleaned.split()) > 8:
        return None
    return await resolve_ticker_fn(cleaned)


async def fetch_stock_snapshot(symbol: str, stock_range, snapshot_fn):
    if stock_range:
        return await snapshot_fn(symbol, stock_range)
    return await snapshot_fn(symbol)


def meta_line(it: dict) -> str:
    return " · ".join(x for x in (it.get("meta"), it.get("date")) if x)


def build_news_source_lines(items: list, *, general: bool, finance: bool,
                            section_label: dict) -> list:
    source_lines = []
    section_body_cap = 400 if (general and not finance) else 1800
    for i, it in enumerate(items):
        head = f"[{i}] {it['title']}"
        prov = meta_line(it)
        if prov:
            head += f" ({prov})"
        tickers = ", ".join(it.get("related_tickers") or [])
        if tickers:
            head += f" [tickers: {tickers}]"
        if general and not finance and it.get("category"):
            head += f" [section: {section_label.get(it['category'], it['category'])}]"
        body = (it.get("body") or it.get("snippet") or "")[:section_body_cap]
        source_lines.append(head + ("\n" + body if body else ""))
    return source_lines


def render_news_item(i: int, it: dict, summaries: dict = None, titles: dict = None,
                     *, finance: bool, general: bool, section_label: dict) -> dict:
    tickers = ", ".join(it.get("related_tickers") or [])
    desc = ((summaries or {}).get(i) or it.get("snippet") or "")[:500]
    return {
        "title": (((titles or {}).get(i) or it["title"]) or "")[:140],
        "description": desc,
        "url": it["url"],
        "image": it.get("image", ""),
        "meta": meta_line(it),
        "badge": (it.get("badge")
                  or ((tickers[:24] or "Markets") if finance
                      else (section_label.get(it.get("category") or "", "News")
                            if general else "News"))),
        "_quality_score": it.get("_quality_score", 0.0),
        "_quality_class": it.get("_quality_class", "GENUINE"),
        "_quality_flags": it.get("_quality_flags", []),
    }


def render_news_items(items: list, summaries: dict, titles: dict, *,
                      finance: bool, general: bool, section_label: dict) -> list:
    return [render_news_item(i, it, summaries, titles, finance=finance,
                             general=general, section_label=section_label)
            for i, it in enumerate(items)]


def _filter_editor_summaries(data: dict, items: list, backup_pool: list, replaced: set,
                             *, general: bool, finance: bool, gated: bool,
                             strip_cites):
    raw_summaries = {}
    titles = {}
    for entry in data["items"]:
        index = entry.get("index")
        if not isinstance(index, int):
            continue
        raw_summaries[index] = strip_cites((entry.get("summary") or "").strip())
        titles[index] = (entry.get("title") or "").strip()
    flagged = {i for i, text in raw_summaries.items() if is_diagnostic_summary(text)}
    summaries = {i: text for i, text in raw_summaries.items()
                 if text and i not in flagged}
    if general and not finance:
        for i in sorted(flagged):
            if backup_pool and 0 <= i < len(items):
                items[i] = backup_pool.pop(0)
                titles.pop(i, None)
                replaced.add(i)
    if not general and not gated:
        kept = [i for i in sorted(summaries) if 0 <= i < len(items)]
        if kept:
            items[:] = [items[i] for i in kept]
            summaries = {n: summaries[i] for n, i in enumerate(kept)}
            titles = {n: titles[i] for n, i in enumerate(kept) if i in titles}
    return summaries, titles


async def _backfill_news_summaries(items: list, backup_pool: list, summaries: dict,
                                   titles: dict, replaced: set, out_items: list, *,
                                   general: bool, finance: bool, gated: bool,
                                   topic: str, display: str, summarize_fn,
                                   backfill_budget_s: float, section_label: dict,
                                   editor_failed: bool):
    missing = [i for i in range(len(out_items))
               if not summaries.get(i) and i not in replaced]
    if missing and general and editor_failed:
        logger.info(f"[NEWS] editor pass failed; keeping {len(missing)} provider "
                    f"snippets for {topic!r}")
        return
    if not missing:
        return
    deadline = (asyncio.get_running_loop().time() + backfill_budget_s
                if backfill_budget_s and backfill_budget_s > 0 else None)
    filled = await summarize_fn(
        [items[i] for i in missing], display, deadline=deadline)
    for i, text in zip(missing, filled):
        if text:
            out_items[i]["description"] = text[:500]
        elif text is None and general and not finance and backup_pool:
            backup = backup_pool.pop(0)
            items[i] = backup
            summaries.pop(i, None)
            titles.pop(i, None)
            replaced.add(i)
            out_items[i] = render_news_item(
                i, backup, summaries, titles, finance=finance,
                general=general, section_label=section_label)
    logger.info(f"[NEWS] filled {sum(1 for t in filled if t)}/"
                f"{len(missing)} summaries the editor skipped for {topic!r}")


def _pop_clean_backup(backup_pool: list):
    """Pop the first backup story whose URL is not an unresolved Google News stub."""
    while backup_pool:
        cand = backup_pool.pop(0)
        if not is_google_news_stub(cand.get("url") or ""):
            return cand
    return None


async def replace_or_strip_google_news_stubs(
    items: list,
    backup_pool: list,
    *,
    resolve_fn=None,
    render_fn=None,
) -> int:
    """Replace unresolved Google News redirect stubs from backup_pool, or strip stub URLs."""
    stub_idxs = [i for i, it in enumerate(items) if is_google_news_stub(it.get("url") or "")]
    if not stub_idxs:
        return 0
    if backup_pool and resolve_fn is not None and any(
        is_google_news_stub(it.get("url") or "") for it in backup_pool
    ):
        try:
            await resolve_fn(backup_pool)
        except Exception as e:
            logger.info(f"[NEWS] backup pool link resolution skipped: {e}")
    replaced = 0
    for i in stub_idxs:
        replacement = _pop_clean_backup(backup_pool)
        if replacement is not None:
            items[i] = render_fn(i, replacement) if render_fn is not None else replacement
            replaced += 1
        else:
            items[i]["url"] = ""
    return replaced


def attach_overview_subtitle(result: dict, raw_overview) -> dict:
    """Clamp overview to a word-boundary subtitle and preserve non-empty overview."""
    strip_cites = _main_or_cb("_strip_citation_markers")
    overview = strip_cites((raw_overview or "").strip())
    result["subtitle"] = first_sentences(overview, count=1, limit=140)
    if overview:
        result["overview"] = overview
    return result


async def select_news_pool_and_clean_stubs(
    items: list,
    *,
    general: bool,
    finance: bool,
    resolve_fn=None,
) -> tuple[list, list]:
    """Slice active stories + backup pool and replace/strip unresolved Google News stubs."""
    item_pool = list(items)
    selected = item_pool[:8 if (general and not finance) else 6]
    backup_pool = item_pool[len(selected):]
    await replace_or_strip_google_news_stubs(selected, backup_pool, resolve_fn=resolve_fn)
    return selected, backup_pool


async def apply_news_editor_and_backfill(items: list, backup_pool: list, data: dict, *,
                                         general: bool, finance: bool, gated: bool,
                                         topic: str, display: str, summarize_fn,
                                         backfill_budget_s: float, strip_cites,
                                         grounded_fn, section_label: dict,
                                         resolve_fn=None):
    summaries = {}
    titles = {}
    replaced = set()
    editor_failed = (not data or not isinstance(data, dict)
                     or not isinstance(data.get("items"), list)
                     or not data["items"])
    if editor_failed:
        logger.info(f"[DEGRADED] news editor pass empty for {topic!r} — serving "
                    "provider snippets")
    else:
        summaries, titles = _filter_editor_summaries(
            data, items, backup_pool, replaced, general=general, finance=finance,
            gated=gated, strip_cites=strip_cites)
    out_items = render_news_items(items, summaries, titles, finance=finance,
                                  general=general, section_label=section_label)
    await _backfill_news_summaries(
        items, backup_pool, summaries, titles, replaced, out_items,
        general=general, finance=finance, gated=gated, topic=topic,
        display=display, summarize_fn=summarize_fn,
        backfill_budget_s=backfill_budget_s, section_label=section_label,
        editor_failed=editor_failed)
    await replace_or_strip_google_news_stubs(
        out_items,
        backup_pool,
        resolve_fn=resolve_fn,
        render_fn=lambda i, it: render_news_item(
            i, it, None, None, finance=finance, general=general,
            section_label=section_label,
        ),
    )
    overview = ""
    if isinstance(data, dict) and data:
        overview = strip_cites((data.get("overview") or "").strip())
    if not overview or not grounded_fn(overview, out_items):
        if overview:
            logger.info(f"[NEWS] overview rejected as generic for {topic!r}: "
                        f"{overview[:80]!r}")
        overview = (next((it["description"] for it in out_items
                          if it.get("description")), "")
                    or next((it["title"] for it in out_items if it.get("title")), ""))
    return out_items, overview
