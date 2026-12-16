"""Enriched YouTube search: scrape → parse signals → language-aware query → score.

This module is intentionally dependency-light (httpx, re, json, stdlib only) so the
benchmark harness under bench/ can import the SAME parser and scorer the live app
uses, without pulling in the FastAPI application. main.py re-exports
`search_youtube_videos` from here.

Why it exists: the old scrape discarded everything except title+channel+id, so no
ranker — heuristic or LLM — could see the signals that actually separate a good hit
from a bad one. YouTube's results page already carries view count, duration, publish
age, a verified-channel badge, and a live marker in each `videoRenderer` block. We
parse all of it, then rank on four axes: intent match, authority, freshness,
watchability.
"""
from __future__ import annotations

import datetime
import json
import re
import urllib.parse
from dataclasses import dataclass, field, asdict
from typing import Optional

import httpx

# ── Search-order → YouTube `sp` filter param ────────────────────────────────
# These are YouTube's own URL-encoded search filters. "date" sorts newest-first;
# "live" applies the LIVE filter (the only reliable way to reach an actual stream —
# a plain search for "cnn live news" returns recorded clips).
_SP_BY_ORDER = {
    "date": "CAI%253D",
    "live": "EgJAAQ%253D%253D",
}

# Upload-date WINDOW filters — YouTube's own "Upload date" facet, the source-side
# bound that post-hoc age sorting can't provide (a relevance pool that only
# contains months-old hits stays months-old no matter how we re-sort it).
# All ten tokens verified live 2026-07-28 against youtube.com/results (21
# videoRenderer blocks each, every parsed age inside the window):
#   combined date-sort+filter: CAISAggB(hour) C(day) D(week) E(month) F(year)
#   filter-only (relevance):   EgIIAQ==(hour) Ag(day) Aw(week) BA(month) BQ(year)
# Keys are the window ceiling in days; lookup picks the smallest window that
# covers the ask.
_SP_DATE_WINDOW = {
    1 / 24: "CAISAggB", 1.0: "CAISAggC", 7.0: "CAISAggD",
    31.0: "CAISAggE", 366.0: "CAISAggF",
}
_SP_RELEVANCE_WINDOW = {
    1 / 24: "EgIIAQ%3D%3D", 1.0: "EgIIAg%3D%3D", 7.0: "EgIIAw%3D%3D",
    31.0: "EgIIBA%3D%3D", 366.0: "EgIIBQ%3D%3D",
}


def sp_token(order: str = "relevance", window_days: Optional[float] = None) -> Optional[str]:
    """The `sp` filter for a (sort order, upload window) pair. Window filters use
    the smallest YouTube facet that covers the ask ("past 3 days" → This week);
    windows beyond a year have no facet and rely on the caller's age post-filter."""
    if order == "live":
        return _SP_BY_ORDER["live"]
    if window_days is not None:
        table = _SP_DATE_WINDOW if order == "date" else _SP_RELEVANCE_WINDOW
        for ceiling in sorted(table):
            if window_days <= ceiling:
                return table[ceiling]
    return _SP_BY_ORDER.get(order)


# ── Freshness intent ─────────────────────────────────────────────────────────
# SOURCE pattern strings. main.py compiles its NEWEST_RE / RECENCY_RE from these
# exact strings (tests assert those names), so the vocabulary can never drift
# between the intent parser here and the legacy call sites there.
NEWEST_PATTERN = (
    r'\b(newest|most[\s-]?recent|latest|just (?:posted|uploaded|dropped|released|out)|'
    r'brand[\s-]?new|freshest|last upload|latest upload)\b'
    r'|\b(?:in|from|over|within) the (?:past|last) (?:hour|few hours|day|24\s?h(?:ours?)?)\b'
    r'|\b\d+\s+(?:minutes?|mins?|hours?|hrs?)\s+ago\b'
    r'|\b(?:an?|one)\s+hour\s+ago\b'
    r'|\bthis (?:morning|afternoon|evening)\b|\bmoments ago\b|\bjust now\b')
