"""Dependency-light JARVIS intent predicates shared by server and benchmark.

Only the stdlib and ``app.recipe_text`` are imported here.  Do not import
``app.main`` or ``app.utils`` at module scope: the offline benchmark and direct
imports must not trigger route initialization or wildcard configuration cycles.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from app.recipe_text import _text_is_explicit_cooking_request
from app.intent_lexicon import (
    CASHTAG_RE,
    CRYPTO_WORD_RE,
    EVM_ADDR_RE,
    KNOWN_CRYPTO_MAJORS,
    MUSIC_FILLER_WORDS,
    VALID_SMART_MIXES,
    extract_music_genre,
    has_ticker_token as _shared_has_ticker_token,
)

# ── Compound asks ────────────────────────────────────────────────────────────
_CONJUNCTION_RE = re.compile(r"\b(?:and|then|also|plus|as\s+well\s+as)\b", re.I)
_ACTION_DOMAIN_RE = re.compile(
    r"\b(?:play(?:ing)?|listen(?:ing)?(?:\s+to)?|music|songs?|tracks?|playlists?|"
    r"radio|favorites?|favourites?|smart\s*mix|smartmix|"
    r"weather|forecast|temperatures?|"
    r"recipes?|cooking|cook|bake|baking|prepare|preparing|"
    r"timers?|reminders?|remind\w*|alarms?|stopwatch|countdown|"
    r"notes?|lists?|shopping\s+list|to-?dos?|checklist|"
    r"emails?|messages?|calendar|appointments?|events?|"
    r"search|maps?|directions?|videos?|trailers?|movies?|scores?|"
    r"games?|chess|poker|checkers|news|headlines?|"
    r"(?:top|latest|breaking)\s+stories|charts?|graphs?|plots?)\b",
    re.I)


def is_compound_request(text: str) -> bool:
    """True when a conjunction joins two distinct requested actions."""
    value = text or ""
    for match in _CONJUNCTION_RE.finditer(value):
        left = value[:match.start()]
        right = value[match.end():]
        if _ACTION_DOMAIN_RE.search(left) and _ACTION_DOMAIN_RE.search(right):
            return True
    return False


# ── Recipe intent ────────────────────────────────────────────────────────────
RECIPE_FOLLOWUP_RE = re.compile(
    r"\b(?:this|that|these|those|it|same|previous|earlier|above|again)\b"
    r"|\b(?:make|turn|change|adjust|modify|edit|update|fix|remove|add|reduce|cut|"
    r"swap|replace|substitute|double|halve|use)\b[^.?!]{0,30}\b(?:the|my|that|this)\s+"
    r"(?:recipe|dish|meal)\b"
    r"|\buse\s+(?:less|more|half)\b", re.I)


def is_recipe_followup(text: str) -> bool:
    return bool(RECIPE_FOLLOWUP_RE.search(text or ""))


def is_recipe_prompt(text: str) -> bool:
    value = (text or "").strip()
    return bool(
        value
        and not is_compound_request(value)
        and _text_is_explicit_cooking_request(value)
        and not is_recipe_followup(value)
    )


# ── News intent ──────────────────────────────────────────────────────────────
NEWS_WORD_RE = re.compile(
    r"\b(?:news|headlines?|(?:top|latest|breaking|today'?s)\s+stories?)\b", re.I)
NEWS_EXCLUDE_RE = re.compile(
    r"\b(?:video|youtube|live|weather|wikipedia|score|scores)\b", re.I)
FINANCE_NEWS_RE = re.compile(
    r"\b(?:stock|stocks|share|shares|ticker|equity|equities|nasdaq|nyse|dow|s&p|"
    r"market|markets|finance|financial|invest|investing|earnings|price|prices|"
    r"crypto|bitcoin|ethereum)\b", re.I)


def is_news_prompt(text: str) -> bool:
    value = text or ""
    return bool(
        NEWS_WORD_RE.search(value)
        and not NEWS_EXCLUDE_RE.search(value)
        and not FINANCE_NEWS_RE.search(value)
        and not is_compound_request(value)
    )


# ── Music intent ─────────────────────────────────────────────────────────────
MUSIC_VERB_RE = re.compile(
    r"^\s*(?:please\s+)?(?:play|put\s+on|listen\s+to|start)\b", re.I)
_MUSIC_START_RE = re.compile(r"^\s*(?:please\s+)?start\b", re.I)
_MUSIC_START_SIGNAL_RE = re.compile(
    r"\b(?:music|songs?|tracks?|playlists?|radio|favorites?|favourites?|"
    r"local|library|smart\s*mix|smartmix|playing|listening)\b", re.I)
MUSIC_EXCLUDE_RE = re.compile(
    r"\b(?:videos?|youtube(?!\s+likes)|watch|movies?|trailers?|clips?|"
    r"timers?|reminders?|remind\w*|alarms?|stopwatch|countdown|"
    r"games?|chess|poker|checkers|board\s+games?|"
    r"weather|recipes?|news|maps?|notes?)\b", re.I)
MUSIC_FAVORITES_RE = re.compile(
    r"\b(?:my\s+)?(?:favorites|favourites|favorite\s+songs?|favourite\s+songs?|"
    r"liked\s+songs?|my\s+likes)\b", re.I)
MUSIC_RADIO_RE = re.compile(r"\b(?:radio|station)\b", re.I)
MUSIC_PLAYLIST_RE = re.compile(r"\bplaylists?\b", re.I)
MUSIC_LOCAL_RE = re.compile(
    r"\b(?:local(?:ly)?|from\s+my\s+library|in\s+my\s+library|my\s+library)\b", re.I)
MUSIC_SMART_MIX_RE = re.compile(r"\b(?:smart\s*mix|smartmix)\b", re.I)
MUSIC_FILLER_RE = re.compile(
    r"\b(?:some|any|my|the|a|an|please|now|all|from|of|on|songs?|tracks?|music|"
    r"radio|stations?)\b", re.I)
SMART_MIX_KEYS = VALID_SMART_MIXES


def smart_mix_match(text: str) -> Optional[str]:
    low = text.lower()
    for key in SMART_MIX_KEYS:
        phrase = r"[\s_-]*".join(re.escape(part) for part in key.split("-"))
        match = re.search(r"\b" + phrase + r"\b", low)
        if not match:
            continue
        residual = low[:match.start()] + " " + low[match.end():]
        residual = re.sub(
            r"\b(?:smart\s*mix|smartmix|mix|music|songs?|play|some|my|the|a|an|"
            r"please|on|put|listen|to|start)\b", " ", residual)
        if not re.sub(r"[^a-z0-9]+", " ", residual).strip():
            return key
    return None


def playlist_name(rest: str) -> str:
    value = re.sub(r"\s+", " ", rest or "").strip(" .!?,;:")
    value = re.sub(r"\s+(?:please|now)$", "", value, flags=re.I).strip()
    match = re.match(
        r"^(?:(?:my|the|a|an)\s+)?playlists?\s+(?:named\s+|called\s+)?(.+)$",
        value, re.I)
    if not match:
        match = re.search(r"(.+?)\s+playlists?$", value, re.I)
    if not match:
        return ""
    name = re.sub(r"^(?:my|the|a|an)\s+", "", match.group(1).strip(), flags=re.I).strip()
    if not name or name.lower() in {"my", "the", "a", "an", "music", "songs", "favorites"}:
        return ""
    return name


def music_subject(text: str) -> str:
    return extract_music_genre(MUSIC_FILLER_RE.sub(" ", text or ""))


def music_request_rest(text: str) -> Optional[str]:
    """Return the request body after a music verb, or None when not music."""
    value = text or ""
    if is_compound_request(value) or MUSIC_EXCLUDE_RE.search(value):
        return None
    match = MUSIC_VERB_RE.match(value)
    if not match:
        return None
    rest = value[match.end():].strip(" .!?,;:")
    if not rest:
        return None
    if _MUSIC_START_RE.match(value):
        if not _MUSIC_START_SIGNAL_RE.search(rest):
            return None
        rest = re.sub(
            r"^(?:playing|listening(?:\s+to)?)\s+", "", rest, flags=re.I).strip()
        if not rest:
            return None
    return rest


def parse_music_intent(text: str) -> Optional[Dict[str, Any]]:
    """Parse a music playback ask into ``{mode, query}`` (kind added by server)."""
    rest = music_request_rest(text)
    if rest is None:
        return None
    modes: List[str] = []
    if MUSIC_FAVORITES_RE.search(rest):
        modes.append("favorites")
    if MUSIC_RADIO_RE.search(rest):
        modes.append("radio")
    if MUSIC_PLAYLIST_RE.search(rest):
        modes.append("playlist")
    if MUSIC_LOCAL_RE.search(rest):
        modes.append("local")
    smart_mix = smart_mix_match(rest)
    if smart_mix or MUSIC_SMART_MIX_RE.search(rest):
        modes.append("smart_mix")
    if len(set(modes)) > 1:
        return None
    if "favorites" in modes:
        residual = MUSIC_FILLER_RE.sub(" ", MUSIC_FAVORITES_RE.sub(" ", rest))
        residual = re.sub(r"[^a-z0-9]+", " ", residual).strip()
        return {"mode": "favorites", "query": ""} if not residual else None
    if "playlist" in modes:
        name = playlist_name(rest)
        return {"mode": "playlist", "query": name} if name else None
    if "radio" in modes:
        query = music_subject(MUSIC_RADIO_RE.sub(" ", rest))
        return {"mode": "radio", "query": query} if query else None
    if "local" in modes:
        query = music_subject(MUSIC_LOCAL_RE.sub(" ", rest))
        return {"mode": "local", "query": query} if query else None
    if "smart_mix" in modes:
        return {"mode": "smart_mix", "query": smart_mix} if smart_mix else None
    query = extract_music_genre(rest)
    return {"mode": "auto", "query": query} if query else None


def is_music_prompt(text: str) -> bool:
    return parse_music_intent(text) is not None


# ── Chart / ticker intent ────────────────────────────────────────────────────
CHART_WORD_RE = re.compile(r"\b(?:chart|charts|graph|graphs|plot|plots)\b", re.I)
PRICE_WORD_RE = re.compile(r"\b(?:price|prices)\b", re.I)
STOCK_WORD_RE = re.compile(
    r"\b(?:stock|stocks|share|shares|share\s+price|ticker|equity|equities|"
    r"nasdaq|nyse|dow|s&p|wall\s+street)\b", re.I)
CHART_EDIT_RE = re.compile(
    r"\b(?:edit|restyle|recolor|recolour|resize|redesign|styl(?:e|ing)|colou?rs?|"
    r"fonts?|themes?|legends?|axis|axes|labels?|titles?|tooltips?|gridlines?|"
    r"smooth(?:ing)?|save|export|download|delete|remove|hide|rename|sort|zoom)\b"
    r"|\b(?:update|change|fix|modify)\b[^.?!]{0,25}\b(?:chart|graph|plot|it|this|"
    r"that|colou?r|style|title|axis|legend|label|range)\b"
    r"|\badd\b[^.?!]{0,25}\b(?:legend|label|title|axis|colou?r|line|series|data|"
    r"chart|graph|plot)\b", re.I)
NONFIN_CHART_RE = re.compile(
    r"\b(?:expenses?|budget|spending|sales|revenue|profits?|population|temperatures?|"
    r"weather|climate|emissions?|gdp|cpu|ram|memory|disk|bandwidth|latency|battery|"
    r"calories|weight|fitness|workouts?|sleep|study|students?|grades?|scores?|views?|"
    r"followers?|subscribers?|traffic|website|seo|growth|timeline|plan|schedule|"
    r"process|workflow|hierarchy|family|tree|network|mind\s*map|org(?:anization)?|"
    r"function|equation|math|sine|cosine|sin|cos|tan|salary|rent|debt|savings|"
    r"income|pollution|rainfall|market\s+share|exchange\s+rate|currenc(?:y|ies)|forex)\b",
    re.I)
AMBIGUOUS_CRYPTO_SYMBOLS = frozenset({
    "sol", "ada", "link", "uni", "dai", "dot", "atom", "near", "apt", "op",
    "ton", "cro", "sui", "sei", "wif", "mog", "arb", "turbo", "brett", "degen",
    "toshi",
})
KNOWN_EQUITY_TICKERS = frozenset({
    "nvda", "tsla", "aapl", "msft", "googl", "goog", "amzn", "meta", "amd",
    "intc", "nflx", "spy", "qqq", "voo", "iwm", "dia", "avgo", "tsm", "jpm",
    "pltr", "orcl", "crm", "adbe", "csco", "qcom", "wmt", "xom", "cvx", "pfe",
    "mrna", "baba",
})
KNOWN_CRYPTO_CASHTAGS = frozenset({
    "BTC", "ETH", "SOL", "DOGE", "XRP", "ADA", "LTC", "DOT", "AVAX", "LINK",
    "TRX", "MATIC", "SHIB", "PEPE", "UNI", "USDT", "USDC", "DAI", "XMR", "BONK",
    "WIF", "NEAR", "APT", "ARB", "OP", "CRO", "TON", "SUI", "SEI", "HBAR",
    "FLOKI", "MOG", "BRETT", "XLM", "ATOM", "BNB",
})
_TICKER_FILLER = frozenset(
    "and are can chart charts for get give how last latest market me month "
    "music news not please play plot price show sports stock the today top "
    "weather week what year you why vs ytd etf ipo gdp cpu ram api ceo usa "
    "gbp usd eur jpy".split())


def cashtag_symbols(text: str) -> List[str]:
    return [match.group(1).upper() for match in CASHTAG_RE.finditer(text or "")]


def classify_cashtag(symbol: str) -> Optional[str]:
    sym = (symbol or "").upper().lstrip("$")
    if sym in KNOWN_CRYPTO_CASHTAGS and sym.lower() in KNOWN_EQUITY_TICKERS:
        return None
    if sym in KNOWN_CRYPTO_CASHTAGS:
        return "crypto"
    if sym.lower() in KNOWN_EQUITY_TICKERS:
        return "stock"
    return None


def cashtag_asset_kind(text: str) -> Optional[str]:
    """Return ``stock``/``crypto`` for resolved cashtags, else unresolved/mixed.

    ``None`` means the text carries no cashtag at all.
    """
    symbols = cashtag_symbols(text)
    if not symbols:
        return None
    kinds = {classify_cashtag(symbol) for symbol in symbols}
    if None in kinds:
        return "unresolved"
    if len(kinds) != 1:
        return "mixed"
    return kinds.pop()


def has_crypto_signal(text: str) -> bool:
    value = text or ""
    if EVM_ADDR_RE.search(value):
        return True
    strong = ambiguous_hit = ambiguous_upper = False
    for match in CRYPTO_WORD_RE.finditer(value):
        token = match.group(0).lower()
        if token in AMBIGUOUS_CRYPTO_SYMBOLS:
            ambiguous_hit = True
            if match.group(0).isupper():
                ambiguous_upper = True
        else:
            strong = True
    low = value.lower()
    for key in KNOWN_CRYPTO_MAJORS:
        if key in AMBIGUOUS_CRYPTO_SYMBOLS:
            if re.search(r"\b" + re.escape(key) + r"\b", low):
                ambiguous_hit = True
                if re.search(r"\b" + re.escape(key.upper()) + r"\b", value):
                    ambiguous_upper = True
        elif re.search(r"\b" + re.escape(key) + r"\b", low):
            strong = True
    return strong or (ambiguous_hit and ambiguous_upper)


def has_ticker_token(text: str) -> bool:
    return _shared_has_ticker_token(
        text or "", known_words=KNOWN_EQUITY_TICKERS, filler=_TICKER_FILLER)


def chart_asset_kind(text: str) -> Optional[str]:
    """Return ``stock``/``crypto`` for a finance chart ask, else None."""
    value = text or ""
    if not (CHART_WORD_RE.search(value) or PRICE_WORD_RE.search(value)):
        return None
    if CHART_EDIT_RE.search(value) or NONFIN_CHART_RE.search(value):
        return None
    if is_compound_request(value):
        return None
    cashtag_kind = cashtag_asset_kind(value)
    if cashtag_kind in ("unresolved", "mixed"):
        return None
    if cashtag_kind:
        return cashtag_kind
    if STOCK_WORD_RE.search(value):
        return "stock"
    if has_crypto_signal(value):
        return "crypto"
    if has_ticker_token(value):
        return "stock"
    return None


def is_finance_chart_prompt(text: str) -> bool:
    return chart_asset_kind(text) in ("stock", "crypto")


def classify_prompt_bucket(text: str) -> str:
    """Classify an utterance as news|recipe|music|chart|other."""
    value = text or ""
    if is_compound_request(value):
        return "other"
    if is_news_prompt(value):
        return "news"
    if is_recipe_prompt(value):
        return "recipe"
    if is_music_prompt(value):
        return "music"
    if is_finance_chart_prompt(value):
        return "chart"
    return "other"