RECENCY_PATTERN = r'\b(news|latest|newest|recent|recently|today|tonight|breaking|update|updates|current|new)\b'
_NEWEST_RE = re.compile(NEWEST_PATTERN, re.IGNORECASE)
_RECENCY_RE = re.compile(RECENCY_PATTERN, re.IGNORECASE)


@dataclass
class Freshness:
    """Parsed time constraint of a video ask. Any recency intent means
    newest-first over on-topic hits (user decision: bare "new" is strict, not a
    soft bias); an explicit phrase like "this week" additionally sets a hard
    `window_days` the results must fall inside."""
    window_days: Optional[float] = None  # hard window in days; None = unbounded
    strict: bool = True                  # recency == newest-first, always
    matched: str = ""                    # phrase that fired, for logging

    @property
    def bounded(self) -> bool:
        return self.window_days is not None


_FRESH_UNIT_DAYS = {
    "minute": 1 / 1440, "min": 1 / 1440, "hour": 1 / 24, "hr": 1 / 24,
    "day": 1.0, "week": 7.0, "month": 31.0, "year": 366.0,
}
_MONTH_NUM = {m: i + 1 for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july",
     "august", "september", "october", "november", "december"])}

# Explicit-window phrases, first match wins. Every lambda returns days.
_WINDOW_PATTERNS: list = [
    (re.compile(r'\b(?:(?:in|from|over|within)\s+)?the\s+(?:past|last)\s+(\d+)?\s*'
                r'(minute|min|hour|hr|day|week|month|year)s?\b', re.IGNORECASE),
     lambda m: max(1, int(m.group(1) or 1)) * _FRESH_UNIT_DAYS[m.group(2).lower()]),
    (re.compile(r'\b(?:past|last)\s+(\d+)\s*(minute|min|hour|hr|day|week|month|year)s?\b',
                re.IGNORECASE),
     lambda m: max(1, int(m.group(1))) * _FRESH_UNIT_DAYS[m.group(2).lower()]),
    (re.compile(r'\bthis\s+(week|month|year)\b', re.IGNORECASE),
     lambda m: _FRESH_UNIT_DAYS[m.group(1).lower()]),
    (re.compile(r'\b(?:past|last)\s+(week|month|year)\b', re.IGNORECASE),
     lambda m: _FRESH_UNIT_DAYS[m.group(1).lower()]),
    (re.compile(r'\b(\d+)\s+(minute|min|hour|hr|day|week|month)s?\s+ago\b', re.IGNORECASE),
     lambda m: max(1, int(m.group(1))) * _FRESH_UNIT_DAYS[m.group(2).lower()]),
    (re.compile(r'\byesterday\b', re.IGNORECASE), lambda m: 2.0),
    (re.compile(r'\b(?:today|tonight|this (?:morning|afternoon|evening))\b',
                re.IGNORECASE), lambda m: 1.0),
]
_SINCE_MONTH_RE = re.compile(
    r'\bsince\s+(' + "|".join(_MONTH_NUM) + r')\b', re.IGNORECASE)
_SINCE_DATE_RE = re.compile(r'\bsince\s+(\d{4}-\d{2}-\d{2})\b')


def parse_freshness(text: str, now: Optional[datetime.date] = None) -> Optional[Freshness]:
    """Distill a time constraint from a message/query. None when the ask has no
    recency intent at all. `now` is injectable for tests ("since June")."""
    t = (text or "").lower()
    if not t.strip():
        return None
    now = now or datetime.date.today()

    for pat, days in _WINDOW_PATTERNS:
        m = pat.search(t)
        if m:
            return Freshness(window_days=float(days(m)), matched=m.group(0))
    m = _SINCE_MONTH_RE.search(t)
    if m:
        month = _MONTH_NUM[m.group(1).lower()]
        year = now.year if month <= now.month else now.year - 1
        return Freshness(window_days=float(max(1, (now - datetime.date(year, month, 1)).days)),
                         matched=m.group(0))
    m = _SINCE_DATE_RE.search(t)
    if m:
        try:
            d = datetime.date.fromisoformat(m.group(1))
            return Freshness(window_days=float(max(1, (now - d).days)), matched=m.group(0))
        except ValueError:
            pass
    m = _NEWEST_RE.search(t) or _RECENCY_RE.search(t)
    if m:
        return Freshness(window_days=None, matched=m.group(0))
    return None


# ── Format intent: Short vs long-form video ─────────────────────────────────
# A channel's uploads feed mixes Shorts in with real uploads, and Shorts are
# posted far more often — so "newest <creator> video" kept answering with a
# 30-second Short. Format is therefore parsed as its OWN axis (like freshness):
# the default is long-form ("video" means a video), and only an explicit ask
# reaches the Shorts side.
#
# SOURCE pattern strings, same contract as NEWEST_PATTERN — main.py compiles its
# own regexes from these so the vocabulary can't drift between the two files.
#
# "shorts" as a MEDIUM word, not the garment or a short film. Requires the word
# to sit where a media noun sits: after a request/possessive word, before a
# from/by/about clause, hyphenated as "short-form", or as the trailing noun of
# the ask ("mkbhd shorts"). "short film"/"short documentary" are excluded
# outright — those are long-form works whose name happens to start with "short".
SHORT_FORM_PATTERN = (
    r'\b(?:yt|youtube)\s*-?\s*shorts?\b'
    r'|\bshort[\s-]?form\b'
    r'|\bshorts\b(?!\s*(?:review|haul|outfit|pants|fashion))'
    r'|\bshort\b(?=\s+(?:video|clip|from|by|about)\b)'
    # Trailing noun: "newest mkbhd short", "pull up a short." The lookbehind
    # keeps the ADJECTIVE out ("i'm short", "the list is short").
    r'|(?<!\bis\s)(?<!\bam\s)(?<!\bare\s)(?<!\bwas\s)(?<!\btoo\s)(?<!\bvery\s)'
    r'(?<!\bso\s)(?<!\brunning\s)\bshorts?\b\s*[.!?]?\s*$'
    r'|(?:\b(?:a|the|another|some|any|his|her|their|newest|latest|new|recent|'
    r'newest|watch|play|show\s+me)\s+)\bshort\b(?!\s+(?:film|documentary|movie|'
    r'story|stories|hair|term|circuit|selling|notice))'
)
# Apparel/"short film" contexts where "shorts" is the SUBJECT, not the format.
# Checked before SHORT_FORM_PATTERN so "cargo shorts review" stays a topic ask.
_SHORT_NOT_FORMAT_RE = re.compile(
    r'\b(?:gym|cargo|running|jean|denim|basketball|swim|bike|board|boxer|'
    r'compression|yoga|sewing|sew|wearing|buy|pair\s+of)\s+shorts\b'
    r'|\bshorts\s+(?:review|haul|outfit|try[\s-]?on|fashion|pants)\b', re.IGNORECASE)
# An explicit long-form ask — also the way to OVERRIDE an incidental Shorts
# match ("not a short", "full video, no shorts").
LONG_FORM_PATTERN = (
    r'\b(?:not|no|without|skip|avoid)\s+(?:a\s+|the\s+|any\s+)?shorts?\b'
    r'|\b(?:full|whole|entire|regular|normal|proper|actual|long)\s+'
    r'(?:length\s+)?(?:video|upload|episode|stream|vod)\b'
    r'|\blong[\s-]?form\b'
)
_SHORT_FORM_RE = re.compile(SHORT_FORM_PATTERN, re.IGNORECASE)
_LONG_FORM_RE = re.compile(LONG_FORM_PATTERN, re.IGNORECASE)

# Longest a YouTube Short can be. Shorts were capped at 60s and are now 3
# minutes, but duration alone can't separate a 2-minute regular upload from a
# 2-minute Short — so the DURATION tell stays at 60s (conservative: it never
# misclassifies a real video as a Short) and the exact answer comes from the
# channel's Shorts playlist feed, which is authoritative.
SHORT_MAX_SECONDS = 60


def parse_video_form(text: str) -> Optional[str]:
    """'short', 'long', or None (no format stated) for a video ask.

    None is NOT the same as 'long': callers default to excluding Shorts, but a
    stated 'long' additionally survives a query rewrite and can be logged."""
    t = (text or "").strip()
    if not t:
        return None
    if _LONG_FORM_RE.search(t):
        return "long"
    if _SHORT_NOT_FORMAT_RE.search(t):
        return None
    if _SHORT_FORM_RE.search(t):
        return "short"
    return None


def hit_is_short(h) -> bool:
    """Is this hit a Short? The `is_short` flag when something authoritative set
    it (the search parser, the channel Shorts feed), else the duration tell.
    Reading duration here too means a hit that arrived from a path which never
    computed the flag is still classified rather than silently passing as a
    video. Live streams are never Shorts."""
    search_hit = h
    if _hit_get(search_hit, "is_short"):
        return True
    if _hit_get(search_hit, "is_live"):
        return False
    dur = _hit_get(search_hit, "duration_sec")
    return dur is not None and dur <= SHORT_MAX_SECONDS


def filter_by_form(hits: list, form: Optional[str]) -> list:
    """Keep only the hits matching the requested format. Accepts dicts or Video
    objects, and reads the `is_short` flag the parser/feed set.

    Fail-open: a filter that would empty the pool returns the pool unchanged —
    an off-format video beats an empty player, and the caller can still tell
    what it got from each hit's own `is_short`."""
    if form == "any" or not hits:
        return list(hits)
    if form == "short":
        kept = [h for h in hits if hit_is_short(h)]
    else:
        # Default (None) and explicit 'long' both mean: no Shorts.
        kept = [h for h in hits if not hit_is_short(h)]
    return kept or list(hits)


def _hit_get(search_hit, key):
    return search_hit.get(key) if isinstance(search_hit, dict) else getattr(search_hit, key, None)


def filter_by_age(hits: list, window_days: Optional[float], slack: float = 1.5) -> list:
    """Keep hits inside the requested upload window. Live streams always pass
    (age is meaningless for live); unknown ages are DROPPED — a hit missing
    publishedTimeText must not masquerade as fresh. The slack absorbs YouTube's
    coarse ages ("1 month ago" spans 30-59 real days). Callers own the
    empty-result fallback. Accepts dicts or Video objects."""
    if not window_days:
        return list(hits)
    lim = window_days * slack + 0.5
    return [h for h in hits
            if _hit_get(h, "is_live")
            or (_hit_get(h, "age_days") is not None and _hit_get(h, "age_days") <= lim)]


def _unescape(s: str) -> str:
    """Undo the \\uXXXX / \\" escaping YouTube uses inside the embedded JSON."""
    try:
        return json.loads('"' + s + '"')
    except Exception:
        return s


# ── Signal parsers ──────────────────────────────────────────────────────────
def _parse_views(block: str) -> Optional[int]:
    """Absolute view count. Handles "1,234,567 views" and the live "N watching"
    form (returned as concurrent viewers). None when absent (rare)."""
    m = re.search(r'"viewCountText":\{"simpleText":"([\d,]+)\s*views?"', block)
    if m:
        return int(m.group(1).replace(",", ""))
    # Live streams carry viewers as runs: [{"442"},{" watching"}]
    m = re.search(r'"viewCountText":\{"runs":\[\{"text":"([\d,]+)"\},\{"text":"\s*watching', block)
    if m:
        return int(m.group(1).replace(",", ""))
    return None


def _parse_video_duration_seconds(block: str) -> Optional[int]:
    """Video length in seconds from "6:51" / "1:02:03". None for live (no length)."""
    # `.*?` (not `[^}]*`) because lengthText nests an accessibility object with
    # its own braces before simpleText: {"accessibility":{...},"simpleText":"6:51"}.
    match = re.search(r'"lengthText":\{.*?"simpleText":"([\d:]+)"', block)
    if not match:
        return None
    parts = [int(part) for part in match.group(1).split(":")]
    total_seconds = 0
    for part in parts:
        total_seconds = total_seconds * 60 + part
    return total_seconds


# "9 months ago" → approximate days. Coarse on purpose: freshness only needs to
# separate "today" from "last week" from "years old", not exact timestamps.
_AGE_UNIT_DAYS = {
    "second": 1 / 86400, "minute": 1 / 1440, "hour": 1 / 24,
    "day": 1, "week": 7, "month": 30, "year": 365,
}


def _parse_age_days(block: str) -> Optional[float]:
    m = re.search(r'"publishedTimeText":\{"simpleText":"(\d+)\s+(\w+?)s?\s+ago"', block)
    if not m:
        return None
    n, unit = int(m.group(1)), m.group(2).rstrip("s")
    return n * _AGE_UNIT_DAYS.get(unit, 30)


def _parse_verified(block: str) -> bool:
    """Channel carries YouTube's Verified checkmark (or Artist badge)."""
    return ("BADGE_STYLE_TYPE_VERIFIED" in block
            or "BADGE_STYLE_TYPE_VERIFIED_ARTIST" in block
            or '"label":"Verified"' in block)


def _parse_is_live(block: str) -> bool:
    return "BADGE_STYLE_TYPE_LIVE_NOW" in block


@dataclass
class Video:
    """One enriched search hit. `video_id`/`id` are duplicated because different
    callers/widgets read one or the other."""
    video_id: str
    id: str
    title: str
    channel: Optional[str] = None
    views: Optional[int] = None
    duration_sec: Optional[int] = None
    age_days: Optional[float] = None
    verified: bool = False
    is_live: bool = False
    is_short: bool = False
    rank: int = 0            # 0-based position in YouTube's own ordering
    score: float = 0.0       # filled in by score_videos()
    score_breakdown: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


def parse_search_html(html: str, limit: int = 10) -> list[Video]:
    """Extract enriched Video objects from a YouTube results page. Pure function —
    unit-testable against a saved fixture, no network."""
    out: list[Video] = []
    seen: set[str] = set()
    for i, block in enumerate(html.split('"videoRenderer":')[1:]):
        vid_m = re.search(r'"videoId":"([a-zA-Z0-9_-]{11})"', block)
        title_m = re.search(r'"title":\{"runs":\[\{"text":"(.*?)"\}\]', block)
        if not vid_m or not title_m:
            continue
        vid = vid_m.group(1)
        if vid in seen:
            continue
        seen.add(vid)
        chan_m = re.search(r'"longBylineText":\{"runs":\[\{"text":"(.*?)"', block)
        dur = _parse_video_duration_seconds(block)
        is_live = _parse_is_live(block)
        out.append(Video(
            video_id=vid,
            id=vid,
            title=_unescape(title_m.group(1)),
            channel=_unescape(chan_m.group(1)) if chan_m else None,
            views=_parse_views(block),
            duration_sec=dur,
            age_days=_parse_age_days(block),
            verified=_parse_verified(block),
            is_live=is_live,
            # A Short is a <=60s vertical clip; length is the reliable tell here.
            is_short=bool(dur is not None and dur <= 60 and not is_live),
            rank=len(out),
        ))
        if len(out) >= limit:
            break
    return out


# ── Language detection + query construction ─────────────────────────────────
# Script-range detection covers non-Latin languages cheaply and unambiguously.
_SCRIPT_RANGES = [
    ("hi", r'[ऀ-ॿ]'),   # Devanagari (Hindi/Marathi)
    ("bn", r'[ঀ-৿]'),   # Bengali
    ("ta", r'[஀-௿]'),   # Tamil
    ("ar", r'[؀-ۿ]'),   # Arabic
    ("ru", r'[Ѐ-ӿ]'),   # Cyrillic
    ("ko", r'[가-힣]'),   # Hangul
    ("ja", r'[぀-ヿ]'),   # Hiragana/Katakana (kanji alone is ambiguous)
    ("zh", r'[一-鿿]'),   # CJK Han (checked after ja)
    ("el", r'[Ͱ-Ͽ]'),   # Greek
    ("he", r'[֐-׿]'),   # Hebrew
    ("th", r'[฀-๿]'),   # Thai
]

# Latin-script languages need stopword hints — the alphabet alone can't tell them
# apart. Small, high-signal function-word sets; ordering doesn't matter.
_LATIN_HINTS = {
    "es": {"cómo", "como", "hacer", "receta", "de", "para", "el", "la", "vídeo", "video", "en", "español", "mejor"},
    "fr": {"comment", "faire", "recette", "de", "pour", "le", "la", "vidéo", "les", "français", "meilleur"},
    "de": {"wie", "macht", "man", "rezept", "für", "das", "video", "auf", "deutsch", "beste"},
    "pt": {"como", "fazer", "receita", "de", "para", "vídeo", "melhor", "português", "em"},
    "it": {"come", "fare", "ricetta", "di", "per", "il", "video", "italiano", "migliore"},
}

# Explicit override: "... in Hindi", "en español", "auf Deutsch", "in French".
_LANG_NAME_TO_CODE = {
    "hindi": "hi", "spanish": "es", "español": "es", "espanol": "es",
    "french": "fr", "français": "fr", "francais": "fr", "german": "de", "deutsch": "de",
    "portuguese": "pt", "português": "pt", "italian": "it", "italiano": "it",
    "arabic": "ar", "russian": "ru", "korean": "ko", "japanese": "ja",
    "chinese": "zh", "mandarin": "zh", "bengali": "bn", "tamil": "ta",
    "greek": "el", "hebrew": "he", "thai": "th", "english": "en",
}
_OVERRIDE_RE = re.compile(
    r'\b(?:in|en|auf|em|su)\s+(' + "|".join(map(re.escape, _LANG_NAME_TO_CODE)) + r')\b',
    re.IGNORECASE)

# hl (interface) + gl (region) pairs. gl steers which regional catalog YouTube
# ranks from — searching Hindi with gl=IN surfaces the Indian results that a
# US-geolocated request buries.
_HL_GL = {
    "en": ("en", "US"), "hi": ("hi", "IN"), "es": ("es", "ES"), "fr": ("fr", "FR"),
    "de": ("de", "DE"), "pt": ("pt", "BR"), "it": ("it", "IT"), "ar": ("ar", "SA"),
    "ru": ("ru", "RU"), "ko": ("ko", "KR"), "ja": ("ja", "JP"), "zh": ("zh-CN", "CN"),
    "bn": ("bn", "IN"), "ta": ("ta", "IN"), "el": ("el", "GR"), "he": ("iw", "IL"),
    "th": ("th", "TH"),
}


@dataclass
class Intent:
    """What the user wants, distilled from their message. The benchmark annotates
    these by hand; the live app derives them from its existing regexes."""
    query: str                    # the cleaned search string (target language)
    lang: str = "en"              # detected/overridden content language code
    want_fresh: bool = False      # news / "latest" → freshness weighted up
    want_live: bool = False       # live stream
    want_short: bool = False      # explicitly wants a Short / quick clip
    explicit_lang: bool = False   # user named the language ("in Hindi")
    window_days: Optional[float] = None  # explicit upload window ("this week")


def detect_language(text: str) -> tuple[str, bool]:
    """Return (lang_code, explicit). Explicit override ("in Spanish") wins; then
    non-Latin script; then Latin stopword hints; else English."""
    m = _OVERRIDE_RE.search(text or "")
    if m:
        return _LANG_NAME_TO_CODE[m.group(1).lower()], True
    for code, pat in _SCRIPT_RANGES:
        if re.search(pat, text or ""):
            return code, False
    words = set(re.findall(r"[a-zàâäéèêëîïôöùûüçñáíóúü]+", (text or "").lower()))
    best, best_hits = "en", 0
    for code, hints in _LATIN_HINTS.items():
        hits = len(words & hints)
        if hits > best_hits:
            best, best_hits = code, hits
    # Require ≥2 stopword hits before overriding English — one shared word like
    # "de" or "video" shouldn't flip an English query to Spanish.
    return (best, False) if best_hits >= 2 else ("en", False)


# Trigger/filler prefixes and video-type words to strip so the search string is
# the SUBJECT only. Mirrors main.clean_video_query but self-contained here.
_TRIGGER_RE = re.compile(
    r'^(?:add|show|open|play|create|get|find|search|pull\s*up|give\s*me|i\s*want|'
    r'can\s*you|please)\b[\s:,-]*', re.IGNORECASE)
_VIDEO_WORDS_RE = re.compile(
    r'\b(?:a|an|the|some|me|us|of|on|about|for|video|clip|youtube|yt|please|now)\b',
    re.IGNORECASE)


def clean_query(text: str, explicit_lang: bool = False) -> str:
    """Reduce a raw message to the search SUBJECT. When the language was named
    explicitly ("... in Hindi"), drop that phrase too — it's captured in `lang`,
    and leaving it in the query pollutes the search."""
    q = (text or "").strip()
    if explicit_lang:
        q = _OVERRIDE_RE.sub(" ", q)
    prev = None
    while prev != q:                       # peel stacked prefixes: "show me a video of"
        prev = q
        q = _TRIGGER_RE.sub("", q).strip()
    q = _VIDEO_WORDS_RE.sub(" ", q)
    return re.sub(r"\s{2,}", " ", q).strip() or (text or "").strip()


# Benchmark alias — kept distinct so a future live-app cleaner can diverge.
clean_for_bench = clean_query


# Consent-bypass cookies. From a datacenter/NAS IP, youtube.com/results serves a
# consent interstitial (no videoRenderer blocks) unless a "consent given" cookie is
# present — which made the parse return [] and the app fall back to a SINGLE proxy
# video (the "same video for every broad query" bug). SOCS=CAI + a CONSENT token are
# the values scrapers/yt-dlp use to get the real results page. A realistic UA helps too.
_YT_CONSENT_COOKIE = "SOCS=CAI; CONSENT=YES+cb.20210328-17-p0.en+FX+100"
_YT_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
          "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36")


def build_search_url(query: str, order: str = "relevance", lang: str = "en",
                     window_days: Optional[float] = None) -> tuple[str, dict]:
    """(url, headers) for a language-aware search. gl/hl bias the regional catalog;
    Accept-Language reinforces it for the HTML the scraper gets back. `window_days`
    applies YouTube's own upload-date facet so recency is bounded at the source."""
    hl, gl = _HL_GL.get(lang, ("en", "US"))
    params = {"search_query": query, "hl": hl, "gl": gl}
    url = "https://www.youtube.com/results?" + urllib.parse.urlencode(params)
    sp = sp_token(order, window_days)
    if sp:
        url += f"&sp={sp}"
    headers = {
        "Accept-Language": f"{hl},{hl[:2]};q=0.9,en;q=0.5",
        "User-Agent": _YT_UA,
        "Cookie": _YT_CONSENT_COOKIE,
    }
    return url, headers


async def fetch_videos(query: str, limit: int = 10, order: str = "relevance",
                       lang: str = "en", window_days: Optional[float] = None) -> list[Video]:
    """Language-aware enriched search. The workhorse the strategies call."""
    url, headers = build_search_url(query, order=order, lang=lang, window_days=window_days)
    try:
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
            resp = await client.get(url, headers=headers)
            return parse_search_html(resp.text, limit=limit)
    except Exception:
        return []


# ── Heuristic scorer (Strategy A, and the pre-filter for B/C) ────────────────
@dataclass
class Weights:
    """Tunable so the benchmark can sweep them. Defaults reflect the priority the
    user picked: intent match first, then authority, then freshness/watchability."""
    intent: float = 1.0
    authority: float = 0.6
    freshness: float = 0.4
    watchability: float = 0.4


_CLICKBAIT_RE = re.compile(r'[!?]{2,}|[🔥😱‼️❗]{1,}|\bGONE WRONG\b|\bYOU WON\'?T BELIEVE\b', re.IGNORECASE)


def _token_overlap(query: str, title: str) -> float:
    """Fraction of query content-words present in the title. Crude but effective
    for 'does this video match the ask' before any LLM sees it."""
    q = set(re.findall(r"\w+", query.lower()))
    q = {w for w in q if len(w) > 2}
    if not q:
        return 0.5
    t = set(re.findall(r"\w+", title.lower()))
    return len(q & t) / len(q)


def score_video(v: Video, intent: Intent, w: Weights = Weights()) -> Video:
    """Fill video.score and video.score_breakdown on the four axes in [0,1] each."""
    video, weights = v, w
    score_breakdown: dict[str, float] = {}

    # 1. INTENT MATCH — title overlap, plus a small bonus for YouTube's own rank
    #    (position 0 is a strong prior we shouldn't fully discard).
    overlap = _token_overlap(intent.query, video.title or "")
    rank_prior = max(0.0, 1.0 - video.rank * 0.08)
    score_breakdown["intent"] = 0.7 * overlap + 0.3 * rank_prior

    # 2. AUTHORITY — verified channel + log-scaled views. log10 keeps a 10M-view
    #    video from swamping a perfectly good 200k one.
    import math
    view_score = min(1.0, math.log10(max(10, video.views or 10)) / 7.0)  # 10^7 → 1.0
    score_breakdown["authority"] = 0.4 * (1.0 if video.verified else 0.0) + 0.6 * view_score

    # 3. FRESHNESS — only heavily rewarded when the ask wants it. Live is always
    #    "now". With a recency ask + explicit window the axis rescales around the
    #    window (full credit inside it, fast decay past it) — the year-scaled
    #    default can't separate 3 days from 3 months, which is how old-but-popular
    #    used to win a "this week" ask back.
    if video.is_live:
        fresh = 1.0
    elif video.age_days is None:
        fresh = 0.5
    elif intent.want_fresh and intent.window_days:
        window_days = intent.window_days
        fresh = 1.0 if video.age_days <= window_days else max(0.0, 1.0 - (video.age_days - window_days) / window_days)
    else:
        fresh = max(0.0, 1.0 - video.age_days / 365.0)  # 1yr old → 0
    score_breakdown["freshness"] = fresh

    # 4. WATCHABILITY — duration fit + anti-clickbait. A Short is wrong for a
    #    depth ask and right for a quick one; a 3h stream is wrong for "quick
    #    recipe". Penalize ALL-CAPS / emoji-spam titles.
    if intent.want_live:
        dur_fit = 1.0 if video.is_live else 0.3
    elif intent.want_short:
        dur_fit = 1.0 if video.is_short else 0.5
    else:
        duration_sec = video.duration_sec
        if duration_sec is None:
            dur_fit = 0.6
        elif duration_sec < 60:
            dur_fit = 0.3   # a Short when they wanted a real video
        elif duration_sec <= 1800:
            dur_fit = 1.0   # 1–30 min sweet spot
        elif duration_sec <= 5400:
            dur_fit = 0.7
        else:
            dur_fit = 0.4   # >90 min
    title = video.title or ""
    caps_ratio = sum(ch.isupper() for ch in title) / max(1, sum(ch.isalpha() for ch in title))
    clickbait_pen = (0.3 if _CLICKBAIT_RE.search(title) else 0.0) + (0.2 if caps_ratio > 0.6 else 0.0)
    score_breakdown["watchability"] = max(0.0, dur_fit - clickbait_pen)

    video.score_breakdown = {axis: round(val, 3) for axis, val in score_breakdown.items()}
    # A recency ask weights freshness like intent — the 0.4 default exists for
    # asks that never mentioned time. (want_fresh was previously set by callers
    # but never read here, which is why "new" asks surfaced months-old videos.)
    fresh_weight = max(weights.freshness, 1.0) if intent.want_fresh else weights.freshness
    video.score = round(
        weights.intent * score_breakdown["intent"] + weights.authority * score_breakdown["authority"]
        + fresh_weight * score_breakdown["freshness"] + weights.watchability * score_breakdown["watchability"], 4)
    return video


def score_videos(videos: list[Video], intent: Intent, w: Weights = Weights()) -> list[Video]:
    """Score and return sorted best-first."""
    weights = w
    for video in videos:
        score_video(video, intent, weights)
    return sorted(videos, key=lambda item: item.score, reverse=True)


# ── Backwards-compatible shim for main.py's existing call sites ──────────────
async def search_youtube_videos(query: str, limit: int = 5, order: str = "relevance",
                                lang: Optional[str] = None) -> list:
    """Drop-in replacement for the old function. Returns plain dicts with the SAME
    keys the old one did (video_id, id, title, channel) PLUS the new signal fields,
    so existing callers keep working and new ones can rank. When `lang` is None the
    language is auto-detected from the query."""
    if lang is None:
        lang, _ = detect_language(query)
    vids = await fetch_videos(query, limit=limit, order=order, lang=lang)
    return [v.to_dict() for v in vids]
